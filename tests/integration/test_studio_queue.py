"""The Studio queue: claim races, lease expiry and fencing, file checks, and a full cycle."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_owner_api import _settings

from ve_api.app import create_app
from ve_api.studio import materialize, queue
from ve_api.studio.credentials import enroll
from ve_artifacts import FilesystemStore
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.execution.transitions import utcnow

pytestmark = pytest.mark.integration

VIDEO = "demo_id_short_std"
DOC = f"videos/{VIDEO}/deliverable.md"
ASSET = f"videos/{VIDEO}/assets/a.svg"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _task(engine: Engine, kind: str = "translate", **cols: Any) -> str:
    with engine.begin() as conn:
        return str(
            conn.execute(
                text(
                    "INSERT INTO studio_task (kind, video_id, max_attempts) "
                    "VALUES (:k, NULL, :m) RETURNING task_id"
                ),
                {"k": kind, "m": cols.get("max_attempts", 2)},
            ).scalar_one()
        )


def _claim(engine: Engine, runner: str = "r1") -> queue.Claim | None:
    with engine.begin() as conn:
        return queue.claim(conn, runner, ["develop", "translate", "package"], utcnow())


@pytest.fixture
def api(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[TestClient]:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    app = create_app(_settings(fresh_database_url), StorageSettings(dir=store.root))
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def runner(engine: Engine) -> dict[str, str]:
    with engine.begin() as conn:
        return {"Authorization": f"Bearer {enroll(conn, 'runner', 'runner')}"}


def test_two_runners_race_for_one_task(engine: Engine) -> None:
    _task(engine)
    results: list[queue.Claim | None] = []
    barrier = threading.Barrier(2)

    def go(name: str) -> None:
        barrier.wait()
        results.append(_claim(engine, name))

    threads = [threading.Thread(target=go, args=(n,)) for n in ("a", "b")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(r is None for r in results) == [False, True]


def test_expired_lease_requeues_and_old_generation_is_stale(
    engine: Engine, api: TestClient, runner: dict[str, str]
) -> None:
    _task(engine)
    first = _claim(engine)
    assert first is not None and first.generation == 1
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task_attempt SET lease_expires_at = now() - interval '1 second'")
        )
    late = api.post(
        f"/v1/studio/runner/attempts/{first.attempt_id}/complete",
        headers=runner,
        json={"generation": first.generation, "files": []},
    )
    assert late.status_code == 409 and late.json()["error"]["code"] == "attempt.stale"
    later = utcnow() + timedelta(seconds=queue.LEASE_SECONDS + 1)
    with engine.begin() as conn:
        assert queue.expire_leases(conn, later) == 1
        status = conn.execute(text("SELECT status FROM studio_task")).scalar_one()
        conn.execute(text("UPDATE studio_task SET not_before = NULL"))
    assert status == "queued"
    second = _claim(engine, "r2")
    assert second is not None and second.generation == 2
    with engine.begin() as conn, pytest.raises(Exception, match="no longer current"):
        queue.current_attempt(conn, first.attempt_id, 1)


def test_attempts_run_out_into_hold(engine: Engine) -> None:
    _task(engine, max_attempts=1)
    claim = _claim(engine)
    assert claim is not None
    with engine.begin() as conn:
        attempt = queue.current_attempt(conn, claim.attempt_id, claim.generation)
        assert (
            queue.fail(
                conn,
                attempt,
                failure_class="retryable",
                reason_code="boom",
                detail=None,
                now=utcnow(),
            )
            == "hold"
        )


@pytest.mark.parametrize("reason", ["scenes.invalid", "claim.unsourced"])
def test_an_invalid_authoring_result_gets_one_repair_with_its_errors(
    engine: Engine, reason: str
) -> None:
    _task(engine, "develop", max_attempts=1)

    def fail_once(detail: str) -> str:
        claim = _claim(engine)
        assert claim is not None
        with engine.begin() as conn:
            attempt = queue.current_attempt(conn, claim.attempt_id, claim.generation)
            return queue.fail(
                conn, attempt, failure_class="input", reason_code=reason,
                detail=detail, now=utcnow(),
                files={f"videos/{VIDEO}/scenes.json": "{}", ASSET: "not kept"},
            )  # fmt: skip

    assert fail_once("scene s3: narration is empty") == "queued"
    with engine.begin() as conn:
        repair = conn.execute(text("SELECT input -> 'repair' FROM studio_task")).scalar_one()
        conn.execute(text("UPDATE studio_task SET not_before = NULL"))
        task_id = conn.execute(text("SELECT task_id FROM studio_task")).scalar_one()
        manifest = {f.path: f.kind for f in materialize.build_manifest(conn, task_id)}
    assert repair == {"reason_code": reason, "errors": "scene s3: narration is empty"}
    # The refused documents come back in the repair run's workspace; an asset is not kept.
    assert manifest[f"videos/{VIDEO}/scenes.json"] == "repair" and ASSET not in manifest
    # The same reason again is not repaired a second time: the owner gets the hold.
    assert fail_once("scene s3: narration is empty") == "hold"


def test_full_cycle_over_http(api: TestClient, engine: Engine, runner: dict[str, str]) -> None:
    _task(engine)
    assert (
        api.post("/v1/studio/runner/claim", headers=runner, params={"kinds": "package"}).status_code
        == 204
    )
    claimed = api.post("/v1/studio/runner/claim", headers=runner).json()
    # The runner gets the day's allowance and the measured engine costs with every claim.
    assert set(claimed["budget"]) == {
        "daily_limit_usd",
        "spent_today_usd",
        "remaining_usd",
        "engine_avg_usd",
        "engine_samples",
        "min_samples",
        "measured_days",
    }
    base = f"/v1/studio/runner/attempts/{claimed['attempt_id']}"
    gen = claimed["generation"]
    assert [f["path"] for f in claimed["materialize"]] == [".studio/task.json"]
    beat = api.post(f"{base}/heartbeat", headers=runner, json={"generation": gen})
    assert beat.status_code == 200 and beat.json()["cancel_requested"] is False
    svg = b"<svg/>"
    put = api.put(
        f"{base}/assets/{_sha(svg)}",
        content=svg,
        headers={
            **runner,
            "X-VE-Generation": str(gen),
            "X-VE-Path": ASSET,
            "Content-Type": "image/svg+xml",
        },
    )
    assert put.status_code == 201
    body = "# Script\n"
    files = [
        {"path": DOC, "sha256": _sha(body.encode()), "media_type": "text/markdown", "body": body},
        {"path": ASSET, "sha256": _sha(svg), "media_type": "image/svg+xml"},
    ]
    done = api.post(
        f"{base}/complete",
        headers=runner,
        json={"generation": gen, "files": files, "usage": {"total_cost_usd": 0.1}},
    )
    assert done.status_code == 200, done.text
    assert done.json()["documents"] == 1 and done.json()["assets"] == 1
    with engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM studio_task")).scalar_one() == "succeeded"
        assert (
            conn.execute(
                text("SELECT usage->>'total_cost_usd' FROM studio_task_attempt")
            ).scalar_one()
            == "0.1"
        )
    again = api.post(f"{base}/complete", headers=runner, json={"generation": gen, "files": []})
    assert again.status_code == 409 and again.json()["error"]["code"] == "attempt.stale"


def test_bad_paths_are_refused_and_unchanged_documents_add_no_version(
    api: TestClient, engine: Engine, runner: dict[str, str]
) -> None:
    _task(engine)
    claimed = api.post("/v1/studio/runner/claim", headers=runner).json()
    base = f"/v1/studio/runner/attempts/{claimed['attempt_id']}"
    gen = claimed["generation"]
    for path in (
        "../etc/passwd",
        "/abs.md",
        "videos/x/../../y.md",
        "elsewhere/a.md",
        "videos//a.md",
    ):
        bad = [{"path": path, "sha256": _sha(b"x"), "media_type": "text/plain", "body": "x"}]
        r = api.post(f"{base}/complete", headers=runner, json={"generation": gen, "files": bad})
        assert r.status_code == 422 and r.json()["error"]["code"] == "studio.path_invalid", path
    good = [{"path": DOC, "sha256": _sha(b"v1"), "media_type": "text/markdown", "body": "v1"}]
    mismatch = [{**good[0], "sha256": _sha(b"other")}]
    r = api.post(f"{base}/complete", headers=runner, json={"generation": gen, "files": mismatch})
    assert r.json()["error"]["code"] == "studio.document_sha_mismatch"
    assert (
        api.post(
            f"{base}/complete", headers=runner, json={"generation": gen, "files": good}
        ).status_code
        == 200
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_preset (preset_key, title, brand_id, format, defaults, source_sha) VALUES ('p', 't', 'b', 'short', '{}', :s)"
            ),
            {"s": "a" * 40},
        )
        conn.execute(
            text(
                "INSERT INTO studio_family (family_id, family_slug, title) VALUES ('fam_1', 'demo', 't')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO studio_video (video_id, family_id, language, format, edition, preset_key, mode) VALUES (:v, 'fam_1', 'id', 'short', 'std', 'p', 'automatic')"
            ),
            {"v": VIDEO},
        )
        conn.execute(
            text("INSERT INTO studio_task (kind, video_id) VALUES ('translate', :v)"), {"v": VIDEO}
        )
    second = api.post(
        "/v1/studio/runner/claim", headers=runner, params={"kinds": "translate"}
    ).json()
    r = api.post(
        f"/v1/studio/runner/attempts/{second['attempt_id']}/complete",
        headers=runner,
        json={"generation": second["generation"], "files": good},
    )
    assert r.json()["unchanged"] == 1
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM studio_document")).scalar_one() == 1


def test_a_task_cannot_write_to_another_video(
    api: TestClient, engine: Engine, runner: dict[str, str]
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, "
                "media_type, body, body_sha256, created_by) VALUES ('video', 'other_id_short_std', "
                "'videos/other_id_short_std/deliverable.md', 1, 'deliverable', 'text/markdown', "
                "'x', :h, 't')"
            ),
            {"h": _sha(b"x")},
        )
    _task(engine)
    claimed = api.post("/v1/studio/runner/claim", headers=runner).json()
    base = f"/v1/studio/runner/attempts/{claimed['attempt_id']}"
    hit = [
        {
            "path": "videos/other_id_short_std/deliverable.md",
            "sha256": _sha(b"evil"),
            "media_type": "text/markdown",
            "body": "evil",
        }
    ]
    r = api.post(f"{base}/complete", headers=runner, json={"generation": 1, "files": hit})
    assert r.status_code == 422 and r.json()["error"]["code"] == "studio.scope_not_allowed"
    two = [
        {
            "path": f"videos/{v}/a.md",
            "sha256": _sha(b"a"),
            "media_type": "text/markdown",
            "body": "a",
        }
        for v in ("new_one_id_short_std", "new_two_id_short_std")
    ]
    r = api.post(f"{base}/complete", headers=runner, json={"generation": 1, "files": two})
    assert r.status_code == 422 and r.json()["error"]["code"] == "studio.scope_not_allowed"
