"""The Orchestrator service: /metrics from PostgreSQL, and the scheduler running inside it."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import pytest
from execsupport import (
    FakeWorker,
    at,
    chain_definition,
    publish,
    settings,
    start_instance,
    task,
    task_ids,
)
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry, generate_latest
from sqlalchemy import Engine

from ve_orchestrator.app import create_app
from ve_orchestrator.config import OrchestratorSettings
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.metrics import StateCollector
from ve_persistence.db import make_engine
from ve_shared.config import load_settings

pytestmark = pytest.mark.integration

CFG = settings(timeouts_seconds={"echo": 3600})


def test_state_collector_reports_queue_and_capacity_from_the_database(engine: Engine) -> None:
    publish(engine, "one", chain_definition(1, with_artifacts=False))
    FakeWorker.register(engine, CFG, "w1")
    t0 = task_ids(engine, start_instance(engine, "one"))["t0"]
    registry = CollectorRegistry()
    registry.register(StateCollector(engine))

    def scrape() -> str:
        return generate_latest(registry).decode()

    before = scrape()
    assert 've_tasks{state="READY"} 1.0' in before
    assert "ve_tasks_ready_undispatched 1.0" in before
    assert "ve_dispatch_outbox_unpublished 0.0" in before
    assert 've_worker_slots{kind="total",worker="w1"} 1.0' in before

    with engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(1))
    after = scrape()
    assert 've_tasks{state="DISPATCHED"} 1.0' in after
    assert "ve_dispatch_outbox_unpublished 1.0" in after
    assert "ve_attempts_active 1.0" in after
    assert 've_worker_slots{kind="used",worker="w1"} 1.0' in after
    assert (
        "ve_dispatch_outbox_oldest_age_seconds" in after and task(engine, t0).state == "DISPATCHED"
    )


def test_a_scrape_never_takes_the_service_down() -> None:
    unreachable = make_engine("postgresql://nobody:x@127.0.0.1:1/none")
    registry = CollectorRegistry()
    registry.register(StateCollector(unreachable))
    assert generate_latest(registry) == b""  # no samples and no exception
    unreachable.dispose()


def test_the_metrics_endpoint_includes_counters_and_database_gauges(
    engine: Engine, fresh_database_url: str, redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    monkeypatch.setenv("VE_REDIS_URL", redis_url)
    app = create_app(load_settings(OrchestratorSettings))
    body = TestClient(app).get("/metrics").text
    for name in (
        "ve_service_info",
        "ve_task_transitions_total",
        "ve_stale_rejections_total",
        "ve_dispatch_outbox_unpublished",
        "ve_attempts_active",
        "ve_notifications_pending",
    ):
        assert name in body, name


def test_the_scheduler_runs_inside_the_service_and_stops_with_it(
    engine: Engine, fresh_database_url: str, redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import redis

    publish(engine, "one", chain_definition(1, with_artifacts=False))
    worker = FakeWorker.register(engine, CFG)
    # The running scheduler uses the real clock; a heartbeat stamped at import time goes stale
    # (lease_seconds) when the suite has been running for a while.
    worker.beat(datetime.now(UTC))
    t0 = task_ids(engine, start_instance(engine, "one"))["t0"]
    queue = f"ve.test.svc.{t0.hex[:8]}"
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    monkeypatch.setenv("VE_REDIS_URL", redis_url)
    monkeypatch.setenv("VE_EXEC_TICK_INTERVAL_SECONDS", "0.2")
    monkeypatch.setenv("VE_EXEC_DISPATCH_QUEUE", queue)
    monkeypatch.setenv("VE_EXEC_TIMEOUTS_SECONDS", '{"echo": 3600}')
    client = redis.Redis.from_url(redis_url)
    try:
        with TestClient(create_app(load_settings(OrchestratorSettings))):
            deadline = time.monotonic() + 15
            state: Any = None
            while time.monotonic() < deadline:
                state = task(engine, t0).state
                if state == "DISPATCHED" and client.llen(f"dramatiq:{queue}.n1") == 1:
                    break
                time.sleep(0.2)
        assert (
            state == "DISPATCHED"
        )  # dispatched by the running scheduler, with no test code calling tick
        assert client.llen(f"dramatiq:{queue}.n1") == 1  # and its message reached Redis
    finally:
        for key in client.scan_iter(match=f"dramatiq:{queue}*"):
            client.delete(key)
        client.close()
