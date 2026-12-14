"""The task lifecycle through the same operations the Worker Gateway will call."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from execsupport import (
    OWNER,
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
from sqlalchemy import Engine, select, update

from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.execution.control import (
    cancel_task,
    cancel_workflow,
    restart_cancelled_task,
    retry_held_task,
)
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.execution.reconcile import reconcile
from ve_orchestrator.execution.scheduling import NO_ELIGIBLE_WORKER
from ve_orchestrator.metrics import STALE_REJECTIONS
from ve_persistence.schema import audit_event, notification, task_artifact, task_instance

pytestmark = pytest.mark.integration

CFG = settings()
HALF = lambda: 0.5  # noqa: E731  (jitter-free backoff)


LONG = settings(timeouts_seconds={"echo": 3600})  # the deadline stays out of the way


def dispatch(engine: Engine, now: Any, cfg: Any = CFG) -> int:
    with engine.begin() as conn:
        return dispatch_ready(conn, cfg, now=now)


def one_task(engine: Engine, key: str = "one") -> tuple[FakeWorker, UUID, UUID]:
    publish(engine, key, chain_definition(1, with_artifacts=False))
    worker = FakeWorker.register(engine, CFG)
    instance = start_instance(engine, key)
    return worker, instance, task_ids(engine, instance)["t0"]


def count(engine: Engine, table: Any, *where: Any) -> int:
    with engine.connect() as conn:
        return len(conn.execute(select(table).where(*where)).all())


def test_a_chain_runs_to_success_with_artifacts(engine: Engine) -> None:
    publish(engine, "chain", chain_definition(2))
    worker = FakeWorker.register(engine, CFG)
    instance = start_instance(engine, "chain")
    ids = task_ids(engine, instance)

    assert dispatch(engine, at(1)) == 1  # only t0 is ready
    assert task(engine, ids["t1"]).state == "PENDING"
    t0 = task(engine, ids["t0"])
    assert (t0.state, t0.generation, t0.timeout_seconds) == ("DISPATCHED", 1, 60)
    attempt = worker.current_attempt(ids["t0"])
    assert attempt.worker_id == worker.id
    assert attempt.placement["selected"] == str(worker.id)

    claimed = worker.claim(attempt.id, at(2))
    assert (claimed.generation, claimed.timeout_seconds) == (1, 60)
    assert claimed.spec["id"] == "t0"
    assert (task(engine, ids["t0"]).state, task(engine, ids["t0"]).attempt_count) == ("CLAIMED", 1)
    assert worker.start(attempt.id, 1, at(3)) == at(63)  # the timeout clock starts at start
    worker.progress(attempt.id, 1, "rendering", None, at(4))
    assert (task(engine, ids["t0"]).phase, task(engine, ids["t0"]).progress_percent) == (
        "rendering",
        None,
    )
    worker.progress(attempt.id, 1, "rendering", 40.0, at(5))
    assert float(task(engine, ids["t0"]).progress_percent) == 40.0

    worker.complete(attempt.id, 1, at(6), {"a0": promoted_artifact(engine)})
    assert task(engine, ids["t0"]).state == "SUCCEEDED"
    t1 = task(engine, ids["t1"])
    assert t1.state == "READY" and t1.ready_at is not None  # the dependency is satisfied
    assert workflow_state(engine, instance) == "RUNNING"

    assert dispatch(engine, at(7)) == 1
    worker.run(ids["t1"], at(8))
    assert workflow_state(engine, instance) == "SUCCEEDED"
    assert count(engine, task_artifact) == 1
    with engine.connect() as conn:
        actions = conn.execute(select(audit_event.c.action)).scalars().all()
    assert actions.count("task.transition") >= 8  # every transition is audited
    assert "workflow_instance.state" in actions


def test_a_result_needs_every_declared_output_promoted_and_of_the_right_type(
    engine: Engine,
) -> None:
    publish(engine, "chain", chain_definition(2))
    worker = FakeWorker.register(engine, CFG)
    ids = task_ids(engine, start_instance(engine, "chain"))
    dispatch(engine, at(1))
    attempt = worker.current_attempt(ids["t0"])
    worker.claim(attempt.id, at(2))
    worker.start(attempt.id, 1, at(2))

    pending = promoted_artifact(engine)
    with engine.begin() as conn:
        from ve_persistence.schema import artifact

        conn.execute(
            update(artifact)
            .where(artifact.c.id == pending)
            .values(state="PENDING", promoted_at=None)
        )
    cases = [
        ({}, "missing"),
        ({"a0": pending}, "not promoted"),
        ({"a0": promoted_artifact(engine, "video.master")}, "type"),
    ]
    for outputs, _ in cases:
        with pytest.raises(UnprocessableError) as caught:
            worker.complete(attempt.id, 1, at(3), outputs)
        assert caught.value.code == "result.artifact_invalid"
    assert task(engine, ids["t0"]).state == "RUNNING"  # nothing was accepted
    assert task(engine, ids["t1"]).state == "PENDING"
    assert count(engine, task_artifact) == 0


def test_claim_is_idempotent_complete_is_idempotent_and_the_wrong_worker_is_refused(
    engine: Engine,
) -> None:
    publish(engine, "chain", chain_definition(2))
    worker = FakeWorker.register(engine, CFG, "w1")
    other = FakeWorker.register(engine, CFG, "w2")
    ids = task_ids(engine, start_instance(engine, "chain"))
    dispatch(engine, at(1))
    attempt = worker.current_attempt(ids["t0"])
    intruder = other if attempt.worker_id == worker.id else worker
    owner = worker if intruder is other else other

    with pytest.raises(ConflictError) as wrong:
        intruder.claim(attempt.id, at(2))
    assert wrong.value.code == "attempt.not_assigned"

    first = owner.claim(attempt.id, at(2))
    again = owner.claim(attempt.id, at(2.5))  # a duplicate message
    assert (again.generation, again.attempt_id) == (first.generation, first.attempt_id)
    assert task(engine, ids["t0"]).attempt_count == 1
    owner.start(attempt.id, 1, at(3))
    outputs = {"a0": promoted_artifact(engine)}
    owner.complete(attempt.id, 1, at(4), outputs)
    owner.complete(attempt.id, 1, at(5), outputs)  # reported twice
    assert count(engine, task_artifact) == 1


def test_a_fenced_execution_can_no_longer_report(engine: Engine) -> None:
    worker, instance, t0 = one_task(engine)
    dispatch(engine, at(1), LONG)
    attempt = worker.current_attempt(t0)
    worker.claim(attempt.id, at(2))
    worker.start(attempt.id, 1, at(3))

    assert (
        sum(reconcile(engine, CFG, now=at(70), rng=HALF).values()) == 0
    )  # lease 60 s + grace 15 s: not yet
    # A late heartbeat must not revive the attempt before the next scheduler tick.
    with pytest.raises(ConflictError) as late:
        worker.heartbeat(attempt.id, 1, at(79))
    assert late.value.code == "attempt.lease_expired"
    assert reconcile(engine, CFG, now=at(79), rng=HALF)["lease_expired"] == 1
    after = task(engine, t0)
    assert (after.state, after.generation, after.state_reason_code) == (
        "RETRY_WAIT",
        2,
        "lease.expired",
    )
    assert attempts_of(engine, t0)[0].state == "FENCED"
    before = STALE_REJECTIONS.labels("heartbeat")._value.get()

    for call in (
        lambda: worker.heartbeat(attempt.id, 1, at(80)),
        lambda: worker.progress(attempt.id, 1, "late", 90.0, at(80)),
        lambda: worker.complete(attempt.id, 1, at(80)),
        lambda: worker.fail(attempt.id, 1, at(80)),
        lambda: worker.confirm_cancelled(attempt.id, 1, at(80)),
    ):
        with pytest.raises(ConflictError) as stale:
            call()
        assert stale.value.code == "attempt.stale"
    assert STALE_REJECTIONS.labels("heartbeat")._value.get() == before + 1
    assert task(engine, t0).state == "RETRY_WAIT"  # nothing the stale worker said changed anything

    # Recovery: backoff 30 s, then a fresh attempt with a newer generation.
    reconcile(engine, CFG, now=at(111), rng=HALF)
    assert task(engine, t0).state == "READY"
    worker.beat(at(111))
    assert dispatch(engine, at(112), LONG) == 1
    new = worker.current_attempt(t0)
    assert (new.attempt_number, new.generation) == (2, 3)
    with pytest.raises(ConflictError):
        worker.claim(attempt.id, at(113))  # the old message arrives late
    worker.claim(new.id, at(113))
    worker.start(new.id, 3, at(113))
    # The exact grace boundary still permits renewal.
    assert worker.heartbeat(new.id, 3, at(188)).lease_expires_at == at(248)
    worker.complete(new.id, 3, at(189))
    assert workflow_state(engine, instance) == "SUCCEEDED"


def test_transient_failures_retry_with_backoff_then_hold(engine: Engine) -> None:
    worker, instance, t0 = one_task(engine)
    now = 1.0
    for execution in (1, 2):
        worker.beat(at(now))
        assert dispatch(engine, at(now)) == 1
        attempt = worker.current_attempt(t0)
        claimed = worker.claim(attempt.id, at(now + 1))
        worker.start(attempt.id, claimed.generation, at(now + 1))
        assert (
            worker.fail(
                attempt.id,
                claimed.generation,
                at(now + 2),
                "transient",
                "nas.unavailable",
                rng=HALF,
            ).value
            == "RETRY_WAIT"
        )
        waiting = task(engine, t0)
        wait = 30 * 2 ** (execution - 1)
        assert waiting.next_eligible_at == at(now + 2 + wait)
        assert dispatch(engine, at(now + 3)) == 0  # not before the backoff ends
        now += 2 + wait
        reconcile(engine, CFG, now=at(now), rng=HALF)
        assert task(engine, t0).state == "READY"

    worker.beat(at(now))
    assert dispatch(engine, at(now)) == 1
    attempt = worker.current_attempt(t0)
    claimed = worker.claim(attempt.id, at(now + 1))
    worker.start(attempt.id, claimed.generation, at(now + 1))
    assert (
        worker.fail(
            attempt.id, claimed.generation, at(now + 2), "transient", "nas.unavailable"
        ).value
        == "HOLD"
    )
    held = task(engine, t0)
    assert (held.state, held.state_reason_code, held.attempt_count) == (
        "HOLD",
        "retry.exhausted",
        3,
    )
    assert workflow_state(engine, instance) == "FAILED"
    assert count(engine, notification) == 1

    # The owner fixes the cause and retries: a fresh budget, a new attempt.
    with engine.begin() as conn:
        retry_held_task(conn, t0, actor=OWNER, reason="NAS is back", now=at(now + 10))
    assert (task(engine, t0).state, task(engine, t0).attempt_count) == ("READY", 0)
    worker.beat(at(now + 10))
    dispatch(engine, at(now + 11))
    worker.run(t0, at(now + 12))
    assert workflow_state(engine, instance) == "SUCCEEDED"
    assert [a.attempt_number for a in attempts_of(engine, t0)] == [1, 2, 3, 4]


@pytest.mark.parametrize(
    ("failure_class", "reason"), [("fatal", "input.invalid"), ("unknown", "worker.crash")]
)
def test_fatal_and_unknown_failures_go_straight_to_hold(
    engine: Engine, failure_class: str, reason: str
) -> None:
    worker, _, t0 = one_task(engine)
    dispatch(engine, at(1))
    attempt = worker.current_attempt(t0)
    worker.claim(attempt.id, at(2))
    worker.start(attempt.id, 1, at(2))
    assert worker.fail(attempt.id, 1, at(3), failure_class, reason).value == "HOLD"
    held = task(engine, t0)
    assert (held.state, held.state_reason_code) == ("HOLD", reason)
    a = attempts_of(engine, t0)[0]
    assert (a.state, a.failure_class, a.failure_reason_code) == ("FAILED", failure_class, reason)


def test_an_unknown_failure_class_is_refused(engine: Engine) -> None:
    worker, _, t0 = one_task(engine)
    dispatch(engine, at(1))
    attempt = worker.current_attempt(t0)
    worker.claim(attempt.id, at(2))
    with pytest.raises(UnprocessableError) as caught:
        worker.fail(attempt.id, 1, at(3), "flaky", "x")
    assert caught.value.code == "failure.invalid_class"


def test_the_deadline_is_not_extended_by_heartbeats_and_ends_in_hold(engine: Engine) -> None:
    worker, instance, t0 = one_task(engine)
    dispatch(engine, at(1))
    attempt = worker.current_attempt(t0)
    worker.claim(attempt.id, at(2))
    assert worker.start(attempt.id, 1, at(2)) == at(62)
    for t in (20, 40, 60):
        assert worker.heartbeat(attempt.id, 1, at(t)).cancel_requested is False
    assert attempts_of(engine, t0)[0].deadline_at == at(62)  # heartbeats renew the lease only
    assert attempts_of(engine, t0)[0].lease_expires_at == at(120)

    assert reconcile(engine, CFG, now=at(63), rng=HALF)["timeout_stop"] == 1
    stopping = task(engine, t0)
    assert (stopping.state, stopping.state_reason_code) == ("CANCEL_REQUESTED", "task.timeout")
    beat = worker.heartbeat(attempt.id, 1, at(64))
    assert (beat.cancel_requested, beat.cancel_grace_seconds) == (True, 30)
    assert worker.confirm_cancelled(attempt.id, 1, at(65)).value == "HOLD"
    held = task(engine, t0)
    assert (held.state, held.state_reason_code) == ("HOLD", "task.timeout")  # not retried
    assert attempts_of(engine, t0)[0].state == "CANCELLED"
    assert workflow_state(engine, instance) == "FAILED"


def test_a_timeout_stop_ends_in_hold_even_if_the_worker_never_answers(engine: Engine) -> None:
    worker, _, t0 = one_task(engine)
    dispatch(engine, at(1))
    attempt = worker.current_attempt(t0)
    worker.claim(attempt.id, at(2))
    worker.start(attempt.id, 1, at(2))
    reconcile(engine, CFG, now=at(63), rng=HALF)
    assert task(engine, t0).state == "CANCEL_REQUESTED"
    assert (
        sum(reconcile(engine, CFG, now=at(70), rng=HALF).values()) == 0
    )  # still inside lease and grace
    assert reconcile(engine, CFG, now=at(80), rng=HALF)["lease_expired"] == 1
    held = task(engine, t0)
    assert (held.state, held.state_reason_code, held.generation) == ("HOLD", "task.timeout", 2)
    with pytest.raises(ConflictError):
        worker.complete(attempt.id, 1, at(81))  # the silent worker cannot publish afterwards


def test_cancelling_work_that_has_not_started_is_immediate_and_a_late_claim_is_refused(
    engine: Engine,
) -> None:
    worker, instance, t0 = one_task(engine)
    dispatch(engine, at(1))
    attempt = worker.current_attempt(t0)
    with engine.begin() as conn:
        assert (
            cancel_task(conn, t0, actor=OWNER, reason="not needed", now=at(2)).value == "CANCELLED"
        )
    assert attempts_of(engine, t0)[0].state == "CANCELLED"
    with pytest.raises(ConflictError) as late:
        worker.claim(attempt.id, at(3))  # the dispatch message is still in the queue
    assert late.value.code == "attempt.stale"
    with engine.begin() as conn:  # asking again changes nothing
        assert cancel_task(conn, t0, actor=OWNER, now=at(4)).value == "CANCELLED"
    # One cancelled task does not cancel the workflow (only an explicit workflow cancel does).
    assert workflow_state(engine, instance) == "BLOCKED"


def test_cancelling_a_running_task_needs_the_worker_and_is_idempotent(engine: Engine) -> None:
    worker, instance, t0 = one_task(engine)
    dispatch(engine, at(1))
    attempt = worker.current_attempt(t0)
    worker.claim(attempt.id, at(2))
    worker.start(attempt.id, 1, at(2))
    for _ in range(2):
        with engine.begin() as conn:
            assert (
                cancel_task(conn, t0, actor=OWNER, reason="stop", now=at(3)).value
                == "CANCEL_REQUESTED"
            )
    held = task(engine, t0)
    assert (held.cancel_requested_by, held.state) == ("owner-sub", "CANCEL_REQUESTED")
    assert workflow_state(engine, instance) == "RUNNING"  # not cancelled until the worker confirms
    assert worker.heartbeat(attempt.id, 1, at(4)).cancel_requested is True
    assert worker.confirm_cancelled(attempt.id, 1, at(5)).value == "CANCELLED"
    assert (
        worker.confirm_cancelled(attempt.id, 1, at(6)).value == "CANCELLED"
    )  # duplicate confirmation
    assert workflow_state(engine, instance) == "BLOCKED"  # see the previous test
    with engine.begin() as conn:
        restart_cancelled_task(conn, t0, actor=OWNER, reason="Resume", now=at(7))
    ready = task(engine, t0)
    assert ready.state == "READY" and ready.current_attempt_id is None
    assert ready.cancel_requested_at is None and ready.cancel_requested_by is None
    assert workflow_state(engine, instance) == "RUNNING"
    dispatch(engine, at(8))
    fresh = worker.current_attempt(t0)
    assert fresh.generation > attempt.generation and fresh.attempt_number == 2
    assert attempts_of(engine, t0)[0].state == "CANCELLED"
    worker.claim(fresh.id, at(9))
    assert not worker.heartbeat(fresh.id, fresh.generation, at(10)).cancel_requested
    with pytest.raises(ConflictError):
        worker.heartbeat(attempt.id, attempt.generation, at(11))


def test_cancel_of_an_unreachable_worker_completes_when_its_lease_is_fenced(engine: Engine) -> None:
    worker, _, t0 = one_task(engine)
    dispatch(engine, at(1))
    attempt = worker.current_attempt(t0)
    worker.claim(attempt.id, at(2))
    with engine.begin() as conn:
        cancel_task(conn, t0, actor=OWNER, now=at(3))
    assert task(engine, t0).state == "CANCEL_REQUESTED"  # the request is durable, not assumed done
    reconcile(engine, CFG, now=at(80), rng=HALF)
    assert task(engine, t0).state == "CANCELLED"


def test_a_result_that_beats_the_cancellation_is_kept(engine: Engine) -> None:
    publish(engine, "chain", chain_definition(2))
    worker = FakeWorker.register(engine, CFG)
    ids = task_ids(engine, start_instance(engine, "chain"))
    dispatch(engine, at(1))
    attempt = worker.current_attempt(ids["t0"])
    worker.claim(attempt.id, at(2))
    worker.start(attempt.id, 1, at(2))
    with engine.begin() as conn:
        cancel_task(conn, ids["t0"], actor=OWNER, now=at(3))
    worker.complete(attempt.id, 1, at(4), {"a0": promoted_artifact(engine)})
    done = task(engine, ids["t0"])
    assert (done.state, done.state_reason_code) == ("SUCCEEDED", "cancel.lost_race")
    assert count(engine, task_artifact) == 1  # the valid artifact is preserved


def test_cancelling_a_workflow_fans_out_and_keeps_finished_work(engine: Engine) -> None:
    publish(engine, "chain", chain_definition(3))
    worker = FakeWorker.register(engine, CFG)
    instance = start_instance(engine, "chain")
    ids = task_ids(engine, instance)
    dispatch(engine, at(1))
    worker.run(ids["t0"], at(2), outputs={"a0": promoted_artifact(engine)})
    dispatch(engine, at(3))
    attempt = worker.current_attempt(ids["t1"])
    worker.claim(attempt.id, at(4))
    worker.start(attempt.id, 1, at(4))

    with engine.begin() as conn:
        assert (
            cancel_workflow(conn, instance, actor=OWNER, reason="abandon", now=at(5))
            == "CANCEL_REQUESTED"
        )
    states = {n: task(engine, i).state for n, i in ids.items()}
    assert states == {"t0": "SUCCEEDED", "t1": "CANCEL_REQUESTED", "t2": "CANCELLED"}
    assert count(engine, task_artifact) == 1  # finished work and its artifacts stay
    worker.confirm_cancelled(attempt.id, 1, at(6))
    assert workflow_state(engine, instance) == "CANCELLED"
    with engine.begin() as conn:  # repeating it is harmless
        assert cancel_workflow(conn, instance, actor=OWNER, now=at(7)) == "CANCELLED"
    with pytest.raises(ConflictError) as finished, engine.begin() as conn:
        cancel_task(conn, ids["t0"], actor=OWNER, now=at(8))
    assert finished.value.code == "task.already_finished"


def test_an_unclaimed_dispatch_expires_without_using_the_retry_budget(engine: Engine) -> None:
    worker, _, t0 = one_task(engine)
    dispatch(engine, at(1))
    assert (
        reconcile(engine, CFG, now=at(70), rng=HALF)["lease_expired"] == 1
    )  # nobody claimed it in 60 s
    back = task(engine, t0)
    assert (back.state, back.attempt_count, back.state_reason_code) == (
        "READY",
        0,
        "dispatch.unclaimed",
    )
    worker.beat(at(70))
    assert dispatch(engine, at(71)) == 1
    new = worker.current_attempt(t0)
    assert (new.attempt_number, new.generation) == (2, 3)


def test_hard_gates_keep_the_task_ready_with_a_reason(engine: Engine) -> None:
    publish(engine, "one", chain_definition(1, with_artifacts=False))
    FakeWorker.register(engine, CFG, "gpu-less", capabilities=("media.ffmpeg.cpu",))
    t0 = task_ids(engine, start_instance(engine, "one"))["t0"]
    assert dispatch(engine, at(1)) == 0
    waiting = task(engine, t0)
    assert (waiting.state, waiting.state_reason_code) == ("READY", NO_ELIGIBLE_WORKER)
    assert attempts_of(engine, t0) == []


def test_a_silent_worker_is_not_used(engine: Engine) -> None:
    worker, _, t0 = one_task(engine)
    assert dispatch(engine, at(61)) == 0  # its last heartbeat was at T0, more than 60 s ago
    worker.beat(at(61))
    assert dispatch(engine, at(62)) == 1
    assert task(engine, t0).state == "DISPATCHED"


def test_priority_orders_dispatch_and_the_hard_limit_holds(engine: Engine) -> None:
    publish(engine, "one", chain_definition(1, with_artifacts=False))
    worker = FakeWorker.register(engine, CFG)  # one slot
    normal = task_ids(engine, start_instance(engine, "one", priority=50))["t0"]
    high = task_ids(engine, start_instance(engine, "one", priority=90))["t0"]
    low = task_ids(engine, start_instance(engine, "one", priority=10))["t0"]
    assert dispatch(engine, at(1)) == 1  # one slot: only the best task goes
    assert [task(engine, t).state for t in (high, normal, low)] == ["DISPATCHED", "READY", "READY"]
    assert task(engine, normal).state_reason_code == NO_ELIGIBLE_WORKER
    worker.run(high, at(2))
    worker.beat(at(2))
    dispatch(engine, at(3))
    assert task(engine, normal).state == "DISPATCHED"  # then normal, then low
    worker.run(normal, at(4))
    worker.beat(at(4))
    dispatch(engine, at(5))
    assert task(engine, low).state == "DISPATCHED"


def test_aging_lets_old_work_pass_newer_work_up_to_the_cap(engine: Engine) -> None:
    publish(engine, "one", chain_definition(1, with_artifacts=False))
    FakeWorker.register(engine, CFG)
    old = task_ids(engine, start_instance(engine, "one", priority=50))["t0"]
    newer = task_ids(engine, start_instance(engine, "one", priority=70))["t0"]
    with engine.begin() as conn:  # the old task has waited 25 minutes: 50 + 25 = 75 > 70
        conn.execute(
            update(task_instance).where(task_instance.c.id == old).values(ready_at=at(-25 * 60))
        )
    dispatch(engine, at(1))
    assert (task(engine, old).state, task(engine, newer).state) == ("DISPATCHED", "READY")


def test_aging_is_capped_so_old_normal_work_never_passes_high(engine: Engine) -> None:
    publish(engine, "one", chain_definition(1, with_artifacts=False))
    FakeWorker.register(engine, CFG)
    old = task_ids(engine, start_instance(engine, "one", priority=50))["t0"]
    high = task_ids(engine, start_instance(engine, "one", priority=90))["t0"]
    with (
        engine.begin() as conn
    ):  # two hours of waiting would be 170 without the cap; the cap makes it 80
        conn.execute(
            update(task_instance).where(task_instance.c.id == old).values(ready_at=at(-120 * 60))
        )
    dispatch(engine, at(1))
    assert (task(engine, high).state, task(engine, old).state) == ("DISPATCHED", "READY")


def test_a_task_class_without_a_timeout_is_held_instead_of_dispatched(engine: Engine) -> None:
    worker, _, t0 = one_task(engine)
    cfg = settings(timeouts_seconds={"render": 100})  # no entry for "echo"
    with engine.begin() as conn:
        dispatch_ready(conn, cfg, now=at(1))
    held = task(engine, t0)
    assert (held.state, held.state_reason_code) == ("HOLD", "timeout.unconfigured")
    assert attempts_of(engine, t0) == [] and worker.id is not None


def test_dispatch_is_atomic_with_its_outbox_row(engine: Engine) -> None:
    from ve_persistence.schema import dispatch_outbox

    _, _, t0 = one_task(engine)
    with pytest.raises(RuntimeError), engine.begin() as conn:
        assert dispatch_ready(conn, CFG, now=at(1)) == 1
        raise RuntimeError("crash before commit")
    assert task(engine, t0).state == "READY"
    assert attempts_of(engine, t0) == []
    assert count(engine, dispatch_outbox) == 0
    assert dispatch(engine, at(2)) == 1
    assert count(engine, dispatch_outbox) == 1


def test_a_wrong_fencing_token_is_refused_even_for_the_live_attempt(engine: Engine) -> None:
    """The token must match; knowing the attempt ID is not enough."""
    worker, _, t0 = one_task(engine)
    dispatch(engine, at(1))
    attempt = worker.current_attempt(t0)
    worker.claim(attempt.id, at(2))
    worker.start(attempt.id, 1, at(2))
    for call in (
        lambda: worker.heartbeat(attempt.id, 2, at(3)),
        lambda: worker.progress(attempt.id, 0, "x", None, at(3)),
        lambda: worker.complete(attempt.id, 99, at(3)),
        lambda: worker.fail(attempt.id, 2, at(3)),
        lambda: worker.confirm_cancelled(attempt.id, 2, at(3)),
        lambda: worker.start(attempt.id, 2, at(3)),
    ):
        with pytest.raises(ConflictError) as refused:
            call()
        assert refused.value.code == "attempt.stale"
    live = task(engine, t0)
    assert (live.state, live.generation, live.phase) == ("RUNNING", 1, None)  # untouched
    assert (
        worker.heartbeat(attempt.id, 1, at(4)).cancel_requested is False
    )  # the right token still works


def drift(engine: Engine) -> None:
    """Remove a projection row, as a failed partial restore or manual edit might."""
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM workflow_version_edge"))


def test_a_drifted_projection_blocks_dispatch_until_reconcile_rebuilds_it(engine: Engine) -> None:
    publish(engine, "chain", chain_definition(2))
    worker = FakeWorker.register(engine, CFG)
    instance = start_instance(engine, "chain")
    ids = task_ids(engine, instance)
    drift(engine)

    assert dispatch(engine, at(1)) == 0
    blocked = task(engine, ids["t0"])
    assert (blocked.state, blocked.state_reason_code) == (
        "READY",
        "definition.projection_unavailable",
    )
    assert attempts_of(engine, ids["t0"]) == []

    assert reconcile(engine, CFG, now=at(2), rng=HALF)["projection_rebuilt"] == 1
    assert (
        reconcile(engine, CFG, now=at(3), rng=HALF).get("projection_rebuilt", 0) == 0
    )  # repaired once
    assert dispatch(engine, at(4)) == 1
    worker.run(ids["t0"], at(5), outputs={"a0": promoted_artifact(engine)})
    with engine.connect() as conn:
        rebuilds = conn.execute(
            select(audit_event).where(audit_event.c.action == "projection.rebuild")
        ).all()
    assert len(rebuilds) == 1


def test_a_projection_that_cannot_be_rebuilt_stays_blocked_and_is_reported(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ve_orchestrator.definitions import projection, upgrade

    publish(engine, "chain", chain_definition(2))
    FakeWorker.register(engine, CFG)
    ids = task_ids(engine, start_instance(engine, "chain"))
    drift(engine)
    monkeypatch.setattr(
        projection, "REGISTRY", upgrade.UpgradeRegistry((), current=2, validate=lambda p: None)
    )

    assert reconcile(engine, CFG, now=at(2), rng=HALF)["projection_rebuild_failed"] == 1
    assert dispatch(engine, at(3)) == 0
    assert task(engine, ids["t0"]).state_reason_code == "definition.projection_unavailable"
