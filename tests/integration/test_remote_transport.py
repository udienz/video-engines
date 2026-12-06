"""The Gateway side of a remote worker: pull assignment and artifact transfer over HTTP.

A remote worker has no Redis, no agent, and no access to the store's disk. These tests drive
the routes it uses against a real PostgreSQL and check what a stale, foreign, corrupt, or
oversized call changes: nothing. Decision: docs/decisions/mvp-remote-render-worker.md.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from execsupport import settings, task
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_worker_gateway import Worker, attempt_of, claimed, one_task

from ve_artifacts import FilesystemStore
from ve_contracts.models import DispatchMessageV1
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.execution.transitions import utcnow
from ve_shared.config import load_settings
from ve_worker_gateway.app import create_app
from ve_worker_gateway.config import WorkerGatewaySettings

pytestmark = pytest.mark.integration

PULL = settings(timeouts_seconds={"echo": 3600}, pull_nodes=["n1"])
DATA = b"frames" * 5000
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture
def make_client(
    fresh_database_url: str, engine: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[Callable[..., TestClient]]:
    stack = ExitStack()

    def make(**env: str) -> TestClient:
        monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
        monkeypatch.setenv("VE_EXEC_ASSIGNMENT_POLL_SECONDS", "0.05")
        monkeypatch.setenv("VE_EXEC_ASSIGNMENT_WAIT_MAX_SECONDS", "0.3")
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        store = FilesystemStore(tmp_path / "store")
        store.initialize()
        monkeypatch.setenv("VE_STORAGE_DIR", str(store.root))
        return stack.enter_context(TestClient(create_app(load_settings(WorkerGatewaySettings))))

    yield make
    stack.close()


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client()


def dispatch_pull(engine: Engine) -> int:
    with engine.begin() as conn:
        return dispatch_ready(conn, PULL)


def outbox_rows(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT count(*) FROM dispatch_outbox")).scalar_one())


def next_assignment(w: Worker, wait: float = 0.2) -> Any:
    return w.client.get(f"/v1/assignments/next?wait={wait}", headers=w.headers)


def generation(n: int = 1) -> dict[str, str]:
    return {"X-VE-Generation": str(n)}


def upload(
    w: Worker, attempt: str, slot: str = "a0", data: bytes = DATA, sha: str | None = None, **kw: Any
) -> Any:
    headers = {**w.headers, **generation(), "X-VE-SHA256": sha or hashlib.sha256(data).hexdigest()}
    headers.update(kw.pop("headers", {}))
    return w.client.put(f"/v1/attempts/{attempt}/staged/{slot}", content=data, headers=headers)


def handoff(attempt: str, slot: str = "a0", data: bytes = DATA) -> dict[str, Any]:
    return {
        "generation": 1,
        "name": slot,
        "artifact_type": "test.echo",
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def staging_listing(client: TestClient, attempt: str) -> list[str]:
    directory = client.app.state.store.root / "staging" / attempt  # type: ignore[attr-defined]
    return sorted(p.name for p in directory.iterdir()) if directory.exists() else []


# --- pull assignment ---------------------------------------------------------------------


def test_a_placed_attempt_is_offered_as_a_dispatch_message_and_claims_as_usual(
    client: TestClient, engine: Engine
) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    assert w.register().status_code == 200
    assert next_assignment(w).status_code == 204  # nothing placed yet
    assert dispatch_pull(engine) == 1
    assert outbox_rows(engine) == 0  # the node is a pull node: no queue message for it

    reply = next_assignment(w)
    assert reply.status_code == 200
    message = DispatchMessageV1.model_validate(reply.json())
    attempt = attempt_of(engine, t0)
    assert message.attempt_id == str(attempt.id) and message.worker_id == str(w.id)
    assert w.post(f"/attempts/{message.attempt_id}/claim").status_code == 200
    assert next_assignment(w).status_code == 204  # a claimed attempt is not offered again


def test_a_node_that_is_not_a_pull_node_still_gets_its_dispatch_message(
    client: TestClient, engine: Engine
) -> None:
    one_task(engine)
    w = Worker(client, engine, node="agent-node")
    assert w.register().status_code == 200
    assert dispatch_pull(engine) == 1
    assert outbox_rows(engine) == 1  # unchanged behavior for the Redis and agent path


def test_nothing_is_offered_to_another_worker_a_draining_worker_or_after_the_lease(
    client: TestClient, engine: Engine
) -> None:
    (t0,) = one_task(engine)
    first = Worker(client, engine, "w1")
    second = Worker(client, engine, "w2", node="n2")
    assert first.register().status_code == 200 and second.register().status_code == 200
    assert dispatch_pull(engine) == 1
    # Placement picks either worker; the test follows it.
    placed = attempt_of(engine, t0).worker_id
    w, other = (first, second) if placed == first.id else (second, first)
    assert next_assignment(other).status_code == 204  # placed on the other worker

    with engine.begin() as conn:
        conn.execute(text("UPDATE worker SET state = 'DRAINING' WHERE id = :w"), {"w": w.id})
    assert next_assignment(w).status_code == 204
    with engine.begin() as conn:
        conn.execute(text("UPDATE worker SET state = 'ONLINE' WHERE id = :w"), {"w": w.id})
    assert next_assignment(w).status_code == 200

    expired = utcnow() - timedelta(seconds=1)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE task_attempt SET lease_expires_at = :t WHERE task_id = :i"),
            {"t": expired, "i": t0},
        )
    assert next_assignment(w).status_code == 204  # reconciliation will replace it, not the worker


def test_a_pull_needs_a_valid_token(client: TestClient) -> None:
    assert client.get("/v1/assignments/next?wait=0").status_code == 401


# --- artifact transfer -------------------------------------------------------------------


def first_output_over_http(client: TestClient, engine: Engine) -> tuple[Worker, UUID, UUID, str]:
    """Run t0 with an upload through the Gateway; return the worker, t0, t1, and the artifact ID."""
    t0, t1 = one_task(engine, 2, with_artifacts=True)
    w = Worker(client, engine)
    first = claimed(engine, w, t0)
    attempt = first["attempt_id"]
    assert w.post(f"/attempts/{attempt}/start", {"generation": 1}).status_code == 200
    sent = upload(w, attempt)
    assert sent.status_code == 200, sent.text
    assert sent.json() == {"slot": "a0", "size_bytes": len(DATA), "sha256": SHA}
    stored = w.post(f"/attempts/{attempt}/artifacts", handoff(attempt)).json()
    assert stored["state"] == "PROMOTED"
    done = w.post(
        f"/attempts/{attempt}/complete", {"generation": 1, "outputs": {"a0": stored["artifact_id"]}}
    )
    assert done.status_code == 200
    return w, t0, t1, stored["artifact_id"]


def test_an_output_uploaded_over_http_is_promoted_and_the_next_task_downloads_it(
    client: TestClient, engine: Engine
) -> None:
    w, _, t1, artifact_id = first_output_over_http(client, engine)
    with engine.begin() as conn:
        assert dispatch_ready(conn, settings(timeouts_seconds={"echo": 3600})) == 1
    second = w.post(f"/attempts/{attempt_of(engine, t1).id}/claim").json()
    assert [i["name"] for i in second["inputs"]] == ["a0"]
    w.post(f"/attempts/{second['attempt_id']}/start", {"generation": 1})

    got = client.get(
        f"/v1/attempts/{second['attempt_id']}/inputs/a0", headers={**w.headers, **generation()}
    )
    assert got.status_code == 200
    assert got.content == DATA and got.headers["X-VE-SHA256"] == SHA
    assert got.headers["Content-Length"] == str(len(DATA))
    assert second["inputs"][0]["artifact_id"] == artifact_id


def test_a_repeated_upload_and_handoff_do_not_duplicate_the_artifact(
    client: TestClient, engine: Engine
) -> None:
    (t0,) = one_task(engine, 2, with_artifacts=True)[:1]
    w = Worker(client, engine)
    attempt = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{attempt}/start", {"generation": 1})
    assert upload(w, attempt).status_code == 200
    first = w.post(f"/attempts/{attempt}/artifacts", handoff(attempt)).json()
    # The reply was lost, so the worker sends both calls again.
    assert upload(w, attempt).status_code == 200
    again = w.post(f"/attempts/{attempt}/artifacts", handoff(attempt)).json()
    assert again["artifact_id"] == first["artifact_id"]
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM artifact")).scalar_one() == 1


def test_an_upload_after_the_attempt_finished_is_refused(
    client: TestClient, engine: Engine
) -> None:
    w, t0, _, _ = first_output_over_http(client, engine)
    late = upload(w, str(attempt_of(engine, t0).id))
    assert late.status_code == 409 and late.json()["error"]["code"] == "attempt.stale"


def test_bytes_that_do_not_match_the_declared_hash_stage_nothing(
    client: TestClient, engine: Engine
) -> None:
    (t0,) = one_task(engine, 2, with_artifacts=True)[:1]
    w = Worker(client, engine)
    attempt = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{attempt}/start", {"generation": 1})
    bad = upload(w, attempt, sha="0" * 64)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "artifact.integrity_mismatch"
    assert staging_listing(client, attempt) == []  # no slot, no temporary file
    refused = w.post(f"/attempts/{attempt}/artifacts", handoff(attempt))
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "artifact.staged_missing"


def test_an_upload_over_the_size_limit_is_refused_and_leaves_nothing(
    make_client: Callable[..., TestClient], engine: Engine
) -> None:
    client = make_client(VE_STORAGE_MAX_ARTIFACT_BYTES="1000")
    (t0,) = one_task(engine, 2, with_artifacts=True)[:1]
    w = Worker(client, engine)
    attempt = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{attempt}/start", {"generation": 1})
    r = upload(w, attempt)
    assert r.status_code == 413 and r.json()["error"]["code"] == "artifact.too_large"
    assert staging_listing(client, attempt) == []


def test_a_stale_or_foreign_worker_can_neither_upload_nor_download(
    client: TestClient, engine: Engine
) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine, "w1")
    attempt = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{attempt}/start", {"generation": 1})

    stale = upload(w, attempt, headers=generation(2))
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "attempt.stale"
    other = Worker(client, engine, "w2", node="n2")
    assert other.register().status_code == 200
    foreign = upload(other, attempt)
    assert foreign.status_code == 409
    assert foreign.json()["error"]["code"] == "attempt.not_assigned"
    assert staging_listing(client, attempt) == []

    for who, headers in ((w, generation(2)), (other, generation())):
        got = client.get(f"/v1/attempts/{attempt}/inputs/a0", headers={**who.headers, **headers})
        assert got.status_code == 409

    # a fenced execution: the attempt moved on, the old worker's upload is refused
    with engine.begin() as conn:
        conn.execute(text("UPDATE task_attempt SET state = 'FAILED' WHERE id = :a"), {"a": attempt})
    assert upload(w, attempt).status_code == 409
    assert staging_listing(client, attempt) == []


def test_an_undeclared_slot_input_or_header_is_refused(client: TestClient, engine: Engine) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    attempt = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{attempt}/start", {"generation": 1})

    assert upload(w, attempt, slot="nope").status_code == 404
    assert upload(w, attempt, slot="../x").status_code in (404, 422)
    assert upload(w, attempt, sha="xyz").status_code == 422
    no_generation = client.put(
        f"/v1/attempts/{attempt}/staged/a0", content=DATA, headers={**w.headers}
    )
    assert no_generation.status_code == 422
    missing = client.get(f"/v1/attempts/{attempt}/inputs/a0", headers={**w.headers, **generation()})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "input.not_found"
    assert client.get(f"/v1/attempts/{attempt}/inputs/a0").status_code == 401
    assert task(engine, t0).state == "RUNNING"  # none of this changed the task


def test_a_task_cannot_download_an_input_it_did_not_declare(
    client: TestClient, engine: Engine
) -> None:
    w, _, t1, _ = first_output_over_http(client, engine)
    with engine.begin() as conn:
        dispatch_ready(conn, settings(timeouts_seconds={"echo": 3600}))
    second = w.post(f"/attempts/{attempt_of(engine, t1).id}/claim").json()
    w.post(f"/attempts/{second['attempt_id']}/start", {"generation": 1})
    r = client.get(
        f"/v1/attempts/{second['attempt_id']}/inputs/a9", headers={**w.headers, **generation()}
    )
    assert r.status_code == 404 and r.json()["error"]["code"] == "input.not_found"


# --- what a transfer costs, as metrics -------------------------------------------------------


def sample(name: str, **labels: str) -> float:
    from ve_orchestrator.metrics import REGISTRY

    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_transfers_are_counted_with_their_bytes_time_and_failure_codes(
    client: TestClient, engine: Engine
) -> None:
    sent = sample("ve_artifact_transfer_bytes_total", direction="upload")
    took = sample("ve_artifact_transfer_seconds_count", direction="upload")
    mismatch = sample(
        "ve_artifact_transfer_failures_total",
        direction="upload",
        code="artifact.integrity_mismatch",
    )
    stale = sample("ve_artifact_transfer_failures_total", direction="upload", code="attempt.stale")
    got = sample("ve_artifact_transfer_bytes_total", direction="download")

    w, t0, t1, _ = first_output_over_http(client, engine)
    assert sample("ve_artifact_transfer_bytes_total", direction="upload") == sent + len(DATA)
    assert sample("ve_artifact_transfer_seconds_count", direction="upload") == took + 1

    attempt = str(attempt_of(engine, t0).id)
    assert upload(w, attempt, sha="0" * 64).status_code == 409  # finished: refused as stale
    assert (
        sample("ve_artifact_transfer_failures_total", direction="upload", code="attempt.stale")
        == stale + 1
    )

    with engine.begin() as conn:
        dispatch_ready(conn, settings(timeouts_seconds={"echo": 3600}))
    second = w.post(f"/attempts/{attempt_of(engine, t1).id}/claim").json()
    w.post(f"/attempts/{second['attempt_id']}/start", {"generation": 1})
    client.get(
        f"/v1/attempts/{second['attempt_id']}/inputs/a0", headers={**w.headers, **generation()}
    )
    assert sample("ve_artifact_transfer_bytes_total", direction="download") == got + len(DATA)
    assert mismatch == sample(
        "ve_artifact_transfer_failures_total",
        direction="upload",
        code="artifact.integrity_mismatch",
    )  # nothing here was corrupt


def test_a_corrupt_upload_is_counted_by_its_code(client: TestClient, engine: Engine) -> None:
    before = sample(
        "ve_artifact_transfer_failures_total",
        direction="upload",
        code="artifact.integrity_mismatch",
    )
    (t0,) = one_task(engine, 2, with_artifacts=True)[:1]
    w = Worker(client, engine)
    attempt = claimed(engine, w, t0)["attempt_id"]
    w.post(f"/attempts/{attempt}/start", {"generation": 1})
    assert upload(w, attempt, sha="0" * 64).status_code == 422
    assert (
        sample(
            "ve_artifact_transfer_failures_total",
            direction="upload",
            code="artifact.integrity_mismatch",
        )
        == before + 1
    )


# --- duplicate delivery and capability mismatch --------------------------------------------


def test_an_assignment_offered_twice_is_one_attempt_and_one_run(
    client: TestClient, engine: Engine
) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    assert w.register().status_code == 200
    assert dispatch_pull(engine) == 1
    first, second = next_assignment(w).json(), next_assignment(w).json()
    assert first == second  # polled again before the claim, the same message comes back

    assert w.post(f"/attempts/{first['attempt_id']}/claim").status_code == 200
    again = w.post(f"/attempts/{second['attempt_id']}/claim")  # the duplicate arrives late
    assert again.status_code in (200, 409)
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT generation, state FROM task_attempt WHERE task_id = :t"), {"t": t0}
        ).all()
    assert [(r.generation, r.state) for r in rows] == [(1, "CLAIMED")]  # no second attempt
    assert dispatch_pull(engine) == 0  # and nothing new is placed for the same task


def test_a_pull_worker_without_the_capability_is_offered_nothing(
    client: TestClient, engine: Engine
) -> None:
    (t0,) = one_task(engine)
    w = Worker(client, engine)
    assert (
        w.register(
            capabilities=[{"capability": "media.ffmpeg.cpu", "status": "validated"}]
        ).status_code
        == 200
    )
    assert dispatch_pull(engine) == 0
    assert next_assignment(w).status_code == 204
    with engine.connect() as conn:
        waiting = conn.execute(
            text("SELECT state, state_reason_code FROM task_instance WHERE id = :t"), {"t": t0}
        ).one()
    assert (waiting.state, waiting.state_reason_code) == ("READY", "scheduling.no_eligible_worker")
