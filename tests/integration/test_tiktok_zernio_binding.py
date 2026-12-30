"""Z4: preview, snapshot, and approval are bound to the verified Zernio binding."""
# ruff: noqa: F811

from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any

import pytest
from execsupport import OWNER, ready_destination
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_publishing import VAULT, WRITE, owned
from test_tiktok_publishing import (  # noqa: F401
    _preview_tiktok,
    api,
    frozen_schedule_clock,
    mp4_bytes,
    storage,
    with_video,
)
from test_zernio_oauth import SECRET, FakeTransport

from ve_orchestrator import (
    app_settings,
    artifacts,
    credentials,
    publication,
    publishing_accounts,
    tiktok,
    tiktok_export,
)
from ve_orchestrator.errors import ConflictError

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]

BRAND = "youtube"
ACCOUNT = "tiktok-main"


@pytest.fixture(autouse=True)
def review_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    from ve_orchestrator.zernio import ZernioAdapter

    monkeypatch.setattr(
        tiktok_export,
        "ZernioAdapter",
        lambda secret: ZernioAdapter(secret, transport=FakeTransport()),
    )


def zernio_setup(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> tuple[Any, str]:
    with engine.begin() as conn:
        credentials.store_zernio_key(conn, VAULT, SECRET, actor=OWNER)
        publishing_accounts.create(
            conn, account_id=ACCOUNT, platform="tiktok", label="TikTok", actor=OWNER
        )
    production = with_video(engine, storage, mp4_bytes)
    owned(engine)
    api.app.state.storage = storage  # type: ignore[attr-defined]
    api.app.state.store = storage.store()  # type: ignore[attr-defined]
    return production, hashlib.sha256(mp4_bytes).hexdigest()


def bind_zernio(
    engine: Engine,
    *,
    destination: str = "tiktok",
    brand: str = BRAND,
    profile: str = "prof_example_01",
    account: str = "acc_tiktok_example",
    connection: str | None = "conn_example_01",
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO zernio_binding "
                "(destination_id, brand_id, profile_id, account_id, connection_id) "
                "VALUES (:d, :b, :p, :a, :c) "
                "ON CONFLICT (destination_id) DO UPDATE SET brand_id = EXCLUDED.brand_id, "
                "profile_id = EXCLUDED.profile_id, account_id = EXCLUDED.account_id, "
                "connection_id = EXCLUDED.connection_id"
            ),
            {"d": destination, "b": brand, "p": profile, "a": account, "c": connection},
        )


def clear_media_origin(engine: Engine) -> None:
    with engine.begin() as conn:
        app_settings.put(conn, tiktok.MEDIA_ORIGIN_KEY, "", actor=OWNER)


def test_zernio_preview_binds_identity_capabilities_without_media_origin(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> None:
    production, sha = zernio_setup(api, engine, storage, mp4_bytes)
    bind_zernio(engine)
    clear_media_origin(engine)

    preview = _preview_tiktok(api, production)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    target = next(t for t in plan["targets"] if t["platform"] == "tiktok")
    assert (target["state"], target["provider"]) == ("ready", "zernio")
    assert plan["approve"] == ["tiktok"]
    view = plan["target_plans"]["tiktok"]
    assert view["provider"] == "zernio"
    assert view["contract_version"] == "zernio-tiktok-contract-v1"
    assert view["zernio_binding"]["profile_id"] == "prof_example_01"
    assert view["zernio_binding"]["account_id"] == "acc_tiktok_example"
    assert view["identity"]["username"] == "example_handle"
    assert view["identity"]["profile_name"] == "Example Brand"
    assert view["identity"]["timezone"] == "Asia/Jakarta"
    assert view["capabilities"]["max_video_duration_sec"] == 600
    assert view["capabilities"]["supports_public"] is True
    assert view["audience"] == "PUBLIC_TO_EVERYONE"
    assert view["interactions"]["disable_stitch"] is True
    assert view["disclosure"]["ai_generated"] is False
    assert view["cover"]["thumbnail_offset_ms"] is None
    assert view["issues"] == []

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
                    "allow_comment": False,
                    "allow_duet": False,
                    "allow_stitch": False,
                    "snapshot_version": view["snapshot_version"],
                }
            },
        },
        headers=WRITE,
    )
    assert approved.status_code == 201, approved.text
    (publication_id,) = approved.json()["publication_ids"]
    with engine.connect() as conn:
        snapshot = conn.execute(
            text(
                "SELECT provider, account_remote_id FROM tiktok_snapshot WHERE publication_id = :p"
            ),
            {"p": publication_id},
        ).one()
        assert (snapshot.provider, snapshot.account_remote_id) == (
            "zernio",
            "acc_tiktok_example",
        )
        stored = conn.execute(
            text("SELECT target_plan FROM publication_plan WHERE publication_id = :p"),
            {"p": publication_id},
        ).scalar_one()
    assert stored["provider"] == "zernio"
    assert stored["contract_version"] == "zernio-tiktok-contract-v1"
    assert stored["zernio_binding"]["account_id"] == "acc_tiktok_example"
    assert stored["identity"]["profile_id"] == "prof_example_01"
    assert stored["capabilities"]["max_video_duration_sec"] == 600
    assert stored["audience"] == "PUBLIC_TO_EVERYONE"


def test_zernio_changed_media_and_account_are_refused(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> None:
    production, sha = zernio_setup(api, engine, storage, mp4_bytes)
    bind_zernio(engine)
    clear_media_origin(engine)
    view = _preview_tiktok(api, production).json()["target_plans"]["tiktok"]
    body: dict[str, Any] = {
        "artifact_id": str(production.video),
        "sha256": sha,
        "destinations": ["tiktok"],
        "target_plans": {
            "tiktok": {
                "mode": "public",
                "ai_generated": False,
                "allow_comment": False,
                "allow_duet": False,
                "allow_stitch": False,
                "snapshot_version": view["snapshot_version"],
            }
        },
    }
    bind_zernio(engine, account="acc_tiktok_example_two", connection="conn_example_02")
    changed_account = api.post("/v1/owner/publication-approvals", json=body, headers=WRITE)
    assert changed_account.status_code == 409
    assert changed_account.json()["error"]["code"] == "approval.plan_changed"
    bind_zernio(engine)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET sha256 = :s WHERE id = :a"),
            {"s": "c" * 64, "a": production.video},
        )
    changed_media = api.post("/v1/owner/publication-approvals", json=body, headers=WRITE)
    assert changed_media.status_code == 409
    assert changed_media.json()["error"]["code"] == "approval.stale"


def test_native_tiktok_is_rejected_locally_without_blocking_other_targets(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> None:
    production, sha = zernio_setup(api, engine, storage, mp4_bytes)
    ready_destination(engine, "youtube", brand=BRAND)
    preview = _preview_tiktok(api, production)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    states = {t["platform"]: t["state"] for t in plan["targets"]}
    assert states == {"youtube": "ready", "tiktok": "not_ready"}
    target = next(t for t in plan["targets"] if t["platform"] == "tiktok")
    assert target["reason_code"] == "tiktok.native_disabled"
    assert target["reason"] and target["consequence"]
    assert plan["approve"] == ["youtube"]

    blocked = api.post(
        "/v1/owner/publication-approvals",
        json={
            "artifact_id": str(production.video),
            "sha256": sha,
            "destinations": ["youtube", "tiktok"],
        },
        headers=WRITE,
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "tiktok.native_disabled"
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM publication")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM approval")).scalar_one() == 0

    approved = api.post(
        "/v1/owner/publication-approvals",
        json={
            "artifact_id": str(production.video),
            "sha256": sha,
            "destinations": ["youtube"],
        },
        headers=WRITE,
    )
    assert approved.status_code == 201, approved.text
    with engine.connect() as conn:
        destinations = conn.execute(text("SELECT destination FROM publication")).scalars().all()
        assert destinations == ["youtube"]
        assert conn.execute(text("SELECT count(*) FROM tiktok_snapshot")).scalar_one() == 0


def test_expired_tiktok_approval_is_refused_at_handoff(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    production, _ = zernio_setup(api, engine, storage, mp4_bytes)
    bind_zernio(engine)
    clear_media_origin(engine)
    with engine.begin() as conn:
        prepared = tiktok_export.prepare(
            conn,
            storage.store(),
            production.video,
            "tiktok",
            mode="public",
            vault=VAULT,
            allow_comment=False,
            allow_duet=False,
            allow_stitch=False,
            ai_generated=False,
        )
        publication.decide(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            decision="APPROVED",
            actor=OWNER,
        )
    monkeypatch.setattr(publication, "APPROVAL_TTL", timedelta(seconds=-1))
    with engine.begin() as conn, pytest.raises(ConflictError) as found:
        publication.hand_off(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            actor=OWNER,
            target_plan=prepared,
        )
    assert found.value.code == "approval.expired"
