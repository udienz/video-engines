"""Z4: preview, snapshot, and approval are bound to the verified Zernio binding."""
# ruff: noqa: F811

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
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
    destinations,
    publication,
    tiktok,
    tiktok_export,
    tiktok_publishing,
)
from ve_orchestrator.errors import ConflictError

pytestmark = pytest.mark.integration

BRAND = "youtube"
REAL_PROBE = tiktok.probe_file


@pytest.fixture(autouse=True)
def fake_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub ffprobe for preview/binding proofs; media validity is checked under ffmpeg."""
    from decimal import Decimal
    from fractions import Fraction

    probe = tiktok.MediaProbe(
        width=1080,
        height=1920,
        fps=Fraction(30),
        duration_ms=Decimal(4000),
        size_bytes=47910,
        has_audio=True,
        format_name="mov,mp4,m4a,3gp,3g2,mj2",
        audio_codec="aac",
    )
    monkeypatch.setattr(tiktok_export.tiktok, "probe_file", lambda path: probe)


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
    *,
    brand: str = BRAND,
    register: bool = True,
    package: str | None = None,
    family: str | None = None,
    family_slug: str | None = None,
    topic: str = "TOP-FRACTAL-001",
    workflow: str = "reviewed",
    worker_name: str = "w1",
    platforms: list[str] | None = None,
) -> tuple[Any, str]:
    """A Zernio-only destination: no legacy publishing_account row and no native credential."""
    with engine.begin() as conn:
        credentials.store_zernio_key(conn, VAULT, SECRET, actor=OWNER)
    kwargs: dict[str, Any] = {
        "brand": brand,
        "linked": False,
        "register": register,
        "topic": topic,
        "workflow": workflow,
        "worker_name": worker_name,
    }
    if package is not None:
        kwargs["package"] = package
    if family is not None:
        kwargs["family"] = family
    if family_slug is not None:
        kwargs["family_slug"] = family_slug
    if platforms is not None:
        kwargs["platforms"] = platforms
    if worker_name != "w1":
        with engine.begin() as conn:
            conn.execute(text("UPDATE worker SET state = 'OFFLINE' WHERE name = 'w1'"))
    production = with_video(engine, storage, mp4_bytes, **kwargs)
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


def test_legacy_native_pending_rows_stay_untouched_by_scheduler_and_direct_approval(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> None:
    production, sha = zernio_setup(api, engine, storage, mp4_bytes)
    publication_id = uuid.uuid4()
    legacy_artifact = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text(
                "INSERT INTO publication "
                "(id, approval_id, artifact_id, destination, created_by) "
                "VALUES (:p, 1, :a, 'tiktok', 'legacy')"
            ),
            {"p": publication_id, "a": legacy_artifact},
        )
        conn.execute(
            text(
                "INSERT INTO tiktok_snapshot "
                "(publication_id, provider, account_id, account_remote_id, mode, artifact_id, "
                " sha256, caption, dedupe_key) "
                "VALUES (:p, 'native', 'legacy', 'legacy-remote', 'public', :a, :sha, "
                "'old caption', 'legacy')"
            ),
            {"p": publication_id, "a": legacy_artifact, "sha": sha},
        )
        conn.execute(
            text(
                "INSERT INTO tiktok_attempt "
                "(publication_id, generation, provider, account_remote_id, state, mode, payload_version, "
                " lease_until, next_check_at) "
                "VALUES (:p, 1, 'native', 'legacy-remote', 'PROCESSING', 'public', 1, "
                " now() - interval '1 hour', now() - interval '1 hour')"
            ),
            {"p": publication_id},
        )
        query = text(
            "SELECT state, intent_at, share_id, checks, retries, lease_until, next_check_at "
            "FROM tiktok_attempt WHERE publication_id = :p"
        )
        before = conn.execute(query, {"p": publication_id}).one()
        audit_before = conn.execute(text("SELECT count(*) FROM audit_event")).scalar_one()

    class NoNativeCalls:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"native adapter was touched: {name}")

    assert tiktok_publishing.run_pass(engine, VAULT, NoNativeCalls(), storage.store()) == 0
    assert (
        tiktok_publishing.run_pass(
            engine,
            VAULT,
            NoNativeCalls(),
            storage.store(),
            now=datetime.now(UTC) + timedelta(hours=1),
        )
        == 0
    )
    with engine.connect() as conn:
        assert conn.execute(query, {"p": publication_id}).one() == before
        assert conn.execute(text("SELECT count(*) FROM audit_event")).scalar_one() == audit_before
        assert conn.execute(text("SELECT count(*) FROM approval")).scalar_one() == 0
        assert (
            conn.execute(
                text("SELECT count(*) FROM publication WHERE id = :p"), {"p": publication_id}
            ).scalar_one()
            == 1
        )

    blocked = api.post(
        "/v1/owner/approvals",
        json={
            "artifact_id": str(production.video),
            "destination": "tiktok",
            "decision": "APPROVED",
        },
        headers=WRITE,
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "tiktok.native_disabled"
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM approval")).scalar_one() == 0
        assert (
            conn.execute(
                text("SELECT count(*) FROM publication WHERE id = :p"), {"p": publication_id}
            ).scalar_one()
            == 1
        )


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


def _approve_tiktok(api: TestClient, production: Any, sha: str, view: dict[str, Any]) -> Any:
    response = api.post(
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
    assert response.status_code == 201, response.text
    return response


def test_shared_zernio_tiktok_serves_science_and_storytelling(
    api: TestClient, engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    science, science_sha = zernio_setup(
        api, engine, storage, mp4_bytes, brand="science", platforms=["science", "tiktok"]
    )
    bind_zernio(engine, brand="science")
    science_preview = _preview_tiktok(api, science).json()
    science_view = science_preview["target_plans"]["tiktok"]
    assert science_preview["targets"][-1]["state"] == "ready"
    _approve_tiktok(api, science, science_sha, science_view)

    story, story_sha = zernio_setup(
        api,
        engine,
        storage,
        mp4_bytes,
        brand="storytelling",
        register=False,
        package="storytelling-package",
        family="fam_01JF9Q3T6Z8M2K4N7P5R1V0WXZ",
        family_slug="storytelling-fractal",
        topic="TOP-STORY-001",
        workflow="storytelling-workflow",
        worker_name="w2",
        platforms=["storytelling", "tiktok"],
    )
    story_preview = _preview_tiktok(api, story).json()
    story_view = story_preview["target_plans"]["tiktok"]
    assert story_preview["targets"][-1]["state"] == "ready"
    _approve_tiktok(api, story, story_sha, story_view)
    with engine.connect() as conn:
        assert destinations.resolve(conn, "tiktok", "storytelling").id == "tiktok"


def test_zernio_shared_binding_rejects_other_brand_and_wrong_binding(
    api: TestClient, engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    production, _ = zernio_setup(
        api, engine, storage, mp4_bytes, brand="science", platforms=["science", "tiktok"]
    )
    bind_zernio(engine, brand="youtube")
    with engine.begin() as conn, pytest.raises(ConflictError) as found:
        tiktok_export.prepare(
            conn,
            storage.store(),
            production.video,
            "tiktok",
            mode="public",
            vault=VAULT,
            ai_generated=False,
            allow_comment=False,
            allow_duet=False,
            allow_stitch=False,
        )
    assert found.value.code == "zernio.binding_brand_mismatch"

    production, _ = zernio_setup(
        api,
        engine,
        storage,
        mp4_bytes,
        brand="storytelling",
        register=False,
        platforms=["storytelling", "tiktok"],
        package="second-package",
        family="fam_01JF9Q3T6Z8M2K4N7P5R1V0WYZ",
        family_slug="second-fractal",
        workflow="second-workflow",
        worker_name="w2",
    )
    bind_zernio(engine, brand="storytelling")
    with engine.begin() as conn, pytest.raises(ConflictError) as found:
        tiktok_export.prepare(
            conn,
            storage.store(),
            production.video,
            "tiktok",
            mode="public",
            vault=VAULT,
            ai_generated=False,
            allow_comment=False,
            allow_duet=False,
            allow_stitch=False,
        )
    assert found.value.code == "zernio.binding_brand_mismatch"


def test_zernio_account_not_authorized_is_not_ready(
    api: TestClient, engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    production, _ = zernio_setup(
        api, engine, storage, mp4_bytes, brand="science", platforms=["science", "tiktok"]
    )
    bind_zernio(engine, brand="science", account="acc_not_authorized")
    preview = _preview_tiktok(api, production)
    assert preview.status_code == 200, preview.text
    target = next(item for item in preview.json()["targets"] if item["platform"] == "tiktok")
    assert target["state"] == "not_ready"
    assert target["reason_code"] == "approval.plan_changed"


def test_fresh_zernio_install_has_only_zernio_credential_and_is_ready(
    api: TestClient, engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    production, sha = zernio_setup(
        api, engine, storage, mp4_bytes, brand="science", platforms=["science", "tiktok"]
    )
    bind_zernio(engine, brand="science")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM publishing_account")).scalar_one() == 0
        assert conn.execute(text("SELECT name FROM credential")).scalars().all() == [
            "zernio.api_key"
        ]
    preview = _preview_tiktok(api, production)
    assert preview.status_code == 200, preview.text
    target = next(item for item in preview.json()["targets"] if item["platform"] == "tiktok")
    assert target["state"] == "ready"
    _approve_tiktok(api, production, sha, preview.json()["target_plans"]["tiktok"])


@pytest.mark.ffmpeg
def test_static_tiktok_fixture_meets_pilot_probe() -> None:
    source = Path(__file__).resolve().parents[1] / "fixtures" / "media"
    probe = REAL_PROBE(source / "tiktok-1080x1920-30fps-4s.mp4")
    assert (probe.width, probe.height, probe.fps, probe.audio_codec) == (1080, 1920, 30, "aac")
    assert probe.size_bytes <= tiktok_export.PILOT_MAX_BYTES
    assert "mp4" in probe.format_name.split(",")
