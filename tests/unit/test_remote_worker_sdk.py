"""The remote side of the worker SDK: transfers through the Gateway, shutdown, and deadlines.

No network and no Gateway: an httpx mock transport stands in for the control plane, and a fake
Gateway client stands in for the protocol, so these tests decide only what the worker does.
"""

from __future__ import annotations

import hashlib
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from ve_artifacts import IntegrityError, Measured, StagedMissingError, StorageUnavailableError
from ve_worker import (
    Adapter,
    Gateway,
    GatewayError,
    OutputObject,
    RemoteArtifactStore,
    TaskContext,
    Worker,
    WorkerSettings,
)
from ve_worker.runtime import COMPLETED, FAILED, NOT_CLAIMED

DATA = b"frames" * 1000
SHA = hashlib.sha256(DATA).hexdigest()
EXPECTED = Measured(len(DATA), SHA)
ATTEMPT = "11111111-1111-4111-8111-111111111111"
KEY = "objects/22222222-2222-4222-8222-222222222222"
INPUTS = [{"name": "bundle", "object_key": KEY, "size_bytes": len(DATA), "sha256": SHA}]


def gateway(handler: Callable[[httpx.Request], httpx.Response]) -> Gateway:
    return Gateway("http://gateway", "token", 5, transport=httpx.MockTransport(handler))


def store(
    handler: Callable[[httpx.Request], httpx.Response], retries: int = 2
) -> tuple[RemoteArtifactStore, list[float]]:
    pauses: list[float] = []
    remote = RemoteArtifactStore(
        gateway(handler), retries=retries, backoff_seconds=1.5, sleep=pauses.append
    )
    remote.bind(ATTEMPT, 3, INPUTS)
    return remote, pauses


def error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": code}})


# --- download ------------------------------------------------------------------------------


def test_a_download_is_bound_to_the_attempt_and_generation_and_verified(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=DATA, headers={"X-VE-SHA256": SHA})

    remote, _ = store(handler)
    target = tmp_path / "in"
    remote.fetch(KEY, target, EXPECTED)
    assert target.read_bytes() == DATA
    assert seen[0].url.path == f"/v1/attempts/{ATTEMPT}/inputs/bundle"
    assert seen[0].headers["X-VE-Generation"] == "3"
    assert seen[0].headers["Authorization"] == "Bearer token"


def test_a_corrupt_download_is_retried_then_refused_and_leaves_no_file(tmp_path: Path) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=DATA[:-1] + b"x")

    remote, pauses = store(handler, retries=2)
    target = tmp_path / "in"
    with pytest.raises(IntegrityError):
        remote.fetch(KEY, target, EXPECTED)
    assert calls == 3 and pauses == [1.5, 3.0] and not target.exists()


def test_a_download_recovers_from_a_server_error_and_a_cut_connection(tmp_path: Path) -> None:
    replies = iter(["503", "cut", "ok"])

    def handler(_: httpx.Request) -> httpx.Response:
        step = next(replies)
        if step == "503":
            return error(503, "storage.unavailable")
        if step == "cut":
            raise httpx.ReadError("connection reset")
        return httpx.Response(200, content=DATA)

    remote, pauses = store(handler)
    target = tmp_path / "in"
    remote.fetch(KEY, target, EXPECTED)
    assert target.read_bytes() == DATA and len(pauses) == 2


def test_a_download_that_never_works_is_a_storage_failure_the_worker_can_retry(
    tmp_path: Path,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    remote, _ = store(handler, retries=1)
    with pytest.raises(StorageUnavailableError) as raised:
        remote.fetch(KEY, tmp_path / "in", EXPECTED)
    assert "ConnectError" in str(raised.value)


@pytest.mark.parametrize(
    ("status", "code"), [(409, "attempt.stale"), (409, "attempt.not_assigned")]
)
def test_a_fenced_worker_is_not_retried(tmp_path: Path, status: int, code: str) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return error(status, code)

    remote, pauses = store(handler)
    with pytest.raises(GatewayError) as raised:
        remote.fetch(KEY, tmp_path / "in", EXPECTED)
    assert raised.value.is_stale and calls == 1 and pauses == []


def test_a_client_error_is_not_retried(tmp_path: Path) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return error(404, "input.not_found")

    remote, _ = store(handler)
    with pytest.raises(GatewayError):
        remote.fetch(KEY, tmp_path / "in", EXPECTED)
    assert calls == 1


def test_an_object_that_is_not_an_input_of_the_bound_attempt_is_refused(tmp_path: Path) -> None:
    remote, _ = store(lambda _: httpx.Response(200, content=DATA))
    with pytest.raises(StagedMissingError):
        remote.fetch("objects/other", tmp_path / "in", EXPECTED)
    remote.unbind(ATTEMPT)
    with pytest.raises(StagedMissingError):
        remote.fetch(KEY, tmp_path / "in", EXPECTED)


# --- upload --------------------------------------------------------------------------------


def test_an_upload_sends_the_hash_the_size_and_the_generation(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = request.read()
        return httpx.Response(
            200,
            json={
                "slot": "video",
                "size_bytes": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
            },
        )

    remote, _ = store(handler)
    source = tmp_path / "out.mp4"
    source.write_bytes(DATA)
    assert remote.stage(ATTEMPT, "video", source) == EXPECTED
    request = seen[0]
    assert request.method == "PUT" and request.url.path == f"/v1/attempts/{ATTEMPT}/staged/video"
    assert request.headers["X-VE-SHA256"] == SHA
    assert request.headers["Content-Length"] == str(len(DATA))
    assert request.headers["X-VE-Generation"] == "3"
    assert request.read() == DATA


def test_an_interrupted_upload_is_sent_again_from_the_start(tmp_path: Path) -> None:
    bodies: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(request.read())
        if len(bodies) == 1:
            raise httpx.WriteError("broken pipe")
        return httpx.Response(200, json={"slot": "video", "size_bytes": len(DATA), "sha256": SHA})

    remote, pauses = store(handler)
    source = tmp_path / "out.mp4"
    source.write_bytes(DATA)
    assert remote.stage(ATTEMPT, "video", source) == EXPECTED
    assert bodies[-1] == DATA and pauses == [1.5]


def test_an_upload_the_gateway_received_differently_is_not_accepted(tmp_path: Path) -> None:
    remote, _ = store(
        lambda _: httpx.Response(200, json={"slot": "video", "size_bytes": 1, "sha256": "0" * 64}),
        retries=0,
    )
    source = tmp_path / "out.mp4"
    source.write_bytes(DATA)
    with pytest.raises(IntegrityError):
        remote.stage(ATTEMPT, "video", source)


def test_an_unbound_attempt_cannot_upload(tmp_path: Path) -> None:
    remote, _ = store(lambda _: httpx.Response(200))
    remote.unbind(ATTEMPT)
    source = tmp_path / "out.mp4"
    source.write_bytes(DATA)
    with pytest.raises(StagedMissingError):
        remote.stage(ATTEMPT, "video", source)


# --- settings ------------------------------------------------------------------------------


def test_a_gateway_worker_needs_no_agent_and_an_agent_worker_does() -> None:
    base: dict[str, Any] = {"gateway_url": "http://g", "worker_token": "t"}
    assert WorkerSettings(**base, transport="gateway").agent_url is None
    with pytest.raises(ValidationError, match="VE_AGENT_URL"):
        WorkerSettings(**base)
    with pytest.raises(ValidationError):
        WorkerSettings(**base, transport="agent", agent_url="http://a")
    assert WorkerSettings(**base, agent_url="http://a", node_token="n").transport == "agent"


# --- the run loop --------------------------------------------------------------------------


class FakeGateway:
    """The protocol calls the run loop makes, recorded."""

    def __init__(self, *, timeout: int = 3600, inputs: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.timeout = timeout
        self.inputs = inputs or []
        self.assignments: list[dict[str, Any] | None] = []

    def claim(self, attempt_id: str) -> dict[str, Any]:
        return {
            "task_id": "t",
            "attempt_id": attempt_id,
            "generation": 1,
            "timeout_seconds": self.timeout,
            "heartbeat_interval_seconds": 0.05,
            "spec": {},
            "inputs": self.inputs,
        }

    def start(self, attempt_id: str, generation: int) -> None: ...

    def heartbeat(self, attempt_id: str, generation: int) -> dict[str, Any]:
        return {"cancel_requested": False}

    def progress(self, *args: Any) -> None: ...

    def hand_off(self, attempt_id: str, generation: int, artifact: dict[str, Any]) -> str:
        self.calls.append(("hand_off", artifact["name"]))
        return "artifact-1"

    def complete(self, attempt_id: str, generation: int, outputs: dict[str, str]) -> str:
        self.calls.append(("complete", outputs))
        return "SUCCEEDED"

    def fail(
        self, attempt_id: str, generation: int, failure_class: str, code: str, detail: Any
    ) -> str:
        self.calls.append(("fail", (failure_class, code)))
        return "RETRY_WAIT"

    def cancelled(self, attempt_id: str, generation: int) -> str:
        self.calls.append(("cancelled", None))
        return "CANCELLED"

    def next_assignment(self, wait: float) -> dict[str, Any] | None:
        return self.assignments.pop(0) if self.assignments else None

    def register(self, *args: Any) -> dict[str, Any]:
        return {"worker_id": "w", "heartbeat_interval_seconds": 15}

    def worker_heartbeat(self, *args: Any) -> None: ...


class Blocking:
    """An adapter that works until it is told to stop."""

    def runtime(self) -> dict[str, Any]:
        return {}

    def capabilities(self) -> list[dict[str, Any]]:
        return []

    def telemetry(self) -> dict[str, Any]:
        return {}

    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        while True:
            ctx.sleep(0.02)


class Quick(Blocking):
    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        out = ctx.scratch / "out.bin"
        out.write_bytes(DATA)
        return {"video": OutputObject(artifact_type="media.video", path=out)}


class NoStore:
    def stage(self, attempt_id: str, slot: str, source: Path) -> Measured:
        return Measured(source.stat().st_size, hashlib.sha256(source.read_bytes()).hexdigest())

    def fetch(self, key: str, destination: Path, expected: Measured) -> None:
        raise AssertionError("nothing may be fetched")


def worker(tmp_path: Path, fake: FakeGateway, adapter: Adapter, **extra: Any) -> Worker:
    settings = WorkerSettings(
        gateway_url="http://g",
        worker_token="t",
        transport="gateway",
        scratch_dir=tmp_path / "scratch",
        shutdown_grace_seconds=0.1,
        **extra,
    )
    return Worker(settings, adapter, gateway=fake, store=NoStore())  # type: ignore[arg-type]


MESSAGE = {"attempt_id": ATTEMPT}


def test_a_stop_signal_lets_the_attempt_finish_then_retries_it_if_it_does_not(
    tmp_path: Path,
) -> None:
    fake = FakeGateway()
    w = worker(tmp_path, fake, Blocking())
    w._stop.set()
    assert w.handle(MESSAGE) == FAILED
    assert fake.calls == [("fail", ("transient", "worker.shutdown"))]
    assert not (tmp_path / "scratch" / ATTEMPT).exists()  # scratch is cleaned on this path too


def test_a_stop_signal_does_not_cut_an_attempt_that_finishes_within_the_grace(
    tmp_path: Path,
) -> None:
    fake = FakeGateway()
    w = worker(tmp_path, fake, Quick())
    w._stop.set()
    assert w.handle(MESSAGE) == COMPLETED
    assert [name for name, _ in fake.calls] == ["hand_off", "complete"]


def test_a_worker_that_cannot_reach_the_gateway_still_stops_at_the_task_deadline(
    tmp_path: Path,
) -> None:
    fake = FakeGateway(timeout=0)  # deadline: the task limit plus two heartbeat intervals
    w = worker(tmp_path, fake, Blocking())
    assert w.handle(MESSAGE) == FAILED
    assert fake.calls == [("fail", ("transient", "task.timeout"))]


def test_a_task_whose_inputs_cannot_fit_in_scratch_fails_before_any_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    free = 100 * 1024 * 1024
    monkeypatch.setattr(
        shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(10 * free, 9 * free, free)
    )
    fake = FakeGateway(inputs=[{"name": "b", "size_bytes": 4 * free}])
    w = worker(tmp_path, fake, Blocking(), scratch_headroom_mb=0)
    assert w.handle(MESSAGE) == FAILED
    assert fake.calls == [("fail", ("transient", "storage.scratch_full"))]


def test_a_pulled_assignment_that_cannot_be_claimed_does_not_spin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ve_worker.runtime.NOT_CLAIMED_PAUSE_SECONDS", 0.3)
    stop = threading.Event()
    asked: list[float] = []

    class Refusing(FakeGateway):
        def claim(self, attempt_id: str) -> dict[str, Any]:
            raise GatewayError(409, "attempt.not_assigned", "no")

        def next_assignment(self, wait: float) -> dict[str, Any] | None:
            asked.append(time.monotonic())
            if len(asked) == 2:
                stop.set()
            return MESSAGE

    w = worker(tmp_path, Refusing(), Blocking())
    w.run_forever(stop)
    assert len(asked) == 2 and asked[1] - asked[0] >= 0.25  # it waits before asking again
    assert w.handle(MESSAGE) == NOT_CLAIMED


def test_a_gateway_worker_pulls_and_an_agent_worker_does_not(tmp_path: Path) -> None:
    fake = FakeGateway()
    fake.assignments = [MESSAGE]
    w = worker(tmp_path, fake, Blocking())
    assert w.agent is None and w._next_message() == MESSAGE and w._next_message() is None


def test_registration_reports_the_sdk_version_and_the_transport(tmp_path: Path) -> None:
    registered: list[dict[str, Any]] = []

    class Recording(FakeGateway):
        def register(self, concurrency: int, capabilities: Any, runtime: dict[str, Any]) -> Any:
            registered.append(runtime)
            return {"worker_id": "w", "heartbeat_interval_seconds": 15}

    worker(tmp_path, Recording(), Quick()).register()
    assert registered[0]["transport"] == "gateway" and registered[0]["sdk_version"]
