"""A live cluster in one process: PostgreSQL, Redis, Orchestrator loop, Gateway, agent, and a worker.

Everything but PostgreSQL and Redis runs for real over HTTP: the Gateway and the dispatch agent
are served by uvicorn on ephemeral ports, the scheduler ticks in a thread, and the worker under
test talks only to the Gateway and the agent with its own tokens.

To test a new worker implementation, add an entry to ``IMPLEMENTATIONS``. A worker must
advertise the validated capability ``test.echo`` and honor the conformance task contract in
``docs/architecture/worker-conformance.md``.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import redis as redis_lib
import uvicorn
from execsupport import chain_definition, publish, start_instance
from sqlalchemy import Engine, text

from ve_artifacts import FilesystemStore
from ve_dispatch_agent.app import create_app as create_agent_app
from ve_dispatch_agent.config import DispatchAgentSettings
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.execution.dispatch import DramatiqPublisher
from ve_orchestrator.execution.reconcile import tick
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.notifications import NotificationSettings
from ve_worker import Worker, WorkerSettings
from ve_worker_dev.echo import EchoAdapter
from ve_worker_gateway import enroll
from ve_worker_gateway.app import create_app as create_gateway_app
from ve_worker_gateway.config import WorkerGatewaySettings

HEARTBEAT = 0.3
LEASE = 3.0
NODE_TOKEN = "conformance-node-token"
EXEC_ENV = {
    "VE_EXEC_HEARTBEAT_INTERVAL_SECONDS": str(HEARTBEAT),
    "VE_EXEC_LEASE_SECONDS": str(LEASE),
    "VE_EXEC_CANCEL_GRACE_SECONDS": "5",
    "VE_EXEC_LEASE_GRACE_SECONDS": "0.5",
    "VE_EXEC_TIMEOUTS_SECONDS": '{"echo": 3600, "ffmpeg": 600, "qc": 600, "render": 600, "tts": 600}',
    "VE_EXEC_TICK_INTERVAL_SECONDS": "0.2",
    "VE_EXEC_BACKOFF_BASE_SECONDS": "0.2",
    "VE_EXEC_BACKOFF_JITTER": "0",
}


class LiveServer:
    def __init__(self, app: Any) -> None:
        config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> str:
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("server did not start")
            time.sleep(0.02)
        port = self.server.servers[0].sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}"

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(10)


class RunningWorker:
    """The SDK worker in a thread; ``outcomes`` records what each handled message ended as."""

    def __init__(self, worker: Worker) -> None:
        self.worker = worker
        self.stop_event = threading.Event()
        self.outcomes: list[str] = []
        original = worker.handle

        def recording(message: dict[str, Any]) -> str:
            outcome = original(message)
            self.outcomes.append(outcome)
            return outcome

        worker.handle = recording  # type: ignore[method-assign]
        self.thread = threading.Thread(
            target=worker.run_forever, args=(self.stop_event,), daemon=True
        )

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.thread.join(15)


def _echo_worker(settings: WorkerSettings) -> RunningWorker:
    return RunningWorker(Worker(settings, EchoAdapter(settings)))


IMPLEMENTATIONS: dict[str, Callable[[WorkerSettings], RunningWorker]] = {"echo": _echo_worker}


@dataclass
class Cluster:
    engine: Engine
    redis_url: str
    queue_prefix: str
    execution: ExecutionSettings
    worker: RunningWorker
    settings: WorkerSettings
    node: str

    @property
    def storage_dir(self) -> Path:
        return self.settings.storage_dir

    def define(
        self, key: str, tasks: list[dict[str, Any]], edges: list[dict[str, Any]] | None = None
    ) -> None:
        publish(
            self.engine,
            key,
            {"schema_version": 1, "name": key, "tasks": tasks, "edges": edges or []},
        )

    def chain(self, key: str, length: int = 2) -> None:
        publish(self.engine, key, chain_definition(length))

    def start(self, key: str) -> uuid.UUID:
        return start_instance(self.engine, key)

    def wait(self, what: str, check: Callable[[], Any], seconds: float = 25) -> Any:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            value = check()
            if value:
                return value
            time.sleep(0.1)
        raise AssertionError(f"timed out waiting for {what}")

    def query(self, sql: str, **params: Any) -> list[Any]:
        with self.engine.connect() as conn:
            return list(conn.execute(text(sql), params))

    def task_state(self, task_id: uuid.UUID) -> str:
        return str(self.query("SELECT state FROM task_instance WHERE id = :t", t=task_id)[0].state)

    def instance_state(self, instance_id: uuid.UUID) -> str:
        return str(
            self.query("SELECT state FROM workflow_instance WHERE id = :i", i=instance_id)[0].state
        )


@pytest.fixture(params=sorted(IMPLEMENTATIONS))
def cluster(
    request: pytest.FixtureRequest,
    engine: Engine,
    fresh_database_url: str,
    redis_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Cluster]:
    for name, value in EXEC_ENV.items():
        monkeypatch.setenv(name, value)
    node = "n1"
    prefix = f"ve.test.conf.{uuid.uuid4().hex[:8]}"
    queue = f"{prefix}.{node}"

    with engine.begin() as conn:
        _, worker_token = enroll.enroll_worker(conn, node, "w1")

    FilesystemStore(tmp_path / "artifacts").initialize()
    gateway = LiveServer(
        create_gateway_app(
            WorkerGatewaySettings(database_url=fresh_database_url),  # type: ignore[arg-type]
            StorageSettings(dir=tmp_path / "artifacts"),
        )
    )
    agent = LiveServer(
        create_agent_app(
            DispatchAgentSettings(
                redis_url=redis_url,  # type: ignore[arg-type]
                queue=queue,
                node_token=NODE_TOKEN,  # type: ignore[arg-type]
                handoff_wait_seconds=2,
            )
        )
    )
    gateway_url = gateway.start()
    agent_url = agent.start()

    settings = WorkerSettings(
        gateway_url=gateway_url,
        agent_url=agent_url,
        worker_token=worker_token,  # type: ignore[arg-type]
        node_token=NODE_TOKEN,  # type: ignore[arg-type]
        wake_wait_seconds=0.5,  # a stop waits for the pending poll, so keep it short
        storage_dir=tmp_path / "artifacts",
        scratch_dir=tmp_path / "scratch",
    )
    worker = IMPLEMENTATIONS[request.param](settings)

    publisher = DramatiqPublisher(redis_url)
    stop = threading.Event()
    notify = NotificationSettings()
    exec_for_ticks = ExecutionSettings(dispatch_queue=prefix)

    def scheduler() -> None:
        while not stop.is_set():
            tick(engine, publisher, (), notify, exec_for_ticks)
            stop.wait(0.2)

    scheduler_thread = threading.Thread(target=scheduler, daemon=True)
    scheduler_thread.start()
    worker.start()
    try:
        yield Cluster(engine, redis_url, prefix, exec_for_ticks, worker, settings, node)
    finally:
        worker.stop()
        stop.set()
        scheduler_thread.join(10)
        publisher.close()
        gateway.stop()
        agent.stop()
        client = redis_lib.Redis.from_url(redis_url)
        for key in client.scan_iter(match=f"dramatiq:{prefix}*"):
            client.delete(key)
        client.close()
