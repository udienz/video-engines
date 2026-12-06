"""Queue wait, attempt duration, and worker heartbeat age as Prometheus metrics."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from test_worker_gateway import ECHO, Worker, claimed, client, one_task  # noqa: F401

from ve_orchestrator.metrics import REGISTRY, StateCollector

pytestmark = pytest.mark.integration


def sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_a_claim_records_the_queue_wait_and_a_result_records_the_duration(
    client: TestClient,  # noqa: F811
    engine: Engine,
) -> None:
    waits = sample("ve_task_queue_wait_seconds_count", task_class="echo")
    done = sample("ve_attempt_duration_seconds_count", task_class="echo", outcome="succeeded")
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    attempt = claimed(engine, w, t0)["attempt_id"]
    assert sample("ve_task_queue_wait_seconds_count", task_class="echo") == waits + 1
    w.post(f"/attempts/{attempt}/start", {"generation": 1})
    assert (
        w.post(f"/attempts/{attempt}/complete", {"generation": 1, "outputs": {}}).status_code == 200
    )
    assert (
        sample("ve_attempt_duration_seconds_count", task_class="echo", outcome="succeeded")
        == done + 1
    )


def test_a_reported_failure_records_the_duration_with_its_outcome(
    client: TestClient,  # noqa: F811
    engine: Engine,
) -> None:
    failed = sample("ve_attempt_duration_seconds_count", task_class="echo", outcome="failed")
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    attempt = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{attempt}/start", {"generation": 1})
    reply = w.post(
        f"/attempts/{attempt}/fail",
        {"generation": 1, "failure_class": "fatal", "reason_code": "x.y"},
    )
    assert reply.status_code == 200
    assert (
        sample("ve_attempt_duration_seconds_count", task_class="echo", outcome="failed")
        == failed + 1
    )


def test_the_heartbeat_age_of_a_worker_is_a_gauge_from_the_database(
    client: TestClient,  # noqa: F811
    engine: Engine,
) -> None:
    w = Worker(client, engine, "w1")
    assert w.post("/workers/heartbeat", {"telemetry": {}}).status_code == 204  # before it registers
    families = {f.name: f for f in StateCollector(engine).collect()}
    ages = {
        s.labels["worker"]: s.value for s in families["ve_worker_heartbeat_age_seconds"].samples
    }
    assert "w1" not in ages or ages["w1"] >= 0  # absent until a heartbeat is recorded
    assert w.register().status_code == 200
    assert w.post("/workers/heartbeat", {"telemetry": {}}).status_code == 204
    families = {f.name: f for f in StateCollector(engine).collect()}
    ages = {
        s.labels["worker"]: s.value for s in families["ve_worker_heartbeat_age_seconds"].samples
    }
    assert 0 <= ages["w1"] < 30
