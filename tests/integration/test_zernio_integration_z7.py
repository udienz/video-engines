# ruff: noqa: F401, F811
"""Z7 integration proofs: router wiring, fixture identity parity, provider isolation, restarts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from execsupport import OWNER, ready_destination
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text
from test_instagram_publishing import Meta, connect_account, link
from test_managed_configuration import KEY
from test_owner_api import _settings
from test_publishing import VAULT, WRITE, FakeAdapter, FakeStore, _update_metadata, api
from test_tiktok_publishing import mp4_bytes, storage
from test_tiktok_zernio_binding import bind_zernio, zernio_setup
from test_tiktok_zernio_publishing import SECRET, T0, FakeZernio, many, one, run, setup
from test_zernio_oauth import FakeTransport, _binding, _callback, _flow, _seed, _start

from ve_api.app import create_app
from ve_orchestrator import app_settings, credentials, publishing, staged, tiktok_export
from ve_orchestrator.publishing import Remote

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]

BRAND = "youtube"
ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "zernio"
CHILD = Path(__file__).resolve().parent / "zernio_standalone_child.py"


def _approve_tiktok(api: TestClient, engine: Engine, production: Any, sha: str) -> str:
    preview = api.post(
        "/v1/owner/publication-plan/preview",
        json={
            "artifact_id": str(production.video),
            "target_plans": {"tiktok": {"mode": "public", "ai_generated": False}},
        },
        headers=WRITE,
    )
    assert preview.status_code == 200, preview.text
    view = preview.json()["target_plans"]["tiktok"]
    approved = api.post(
        "/v1/owner/publication-approvals",
        json={
            "artifact_id": str(production.video),
            "sha256": sha,
            "destinations": ["tiktok"],
            "target_plans": {
                "tiktok": {
                    "mode": "public",
                    "ai_generated": False,
                    "snapshot_version": view["snapshot_version"],
                }
            },
        },
        headers=WRITE,
    )
    assert approved.status_code == 201, approved.text
    (publication_id,) = approved.json()["publication_ids"]
    with engine.begin() as conn:
        credentials.store_zernio_key(conn, VAULT, SECRET, actor=OWNER)
        app_settings.put(conn, app_settings.TIKTOK_ZERNIO_ENABLED_KEY, "true", actor=OWNER)
    return str(publication_id)


def _add_metadata(engine: Engine, **fields: Any) -> None:
    with engine.begin() as conn:
        latest = conn.execute(
            text("SELECT metadata FROM intake_metadata_update ORDER BY id DESC LIMIT 1")
        ).scalar()
        merged = {**(latest or {}), **fields}
        conn.execute(
            text(
                "INSERT INTO intake_metadata_update (intake_record_id, metadata, content_sha256, "
                "submitted_by) SELECT id, CAST(:m AS jsonb), :h, 'service:test' FROM intake_record"
            ),
            {"m": json.dumps(merged), "h": "0" * 64},
        )


def _zernio_publication(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> tuple[Any, str, str]:
    production, sha = zernio_setup(api, engine, storage, mp4_bytes)
    bind_zernio(engine)
    publication_id = _approve_tiktok(api, engine, production, sha)
    return production, sha, publication_id


def test_app_registers_zernio_owner_routes_without_clash(
    fresh_database_url: str,
) -> None:
    settings = _settings(fresh_database_url).model_copy(
        update={"credential_key": SecretStr(KEY.get_secret_value())}
    )
    app = create_app(settings)
    try:
        schema = app.openapi()
        expected = {
            ("/v1/owner/zernio/credential", "get"),
            ("/v1/owner/zernio/credential", "put"),
            ("/v1/owner/zernio/credential", "delete"),
            ("/v1/owner/zernio/status", "get"),
            ("/v1/owner/zernio/profiles/check", "get"),
            ("/v1/owner/zernio/profiles/check", "post"),
            ("/v1/owner/zernio/profiles", "post"),
            ("/v1/owner/zernio/destinations/{destination_id}/binding", "post"),
            ("/v1/owner/zernio/destinations/{destination_id}/connect", "post"),
            ("/v1/owner/zernio/oauth/callback", "get"),
            ("/v1/owner/zernio/oauth/recheck", "post"),
            ("/v1/owner/zernio/oauth/status", "get"),
        }
        for path, method in expected:
            assert path in schema["paths"], path
            assert method in schema["paths"][path], (path, method)
        seen = [
            (getattr(route, "path", None), method)
            for route in app.routes
            for method in (getattr(route, "methods", None) or ())
        ]
        duplicates = {pair for pair in seen if seen.count(pair) > 1}
        assert not duplicates
    finally:
        app.state.engine.dispose()


def test_oauth_callback_identity_matches_z1_fixture_map(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "true")
    _seed(engine)
    fake = FakeTransport()
    _start(engine, fake)
    done = _callback(engine, fake, fake.callback_state())
    assert done["status"] == "connected"
    profile = json.loads((FIXTURES / "profiles-list.json").read_text())["data"][0]
    account = json.loads((FIXTURES / "accounts-list-page1.json").read_text())["data"][0]
    limits = json.loads((FIXTURES / "publishing-limits.json").read_text())
    profiles = {profile["id"]: {"name": profile["name"], "timezone": profile["timezone"]}}
    accounts = {
        account["id"]: {
            "username": account["username"],
            "display_name": account["displayName"],
            "status": account["status"],
        }
    }
    assert profiles == tiktok_export._Z1_PROFILES
    assert accounts == tiktok_export._Z1_ACCOUNTS
    capabilities = tiktok_export._Z1_CAPABILITIES
    assert (capabilities["platform"], capabilities["can_post_more"]) == (
        limits["platform"],
        limits["canPostMore"],
    )
    assert capabilities["max_video_duration_sec"] == limits["postingLimits"]["maxVideoDurationSec"]
    assert capabilities["supports_public"] is True
    assert any(item["value"] == "PUBLIC_TO_EVERYONE" for item in limits["privacyLevels"])
    assert {
        key: value["enabled"] for key, value in capabilities["interaction_settings"].items()
    } == {
        key: value["enabled"]
        for key, value in limits["postingLimits"]["interactionSettings"].items()
    }
    assert [item["value"] for item in capabilities["commercial_content_types"]] == [
        item["value"] for item in limits["commercialContentTypes"]
    ]
    _, profile_id, account_id, connection_id = _binding(engine)
    assert (profile_id, account_id, connection_id) == (profile["id"], account["id"], None)
    flow = _flow(engine)
    assert flow.connection_id == "conn_example_01"
    assert done["account"]["id"] == account["id"]
    assert done["limits"]["supports_public"] is capabilities["supports_public"]
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT profile_id, account_id, :c AS connection_id "
                "FROM zernio_binding WHERE destination_id = 'tt'"
            ),
            {"c": flow.connection_id},
        ).one()
    assert tiktok_export._zernio_identity(row) == {
        "platform": "tiktok",
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "timezone": profile["timezone"],
        "account_id": account["id"],
        "username": account["username"],
        "display_name": account["displayName"],
        "connection_id": "conn_example_01",
        "connection_status": "connected",
        "account_status": account["status"],
    }
    assert tiktok_export._zernio_capabilities() == capabilities
    assert tiktok_export._zernio_permissions(capabilities) == {
        "public": True,
        "draft": True,
        "max_video_post_duration_sec": 600,
        "comment_disabled": False,
        "duet_disabled": False,
        "stitch_disabled": True,
    }


def test_two_concurrent_zernio_transactions_and_provider_separation(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fakes = [FakeZernio(), FakeZernio()]
    with ThreadPoolExecutor(max_workers=2) as pool:
        touched = list(pool.map(lambda fake: run(engine, storage, fake, T0), fakes))
    assert sum(touched) == 1
    assert sum(fake.counts("POST", "/v2/media/uploads") for fake in fakes) == 1
    assert sum(len(fake.puts) for fake in fakes) == 1
    assert sum(fake.counts("POST", "/v2/posts") for fake in fakes) == 1
    attempt = one(
        engine, "SELECT provider, state FROM tiktok_attempt WHERE publication_id = :p", p=pub
    )
    assert attempt.provider == "zernio"
    assert len(many(engine, "SELECT id FROM zernio_upload WHERE publication_id = :p", p=pub)) == 1
    assert not many(engine, "SELECT id FROM audit_event WHERE action = 'publication.published'")


def test_native_provider_ignored_without_zernio_transport_calls(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE tiktok_snapshot DISABLE TRIGGER USER"))
        conn.execute(
            text("UPDATE tiktok_snapshot SET provider = 'native' WHERE publication_id = :p"),
            {"p": pub},
        )
        conn.execute(text("ALTER TABLE tiktok_snapshot ENABLE TRIGGER USER"))
    fake = FakeZernio()
    assert run(engine, storage, fake, T0) == 0
    assert fake.calls == []
    assert not many(engine, "SELECT id FROM tiktok_attempt WHERE publication_id = :p", p=pub)
    assert (
        len(many(engine, "SELECT action FROM audit_event WHERE action = 'tiktok.native_disabled'"))
        == 1
    )


def test_one_approval_three_targets_isolated_results(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
    tmp_path: Path,
) -> None:
    production, sha = zernio_setup(api, engine, storage, mp4_bytes)
    bind_zernio(engine)
    ready_destination(engine, "youtube", brand=BRAND)
    with engine.begin() as conn:
        credentials.store(conn, VAULT, publishing.YOUTUBE_CLIENT_ID, "client-1", actor=OWNER)
        credentials.store(conn, VAULT, publishing.YOUTUBE_CLIENT_SECRET, "secret-1", actor=OWNER)
        credentials.store(conn, VAULT, "destination:youtube", "token-1", actor=OWNER)
        credentials.store_zernio_key(conn, VAULT, SECRET, actor=OWNER)
        app_settings.put(conn, app_settings.TIKTOK_ZERNIO_ENABLED_KEY, "true", actor=OWNER)
        conn.execute(
            text(
                "UPDATE artifact SET provenance = provenance || "
                "'{\"duration_seconds\": 10.0}'::jsonb WHERE id = :a"
            ),
            {"a": production.video},
        )
    connect_account(engine)
    link(engine)
    _update_metadata(engine, description="A story", tags=["space"])
    _add_metadata(engine, target_platforms=[BRAND, "tiktok", "instagram"])

    preview = api.post(
        "/v1/owner/publication-plan/preview",
        json={
            "artifact_id": str(production.video),
            "target_plans": {"tiktok": {"mode": "public", "ai_generated": False}},
        },
        headers=WRITE,
    )
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert {t["destination_id"]: t["state"] for t in plan["targets"]} == {
        "ig": "ready",
        "tiktok": "ready",
        "youtube": "ready",
    }
    assert sorted(plan["approve"]) == ["ig", "tiktok", "youtube"]
    view = plan["target_plans"]["tiktok"]
    approved = api.post(
        "/v1/owner/publication-approvals",
        json={
            "artifact_id": str(production.video),
            "sha256": sha,
            "destinations": ["ig", "tiktok", "youtube"],
            "target_plans": {
                "tiktok": {
                    "mode": "public",
                    "ai_generated": False,
                    "snapshot_version": view["snapshot_version"],
                }
            },
        },
        headers=WRITE,
    )
    assert approved.status_code == 201, approved.text
    assert len(approved.json()["publication_ids"]) == 3

    tiktok_fake = FakeZernio()
    tiktok_fake.create_override = (403, {"error": {"code": "forbidden", "message": "no"}})
    youtube = FakeAdapter(Remote("yt-1", "https://www.youtube.com/watch?v=yt-1"))
    meta = Meta()
    path = tmp_path / "video.mp4"
    path.write_bytes(b"video")
    store = FakeStore(path)
    now = datetime.now(UTC) + timedelta(seconds=30)
    run(engine, storage, tiktok_fake, now)
    publishing.run_pass(engine, VAULT, {"youtube": youtube}, store, now=now)
    for offset in (0, 60):
        meta.now = now + timedelta(seconds=offset)
        staged.run_pass(engine, VAULT, meta.adapter(), store, now=meta.now)

    states = {
        row.destination: row.state
        for row in engine.connect()
        .execute(
            text(
                "SELECT p.destination, a.state FROM publication p "
                "JOIN publication_attempt a ON a.publication_id = p.id"
            )
        )
        .all()
    }
    assert states == {"ig": "PUBLISHED", "tiktok": "FAILED", "youtube": "PUBLISHED"}
    assert (
        one(
            engine,
            "SELECT state FROM tiktok_attempt WHERE publication_id = "
            "(SELECT id FROM publication WHERE destination = 'tiktok')",
        ).state
        == "FAILED"
    )
    assert tiktok_fake.counts("POST", "/v2/posts") == 1
    assert len(youtube.calls) == 1
    assert any("publish" in call for call in meta.calls)
    published = many(
        engine,
        "SELECT entity_id FROM audit_event WHERE action = 'publication.published'",
    )
    assert len(published) == 2
    tiktok_dest = one(engine, "SELECT id FROM publication WHERE destination = 'tiktok'").id
    assert all(str(row.entity_id) != str(tiktok_dest) for row in published)


def test_standalone_engine_process_continues_after_restart(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
    fresh_database_url: str,
    tmp_path: Path,
) -> None:
    _, _, publication_id = _zernio_publication(api, engine, storage, mp4_bytes)
    now1 = datetime.now(UTC) + timedelta(seconds=30)
    now2 = now1 + timedelta(seconds=70)
    now3 = now2 + timedelta(seconds=20)
    env = os.environ.copy()
    env["VE_PUBLISHING_ENABLED"] = "true"
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "services" / name / "src") for name in ("api", "orchestrator")]
        + [str(ROOT / "packages" / name / "src") for name in ("contracts", "persistence", "shared")]
        + [env.get("PYTHONPATH", "")]
    )
    log1, log2 = tmp_path / "pass1.jsonl", tmp_path / "pass2.jsonl"

    def child(log: Path, now: datetime) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(CHILD),
                "--database-url",
                fresh_database_url,
                "--storage-dir",
                str(storage.dir),
                "--vault-key",
                KEY.get_secret_value(),
                "--log",
                str(log),
                "--now",
                now.isoformat(),
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=90,
        )

    first = child(log1, now1)
    assert first.returncode == 0, first.stderr
    calls1 = [tuple(json.loads(line)) for line in log1.read_text().splitlines()]
    assert ("POST", "/v2/media/uploads") in calls1
    assert sum(1 for method, _ in calls1 if method == "PUT") == 1
    assert (
        one(
            engine,
            "SELECT state FROM publication_attempt WHERE publication_id = :p",
            p=publication_id,
        ).state
        != "PUBLISHED"
    )
    second = child(log2, now2)
    assert second.returncode == 0, second.stderr
    calls2 = [tuple(json.loads(line)) for line in log2.read_text().splitlines()]
    third = child(tmp_path / "pass3.jsonl", now3)
    assert third.returncode == 0, third.stderr
    calls3 = [
        tuple(json.loads(line)) for line in (tmp_path / "pass3.jsonl").read_text().splitlines()
    ]
    all_calls = calls1 + calls2 + calls3
    assert sum(1 for call in all_calls if call == ("POST", "/v2/posts")) == 1
    assert sum(1 for call in all_calls if call == ("POST", "/v2/media/uploads")) == 1
    assert sum(1 for method, _ in all_calls if method == "PUT") == 1
    assert (
        one(
            engine,
            "SELECT state FROM publication_attempt WHERE publication_id = :p",
            p=publication_id,
        ).state
        == "PUBLISHED"
    )
    assert (
        one(
            engine,
            "SELECT state FROM tiktok_attempt WHERE publication_id = :p",
            p=publication_id,
        ).state
        == "PUBLISHED"
    )
    assert (
        len(
            many(
                engine, "SELECT id FROM tiktok_attempt WHERE publication_id = :p", p=publication_id
            )
        )
        == 1
    )
    assert (
        len(many(engine, "SELECT id FROM audit_event WHERE action = 'publication.published'")) == 1
    )
