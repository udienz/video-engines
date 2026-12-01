"""Dispatch durability and recovery (issues #29 and #31): the outbox, the relay, and fault injection.

Faults injected: the broker is down, a message is lost with the broker's data,
the Orchestrator stops between steps, and messages arrive twice, late, or in
the wrong order. None may lose work or let a stale execution publish.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from execsupport import (
    FakeWorker,
    at,
    attempts_of,
    chain_definition,
    promoted_artifact,
    publish,
    settings,
    start_instance,
    task,
    task_ids,
    workflow_state,
)
from sqlalchemy import Engine, select
from sqlalchemy import text as sql

from ve_contracts.models import DispatchMessageV1
from ve_orchestrator import notifications
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.execution import reconcile as reconcile_module
from ve_orchestrator.execution.dispatch import DramatiqPublisher, dispatch_ready, relay_outbox
from ve_orchestrator.execution.reconcile import reconcile, tick
from ve_orchestrator.metrics import OUTBOX_PUBLISH_FAILURES, TICK_FAILURES
from ve_persistence.db import make_engine
from ve_persistence.schema import dispatch_outbox

pytestmark = pytest.mark.integration

CFG = settings(timeouts_seconds={"echo": 3600})
NOTIFY = notifications.NotificationSettings()
HALF = lambda: 0.5  # noqa: E731


class MemoryPublisher:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.queues: list[str] = []
        self.down = False

    def publish(self, message: dict[str, Any], queue: str) -> None:
        if self.down:
            raise ConnectionError("broker is down")
        self.messages.append(dict(message))
        self.queues.append(queue)


def dispatch(engine: Engine, now: Any, *, prefix: str | None = None) -> int:
    cfg = (
        CFG if prefix is None else settings(timeouts_seconds={"echo": 3600}, dispatch_queue=prefix)
    )
    with engine.begin() as conn:
        return dispatch_ready(conn, cfg, now=now)


def relay(engine: Engine, publisher: Any, now: Any) -> int:
    with engine.begin() as conn:
        return relay_outbox(conn, publisher, now=now)


def outbox(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(dispatch_outbox).order_by(dispatch_outbox.c.id)))


def one_task(engine: Engine) -> tuple[FakeWorker, UUID, UUID]:
    publish(engine, "one", chain_definition(1, with_artifacts=False))
    worker = FakeWorker.register(engine, CFG)
    instance = start_instance(engine, "one")
    return worker, instance, task_ids(engine, instance)["t0"]


def test_a_message_goes_to_the_queue_of_the_workers_node(engine: Engine) -> None:
    one_task(engine)
    publisher = MemoryPublisher()
    dispatch(engine, at(1))
    (row,) = outbox(engine)
    assert row.queue == "ve.dispatch.n1"
    relay(engine, publisher, at(2))
    assert publisher.queues == ["ve.dispatch.n1"]


def test_the_relay_publishes_the_contract_message_once(engine: Engine) -> None:
    w, _, t0 = one_task(engine)
    publisher = MemoryPublisher()
    dispatch(engine, at(1))
    (row,) = outbox(engine)
    assert row.published_at is None
    assert relay(engine, publisher, at(2)) == 1
    assert relay(engine, publisher, at(3)) == 0  # nothing left to publish
    attempt = attempts_of(engine, t0)[0]
    assert publisher.messages == [
        {
            "schema_version": 1,
            "task_id": str(t0),
            "attempt_id": str(attempt.id),
            "worker_id": str(w.id),
        }
    ]
    DispatchMessageV1.model_validate(
        publisher.messages[0]
    )  # exactly the versioned contract, nothing more
    (row,) = outbox(engine)
    assert row.published_at == at(2) and row.publish_attempts == 1


def test_a_broker_outage_leaves_the_message_for_the_next_pass(engine: Engine) -> None:
    _, _, _ = one_task(engine)
    publisher = MemoryPublisher()
    publisher.down = True
    dispatch(engine, at(1))
    before = OUTBOX_PUBLISH_FAILURES._value.get()
    assert relay(engine, publisher, at(2)) == 0
    (row,) = outbox(engine)
    assert (row.published_at, row.publish_attempts, row.last_error_code) == (
        None,
        1,
        "ConnectionError",
    )
    assert OUTBOX_PUBLISH_FAILURES._value.get() == before + 1
    publisher.down = False  # the broker came back
    assert relay(engine, publisher, at(10)) == 1
    (row,) = outbox(engine)
    assert (row.published_at, row.last_error_code) == (at(10), None)
    assert len(publisher.messages) == 1


def test_a_crash_after_publishing_republishes_and_duplicates_are_harmless(engine: Engine) -> None:
    worker, _, t0 = one_task(engine)
    publisher = MemoryPublisher()
    dispatch(engine, at(1))
    with pytest.raises(RuntimeError), engine.begin() as conn:
        relay_outbox(conn, publisher, now=at(2))
        raise RuntimeError("crash before the row was marked published")
    assert outbox(engine)[0].published_at is None
    assert relay(engine, publisher, at(3)) == 1
    assert (
        len(publisher.messages) == 2 and publisher.messages[0] == publisher.messages[1]
    )  # at-least-once

    attempt_id = UUID(publisher.messages[0]["attempt_id"])
    first = worker.claim(attempt_id, at(4))
    second = worker.claim(UUID(publisher.messages[1]["attempt_id"]), at(4.5))
    assert (first.generation, second.generation) == (1, 1)
    assert task(engine, t0).attempt_count == 1  # one execution, not two


def test_a_restarted_orchestrator_finishes_what_the_old_one_started(
    engine: Engine, fresh_database_url: str
) -> None:
    worker, _, t0 = one_task(engine)
    dispatch(
        engine, at(1)
    )  # the first Orchestrator committed the dispatch, then died before publishing
    assert outbox(engine)[0].published_at is None

    restarted = make_engine(fresh_database_url)
    try:
        publisher = MemoryPublisher()
        result = tick(restarted, publisher, [], NOTIFY, CFG, now=at(5))
        assert result["published"] == 1
        attempt_id = UUID(publisher.messages[0]["attempt_id"])
    finally:
        restarted.dispose()
    worker.claim(attempt_id, at(6))
    assert task(engine, t0).state == "CLAIMED"


def test_duplicate_delayed_and_reordered_messages_cannot_corrupt_state(engine: Engine) -> None:
    worker, instance, t0 = one_task(engine)
    publisher = MemoryPublisher()
    dispatch(engine, at(1))
    relay(engine, publisher, at(1))
    first = UUID(publisher.messages[0]["attempt_id"])
    reconcile(engine, CFG, now=at(70), rng=HALF)  # the first dispatch was never claimed
    worker.beat(at(70))
    dispatch(engine, at(71))
    relay(engine, publisher, at(71))
    second = UUID(publisher.messages[1]["attempt_id"])
    assert first != second

    # The newer message arrives first; the delayed older one arrives after the claim.
    claimed = worker.claim(second, at(72))
    assert claimed.generation == 3
    with pytest.raises(ConflictError) as late:
        worker.claim(first, at(73))
    assert late.value.code == "attempt.stale"
    assert worker.claim(second, at(74)).generation == 3  # a duplicate of the newer message
    worker.start(second, 3, at(74))
    worker.complete(second, 3, at(75))
    assert workflow_state(engine, instance) == "SUCCEEDED"
    with pytest.raises(ConflictError):
        worker.complete(first, 1, at(76))  # nor can the old generation publish after the fact
    assert [a.state for a in attempts_of(engine, t0)] == ["FENCED", "SUCCEEDED"]


def test_dramatiq_carries_the_message_through_a_real_redis(engine: Engine, redis_url: str) -> None:
    from dramatiq.brokers.redis import RedisBroker

    w, _, t0 = one_task(engine)
    queue = f"ve.test.{t0.hex[:8]}.n1"  # the queue of node n1
    publisher = DramatiqPublisher(redis_url)
    consumer_broker = RedisBroker(url=redis_url)  # type: ignore[no-untyped-call]
    consumer_broker.declare_queue(queue)
    consumer = consumer_broker.consume(queue, timeout=2000)
    try:
        dispatch(engine, at(1), prefix=queue.removesuffix(".n1"))
        assert relay(engine, publisher, at(2)) == 1
        message = next(consumer)
        assert message is not None
        assert message.actor_name == "dispatch-message" and message.queue_name == queue
        attempt = attempts_of(engine, t0)[0]
        assert message.kwargs == {
            "schema_version": 1,
            "task_id": str(t0),
            "attempt_id": str(attempt.id),
            "worker_id": str(w.id),
        }
        consumer.ack(message)
    finally:
        consumer.close()
        consumer_broker.close()
        publisher.close()


def test_a_message_lost_with_the_broker_is_dispatched_again(engine: Engine, redis_url: str) -> None:
    import redis

    worker, instance, t0 = one_task(engine)
    prefix = f"ve.test.{t0.hex[:8]}"
    queue = f"{prefix}.n1"
    publisher = DramatiqPublisher(redis_url)
    client = redis.Redis.from_url(redis_url)
    try:
        dispatch(engine, at(1), prefix=prefix)
        relay(engine, publisher, at(1))  # published, and marked as such in PostgreSQL
        for key in client.scan_iter(match=f"dramatiq:{queue}*"):
            client.delete(key)  # the broker lost its data
        assert client.llen(f"dramatiq:{queue}") == 0

        reconcile(engine, CFG, now=at(70), rng=HALF)  # PostgreSQL knows nobody claimed it
        worker.beat(at(70))
        dispatch(engine, at(71), prefix=prefix)
        assert relay(engine, publisher, at(71)) == 1
        assert client.llen(f"dramatiq:{queue}") == 1  # a fresh message is waiting
        attempt = worker.current_attempt(t0)
        assert attempt.attempt_number == 2
        worker.run(t0, at(72))
        assert workflow_state(engine, instance) == "SUCCEEDED"
    finally:
        for key in client.scan_iter(match=f"dramatiq:{queue}*"):
            client.delete(key)
        client.close()
        publisher.close()


def test_a_down_redis_is_recorded_not_fatal(engine: Engine) -> None:
    _, _, _ = one_task(engine)
    dispatch(engine, at(1))
    broken = DramatiqPublisher("redis://127.0.0.1:1/0")
    assert relay(engine, broken, at(2)) == 0
    (row,) = outbox(engine)
    assert row.published_at is None and row.publish_attempts == 1
    assert row.last_error_code is not None


def test_a_failing_stage_does_not_stop_the_others(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    one_task(engine)
    publisher = MemoryPublisher()

    def explode(*args: Any, **kwargs: Any) -> int:
        raise RuntimeError("dispatch bug")

    monkeypatch.setattr(reconcile_module, "dispatch_ready", explode)
    before = TICK_FAILURES._value.get()
    result = tick(engine, publisher, [], NOTIFY, CFG, now=at(1))
    assert "dispatched" not in result and result["reconciled"] == 0 and result["published"] == 0
    assert TICK_FAILURES._value.get() == before + 1
    monkeypatch.undo()
    assert tick(engine, publisher, [], NOTIFY, CFG, now=at(2))["dispatched"] == 1


def test_the_whole_loop_runs_a_workflow_with_nothing_but_ticks(engine: Engine) -> None:
    """Orchestrator ticks, a dispatch-agent stand-in reading messages, and a worker: three tasks end to end."""
    publish(engine, "chain", chain_definition(3))
    worker = FakeWorker.register(engine, CFG)
    instance = start_instance(engine, "chain")
    publisher = MemoryPublisher()
    handled = 0
    for step in range(1, 40):
        now = at(step * 5)
        worker.beat(now)
        tick(engine, publisher, [], NOTIFY, CFG, now=now)
        while handled < len(publisher.messages):  # the agent hands each message to the worker
            attempt_id = UUID(publisher.messages[handled]["attempt_id"])
            handled += 1
            with engine.connect() as conn:
                node_id = conn.execute(
                    sql(
                        "SELECT t.node_id FROM task_attempt a JOIN task_instance t ON t.id = a.task_id WHERE a.id = :a"
                    ),
                    {"a": attempt_id},
                ).scalar_one()
            outputs = (
                {"a0": promoted_artifact(engine)}
                if node_id == "t0"
                else ({"a1": promoted_artifact(engine)} if node_id == "t1" else {})
            )
            claimed = worker.claim(attempt_id, now)
            worker.start(attempt_id, claimed.generation, now)
            worker.complete(attempt_id, claimed.generation, now, outputs)
        if workflow_state(engine, instance) == "SUCCEEDED":
            break
    assert workflow_state(engine, instance) == "SUCCEEDED"
    assert handled == 3 and len(publisher.messages) == 3
