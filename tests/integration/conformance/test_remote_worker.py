"""A worker with no Redis, no agent, and no access to the store's disk, against a live Gateway.

The worker pulls its assignments and moves every byte over HTTP (docs/architecture/
remote-render-worker.md). Everything else is real: PostgreSQL, the scheduler, the Gateway served
by uvicorn, and the SDK worker. The worker's ``storage_dir`` points at a path that does not
exist, so any attempt to use a shared directory would fail the test.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from execsupport import echo_task
from harness import EXEC_ENV, Cluster, LiveServer, RunningWorker
from sqlalchemy import Engine

from ve_artifacts import FilesystemStore
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.execution.reconcile import tick
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.notifications import NotificationSettings
from ve_worker import Worker, WorkerSettings
from ve_worker_dev.echo import EchoAdapter
from ve_worker_gateway import enroll
from ve_worker_gateway.app import create_app as create_gateway_app
from ve_worker_gateway.config import WorkerGatewaySettings

pytestmark = pytest.mark.integration

NODE = "remote-1"


class NoQueue:
    """Pull nodes publish nothing: a call here means a message went to a queue nobody reads."""

    def publish(self, message: dict[str, Any], queue: str) -> None:
        raise AssertionError(f"a pull node must not publish to {queue}")


class Remote:
    """The live cluster plus the means to start another worker on the same credentials."""

    def __init__(self, cluster: Cluster, new_worker: Any) -> None:
        self.cluster = cluster
        self.new_worker = new_worker
        self.extra: list[RunningWorker] = []

    def another(self) -> RunningWorker:
        running = self.new_worker()
        self.extra.append(running)
        running.start()
        return running


@pytest.fixture
def remote(
    engine: Engine, fresh_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Remote]:
    for name, value in EXEC_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("VE_EXEC_ASSIGNMENT_POLL_SECONDS", "0.1")
    monkeypatch.setenv("VE_EXEC_ASSIGNMENT_WAIT_MAX_SECONDS", "2")

    with engine.begin() as conn:
        _, token = enroll.enroll_worker(conn, NODE, "w1")
    FilesystemStore(tmp_path / "artifacts").initialize()
    gateway = LiveServer(
        create_gateway_app(
            WorkerGatewaySettings(database_url=fresh_database_url),  # type: ignore[arg-type]
            StorageSettings(dir=tmp_path / "artifacts"),
        )
    )
    url = gateway.start()
    unreachable = tmp_path / "no-shared-disk"  # never created: the worker cannot use it
    settings = WorkerSettings(
        gateway_url=url,
        worker_token=token,  # type: ignore[arg-type]
        transport="gateway",
        wake_wait_seconds=0.5,
        storage_dir=unreachable,
        scratch_dir=tmp_path / "scratch",
        transfer_backoff_seconds=0.05,
        shutdown_grace_seconds=0.3,
    )

    def new_worker() -> RunningWorker:
        return RunningWorker(Worker(settings, EchoAdapter(settings)))

    first = new_worker()
    execution = ExecutionSettings(pull_nodes=[NODE])
    stop = threading.Event()

    def scheduler() -> None:
        while not stop.is_set():
            tick(engine, NoQueue(), (), NotificationSettings(), execution)
            stop.wait(0.2)

    thread = threading.Thread(target=scheduler, daemon=True)
    thread.start()
    first.start()
    cluster = Cluster(engine, "", "", execution, first, settings, NODE)
    handle = Remote(cluster, new_worker)
    try:
        yield handle
    finally:
        for running in (first, *handle.extra):
            running.stop()
        stop.set()
        thread.join(10)
        gateway.stop()


def run_chain(cluster: Cluster, length: int = 2) -> Any:
    cluster.chain("chain", length)
    return cluster.start("chain")


def test_a_worker_without_a_shared_disk_runs_a_chain_and_passes_the_artifact(
    remote: Remote, tmp_path: Path
) -> None:
    cluster = remote.cluster
    instance = run_chain(cluster)
    cluster.wait("workflow done", lambda: cluster.instance_state(instance) == "SUCCEEDED")

    rows = cluster.query("SELECT state, sha256 FROM artifact ORDER BY created_at")
    assert [r.state for r in rows] == ["PROMOTED"]
    assert not cluster.settings.storage_dir.exists()  # the worker never saw the store's disk
    assert cluster.query("SELECT count(*) AS n FROM dispatch_outbox")[0].n == 0
    assert sorted(set(remote.cluster.worker.outcomes)) == ["completed"]
    # The second task reads its input with ctx.stage_input, which fails without a working fetch:
    # its success is the proof that the bytes came over HTTP, as no other store exists here.
    assert len(cluster.query("SELECT 1 FROM task_attempt WHERE state = 'SUCCEEDED'")) == 2


def test_the_worker_registers_and_keeps_heartbeating_without_a_store_directory(
    remote: Remote,
) -> None:
    cluster = remote.cluster
    row = cluster.wait(
        "an online worker with telemetry",
        lambda: next(
            iter(cluster.query("SELECT state, telemetry FROM worker WHERE telemetry IS NOT NULL")),
            None,
        ),
    )
    assert row.state == "ONLINE"
    assert row.telemetry["storage_ready"] is True  # no mount to check: scratch decides


def test_a_stopped_worker_returns_its_task_and_a_restarted_worker_finishes_it(
    remote: Remote,
) -> None:
    cluster = remote.cluster
    cluster.define("slow", [dict(echo_task("t0"), parameters={"sleep": 2.0})])
    instance = cluster.start("slow")
    cluster.wait(
        "the task is running",
        lambda: cluster.query("SELECT 1 FROM task_instance WHERE state = 'RUNNING'"),
    )

    cluster.worker.stop()  # SIGTERM: the grace is 0.3 s, the task needs 2 s
    failed = cluster.query(
        "SELECT state, failure_class, failure_reason_code FROM task_attempt ORDER BY attempt_number"
    )
    assert [(r.state, r.failure_class, r.failure_reason_code) for r in failed] == [
        ("FAILED", "transient", "worker.shutdown")
    ]  # handed back at once, not left for the lease to expire

    remote.another()  # the restarted worker, same credentials
    cluster.wait("workflow done", lambda: cluster.instance_state(instance) == "SUCCEEDED", 40)
    attempts = cluster.query("SELECT state FROM task_attempt ORDER BY attempt_number")
    assert [a.state for a in attempts] == ["FAILED", "SUCCEEDED"]


def test_the_scratch_directory_is_empty_once_the_chain_is_done(
    remote: Remote, tmp_path: Path
) -> None:
    cluster = remote.cluster
    instance = run_chain(cluster)
    cluster.wait("workflow done", lambda: cluster.instance_state(instance) == "SUCCEEDED")
    scratch = tmp_path / "scratch"
    cluster.wait(
        "an empty scratch directory",
        lambda: scratch.exists() and not any(scratch.iterdir()),
    )  # inputs, outputs, and the attempt's directory are gone; nothing is left to fill the disk


def test_a_killed_worker_is_recovered_by_the_lease_and_is_retried_after_the_lease(
    remote: Remote,
) -> None:
    cluster = remote.cluster
    cluster.worker.stop()  # the in-process worker steps aside; a real process takes its place
    cluster.define("slow", [dict(echo_task("t0"), parameters={"sleep": 8.0})])
    instance = cluster.start("slow")
    environment = {
        **os.environ,
        "VE_TRANSPORT": "gateway",
        "VE_GATEWAY_URL": cluster.settings.gateway_url,
        "VE_WORKER_TOKEN": cluster.settings.worker_token.get_secret_value(),  # type: ignore[union-attr]
        "VE_SCRATCH_DIR": str(cluster.settings.scratch_dir),
        "VE_WAKE_WAIT_SECONDS": "2",
    }
    process = subprocess.Popen([sys.executable, "-m", "ve_worker_dev"], env=environment)
    try:
        cluster.wait(
            "the task is running in the other process",
            lambda: cluster.query("SELECT 1 FROM task_instance WHERE state = 'RUNNING'"),
        )
        killed = time.monotonic()
        process.send_signal(signal.SIGKILL)  # no shutdown path runs: only the lease can notice
        process.wait(10)
        failed = cluster.wait(
            "the lease to expire",
            lambda: cluster.query(
                "SELECT failure_class, failure_reason_code FROM task_attempt WHERE state = 'FENCED'"
            ),
            30,
        )
        recovery = time.monotonic() - killed
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(10)
    assert [(r.failure_class, r.failure_reason_code) for r in failed] == [
        ("transient", "lease.expired")
    ]
    assert recovery < 15  # lease 3 s, grace 0.5 s, and the scheduler tick; recorded for the runbook

    remote.another()  # the host comes back with the same credentials
    cluster.wait("the retry to finish", lambda: cluster.instance_state(instance) == "SUCCEEDED", 60)
    states = [
        a.state for a in cluster.query("SELECT state FROM task_attempt ORDER BY attempt_number")
    ]
    assert states == ["FENCED", "SUCCEEDED"]


def test_an_upload_cut_in_the_middle_leaves_nothing_and_the_task_still_finishes(
    remote: Remote, tmp_path: Path
) -> None:
    cluster = remote.cluster
    cluster.define("cut", [dict(echo_task("t0", outputs=("a0",)), parameters={"sleep": 3.0})])
    instance = cluster.start("cut")
    running = cluster.wait(
        "the attempt to run",
        lambda: cluster.query("SELECT id, generation FROM task_attempt WHERE state = 'RUNNING'"),
    )[0]
    host, port = cluster.settings.gateway_url.removeprefix("http://").split(":")
    token = cluster.settings.worker_token.get_secret_value()  # type: ignore[union-attr]
    request = (
        f"PUT /v1/attempts/{running.id}/staged/a0 HTTP/1.1\r\nHost: {host}\r\n"
        f"Authorization: Bearer {token}\r\nX-VE-Generation: {running.generation}\r\n"
        f"X-VE-SHA256: {'0' * 64}\r\nContent-Length: 1000000\r\n\r\n"
    ).encode()
    with socket.create_connection((host, int(port)), timeout=5) as connection:
        connection.sendall(request + b"x" * 4096)  # a fraction of the body, then the line drops

    staging = tmp_path / "artifacts" / "staging" / str(running.id)
    time.sleep(0.5)
    assert not staging.exists() or list(staging.iterdir()) == []  # no slot and no .part file

    cluster.wait("workflow done", lambda: cluster.instance_state(instance) == "SUCCEEDED", 40)
    artifacts = cluster.query("SELECT state FROM artifact")
    assert [a.state for a in artifacts] == ["PROMOTED"]  # the worker's own upload went through
