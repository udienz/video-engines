"""The Artifact Storage Manager: nothing is visible downstream before verified promotion,
and every interruption can be repeated or cleaned up."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import test_worker_gateway as gateway_tests
from execsupport import task
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_worker_gateway import DATA, SHA, Worker, claimed, one_task

from ve_artifacts import FilesystemStore, Measured, StorageUnavailableError
from ve_orchestrator import artifacts
from ve_orchestrator.artifacts import StorageSettings

pytestmark = pytest.mark.integration

NOW_PLUS_A_DAY = datetime.now(UTC) + timedelta(days=1)
client = gateway_tests.client  # the same fixture: a Gateway with a store on disk


def store_of(client: TestClient) -> FilesystemStore:
    store: FilesystemStore = client.app.state.store  # type: ignore[attr-defined]
    return store


def rows(engine: Engine, sql: str = "SELECT * FROM artifact ORDER BY created_at") -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(text(sql)))


def running(client: TestClient, engine: Engine) -> tuple[Worker, UUID, str]:
    first, _ = one_task(engine, 2, with_artifacts=True)
    w = Worker(client, engine)
    attempt = claimed(engine, w, first)["attempt_id"]
    w.post(f"/attempts/{attempt}/start", {"generation": 1})
    return w, first, attempt


def recover(client: TestClient, engine: Engine, **settings: Any) -> artifacts.Recovery:
    store = store_of(client)
    return artifacts.recover(
        engine, store, StorageSettings(dir=store.root, **settings), now=NOW_PLUS_A_DAY
    )


def fence(engine: Engine, attempt: str) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE task_attempt SET state = 'FENCED' WHERE id = :a"), {"a": attempt})
        conn.execute(text("UPDATE task_instance SET generation = generation + 1"))


def test_bytes_that_do_not_match_are_invalidated_and_the_slot_can_be_retried(
    client: TestClient, engine: Engine
) -> None:
    w, _, attempt = running(client, engine)
    handoff = w.stage(attempt)
    wrong = w.post(f"/attempts/{attempt}/artifacts", {**handoff, "sha256": "0" * 64})
    assert wrong.status_code == 422
    assert wrong.json()["error"]["code"] == "artifact.integrity_mismatch"
    assert [r.state for r in rows(engine)] == ["INVALID"]
    right = w.post(f"/attempts/{attempt}/artifacts", handoff)
    assert right.status_code == 200 and right.json()["state"] == "PROMOTED"
    assert [r.state for r in rows(engine)] == ["INVALID", "PROMOTED"]
    actions = [r.action for r in rows(engine, "SELECT action FROM audit_event ORDER BY id")]
    assert [a for a in actions if a.startswith("artifact.")] == [
        "artifact.handed_off",
        "artifact.invalidated",
        "artifact.handed_off",
        "artifact.promoted",
    ]


def test_an_interrupted_promotion_stays_pending_and_the_same_call_finishes_it(
    client: TestClient, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, task_id, attempt = running(client, engine)
    handoff = w.stage(attempt)
    store = store_of(client)

    def unavailable(*_: Any) -> None:
        raise StorageUnavailableError("share gone")

    with monkeypatch.context() as patched:
        patched.setattr(store, "promote", unavailable)
        refused = w.post(f"/attempts/{attempt}/artifacts", handoff)
    assert refused.status_code == 503 and refused.json()["error"]["code"] == "storage.unavailable"
    (pending,) = rows(engine)
    assert pending.state == "PENDING" and pending.promoted_at is None
    done = w.post(
        f"/attempts/{attempt}/complete",
        {"generation": 1, "outputs": {"a0": str(pending.id)}},
    )
    assert done.status_code == 422 and task(engine, task_id).state == "RUNNING"

    again = w.post(f"/attempts/{attempt}/artifacts", handoff)
    assert again.json() == {"artifact_id": str(pending.id), "state": "PROMOTED"}


def test_an_execution_fenced_while_copying_publishes_nothing(
    client: TestClient, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, _, attempt = running(client, engine)
    handoff = w.stage(attempt)
    store = store_of(client)
    promote = store.promote

    def promote_then_lose_the_lease(*args: Any) -> None:
        promote(*args)
        fence(engine, attempt)

    monkeypatch.setattr(store, "promote", promote_then_lose_the_lease)
    r = w.post(f"/attempts/{attempt}/artifacts", handoff)
    assert r.status_code == 409 and r.json()["error"]["code"] == "attempt.stale"
    (row,) = rows(engine)
    assert row.state == "INVALID" and not (store.root / row.object_key).exists()


def test_a_missing_mount_makes_the_gateway_not_ready(client: TestClient) -> None:
    assert client.get("/readyz").status_code == 200
    shutil.rmtree(store_of(client).root / "objects")
    r = client.get("/readyz")
    assert r.status_code == 503
    (storage,) = [c for c in r.json()["checks"] if c["name"] == "storage"]
    assert storage["reason_code"] == "storage.unavailable"


def test_a_result_cannot_name_an_artifact_of_another_attempt(
    client: TestClient, engine: Engine
) -> None:
    w, task_id, attempt = running(client, engine)
    with engine.begin() as conn:
        foreign = conn.execute(
            text(
                "INSERT INTO artifact (artifact_type, state, storage_provider, object_key, "
                "size_bytes, sha256, promoted_at) VALUES ('test.echo', 'PROMOTED', 'primary', "
                "'objects/foreign', 1, :s, now()) RETURNING id"
            ),
            {"s": SHA},
        ).scalar_one()
    r = w.post(f"/attempts/{attempt}/complete", {"generation": 1, "outputs": {"a0": str(foreign)}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "result.artifact_invalid"
    assert task(engine, task_id).state == "RUNNING"
    assert rows(engine, "SELECT * FROM task_artifact") == []


def test_an_output_larger_than_the_limit_is_refused(client: TestClient, engine: Engine) -> None:
    w, _, attempt = running(client, engine)
    handoff = w.stage(attempt)
    client.app.state.storage = StorageSettings(  # type: ignore[attr-defined]
        dir=store_of(client).root, max_artifact_bytes=1
    )
    r = w.post(f"/attempts/{attempt}/artifacts", handoff)
    assert r.status_code == 422 and r.json()["error"]["code"] == "artifact.too_large"
    assert rows(engine) == []


# --- recovery ---------------------------------------------------------------------------------


def pending_upload(client: TestClient, engine: Engine, *, committed: bool) -> Any:
    """What a crash between recording an upload and promoting it leaves behind."""
    store = store_of(client)
    upload = store.upload(100)
    upload.write(DATA)
    measured: Measured = upload.seal()
    with engine.begin() as conn:
        key = "objects/11111111-1111-4111-8111-111111111111"
        conn.execute(
            text(
                "INSERT INTO artifact (artifact_type, state, storage_provider, object_key, "
                "size_bytes, sha256) VALUES ('media.video', 'PENDING', 'primary', :k, :n, :s)"
            ),
            {"k": key, "n": measured.size_bytes, "s": measured.sha256},
        )
    if committed:
        upload.commit(key)
    else:
        upload.abort()
    return key


@pytest.mark.parametrize(
    ("committed", "state"), [(True, "PROMOTED"), (False, "INVALID")], ids=["intact", "lost"]
)
def test_an_interrupted_upload_is_promoted_only_when_its_bytes_arrived(
    client: TestClient, engine: Engine, committed: bool, state: str
) -> None:
    pending_upload(client, engine, committed=committed)
    done = recover(client, engine)
    assert (done.promoted, done.invalidated) == ((1, 0) if committed else (0, 1))
    assert [r.state for r in rows(engine)] == [state]


def test_a_promotion_still_within_its_grace_period_is_left_alone(
    client: TestClient, engine: Engine
) -> None:
    pending_upload(client, engine, committed=False)
    store = store_of(client)
    artifacts.recover(engine, store, StorageSettings(dir=store.root))
    assert [r.state for r in rows(engine)] == ["PENDING"]


def test_recovery_keeps_live_work_and_discards_what_an_ended_attempt_left(
    client: TestClient, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, _, attempt = running(client, engine)
    handoff = w.stage(attempt)
    store = store_of(client)
    unknown = store.root / "staging" / "22222222-2222-4222-8222-222222222222"
    unknown.mkdir()

    def copy_then_crash(attempt_id: str, slot: str, key: str, expected: Measured) -> None:
        FilesystemStore.promote(store, attempt_id, slot, key, expected)
        raise StorageUnavailableError("crashed after the copy")

    monkeypatch.setattr(store, "promote", copy_then_crash)
    assert w.post(f"/attempts/{attempt}/artifacts", handoff).status_code == 503
    (pending,) = rows(engine)

    assert recover(client, engine) == artifacts.Recovery()  # the attempt is still running
    assert (store.root / "staging" / attempt).is_dir()

    fence(engine, attempt)
    done = recover(client, engine)
    assert (done.invalidated, done.staging_removed) == (1, 1)
    assert [r.state for r in rows(engine)] == ["INVALID"]
    assert not (store.root / pending.object_key).exists()
    assert not (store.root / "staging" / attempt).exists()
    assert unknown.is_dir()  # no database row explains it, so it is not ours to delete


def test_recovery_never_removes_a_promoted_artifact(client: TestClient, engine: Engine) -> None:
    w, _, attempt = running(client, engine)
    stored = w.post(f"/attempts/{attempt}/artifacts", w.stage(attempt)).json()
    w.post(
        f"/attempts/{attempt}/complete",
        {"generation": 1, "outputs": {"a0": stored["artifact_id"]}},
    )
    done = recover(client, engine)
    (row,) = rows(engine)
    assert (done.invalidated, done.staging_removed) == (0, 1)
    assert row.state == "PROMOTED"
    assert (store_of(client).root / row.object_key).read_bytes() == DATA


def test_each_pass_is_bounded(client: TestClient, engine: Engine, tmp_path: Path) -> None:
    with engine.begin() as conn:
        for i in range(3):
            conn.execute(
                text(
                    "INSERT INTO artifact (artifact_type, state, storage_provider, object_key, "
                    "size_bytes, sha256) VALUES ('media.video', 'PENDING', 'primary', :k, 1, :s)"
                ),
                {"k": f"objects/33333333-3333-4333-8333-33333333333{i}", "s": SHA},
            )
    assert recover(client, engine, maintenance_batch=2).invalidated == 2
    assert recover(client, engine, maintenance_batch=2).invalidated == 1
