"""The dispatch agent against a real Redis: the only Dramatiq consumer on a node."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
import redis
from fastapi.testclient import TestClient

from ve_dispatch_agent.app import create_app
from ve_dispatch_agent.config import DispatchAgentSettings
from ve_orchestrator.execution.dispatch import DramatiqPublisher

pytestmark = pytest.mark.integration

TOKEN = "node-token-for-tests"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
TASK = "7d0f5c1e-2f4b-4b8e-9a51-3c2f0e6d9a10"
ATTEMPT = "0b6e8c34-5a7d-4f19-8e2b-91c4d7a3f650"
W1 = "11111111-1111-4111-8111-111111111111"
W2 = "22222222-2222-4222-8222-222222222222"


def settings(redis_url: str, queue: str, **kw: Any) -> DispatchAgentSettings:
    return DispatchAgentSettings(
        redis_url=redis_url,  # type: ignore[arg-type]
        queue=queue,
        node_token=TOKEN,  # type: ignore[arg-type]
        handoff_wait_seconds=kw.pop("handoff_wait_seconds", 3),
        **kw,
    )


@pytest.fixture
def queue(redis_url: str) -> Iterator[str]:
    name = f"ve.test.agent.{uuid.uuid4().hex[:8]}"
    yield name
    client = redis.Redis.from_url(redis_url)
    for key in client.scan_iter(match=f"dramatiq:{name}*"):
        client.delete(key)
    client.close()


def publish(redis_url: str, queue: str, **kw: Any) -> None:
    publisher = DramatiqPublisher(redis_url)
    try:
        publisher.publish(
            {"schema_version": 1, "task_id": TASK, "attempt_id": ATTEMPT, **kw}, queue
        )
    finally:
        publisher.close()


def llen(redis_url: str, queue: str) -> int:
    client = redis.Redis.from_url(redis_url)
    try:
        return int(client.llen(f"dramatiq:{queue}"))
    finally:
        client.close()


def outstanding(redis_url: str, queue: str) -> int:
    """Messages Dramatiq still holds: queued, or delivered and not acknowledged."""
    client = redis.Redis.from_url(redis_url)
    try:
        return int(client.hlen(f"dramatiq:{queue}.msgs"))
    finally:
        client.close()


def wake_in_thread(
    client: TestClient, worker: str, out: list[Any], wait: float = 8
) -> threading.Thread:
    def run() -> None:
        out.append(
            client.get("/v1/wake", params={"worker_id": worker, "wait": wait}, headers=HEADERS)
        )

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def test_a_waiting_worker_is_woken_and_the_message_is_acknowledged(
    redis_url: str, queue: str
) -> None:
    with TestClient(create_app(settings(redis_url, queue))) as client:
        out: list[Any] = []
        thread = wake_in_thread(client, W1, out)
        time.sleep(0.3)
        publish(redis_url, queue, worker_id=W1)
        thread.join(10)
    (response,) = out
    assert response.status_code == 200
    assert response.json() == {
        "schema_version": 1, "task_id": TASK, "attempt_id": ATTEMPT, "worker_id": W1,
    }  # fmt: skip
    assert outstanding(redis_url, queue) == 0  # acknowledged, nothing left to redeliver


def test_a_message_goes_only_to_the_worker_it_names(redis_url: str, queue: str) -> None:
    with TestClient(create_app(settings(redis_url, queue))) as client:
        first: list[Any] = []
        second: list[Any] = []
        t1 = wake_in_thread(client, W1, first, wait=4)
        t2 = wake_in_thread(client, W2, second, wait=4)
        time.sleep(0.3)
        publish(redis_url, queue, worker_id=W2)
        t1.join(10)
        t2.join(10)
    assert second[0].status_code == 200 and second[0].json()["worker_id"] == W2
    assert first[0].status_code == 204  # W1 kept waiting and was not woken


def test_with_no_worker_the_message_is_refused_and_acknowledged(redis_url: str, queue: str) -> None:
    with TestClient(create_app(settings(redis_url, queue, handoff_wait_seconds=0.3))) as client:
        publish(redis_url, queue, worker_id=W1)
        deadline = time.monotonic() + 8
        while (
            time.monotonic() < deadline
            and 'outcome="rejected_no_worker"' not in client.get("/metrics").text
        ):
            time.sleep(0.2)
        assert 'outcome="rejected_no_worker"' in client.get("/metrics").text
    assert outstanding(redis_url, queue) == 0  # reconciliation, not the queue, brings it back


def test_a_message_the_agent_does_not_understand_is_refused(redis_url: str, queue: str) -> None:
    with TestClient(create_app(settings(redis_url, queue))) as client:
        publisher = DramatiqPublisher(redis_url)
        publisher.publish({"schema_version": 2, "task_id": TASK, "attempt_id": ATTEMPT}, queue)
        publisher.close()
        deadline = time.monotonic() + 8
        while (
            time.monotonic() < deadline
            and 'outcome="rejected_invalid"' not in client.get("/metrics").text
        ):
            time.sleep(0.2)
        assert 'outcome="rejected_invalid"' in client.get("/metrics").text


def test_a_message_published_while_the_agent_was_down_is_delivered_after_it_starts(
    redis_url: str, queue: str
) -> None:
    publish(redis_url, queue, worker_id=W1)  # nobody is consuming yet
    assert llen(redis_url, queue) == 1
    with TestClient(create_app(settings(redis_url, queue))) as client:
        response = client.get("/v1/wake", params={"worker_id": W1, "wait": 8}, headers=HEADERS)
    assert response.status_code == 200 and response.json()["attempt_id"] == ATTEMPT


def test_the_wake_endpoint_needs_the_node_token(redis_url: str, queue: str) -> None:
    with TestClient(create_app(settings(redis_url, queue))) as client:
        for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": f"Basic {TOKEN}"}):
            r = client.get("/v1/wake", params={"worker_id": W1, "wait": 0.1}, headers=headers)
            assert r.status_code == 401 and r.json()["error"]["code"] == "auth.unauthorized"
        r = client.get("/v1/wake", params={"worker_id": "not-a-uuid"}, headers=HEADERS)
        assert r.status_code == 422


def test_a_worker_with_nothing_to_do_gets_204_and_a_redis_outage_does_not_stop_the_agent(
    queue: str,
) -> None:
    app = create_app(settings("redis://127.0.0.1:1/0", queue))
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 503  # not ready, but alive
        r = client.get("/v1/wake", params={"worker_id": W1, "wait": 0.2}, headers=HEADERS)
        assert r.status_code == 204
        assert "ve_agent_broker_errors_total" in client.get("/metrics").text
