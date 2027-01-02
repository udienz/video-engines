"""The work done to a visual asset: importing it, previewing it, queueing and scheduling.

The registry test covers what an asset *is*. This file covers the four tables added in 0024: an
import batch and its items, the coordinator jobs, the preview of one version through a real render
bundle, and the cron schedules that create jobs. The renderer is not run here; the bundle a preview
hands it is checked against the worker's own ``unpack``, which is what decides whether a render
would start at all. Everything else — the gate, the lease, the fence, the fire key — is the
coordinator's own code taking one bounded pass over the rows.
"""

from __future__ import annotations

import hashlib
import io
import json
import struct
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine, text
from test_owner_api import _register_owner_session, _settings

from ve_api.app import create_app
from ve_api.visual_assets import fetch, jobs, previews, storage
from ve_api.visual_assets.imports import Deps
from ve_api.visual_assets.settings import VisualAssetSettings, effective
from ve_artifacts import FilesystemStore
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence import audit

pytestmark = pytest.mark.integration

ORIGIN = "https://lan.internal:8443"
ROOT = "/v1/owner/visual-assets"
WORK = f"{ROOT}/work"


def _headers() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}


def png(width: int = 64, height: int = 64, colour: tuple[int, int, int] = (30, 90, 160)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(buffer, format="PNG")
    return buffer.getvalue()


def glb(width: float = 1, texture: bytes = b"", clips: tuple[str, ...] = ()) -> bytes:
    """One triangle, embedded: the smallest model the worker's own validator accepts."""
    corners = struct.pack("<9f", 0, 0, 0, width, 0, 0, 0, 1, 0)
    buf = corners + texture + b"\0" * (-len(texture) % 4)
    document = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [{"buffer": 0, "byteLength": len(corners)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
    }
    if clips:
        document["animations"] = [{"name": name, "samplers": [], "channels": []} for name in clips]
    if texture:
        view = {"buffer": 0, "byteOffset": len(corners), "byteLength": len(texture)}
        document["bufferViews"].append(view)
        document["images"] = [{"bufferView": 1, "mimeType": "image/png"}]
    raw = json.dumps(document).encode()
    raw += b" " * (-len(raw) % 4)
    return (
        struct.pack("<4s4I", b"glTF", 2, 28 + len(raw) + len(buf), len(raw), 0x4E4F534A)
        + raw
        + struct.pack("<2I", len(buf), 0x004E4942)
        + buf
    )


@dataclass(frozen=True)
class Lab:
    client: TestClient
    engine: Engine
    store: FilesystemStore
    storage: StorageSettings
    settings: VisualAssetSettings
    deps: Deps


@pytest.fixture
def lab(
    monkeypatch: pytest.MonkeyPatch, fresh_database_url: str, engine: Engine, tmp_path: Path
) -> Iterator[Lab]:
    monkeypatch.setenv("VE_VISUAL_RESOURCE_GATE", "permissive")
    monkeypatch.setenv("VE_VISUAL_JOBS_ENABLED", "0")
    monkeypatch.setattr(previews, "_published", set())  # each test has its own database
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    storage = StorageSettings(dir=store.root)
    app = create_app(_settings(fresh_database_url), storage)
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        _register_owner_session(engine, "owner-token", "owner-csrf")
        client.cookies.set("ve_owner_session", "owner-token", domain="lan.internal", path="/")
        client.cookies.set("ve_owner_csrf", "owner-csrf", domain="lan.internal", path="/")
        settings = app.state.visual
        yield Lab(
            client=client,
            engine=engine,
            store=store,
            storage=storage,
            settings=settings,
            deps=Deps(
                engine=engine,
                store=store,
                storage=storage,
                settings=settings,
                owner="test-owner",
            ),
        )


def _upload(lab: Lab, body: bytes, content_type: str) -> str:
    sha256 = hashlib.sha256(body).hexdigest()
    response = lab.client.put(
        f"{ROOT}/objects/{sha256}?content_type={content_type}",
        content=body,
        headers=_headers(),
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["artifact_id"]


def _manifest(items: list[dict[str, Any]], **changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"schema_version": 1, "items": items}
    body.update(changes)
    return body


def _item(key: str, artifact_id: str, **changes: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "item_key": key,
        "name": f"Fixture {key}",
        "category": "prop",
        "format": "png",
        "creator": "fixture-author",
        "license_id": "CC0-1.0",
        "source": {"kind": "upload", "artifact_id": artifact_id},
    }
    item.update(changes)
    return item


def _batch(lab: Lab, items: list[dict[str, Any]], key: str | None = None) -> dict[str, Any]:
    headers = dict(_headers())
    if key:
        headers["Idempotency-Key"] = key
    response = lab.client.post(f"{WORK}/imports", json=_manifest(items), headers=headers)
    assert response.status_code == 202, response.text
    return response.json()


def _drain(lab: Lab, deps: Deps | None = None, rounds: int = 4) -> None:
    """Run the coordinator until nothing is due. Imports finish in the pass that claims them."""
    for _ in range(rounds):
        jobs.tick(deps or lab.deps)


# --- importing ----------------------------------------------------------------------------------


def test_a_batch_imports_a_picture_and_a_model_with_the_role_each_deserves(lab: Lab) -> None:
    picture = _upload(lab, png(), "image/png")
    model = _upload(lab, glb(clips=("the bucket rises",)), "model/gltf-binary")
    batch = _batch(
        lab,
        [
            _item("lantern", picture),
            _item("well", model, format="glb", category="environment"),
        ],
    )
    assert batch["total"] == 2 and batch["status"] == "queued"

    _drain(lab)

    done = lab.client.get(f"{WORK}/imports/{batch['id']}", headers=_headers()).json()
    assert done["status"] == "succeeded", done
    assert (done["succeeded"], done["failed"]) == (2, 0)
    assert [item["state"] for item in done["items"]] == ["succeeded", "succeeded"]

    with lab.engine.connect() as conn:
        roles = {
            str(row.name): str(row.role)
            for row in conn.execute(
                text(
                    "SELECT a.name, f.role FROM visual_asset a "
                    "JOIN visual_asset_version v ON v.asset_id = a.id "
                    "JOIN visual_asset_file f ON f.version_id = v.id WHERE a.name LIKE 'Fixture %'"
                )
            )
        }
        validations = conn.execute(
            text("SELECT count(*) FROM visual_asset_validation WHERE result = 'pass'")
        ).scalar()
    assert roles == {"Fixture lantern": "image", "Fixture well": "model"}
    assert validations == 2
    with lab.engine.connect() as conn:
        # The clip names of a model are its actions, so a demand for that movement can take it.
        manifests = {
            str(row.name): row.manifest
            for row in conn.execute(
                text(
                    "SELECT a.name, v.manifest FROM visual_asset a "
                    "JOIN visual_asset_version v ON v.asset_id = a.id WHERE a.name LIKE 'Fixture %'"
                )
            )
        }
    assert manifests["Fixture well"]["actions"] == ["the bucket rises"]
    assert "actions" not in manifests["Fixture lantern"]


def test_the_same_bytes_imported_twice_reuse_one_version(lab: Lab) -> None:
    body = png(32, 32, (200, 20, 20))
    first = _upload(lab, body, "image/png")
    _batch(lab, [_item("one", first)])
    _drain(lab)
    second = _batch(lab, [_item("two", _upload(lab, body, "image/png"))])
    _drain(lab)

    with lab.engine.connect() as conn:
        versions = conn.execute(
            text("SELECT count(*) FROM visual_asset_version WHERE sha256 = :sha"),
            {"sha": hashlib.sha256(body).hexdigest()},
        ).scalar()
        assets = conn.execute(text("SELECT count(*) FROM visual_asset")).scalar()
    assert versions == 1
    assert assets == 1
    done = lab.client.get(f"{WORK}/imports/{second['id']}", headers=_headers()).json()
    assert done["status"] == "succeeded"
    assert done["items"][0]["version_id"] is not None


def test_unsafe_bytes_are_quarantined_and_kept_as_evidence(lab: Lab) -> None:
    drawing = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    artifact = _upload(lab, drawing, "image/svg+xml")
    batch = _batch(lab, [_item("trap", artifact, format="svg")])
    _drain(lab)

    done = lab.client.get(f"{WORK}/imports/{batch['id']}", headers=_headers()).json()
    item = done["items"][0]
    assert item["state"] == "succeeded"
    assert item["quarantined"] is True
    assert item["error_code"] == "visual.quarantined"
    with lab.engine.connect() as conn:
        version = conn.execute(
            text(
                "SELECT v.status, val.result, val.detail->>'issue' AS issue "
                "FROM visual_asset_version v "
                "JOIN visual_asset_validation val ON val.version_id = v.id WHERE v.id = :id"
            ),
            {"id": item["version_id"]},
        ).one()
        stored = conn.execute(
            text("SELECT count(*) FROM artifact WHERE sha256 = :sha"),
            {"sha": hashlib.sha256(drawing).hexdigest()},
        ).scalar()
    assert version.status == "quarantined"
    assert version.result == "fail"
    assert version.issue == "svg.script"
    assert stored == 1, "the refused bytes are kept, not silently dropped"


def test_a_batch_keeps_its_successes_when_one_item_fails(lab: Lab) -> None:
    good = _upload(lab, png(), "image/png")
    missing = "0" * 64
    batch = _batch(
        lab,
        [
            _item("good", good),
            {
                "item_key": "missing",
                "name": "Nowhere",
                "format": "glb",
                "source": {"kind": "upload", "sha256": missing},
            },
        ],
    )
    _drain(lab)

    done = lab.client.get(f"{WORK}/imports/{batch['id']}", headers=_headers()).json()
    assert done["status"] == "partial"
    assert (done["succeeded"], done["failed"]) == (1, 1)
    failed = next(item for item in done["items"] if item["item_key"] == "missing")
    assert failed["state"] == "failed"
    assert failed["error_code"] == "visual.artifact_not_found"

    retried = lab.client.post(f"{WORK}/imports/{batch['id']}/retry", headers=_headers()).json()
    assert retried["status"] == "queued"
    assert next(item for item in retried["items"] if item["item_key"] == "missing")["state"] == (
        "queued"
    )
    with lab.engine.connect() as conn:
        kept = conn.execute(
            text("SELECT state FROM visual_asset_batch_item WHERE item_key = 'good'")
        ).scalar()
    assert kept == "succeeded", "a retry leaves what already worked alone"


def test_preflight_names_the_problems_before_any_bytes_are_read(lab: Lab) -> None:
    artifact = _upload(lab, png(), "image/png")
    response = lab.client.post(
        f"{WORK}/imports/preflight",
        json=_manifest(
            [
                _item("dup", artifact),
                _item("dup", artifact),
                {"item_key": "no-bytes", "name": "Nothing", "source": {"kind": "upload"}},
                _item(
                    "clear", artifact, source={"kind": "url", "url": "http://example.test/a.png"}
                ),
            ]
        ),
        headers=_headers(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    codes = {issue["code"] for issue in body["issues"]}
    assert {"item.key_duplicate", "source.bytes_missing", "visual.url_scheme"} <= codes


def _set(lab: Lab, key: str, value: str | None) -> None:
    response = lab.client.put(
        f"/v1/owner/managed-settings/{key}", json={"value": value}, headers=_headers()
    )
    assert response.status_code == 204, response.text


def test_the_owner_changes_what_an_import_accepts_without_a_restart(lab: Lab) -> None:
    """A stored limit holds for the next import, a refusal names it, and raising it recovers."""
    picture = _upload(lab, png(), "image/png")
    model = _upload(lab, glb(texture=png(1500, 8)), "model/gltf-binary")
    pair = [_item("one", picture), _item("two", model, format="glb")]

    _set(lab, "visual.import.max_items", "1")
    _set(lab, "visual.import.max_file_mb", "3")
    _set(lab, "visual.import.max_texture", "1024")
    checked = lab.client.post(
        f"{WORK}/imports/preflight", json=_manifest(pair), headers=_headers()
    ).json()
    assert [issue["code"] for issue in checked["issues"]] == ["batch.too_large"]
    assert checked["limits"] == {
        "max_batch_items": 1,
        "max_item_bytes": 3 * 1024 * 1024,
        "max_texture_dimension": 1024,
    }

    heavy = _upload(lab, b"\x89PNG\r\n\x1a\n" + bytes(3 * 1024 * 1024), "image/png")
    batch = _batch(lab, [_item("model", model, format="glb"), _item("heavy", heavy)])
    _drain(lab)
    path = f"{WORK}/imports/{batch['id']}"
    refused = {i["item_key"]: i for i in lab.client.get(path, headers=_headers()).json()["items"]}
    assert refused["model"]["error_code"] == "texture.too_large"
    assert refused["model"]["error_detail"]["limit"] == 1024
    assert refused["heavy"]["error_code"] == "file.too_large"
    assert "3 MB" in refused["heavy"]["error_detail"]["message"]

    _set(lab, "visual.import.max_texture", None)
    lab.client.post(f"{path}/retry", headers=_headers())
    with lab.engine.begin() as conn:
        conn.execute(text("UPDATE visual_asset_job SET next_attempt_at = now()"))
    _drain(lab)
    after = {i["item_key"]: i for i in lab.client.get(path, headers=_headers()).json()["items"]}
    assert after["model"]["state"] == "succeeded", after["model"]


def test_the_owner_tightens_the_model_search_and_the_resource_gate_within_their_caps(
    lab: Lab,
) -> None:
    refused = {
        "visual.acquire.max_tokens": "70000",
        "visual.acquire.max_minutes": "16",
        "visual.gate.min_memory_gb": "0",
    }
    for key, value in refused.items():
        response = lab.client.put(
            f"/v1/owner/managed-settings/{key}", json={"value": value}, headers=_headers()
        )
        assert response.status_code == 422, key
    for key, value in {
        "visual.acquire.max_tokens": "20000",
        "visual.acquire.max_minutes": "5",
        "visual.acquire.max_download_mb": "10",
        "visual.gate.min_memory_gb": "3",
        "visual.gate.min_disk_gb": "7",
    }.items():
        _set(lab, key, value)
    with lab.engine.connect() as conn:
        now = effective(conn, VisualAssetSettings())
    assert (now.acquire_max_tokens, now.acquire_max_active_seconds) == (20000, 300)
    assert now.acquire_max_download_bytes == 10 * 1024**2
    assert (now.min_available_memory_bytes, now.min_free_disk_bytes) == (3 * 1024**3, 7 * 1024**3)
    _set(lab, "visual.acquire.max_tokens", None)
    with lab.engine.connect() as conn:
        assert effective(conn, VisualAssetSettings()).acquire_max_tokens == 60000


def test_a_web_page_given_as_a_file_says_so(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "download", lambda *a, **k: b"<!DOCTYPE html><html></html>")
    batch = _batch(
        lab,
        [
            _item(
                "page",
                "",
                format="nl/asset",
                source={"kind": "url", "url": "https://example.test/assets/food-kit"},
            )
        ],
    )

    _drain(lab)

    item = lab.client.get(f"{WORK}/imports/{batch['id']}", headers=_headers()).json()["items"][0]
    assert item["error_code"] == "visual.url_is_page", item
    assert "Acquire Resources" in item["error_detail"]["message"]


def test_an_import_idempotency_key_returns_the_same_batch(lab: Lab) -> None:
    artifact = _upload(lab, png(), "image/png")
    first = _batch(lab, [_item("once", artifact)], key="import-key-1")
    second = _batch(lab, [_item("once", artifact)], key="import-key-1")
    assert first["id"] == second["id"]


# --- the coordinator -----------------------------------------------------------------------------


def _enforced(lab: Lab) -> Deps:
    settings = VisualAssetSettings(
        resource_gate="enforced",
        resource_status_file=lab.storage.dir / "status.json",
    )
    return Deps(
        engine=lab.deps.engine,
        store=lab.deps.store,
        storage=lab.deps.storage,
        settings=settings,
        owner=lab.deps.owner,
    )


def test_an_enforced_gate_defers_what_it_cannot_measure(lab: Lab) -> None:
    _batch(lab, [_item("waiting", _upload(lab, png(), "image/png"))])
    assert jobs.tick(_enforced(lab)) == 0

    with lab.engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, reason FROM visual_asset_job WHERE kind = 'import'")
        ).one()
        items = conn.execute(text("SELECT count(*) FROM visual_asset")).scalar()
    assert row.status == "queued"
    assert row.reason == "resource.unknown"
    assert items == 0


def test_a_deferred_batch_runs_once_the_host_says_it_is_free(lab: Lab) -> None:
    _batch(lab, [_item("queued", _upload(lab, png(), "image/png"))])
    status = lab.storage.dir / "status.json"
    status.write_text(json.dumps({"production_busy": True}))
    enforced = _enforced(lab)
    assert jobs.tick(enforced) == 0
    with lab.engine.connect() as conn:
        assert conn.execute(text("SELECT reason FROM visual_asset_job")).scalar() == (
            "resource.production_busy"
        )

    status.write_text(json.dumps({"production_busy": False}))
    assert jobs.tick(enforced) == 1
    with lab.engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM visual_asset")).scalar() == 1


def test_a_stale_attempt_cannot_write_its_result(lab: Lab) -> None:
    _batch(lab, [_item("fenced", _upload(lab, png(), "image/png"))])
    with lab.engine.begin() as conn:
        claim = jobs._claimed(conn, datetime.now(UTC), 1, lab.settings)[0]
        # Another runner took the row: the generation moved on.
        conn.execute(
            text("UPDATE visual_asset_job SET generation = generation + 1 WHERE id = :id"),
            {"id": claim.id},
        )
        jobs._finish(
            conn,
            claim,
            ok=True,
            code=None,
            detail={"written": "by the stale attempt"},
            now=datetime.now(UTC),
            settings=lab.settings,
        )
    with lab.engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, generation FROM visual_asset_job WHERE id = :id"),
            {"id": claim.id},
        ).one()
        assets = conn.execute(text("SELECT count(*) FROM visual_asset")).scalar()
    assert row.status == "running"
    assert row.generation == claim.generation + 1
    assert assets == 0


def test_a_failed_item_waits_before_its_next_try(lab: Lab) -> None:
    _batch(
        lab,
        [
            {
                "item_key": "retryable",
                "name": "Retryable",
                "format": "glb",
                "source": {"kind": "upload", "sha256": "1" * 64},
            }
        ],
    )
    _drain(lab, rounds=1)
    with lab.engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, attempts, reason, next_attempt_at FROM visual_asset_job")
        ).one()
    # ``visual.artifact_not_found`` is not retryable: the bytes are simply not there.
    assert row.status == "failed"
    assert row.attempts == 1
    assert row.reason == "visual.artifact_not_found"
    assert row.next_attempt_at is not None


# --- schedules -----------------------------------------------------------------------------------


def test_a_schedule_fires_once_per_instant_and_never_doubles(lab: Lab) -> None:
    created = lab.client.post(
        f"{WORK}/schedules",
        json={"name": "nightly check", "cron": "0 2 * * *", "kind": "validate", "enabled": True},
        headers=_headers(),
    )
    assert created.status_code == 201, created.text
    schedule = created.json()
    assert schedule["next_fire_at"] is not None

    with lab.engine.begin() as conn:
        conn.execute(
            text("UPDATE visual_asset_schedule SET next_fire_at = :past WHERE id = :id"),
            {"id": schedule["id"], "past": datetime.now(UTC)},
        )
    jobs.tick(lab.deps)
    jobs.tick(lab.deps)
    with lab.engine.connect() as conn:
        made = conn.execute(
            text("SELECT count(*) FROM visual_asset_job WHERE kind = 'validate'")
        ).scalar()
        row = conn.execute(
            text("SELECT last_fire_key, next_fire_at FROM visual_asset_schedule WHERE id = :id"),
            {"id": schedule["id"]},
        ).one()
    assert made == 1
    assert row.last_fire_key is not None
    assert row.next_fire_at > datetime.now(UTC)

    # A draft changes the answer once. Keep both runs, but only audit the first.
    version_id = _imported_version(lab, png(), fmt="png", name="Scheduled")
    for _ in range(2):
        with lab.engine.begin() as conn:
            conn.execute(
                text("UPDATE visual_asset_schedule SET next_fire_at = now() WHERE id = :id"),
                {"id": schedule["id"]},
            )
        _drain(lab)
    manual = lab.client.post(f"{WORK}/versions/{version_id}/validate", headers=_headers())
    assert manual.status_code == 202
    _drain(lab)
    with lab.engine.connect() as conn:
        history = conn.execute(
            text(
                "SELECT j.result->>'changed', a.id IS NOT NULL FROM visual_asset_job j "
                "LEFT JOIN audit_event a ON a.entity_id = j.id::text "
                "AND a.action = 'visual_asset.job.succeeded' "
                "WHERE j.kind = 'validate' AND j.status = 'succeeded' ORDER BY j.created_at"
            )
        ).all()
    assert history == [("0", False), ("1", True), ("0", False), ("0", True)]


def test_a_repeated_validation_is_recorded_once_and_cancel_keeps_its_reason(lab: Lab) -> None:
    version_id = _imported_version(lab, png(), fmt="png", name="Repeat")
    _drain(lab)

    def validations() -> int:
        with lab.engine.connect() as conn:
            return int(
                conn.execute(
                    text("SELECT count(*) FROM visual_asset_validation WHERE version_id = :v"),
                    {"v": version_id},
                ).scalar_one()
            )

    before = validations()
    queued = lab.client.post(f"{WORK}/versions/{version_id}/validate", headers=_headers())
    assert queued.status_code == 202, queued.text
    job = queued.json()
    # The page offers only what the API allows for this status.
    assert job["allowed_actions"] == ["pause", "cancel"]

    # A schedule may ask again and again; the same version and validator answer the same, so the
    # second and third run add neither a row nor an audit event.
    for _ in range(2):
        assert (
            lab.client.post(
                f"{WORK}/versions/{version_id}/validate", headers=_headers()
            ).status_code
            == 202
        )
        _drain(lab)
    assert validations() == before + 1

    cancelling = lab.client.post(
        f"{WORK}/versions/{version_id}/validate", headers=_headers()
    ).json()
    path = f"{WORK}/jobs/{cancelling['id']}/cancel"
    for invalid in ({}, {"reason": " "}):
        assert lab.client.post(path, json=invalid, headers=_headers()).status_code == 422
    cancelled = lab.client.post(
        f"{WORK}/jobs/{cancelling['id']}/cancel", json={"reason": "duplikat"}, headers=_headers()
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["allowed_actions"] == ["retry"]
    everything = lab.client.get(f"{WORK}/jobs?limit=100").json()["items"]
    for sort in ("created", "kind", "status", "attempts"):
        seen: list[str] = []
        cursor = ""
        while True:
            page = lab.client.get(f"{WORK}/jobs?sort={sort}&order=asc&limit=1{cursor}").json()
            seen += [job["id"] for job in page["items"]]
            assert page["next_before"] is None
            if not page["next_after"]:
                break
            cursor = f"&after={page['next_after']}"
        assert sorted(seen) == sorted(job["id"] for job in everything), sort
    assert (
        lab.client.post(path, json={"reason": "duplicate"}, headers=_headers()).status_code == 409
    )
    with lab.engine.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT reason FROM audit_event WHERE action = 'visual_asset.job.cancelled' "
                    "ORDER BY id DESC LIMIT 1"
                )
            ).scalar_one()
            == "duplikat"
        )


def test_only_a_schedule_a_kind_can_run_without_an_owner_is_accepted(lab: Lab) -> None:
    for kind in ("import", "preview"):
        refused = lab.client.post(
            f"{WORK}/schedules",
            json={"name": f"{kind} nightly", "cron": "0 3 * * *", "kind": kind, "enabled": True},
            headers=_headers(),
        )
        assert refused.status_code == 422, refused.text
    made = lab.client.post(
        f"{WORK}/schedules",
        json={"name": "check nightly", "cron": "0 3 * * *", "kind": "validate", "enabled": True},
        headers=_headers(),
    )
    assert made.status_code == 201, made.text


def test_a_saved_import_schedule_is_disabled_instead_of_firing_a_dead_job(lab: Lab) -> None:
    with lab.engine.begin() as conn:
        schedule_id = conn.execute(
            text(
                "INSERT INTO visual_asset_schedule (id, name, cron, kind, params, enabled, "
                "next_fire_at, created_by, created_at, updated_at) VALUES "
                "(gen_random_uuid(), 'legacy import', '0 4 * * *', 'import', '{}'::jsonb, true, "
                "now() - interval '1 minute', 'test', now(), now()) RETURNING id"
            )
        ).scalar_one()
    jobs.tick(lab.deps)
    with lab.engine.connect() as conn:
        row = conn.execute(
            text("SELECT enabled, next_fire_at FROM visual_asset_schedule WHERE id = :id"),
            {"id": schedule_id},
        ).one()
        assert row.enabled is False and row.next_fire_at is None
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM visual_asset_job WHERE kind = 'import' "
                    "AND batch_item_id IS NULL"
                )
            ).scalar()
            == 0
        )


def test_a_bad_cron_is_refused_and_a_paused_schedule_stops(lab: Lab) -> None:
    bad = lab.client.post(
        f"{WORK}/schedules",
        json={"name": "bad", "cron": "every minute", "enabled": True},
        headers=_headers(),
    )
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "visual.cron_invalid"

    made = lab.client.post(
        f"{WORK}/schedules",
        json={"name": "then off", "cron": "* * * * *", "enabled": True},
        headers=_headers(),
    ).json()
    paused = lab.client.patch(
        f"{WORK}/schedules/{made['id']}", json={"enabled": False}, headers=_headers()
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["enabled"] is False and paused.json()["next_fire_at"] is None


# --- previews ------------------------------------------------------------------------------------


def _imported_version(lab: Lab, body: bytes, *, fmt: str, name: str) -> str:
    artifact = _upload(lab, body, "image/png" if fmt == "png" else "model/gltf-binary")
    batch = _batch(lab, [_item(name.lower(), artifact, format=fmt, name=name)])
    _drain(lab)
    done = lab.client.get(f"{WORK}/imports/{batch['id']}", headers=_headers()).json()
    version_id = done["items"][0]["version_id"]
    assert version_id is not None, done
    return str(version_id)


SHAPES = pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])


@SHAPES
def test_the_picture_bundle_is_one_the_real_renderer_accepts(
    lab: Lab, tmp_path: Path, size: tuple[int, int]
) -> None:
    from ve_worker_render import bundle as render

    version_id = _imported_version(lab, png(96, 96), fmt="png", name="Lantern")
    with lab.engine.connect() as conn:
        source = previews.source_of(conn, lab.store, __import__("uuid").UUID(version_id))
    assert previews.kind_of(source) == "2d"
    data, image = previews.bundle_2d(source, screen_text="Lantern", name="Lantern", size=size)
    path = tmp_path / "bundle.zip"
    path.write_bytes(data)
    public = tmp_path / "public"
    public.mkdir()

    unpacked = render.unpack(path, public, universal=True)

    assert unpacked["fps"] == 30
    assert (unpacked["width"], unpacked["height"]) == size
    drawn = unpacked["scenes"][0]["images"]
    assert len(drawn) == 1 and drawn[0].endswith(image[-4:])
    assert (public / drawn[0]).is_file()


@SHAPES
def test_the_model_bundle_binds_the_registered_bytes(
    lab: Lab, tmp_path: Path, size: tuple[int, int]
) -> None:
    from ve_worker_render import bundle as render

    body = glb()
    version_id = _imported_version(lab, body, fmt="glb", name="Well")
    import uuid

    with lab.engine.connect() as conn:
        source = previews.source_of(conn, lab.store, uuid.UUID(version_id))
    assert previews.kind_of(source) == "3d"
    digest = hashlib.sha256(body).hexdigest()
    data = previews.bundle_3d(
        source,
        digest=digest,
        params={"template_params": {"turns": 0.5, "nonsense": 1}},
        screen_text="Well",
        name="Well",
        size=size,
    )
    path = tmp_path / "bundle.zip"
    path.write_bytes(data)
    public = tmp_path / "public"
    public.mkdir()

    unpacked = render.unpack(path, public, universal=True)

    shot = unpacked["scenes"][0]["shots"][0]
    assert shot["template"] == "model_showcase@1"
    assert shot["models"] == [digest]
    assert shot["params"] == {"turns": 0.5}, "only the parameters the template declares"
    assert (public / f"models/{digest}.glb").read_bytes() == body


def test_the_narration_archive_matches_the_text_and_the_length(lab: Lab) -> None:
    from ve_contracts.narration import MANIFEST_NAME

    archive = previews.narration(seconds=4.4)
    with zipfile.ZipFile(io.BytesIO(archive)) as opened:
        names = set(opened.namelist())
        manifest = json.loads(opened.read(MANIFEST_NAME))
        wav = opened.read("scene0.wav")
    assert names == {"scene0.wav", MANIFEST_NAME}
    scene = manifest["scenes"][0]
    assert scene["text_sha256"] == previews.text_sha256(previews.NARRATION_TEXT)
    assert abs(sum(scene["sentence_seconds"]) - scene["seconds"]) <= 0.1
    assert wav[8:12] == b"WAVE" and len(wav) > 44


def test_the_renderer_accepts_a_picture_preview_end_to_end(lab: Lab, tmp_path: Path) -> None:
    """Unpack the bundle and read the narration, the two things a render task does first."""
    import uuid

    from ve_worker_render import bundle as render

    version_id = _imported_version(lab, png(160, 90, (240, 200, 40)), fmt="png", name="Kite")
    with lab.engine.connect() as conn:
        source = previews.source_of(conn, lab.store, uuid.UUID(version_id))
    data, _ = previews.bundle_2d(source, screen_text="Kite", name="Kite")
    bundle_path = tmp_path / "bundle.zip"
    bundle_path.write_bytes(data)
    narration_path = tmp_path / "narration.zip"
    narration_path.write_bytes(previews.narration(seconds=4.4))
    public = tmp_path / "public"
    public.mkdir()

    props = render.unpack(bundle_path, public, universal=True)
    seconds, manifest = render.apply_narration(props, public, narration_path)

    assert seconds >= 4.4
    assert manifest["scenes"][0]["text_sha256"] == previews.text_sha256(previews.NARRATION_TEXT)
    assert (public / "scene0.wav").is_file()


def test_queuing_a_preview_twice_reuses_the_open_job_and_force_makes_a_new_one(lab: Lab) -> None:
    version_id = _imported_version(lab, png(), fmt="png", name="Sign")
    first = lab.client.post(
        f"{WORK}/versions/{version_id}/preview",
        json={"params": {"screen_text": "Sign"}},
        headers=_headers(),
    )
    assert first.status_code == 202, first.text
    again = lab.client.post(
        f"{WORK}/versions/{version_id}/preview",
        json={"params": {"screen_text": "Sign"}},
        headers=_headers(),
    )
    assert again.json()["job_id"] == first.json()["job_id"]
    assert again.json()["status"] == "queued"

    forced = lab.client.post(
        f"{WORK}/versions/{version_id}/preview",
        json={"params": {"screen_text": "Sign"}, "force": True},
        headers=_headers(),
    )
    assert forced.json()["job_id"] != first.json()["job_id"]
    with lab.engine.connect() as conn:
        jobs_count = conn.execute(
            text("SELECT count(*) FROM visual_asset_job WHERE kind = 'preview'")
        ).scalar()
    assert jobs_count == 2


def test_a_finished_preview_is_reused_without_rendering_again(lab: Lab) -> None:
    version_id = _imported_version(lab, png(), fmt="png", name="Basket")
    with lab.engine.begin() as conn:
        job_id, reused = previews.queue(
            conn,
            version_id=__import__("uuid").UUID(version_id),
            params={},
            actor=audit.Actor("user", "owner"),
            now=datetime.now(UTC),
            settings=lab.settings,
        )
        assert reused is False
        conn.execute(
            text(
                "UPDATE visual_asset_job SET status = 'succeeded', finished_at = now(), "
                "result = '{\"video_artifact_id\": null}'::jsonb WHERE id = :id"
            ),
            {"id": job_id},
        )
        same, reused = previews.queue(
            conn,
            version_id=__import__("uuid").UUID(version_id),
            params={},
            actor=audit.Actor("user", "owner"),
            now=datetime.now(UTC),
            settings=lab.settings,
        )
    assert reused is True and same == job_id
    latest = lab.client.get(f"{WORK}/versions/{version_id}/preview", headers=_headers())
    assert latest.status_code == 200
    assert latest.json()["status"] == "succeeded"


def test_a_started_preview_returns_to_the_queue_instead_of_holding_a_dead_lease(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Starting a preview frees the row with a short lease, so the next pass can poll it."""
    from types import SimpleNamespace
    from uuid import uuid4

    version_id = _imported_version(lab, png(), fmt="png", name="Lease")
    queued = lab.client.post(
        f"{WORK}/versions/{version_id}/preview",
        json={"params": {"screen_text": "Lease"}},
        headers=_headers(),
    )
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["job_id"]
    instance_id = uuid4()

    def start(deps: Any, *, job_id: UUID, actor: Any, now: Any) -> Any:
        with deps.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE visual_asset_job SET status = 'running', "
                    "result = CAST(:result AS jsonb) WHERE id = :id"
                ),
                {"id": job_id, "result": json.dumps({"instance_id": str(instance_id)})},
            )
        return SimpleNamespace(instance_id=instance_id)

    monkeypatch.setattr(previews, "start", start)
    assert jobs.tick(lab.deps) == 1
    with lab.engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, lease_expires_at FROM visual_asset_job WHERE id = :id"),
            {"id": job_id},
        ).one()
    assert row.status == "running"
    assert row.lease_expires_at is not None

    # The poll lease expires and the row is claimed again; without it the job never advances.
    monkeypatch.setattr(previews, "advance", lambda *a, **k: previews.Progress("pending"))
    with lab.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE visual_asset_job SET lease_expires_at = now() - interval '1 second', "
                "next_attempt_at = now() - interval '1 second' WHERE id = :id"
            ),
            {"id": job_id},
        )
    assert jobs.tick(lab.deps) == 1


def test_the_owner_changes_how_a_preview_is_drawn(lab: Lab) -> None:
    """The stored length and shape reach the bundle, and the page reads them back."""
    import uuid

    version_id = uuid.UUID(_imported_version(lab, png(96, 96), fmt="png", name="Lantern"))
    actor = audit.Actor("user", "owner")

    def drawn() -> tuple[UUID, dict[str, Any]]:
        now = datetime.now(UTC)
        with lab.engine.begin() as conn:
            job_id, _ = previews.queue(
                conn,
                version_id=version_id,
                params={},
                actor=actor,
                now=now,
                settings=lab.settings,
            )
        previews.start(lab.deps, job_id=job_id, actor=actor, now=now)
        with lab.engine.connect() as conn:
            key = conn.execute(
                text(
                    "SELECT a.object_key FROM artifact a JOIN visual_asset_job j "
                    "ON j.result->>'bundle_sha256' = a.sha256 WHERE j.id = :id"
                ),
                {"id": job_id},
            ).scalar_one()
        with zipfile.ZipFile(storage.readable_path(lab.store, key)) as opened:
            return job_id, json.loads(opened.read("bundle.json"))

    first, bundle = drawn()
    assert (bundle["width"], bundle["height"]) == (1080, 1920)
    _set(lab, "visual.preview.size", "1920x1080")
    _set(lab, "visual.preview.seconds", "8")
    second, bundle = drawn()
    assert second != first
    assert (bundle["width"], bundle["height"]) == (1920, 1080)

    limits = lab.client.get(f"{WORK}/status", headers=_headers()).json()["limits"]
    assert (limits["preview_seconds"], limits["preview_width"]) == (8, 1920)
    for key, value in (("size", "700x700"), ("seconds", "21"), ("seconds", "0")):
        refused = lab.client.put(
            f"/v1/owner/managed-settings/visual.preview.{key}",
            json={"value": value},
            headers=_headers(),
        )
        assert refused.status_code == 422, value


def test_the_work_status_reports_the_queue_and_the_gate(lab: Lab) -> None:
    response = lab.client.get(f"{WORK}/status", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["gate"]["ok"] is True
    assert body["limits"]["preview_seconds"] > 0
    assert body["queue"]["jobs"] == 0

    # The queue is listed without filters: every optional filter arrives as NULL.
    jobs_list = lab.client.get(f"{WORK}/jobs", headers=_headers())
    assert jobs_list.status_code == 200, jobs_list.text
    assert jobs_list.json()["items"] == []


def test_a_finished_preview_keeps_its_poster_as_the_asset_thumbnail(lab: Lab) -> None:
    """The library reads one role for a card; a finished preview writes that role."""
    from types import SimpleNamespace
    from uuid import UUID

    version_id = _imported_version(lab, png(), fmt="png", name="Kite")
    poster_bytes = png(120, 68, (200, 60, 40))
    poster = SimpleNamespace(artifact_id=UUID(_upload(lab, poster_bytes, "image/png")))
    with lab.engine.begin() as conn:
        job_id, _ = previews.queue(
            conn,
            version_id=UUID(version_id),
            params={},
            actor=audit.Actor("user", "owner"),
            now=datetime.now(UTC),
            settings=lab.settings,
        )
        previews._keep_poster(
            conn,
            job_id=job_id,
            stored={"poster": (poster, poster_bytes)},
        )

    with lab.engine.connect() as conn:
        rows = list(
            conn.execute(
                text(
                    "SELECT role, artifact_id FROM visual_asset_file "
                    "WHERE version_id = :v ORDER BY role"
                ),
                {"v": UUID(version_id)},
            )
        )
    roles = [row.role for row in rows]
    assert roles.count("preview") == 1, rows
    assert str(rows[roles.index("preview")].artifact_id) == str(poster.artifact_id)

    asset_id = lab.client.get(f"{ROOT}/versions/{version_id}", headers=_headers()).json()[
        "asset_id"
    ]
    detail = lab.client.get(f"{ROOT}/{asset_id}", headers=_headers()).json()
    assert detail["thumbnail_artifact_id"] == str(poster.artifact_id)

    # A finished preview that its fingerprint reuses keeps the same thumbnail link.
    with lab.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE visual_asset_job SET status = 'succeeded', finished_at = now(), "
                "result = CAST(:result AS jsonb) WHERE id = :id"
            ),
            {
                "id": job_id,
                "result": json.dumps({"poster_artifact_id": str(poster.artifact_id)}),
            },
        )
        conn.execute(
            text("DELETE FROM visual_asset_file WHERE version_id = :v"),
            {"v": UUID(version_id)},
        )
        same, reused = previews.queue(
            conn,
            version_id=UUID(version_id),
            params={},
            actor=audit.Actor("user", "owner"),
            now=datetime.now(UTC),
            settings=lab.settings,
        )
    assert reused is True and same == job_id
    again = lab.client.get(f"{ROOT}/{asset_id}", headers=_headers()).json()
    assert again["thumbnail_artifact_id"] == str(poster.artifact_id)


def test_a_preview_the_system_queued_waits_behind_the_videos(lab: Lab) -> None:
    from uuid import UUID

    version_id = UUID(_imported_version(lab, png(), fmt="png", name="Quiet"))
    now = datetime.now(UTC)
    priorities = {}
    for actor in (audit.Actor("system", "science-catalogue"), audit.Actor("user", "owner")):
        with lab.engine.begin() as conn:
            job_id, _ = previews.queue(
                conn,
                version_id=version_id,
                params={},
                actor=actor,
                now=now,
                settings=lab.settings,
                force=True,
            )
        started = previews.start(lab.deps, job_id=job_id, actor=actor, now=now)
        with lab.engine.connect() as conn:
            priorities[actor.type] = set(
                conn.execute(
                    text("SELECT priority FROM task_instance WHERE workflow_instance_id = :i"),
                    {"i": started.instance_id},
                ).scalars()
            )
    # Ageing adds at most 30, so 10 never reaches the 50 every video has.
    assert priorities == {"system": {10}, "user": {50}}


def test_both_preview_definitions_pass_the_contract_the_worker_reads(lab: Lab) -> None:
    """A published definition is validated by the orchestrator, not by this module's hopes."""
    from pydantic import ValidationError

    from ve_contracts.models import WorkflowDefinitionV2

    for key, definition in previews.DEFINITIONS.items():
        try:
            WorkflowDefinitionV2.model_validate(definition)
        except ValidationError as exc:  # pragma: no cover - the message is the failure
            raise AssertionError(f"{key} fails the definition contract: {exc}") from exc
