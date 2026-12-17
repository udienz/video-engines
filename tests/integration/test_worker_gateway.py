"""The Worker Gateway protocol over HTTP, against a real PostgreSQL.

Workers hold only a bearer token. These tests drive the whole execution protocol
through the HTTP surface and check that stale, duplicate, and foreign calls change nothing.
"""

from __future__ import annotations

import hashlib
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple, cast
from uuid import UUID

import pytest
from execsupport import (
    OWNER,
    chain_definition,
    publish,
    settings,
    start_instance,
    task,
    task_ids,
)
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from ve_artifacts import ArtifactStore, FilesystemStore, StorageError
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.execution.control import cancel_task
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_persistence.db import make_engine
from ve_shared.config import load_settings
from ve_shared.errors import ConfigurationError
from ve_worker_gateway import attempts as gateway
from ve_worker_gateway import enroll
from ve_worker_gateway.app import create_app
from ve_worker_gateway.config import WorkerGatewaySettings

pytestmark = pytest.mark.integration

CFG = settings(timeouts_seconds={"echo": 3600})
ECHO = {"capability": "test.echo", "status": "validated"}
DATA = b"hello"
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture
def client(
    fresh_database_url: str, engine: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[TestClient]:
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    monkeypatch.setenv("VE_STORAGE_DIR", str(store.root))
    with TestClient(create_app(load_settings(WorkerGatewaySettings))) as c:
        yield c


class Worker:
    """A worker as the Gateway sees it: a token and HTTP calls."""

    def __init__(
        self, client: TestClient, engine: Engine, name: str = "w1", node: str = "n1"
    ) -> None:
        with engine.begin() as conn:
            self.id, self.token = enroll.enroll_worker(conn, node, name)
        self.client = client
        self.engine = engine
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def post(self, path: str, body: dict[str, Any] | None = None, **kw: Any) -> Any:
        return self.client.post(f"/v1{path}", json=body or {}, headers=self.headers, **kw)

    def stage(self, attempt_id: str, slot: str = "a0", data: bytes = DATA) -> dict[str, Any]:
        """Stage an output in the Gateway's store and return the handoff body for it."""
        source = self.client.app.state.store.root.parent / f"scratch-{slot}"  # type: ignore[attr-defined]
        source.write_bytes(data)
        measured = self.client.app.state.store.stage(attempt_id, slot, source)  # type: ignore[attr-defined]
        return {
            "generation": 1,
            "name": slot,
            "artifact_type": "test.echo",
            "size_bytes": measured.size_bytes,
            "sha256": measured.sha256,
        }

    def register(self, capabilities: list[dict[str, Any]] | None = None, **extra: Any) -> Any:
        body = {"max_concurrency": 1, "capabilities": capabilities or [ECHO], **extra}
        return self.post("/workers/register", body)


def one_task(engine: Engine, length: int = 1, with_artifacts: bool = False) -> list[UUID]:
    publish(engine, "wf", chain_definition(length, with_artifacts=with_artifacts))
    ids = task_ids(engine, start_instance(engine, "wf"))
    return [ids[f"t{i}"] for i in range(length)]


def dispatch(engine: Engine) -> int:
    with engine.begin() as conn:
        return dispatch_ready(conn, CFG)


def attempt_of(engine: Engine, task_id: UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT * FROM task_attempt WHERE task_id = :t ORDER BY attempt_number DESC"),
            {"t": task_id},
        ).first()


def claimed(engine: Engine, w: Worker, task_id: UUID) -> dict[str, Any]:
    """Register, dispatch, and claim: returns the claim body."""
    assert w.register().status_code == 200
    assert dispatch(engine) == 1
    response = w.post(f"/attempts/{attempt_of(engine, task_id).id}/claim")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


# --- authentication ---------------------------------------------------------------


def test_a_request_without_a_valid_token_is_refused(client: TestClient, engine: Engine) -> None:
    w = Worker(client, engine)
    for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic abc"}):
        r = client.post("/v1/workers/heartbeat", json={"telemetry": {}}, headers=headers)
        assert r.status_code == 401 and r.json()["error"]["code"] == "auth.unauthorized"
    assert w.post("/workers/heartbeat", {"telemetry": {}}).status_code == 204


def test_a_revoked_or_disabled_worker_is_refused(client: TestClient, engine: Engine) -> None:
    w = Worker(client, engine)
    assert w.post("/workers/heartbeat", {"telemetry": {}}).status_code == 204
    with engine.begin() as conn:
        conn.execute(text("UPDATE worker SET state = 'DISABLED'"))
    r = w.post("/workers/heartbeat", {"telemetry": {}})
    assert r.status_code == 403 and r.json()["error"]["code"] == "auth.worker_disabled"
    with engine.begin() as conn:
        conn.execute(text("UPDATE worker SET state = 'REGISTERED'"))
        assert enroll.revoke_worker(conn, "n1", "w1") == 1
    assert w.post("/workers/heartbeat", {"telemetry": {}}).status_code == 401


def test_retirement_disables_the_worker_and_refuses_to_enroll_it_again(
    client: TestClient, engine: Engine
) -> None:
    """A retired worker keeps its row and its audit trail, and cannot come back by restarting."""
    w = Worker(client, engine)
    assert w.post("/workers/heartbeat", {"telemetry": {}}).status_code == 204
    with engine.begin() as conn:
        assert enroll.retire_worker(conn, "n1", "w1") == 1
    with engine.connect() as conn:
        state = conn.execute(
            text("SELECT state FROM worker WHERE id = :w"), {"w": w.id}
        ).scalar_one()
        live = conn.execute(
            text("SELECT count(*) FROM worker_credential WHERE revoked_at IS NULL")
        ).scalar_one()
        retired = conn.execute(
            text("SELECT count(*) FROM audit_event WHERE action = 'worker.retired'")
        ).scalar_one()
        kept = conn.execute(text("SELECT count(*) FROM worker WHERE id = :w"), {"w": w.id})
    assert (state, live, retired, kept.scalar_one()) == ("DISABLED", 0, 1, 1)
    assert w.post("/workers/heartbeat", {"telemetry": {}}).status_code == 401
    with pytest.raises(ConfigurationError) as refused, engine.begin() as conn:
        enroll.enroll_worker(conn, "n1", "w1")
    assert refused.value.code == "worker.retired"
    # Retiring again changes nothing.
    with engine.begin() as conn:
        assert enroll.retire_worker(conn, "n1", "w1") == 0
    # Reactivation is deliberate and leaves its own trail.
    with engine.begin() as conn:
        _, token = enroll.enroll_worker(conn, "n1", "w1", reactivate=True)
    with engine.connect() as conn:
        state = conn.execute(
            text("SELECT state FROM worker WHERE id = :w"), {"w": w.id}
        ).scalar_one()
        reactivated = conn.execute(
            text("SELECT count(*) FROM audit_event WHERE action = 'worker.reactivated'")
        ).scalar_one()
    assert (state, reactivated) == ("REGISTERED", 1)
    r = client.post(
        "/v1/workers/heartbeat",
        json={"telemetry": {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 204


def test_the_database_holds_only_the_hash_of_a_token(client: TestClient, engine: Engine) -> None:
    w = Worker(client, engine)
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT token_sha256 FROM worker_credential")).scalar_one()
        everything = str(conn.execute(text("SELECT row_to_json(c) FROM worker_credential c")).all())
    assert w.token not in everything and len(stored) == 64


# --- registration and capabilities ----------------------------------------------------


def test_only_validated_capabilities_attract_work(client: TestClient, engine: Engine) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    assert w.register([{"capability": "test.echo", "status": "advertised"}]).status_code == 200
    assert dispatch(engine) == 0 and task(engine, t0).state == "READY"
    assert w.register([ECHO]).status_code == 200
    assert dispatch(engine) == 1 and task(engine, t0).state == "DISPATCHED"


def test_a_failed_probe_and_a_dropped_capability_are_revoked_with_a_reason(
    client: TestClient, engine: Engine
) -> None:
    w = Worker(client, engine)
    assert (
        w.register([ECHO, {"capability": "ffmpeg.vaapi", "status": "validated"}]).status_code == 200
    )
    r = w.register(
        [{"capability": "ffmpeg.vaapi", "status": "failed", "reason_code": "probe.encode_failed"}]
    )
    assert r.status_code == 200
    with engine.connect() as conn:
        rows = {
            row.capability: row for row in conn.execute(text("SELECT * FROM worker_capability"))
        }
    assert rows["ffmpeg.vaapi"].status == "revoked"
    assert rows["ffmpeg.vaapi"].details["reason_code"] == "probe.encode_failed"
    assert rows["test.echo"].status == "revoked"
    assert rows["test.echo"].details["reason_code"] == "capability.not_reported"
    assert rows["test.echo"].validated_at is None


def test_registration_goes_online_and_the_heartbeat_keeps_a_draining_worker_draining(
    client: TestClient, engine: Engine
) -> None:
    w = Worker(client, engine)
    body = w.register(runtime={"adapter": "echo"}).json()
    assert body["node"] == "n1" and body["lease_seconds"] > 0
    with engine.begin() as conn:
        assert conn.execute(text("SELECT state FROM worker")).scalar_one() == "ONLINE"
        conn.execute(text("UPDATE worker SET state = 'DRAINING'"))
    assert w.post("/workers/heartbeat", {"telemetry": {"cpu_cores_free": 2}}).status_code == 204
    with engine.connect() as conn:
        row = conn.execute(text("SELECT state, telemetry FROM worker")).one()
    assert row.state == "DRAINING" and row.telemetry["cpu_cores_free"] == 2
    assert row.telemetry["storage_ready"] is True  # a default the worker did not have to send


def test_an_unknown_field_is_refused(client: TestClient, engine: Engine) -> None:
    w = Worker(client, engine)
    r = w.post("/workers/register", {"max_concurrency": 1, "capabilities": [], "root": True})
    assert r.status_code == 422 and r.json()["error"]["code"] == "request.invalid"


# --- the execution protocol -----------------------------------------------------------


def test_a_task_runs_through_the_gateway_and_the_next_one_gets_its_input(
    client: TestClient, engine: Engine
) -> None:
    t0, t1 = one_task(engine, 2, with_artifacts=True)
    w = Worker(client, engine)
    first = claimed(engine, w, t0)
    assert first["generation"] == 1 and first["inputs"] == [] and first["spec"]["outputs"]
    a = first["attempt_id"]
    assert w.post(f"/attempts/{a}/start", {"generation": 1}).status_code == 200
    beat = w.post(f"/attempts/{a}/heartbeat", {"generation": 1}).json()
    assert beat["cancel_requested"] is False
    assert (
        w.post(
            f"/attempts/{a}/progress", {"generation": 1, "phase": "render", "percent": 40}
        ).status_code
        == 204
    )
    assert task(engine, t0).phase == "render"
    stored = w.post(f"/attempts/{a}/artifacts", w.stage(a)).json()
    assert stored["state"] == "PROMOTED"
    done = w.post(
        f"/attempts/{a}/complete", {"generation": 1, "outputs": {"a0": stored["artifact_id"]}}
    )
    assert done.status_code == 200 and done.json()["task_state"] == "SUCCEEDED"

    assert dispatch(engine) == 1  # the successor became ready and is dispatched
    second = w.post(f"/attempts/{attempt_of(engine, t1).id}/claim").json()
    assert [
        (i["name"], i["artifact_id"], i["sha256"], i["object_key"]) for i in second["inputs"]
    ] == [("a0", stored["artifact_id"], SHA, f"objects/{stored['artifact_id']}")]


def test_a_queue_message_alone_authorizes_nothing(client: TestClient, engine: Engine) -> None:
    (t0,) = one_task(engine)
    owner = Worker(client, engine, "w1")
    assert owner.register().status_code == 200
    dispatch(engine)
    other = Worker(client, engine, "w2")
    assert other.register().status_code == 200
    attempt = attempt_of(engine, t0)
    r = other.post(f"/attempts/{attempt.id}/claim")  # it saw the message, but is not the assignee
    assert r.status_code == 409 and r.json()["error"]["code"] == "attempt.not_assigned"
    assert task(engine, t0).state == "DISPATCHED"
    r = other.post(f"/attempts/{UUID(int=1)}/claim")
    assert r.status_code == 404


def test_a_claim_is_idempotent(client: TestClient, engine: Engine) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    first = claimed(engine, w, t0)
    again = w.post(f"/attempts/{first['attempt_id']}/claim").json()
    assert again["generation"] == first["generation"]
    assert task(engine, t0).attempt_count == 1


def test_a_draining_worker_takes_no_new_work(client: TestClient, engine: Engine) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    w.register()
    dispatch(engine)
    with engine.begin() as conn:
        conn.execute(text("UPDATE worker SET state = 'DRAINING'"))
    r = w.post(f"/attempts/{attempt_of(engine, t0).id}/claim")
    assert r.status_code == 409 and r.json()["error"]["code"] == "worker.not_accepting"


def test_a_stale_generation_changes_nothing(client: TestClient, engine: Engine) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    a = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{a}/start", {"generation": 1})
    for path, body in (
        ("start", {}),
        ("heartbeat", {}),
        ("progress", {"phase": "x"}),
        ("complete", {}),
        ("fail", {"failure_class": "fatal", "reason_code": "x"}),
        ("cancelled", {}),
    ):
        r = w.post(f"/attempts/{a}/{path}", {"generation": 2, **body})
        assert r.status_code == 409, path
        assert r.json()["error"]["code"] == "attempt.stale", path
    assert task(engine, t0).state == "RUNNING"
    assert w.post(f"/attempts/{a}/heartbeat", {"generation": 1}).status_code == 200


def test_a_fenced_worker_cannot_report_after_the_lease_ran_out(
    client: TestClient, engine: Engine
) -> None:
    from execsupport import at

    from ve_orchestrator.execution.reconcile import reconcile

    (t0,) = one_task(engine)
    w = Worker(client, engine)
    a = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{a}/start", {"generation": 1})
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE task_attempt SET lease_expires_at = now() - interval '5 minutes'")
        )
    reconcile(engine, CFG, now=at(3600), rng=lambda: 0.5)
    assert task(engine, t0).state != "RUNNING"
    r = w.post(f"/attempts/{a}/complete", {"generation": 1})
    assert r.status_code == 409 and r.json()["error"]["code"] == "attempt.stale"


def test_duplicate_results_and_handoffs_are_harmless(client: TestClient, engine: Engine) -> None:
    t0, _ = one_task(engine, 2, with_artifacts=True)
    w = Worker(client, engine)
    a = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{a}/start", {"generation": 1})
    handoff = w.stage(a)
    first = w.post(f"/attempts/{a}/artifacts", handoff).json()
    assert w.post(f"/attempts/{a}/artifacts", handoff).json() == first
    different = w.post(f"/attempts/{a}/artifacts", {**handoff, "sha256": "c" * 64})
    assert different.status_code == 409 and different.json()["error"]["code"] == "artifact.conflict"
    body = {"generation": 1, "outputs": {"a0": first["artifact_id"]}}
    assert w.post(f"/attempts/{a}/complete", body).status_code == 200
    assert w.post(f"/attempts/{a}/complete", body).json()["task_state"] == "SUCCEEDED"
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM artifact")).scalar_one() == 1
        assert conn.execute(text("SELECT count(*) FROM task_artifact")).scalar_one() == 1


def test_an_undeclared_or_unstaged_output_cannot_complete_a_task(
    client: TestClient, engine: Engine
) -> None:
    t0, _ = one_task(engine, 2, with_artifacts=True)
    w = Worker(client, engine)
    a = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{a}/start", {"generation": 1})
    base = {
        "generation": 1, "name": "a0", "artifact_type": "test.echo", "size_bytes": 5, "sha256": SHA,
    }  # fmt: skip
    r = w.post(f"/attempts/{a}/artifacts", {**base, "name": "nope"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "artifact.not_declared"
    r = w.post(f"/attempts/{a}/artifacts", base)  # declared, but nothing was staged
    assert r.status_code == 422 and r.json()["error"]["code"] == "artifact.staged_missing"
    # The old protocol, where the worker named the object and called it durable, is refused.
    r = w.post(f"/attempts/{a}/artifacts", {**base, "object_key": "echo/a0", "durable": True})
    assert r.status_code == 422 and r.json()["error"]["code"] == "request.invalid"
    r = w.post(f"/attempts/{a}/complete", {"generation": 1, "outputs": {}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "result.artifact_invalid"
    assert task(engine, t0).state == "RUNNING"


def test_cancellation_reaches_the_worker_through_its_heartbeat(
    client: TestClient, engine: Engine
) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    a = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{a}/start", {"generation": 1})
    with engine.begin() as conn:
        cancel_task(conn, t0, actor=OWNER)
    assert task(engine, t0).state == "CANCEL_REQUESTED"
    beat = w.post(f"/attempts/{a}/heartbeat", {"generation": 1}).json()
    assert beat["cancel_requested"] is True and beat["cancel_grace_seconds"] > 0
    r = w.post(f"/attempts/{a}/cancelled", {"generation": 1})
    assert r.json()["task_state"] == "CANCELLED"
    assert w.post(f"/attempts/{a}/cancelled", {"generation": 1}).json()["task_state"] == "CANCELLED"


def test_a_transient_failure_goes_to_retry_and_a_fatal_one_to_hold(
    client: TestClient, engine: Engine
) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    a = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{a}/start", {"generation": 1})
    r = w.post(
        f"/attempts/{a}/fail",
        {"generation": 1, "failure_class": "transient", "reason_code": "io.reset"},
    )
    assert r.json()["task_state"] == "RETRY_WAIT"
    assert attempt_of(engine, t0).failure_reason_code == "io.reset"


def test_a_fatal_failure_holds_the_task(client: TestClient, engine: Engine) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    a = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{a}/start", {"generation": 1})
    r = w.post(
        f"/attempts/{a}/fail",
        {"generation": 1, "failure_class": "fatal", "reason_code": "bad.input"},
    )
    assert r.json()["task_state"] == "HOLD"


def test_the_gateway_exposes_stale_rejections_as_a_metric(
    client: TestClient, engine: Engine
) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    a = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{a}/start", {"generation": 7})
    assert 've_stale_rejections_total{operation="start"}' in client.get("/metrics").text


# --- enrollment -------------------------------------------------------------------------


def test_enrollment_writes_a_read_only_token_file_and_is_safe_to_repeat(
    engine: Engine, fresh_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    target = tmp_path / "secrets" / "worker-w1.token"
    args = ["enroll", "--node", "n1", "--name", "w1", "--token-file", str(target)]
    assert enroll.main(args) == 0
    token = target.read_text().strip()
    assert stat.S_IMODE(target.stat().st_mode) == 0o400
    assert enroll.main(args) == 0  # a second run keeps the same, still valid token
    assert target.read_text().strip() == token
    assert enroll.main([*args, "--rotate"]) == 0  # rotation issues a new one and revokes the old
    assert target.read_text().strip() != token
    with engine.connect() as conn:
        live = conn.execute(
            text("SELECT count(*) FROM worker_credential WHERE revoked_at IS NULL")
        ).scalar_one()
        total = conn.execute(text("SELECT count(*) FROM worker_credential")).scalar_one()
    assert (live, total) == (1, 2)


def test_a_lost_token_file_is_replaced_not_reused(
    engine: Engine, fresh_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    target = tmp_path / "w.token"
    args = ["enroll", "--node", "n1", "--name", "w1", "--token-file", str(target)]
    enroll.main(args)
    old = target.read_text()
    target.unlink()
    enroll.main(args)
    assert target.read_text() != old
    with make_engine(fresh_database_url).connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM worker")).scalar_one() == 1


# --- reading a QC report back ---------------------------------------------------------------


class ReportRow(NamedTuple):
    id: UUID
    object_key: str
    size_bytes: int
    sha256: str


class ReportStore:
    """A store whose reads fail ``failures`` times before it answers."""

    def __init__(self, content: bytes, failures: int) -> None:
        self.content = content
        self.failures = failures
        self.calls = 0

    def fetch(self, object_key: str, path: Path, measured: Any) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            raise StorageError("storage error")
        path.write_bytes(self.content)


def _report_row(content: bytes) -> ReportRow:
    return ReportRow(UUID(int=7), "objects/7", len(content), hashlib.sha256(content).hexdigest())


def test_a_report_read_that_fails_once_is_retried(tmp_path: Path) -> None:
    """A promoted object answered late must not fail the task with ``result.report_invalid``."""
    content = b'{"schema_version": 1, "verdict": "PASS"}'
    store = ReportStore(content, failures=1)
    document = gateway._read_report(
        cast(ArtifactStore, store), _report_row(content), tmp_path / "copy"
    )
    assert document == {"schema_version": 1, "verdict": "PASS"}
    assert store.calls == 2


def test_a_report_that_stays_unreadable_names_the_storage_error(tmp_path: Path) -> None:
    content = b"{}"
    store = ReportStore(content, failures=99)
    with pytest.raises(UnprocessableError) as caught:
        gateway._read_report(cast(ArtifactStore, store), _report_row(content), tmp_path / "copy")
    assert caught.value.code == "storage.error"
    assert store.calls == gateway.REPORT_READ_ATTEMPTS
