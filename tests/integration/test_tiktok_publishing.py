"""TikTok native publishing is permanently disabled; the shutdown contract is enforced locally.

The scheduler returns without claiming or sending, token storage is refused, and every path that
could approve or hand off a native TikTok publication is rejected with ``tiktok.native_disabled``.
Manual export remains available without creating an API publication, and the public media route
still serves only an unexpired, unrevoked grant whose artifact is unchanged and in place.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command as alembic_command
from execsupport import OWNER
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_managed_configuration import add
from test_publication_gate import Production, report, running_check
from test_publishing import (
    VAULT,
    WRITE,
    _update_metadata,
    api,  # noqa: F401
    owned,
)

from ve_api import tiktok_routes
from ve_artifacts import object_key
from ve_orchestrator import (
    app_settings,
    artifacts,
    credentials,
    destinations,
    publication,
    publish_metadata,
    publishing,
    publishing_accounts,
    tiktok,
    tiktok_accounts,
    tiktok_export,
    tiktok_publishing,
)
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.tiktok import TokenSet
from ve_persistence.db import make_engine
from ve_persistence.migrate import alembic_config
from ve_shared.errors import VideoEnginesError

# Fixtures imported by name are "redefined" by the tests that take them.
# ruff: noqa: F811
pytestmark = pytest.mark.integration

NOW = datetime(2027, 1, 9, 12, 0, tzinfo=UTC)
ACCOUNT = "tiktok-main"
REMOTE_ID = "7000000000000000001"
TOKEN = "tt-access-token-that-must-never-leak"
REFRESH = "tt-refresh-token-that-must-never-leak"
FAMILY = "fam_01JF9Q3T6Z8M2K4N7P5R1V0WXY"
VIDEO = "fractal-pola-alam_id_short_std"
MEDIA_TOKEN = "A" * 40
MEDIA_PATH = f"/tiktok-media/{MEDIA_TOKEN}.mp4"


@pytest.fixture(autouse=True)
def frozen_schedule_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hand-offs scheduled at NOW are inside the 15-minute lead when written."""
    monkeypatch.setattr(publishing, "utcnow", lambda: NOW - timedelta(hours=1))


@pytest.fixture(scope="session")
def mp4_bytes() -> bytes:
    """The committed 4-second 1080x1920 30 fps MP4 fixture with AAC audio."""
    path = (
        Path(__file__).resolve().parents[1] / "fixtures" / "media" / "tiktok-1080x1920-30fps-4s.mp4"
    )
    return path.read_bytes()


@pytest.fixture
def storage(tmp_path: Path) -> artifacts.StorageSettings:
    settings = artifacts.StorageSettings(dir=tmp_path / "store", provider="test")
    settings.store().initialize()  # type: ignore[attr-defined]
    return settings


class Media:
    """The public media route reached directly, as TikTok's fetcher would reach it."""

    def __init__(self, engine: Engine, storage: artifacts.StorageSettings) -> None:
        app = FastAPI()
        app.state.engine = engine
        app.state.storage = storage
        app.state.store = storage.store()
        app.include_router(tiktok_routes.media_router)

        @app.exception_handler(VideoEnginesError)
        async def domain_error(_: Any, exc: VideoEnginesError) -> JSONResponse:
            return JSONResponse(
                {"error": {"code": exc.code, "message": exc.message}},
                status_code=exc.http_status,
            )

        self.client = TestClient(app)

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.client.get(path, **kwargs)


def connect_account(engine: Engine) -> None:
    with engine.begin() as conn:
        publishing_accounts.create(
            conn, account_id=ACCOUNT, platform="tiktok", label="TikTok", actor=OWNER
        )


def link(
    engine: Engine,
    destination: str = "tiktok",
    *,
    brand: str = "youtube",
    account: str = ACCOUNT,
) -> None:
    add(engine, destination, platform="tiktok", brand=brand)
    with engine.begin() as conn:
        publishing_accounts.get(conn, account)
        destinations.change(
            conn,
            destination,
            actor=OWNER,
            enabled=True,
            account_id=account,
        )


def with_video(
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4: bytes,
    *,
    destination: str = "tiktok",
    brand: str = "youtube",
    linked: bool = True,
    register: bool = True,
    package: str = VIDEO,
    family: str = FAMILY,
    family_slug: str = "fractal-pola-alam",
    topic: str = "TOP-FRACTAL-001",
    workflow: str = "reviewed",
    worker_name: str = "w1",
    platforms: list[str] | None = None,
) -> Production:
    """A finished production whose video artifact holds the real MP4 bytes and passes QC.

    ``linked=False`` creates a Zernio-only destination: no legacy publishing account or token.
    ``register=False`` reuses an existing destination and only adds another production, with
    its own package and video family identity.
    """
    production = running_check(engine, key=workflow, worker_name=worker_name)
    sha = hashlib.sha256(mp4).hexdigest()
    store = storage.store()
    upload = store.upload(storage.max_artifact_bytes)
    upload.write(mp4)
    sealed = upload.seal()
    key = object_key(uuid.uuid4())
    upload.commit(key)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE artifact SET object_key = :k, sha256 = :s, size_bytes = :z, "
                "storage_provider = 'test' WHERE id = :a"
            ),
            {"k": key, "s": sha, "z": sealed.size_bytes, "a": production.video},
        )
    production.complete(report(production.video, sha256=sha))
    package_id = package
    package = {
        "id": package_id,
        "package_revision": "1.0",
        "title": "TikTok test",
        "brand_id": brand,
        "target_platforms": platforms if platforms is not None else [brand, "tiktok"],
    }
    with engine.begin() as conn:
        credential = conn.execute(
            text("SELECT id FROM submitter_credential WHERE name = 'video-editorial' LIMIT 1")
        ).scalar()
        if credential is None:
            from ve_api import submitters

            submitters.enroll_submitter(conn, "video-editorial")
            credential = conn.execute(
                text("SELECT id FROM submitter_credential WHERE name = 'video-editorial'")
            ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO intake_record (package_id, package_revision, content_sha256, package, "
                "decision_record, decision_id, assets, warnings, submitter_credential_id, "
                "workflow_instance_id) VALUES (:v, :r, :h, CAST(:p AS jsonb), '{}'::jsonb, :d, "
                "'[]'::jsonb, '[]'::jsonb, :c, :i)"
            ),
            {
                "v": package_id,
                "r": "1.0",
                "h": "a" * 64,
                "p": json.dumps(package),
                "d": f"DEC-{package_id}",
                "c": credential,
                "i": production.instance,
            },
        )
        conn.execute(
            text(
                "INSERT INTO video_family (family_id, family_slug, topic_id) "
                "VALUES (:f, :slug, :topic) ON CONFLICT DO NOTHING"
            ),
            {"f": family, "slug": family_slug, "topic": topic},
        )
        conn.execute(
            text(
                "INSERT INTO video (video_id, family_id, lang, language, format, edition) "
                "VALUES (:v, :f, 'id', 'id-ID', 'short', 'std') ON CONFLICT DO NOTHING"
            ),
            {"v": package_id, "f": family},
        )
        conn.execute(
            text(
                "INSERT INTO video_package (package_id, package_revision, video_id, video_revision) "
                "VALUES (:v, :r, :v, 1)"
            ),
            {"v": package_id, "r": "1.0"},
        )
    _update_metadata(engine, description="A TikTok story", tags=["space"])
    if register:
        if linked:
            link(engine, destination, brand=brand)
        else:
            add(engine, destination, platform="tiktok", brand=brand)
            with engine.begin() as conn:
                destinations.change(conn, destination, actor=OWNER, enabled=True)
    return production


def rows(engine: Engine, sql: str, **params: Any) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(text(sql), params))


def actions(engine: Engine) -> list[str]:
    return [r.action for r in rows(engine, "SELECT action FROM audit_event ORDER BY id")]


def seed_legacy_publication(engine: Engine, *, artifact_id: uuid.UUID, sha256: str) -> uuid.UUID:
    """A pending native publication from before the shutdown, written directly like a migrated
    row: publication, snapshot, attempt, and a live media grant."""
    publication_id = uuid.uuid4()
    token_sha = hashlib.sha256(MEDIA_TOKEN.encode()).hexdigest()
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text(
                "INSERT INTO publication (id, approval_id, artifact_id, destination, created_by) "
                "VALUES (:p, 1, :a, 'tiktok', 'legacy')"
            ),
            {"p": publication_id, "a": artifact_id},
        )
        conn.execute(
            text(
                "INSERT INTO tiktok_snapshot (publication_id, provider, account_id, "
                "account_remote_id, mode, artifact_id, sha256, caption, dedupe_key) "
                "VALUES (:p, 'native', :account, :remote, 'public', :a, :sha, 'old caption', "
                "'legacy-dedupe')"
            ),
            {
                "p": publication_id,
                "account": ACCOUNT,
                "remote": REMOTE_ID,
                "a": artifact_id,
                "sha": sha256,
            },
        )
        conn.execute(
            text(
                "INSERT INTO tiktok_attempt (publication_id, generation, provider, "
                "account_remote_id, state, mode, payload_version, lease_until, next_check_at) "
                "VALUES (:p, 1, 'native', :remote, 'PROCESSING', 'public', 1, "
                "now() - interval '1 hour', now() - interval '1 hour')"
            ),
            {"p": publication_id, "remote": REMOTE_ID},
        )
        conn.execute(
            text(
                "INSERT INTO tiktok_grant (token_sha256, publication_id, generation, "
                "artifact_id, sha256, expires_at) "
                "VALUES (:h, :p, 1, :a, :sha, now() + interval '1 hour')"
            ),
            {"h": token_sha, "p": publication_id, "a": artifact_id, "sha": sha256},
        )
    return publication_id


def native_plan(
    engine: Engine, storage: artifacts.StorageSettings, production: Production
) -> tiktok_export.Prepared:
    with engine.connect() as conn:
        return tiktok_export.prepare(
            conn,
            storage.store(),
            production.video,
            "tiktok",
            mode="public",
            ai_generated=False,
            require_mode=False,
            require_disclosure=False,
            require_origin=False,
        )


def _api_tiktok_setup(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> tuple[Production, str]:
    connect_account(engine)
    production = with_video(engine, storage, mp4_bytes)
    owned(engine)
    api.app.state.storage = storage  # type: ignore[attr-defined]
    api.app.state.store = storage.store()  # type: ignore[attr-defined]
    return production, hashlib.sha256(mp4_bytes).hexdigest()


# --- the shutdown contract -------------------------------------------------------------------


def test_native_token_storage_is_rejected_and_sending_can_never_be_enabled(engine: Engine) -> None:
    connect_account(engine)
    with engine.begin() as conn:
        app_settings.put(conn, tiktok.ENABLED_KEY, "true", actor=OWNER)
    with engine.begin() as conn, pytest.raises(ConflictError) as refused:
        tiktok_accounts.store_new_token(
            conn, VAULT, ACCOUNT, TokenSet(TOKEN, REFRESH, 86400), actor=OWNER
        )
    assert refused.value.code == "tiktok.native_disabled"
    with engine.connect() as conn:
        assert credentials.present(conn) == {}
        assert (
            conn.execute(
                text("SELECT token_version FROM publishing_account WHERE id = :a"),
                {"a": ACCOUNT},
            ).scalar_one()
            == 0
        )
        assert tiktok_accounts.sending_enabled(conn) is False


def test_legacy_pending_native_publication_is_untouched_by_the_scheduler(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    connect_account(engine)
    production = with_video(engine, storage, mp4_bytes)
    sha = hashlib.sha256(mp4_bytes).hexdigest()
    publication_id = seed_legacy_publication(engine, artifact_id=production.video, sha256=sha)
    before = rows(
        engine,
        "SELECT state, intent_at, share_id, checks, retries, lease_until, next_check_at "
        "FROM tiktok_attempt WHERE publication_id = :p",
        p=publication_id,
    )
    audit_before = len(actions(engine))
    assert media.get(MEDIA_PATH).status_code == 200

    class NoNativeCalls:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"native adapter was touched: {name}")

    assert tiktok_publishing.run_pass(engine, VAULT, NoNativeCalls(), storage.store(), now=NOW) == 0
    assert (
        tiktok_publishing.run_pass(
            engine,
            VAULT,
            NoNativeCalls(),
            storage.store(),
            now=NOW + timedelta(hours=1),
        )
        == 0
    )
    assert (
        rows(
            engine,
            "SELECT state, intent_at, share_id, checks, retries, lease_until, next_check_at "
            "FROM tiktok_attempt WHERE publication_id = :p",
            p=publication_id,
        )
        == before
    )
    assert len(actions(engine)) == audit_before
    with engine.connect() as conn:
        assert credentials.present(conn) == {}
    assert media.get(MEDIA_PATH).status_code == 200


def test_native_tiktok_approval_is_refused_by_the_domain_and_the_owner_api(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> None:
    production, _ = _api_tiktok_setup(api, engine, storage, mp4_bytes)
    with engine.begin() as conn, pytest.raises(ConflictError) as refused:
        publication.decide(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            decision="APPROVED",
            actor=OWNER,
        )
    assert refused.value.code == "tiktok.native_disabled"
    assert refused.value.details["destination"] == "tiktok"
    assert rows(engine, "SELECT 1 FROM approval") == []
    assert rows(engine, "SELECT 1 FROM publication") == []

    reply = api.post(
        "/v1/owner/approvals",
        json={
            "artifact_id": str(production.video),
            "destination": "tiktok",
            "decision": "APPROVED",
        },
        headers=WRITE,
    )
    assert reply.status_code == 409
    assert reply.json()["error"]["code"] == "tiktok.native_disabled"
    assert rows(engine, "SELECT 1 FROM approval") == []
    assert rows(engine, "SELECT 1 FROM publication") == []


def test_native_handoff_is_refused_even_with_a_verified_zernio_binding(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    connect_account(engine)
    production = with_video(engine, storage, mp4_bytes)
    plan = native_plan(engine, storage, production)
    assert plan.provider == "native"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO zernio_binding (destination_id, brand_id, profile_id, account_id) "
                "VALUES ('tiktok', 'youtube', 'prof_example_01', 'acc_tiktok_example')"
            )
        )
    with engine.begin() as conn:
        publication.decide(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            decision="APPROVED",
            actor=OWNER,
        )
    with engine.begin() as conn, pytest.raises(ConflictError) as refused:
        publication.hand_off(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            actor=OWNER,
            target_plan=plan,
        )
    assert refused.value.code == "tiktok.native_disabled"
    assert rows(engine, "SELECT 1 FROM publication") == []


@pytest.mark.ffmpeg
def test_manual_export_is_recorded_cancelled_restarted_and_blocks_after_confirmation(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    connect_account(engine)
    production = with_video(engine, storage, mp4_bytes)
    sha = hashlib.sha256(mp4_bytes).hexdigest()
    with engine.begin() as conn:
        document = tiktok_export.manual_document(conn, storage.store(), production.video, "tiktok")
    assert document["sha256"] == sha
    assert document["caption"].startswith("A TikTok story")

    with engine.begin() as conn:
        started = tiktok_export.start_manual_export(
            conn,
            artifact_id=production.video,
            destination_id="tiktok",
            video_id=VIDEO,
            document=document,
            actor=OWNER,
        )
    assert started["state"] == "AWAITING" and started["sha256"] == sha
    with engine.begin() as conn:
        again = tiktok_export.start_manual_export(
            conn,
            artifact_id=production.video,
            destination_id="tiktok",
            video_id=VIDEO,
            document=document,
            actor=OWNER,
        )
    assert again["id"] == started["id"]
    with engine.begin() as conn:
        cancelled = tiktok_export.cancel_manual_export(conn, uuid.UUID(started["id"]), actor=OWNER)
    assert cancelled["state"] == "CANCELLED"
    with engine.begin() as conn:
        restarted = tiktok_export.start_manual_export(
            conn,
            artifact_id=production.video,
            destination_id="tiktok",
            video_id=VIDEO,
            document=document,
            actor=OWNER,
        )
    assert restarted["id"] != started["id"] and restarted["state"] == "AWAITING"
    with engine.begin() as conn:
        confirmed = tiktok_export.confirm_manual_export(
            conn, uuid.UUID(restarted["id"]), note="Posted by hand", actor=OWNER
        )
    assert confirmed["state"] == "CONFIRMED" and confirmed["note"] == "Posted by hand"
    with engine.begin() as conn, pytest.raises(ConflictError) as blocked:
        tiktok_export.start_manual_export(
            conn,
            artifact_id=production.video,
            destination_id="tiktok",
            video_id=VIDEO,
            document=document,
            actor=OWNER,
        )
    assert blocked.value.code == "tiktok.manual_export_confirmed"
    assert blocked.value.details["export_id"] == restarted["id"]
    assert actions(engine).count("tiktok.manual_export_started") == 2
    assert actions(engine).count("tiktok.manual_export_cancelled") == 1
    assert actions(engine).count("tiktok.manual_export_confirmed") == 1
    assert rows(engine, "SELECT 1 FROM publication") == []


@pytest.mark.ffmpeg
def test_manual_export_refuses_while_a_snapshot_publication_is_active(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    connect_account(engine)
    production = with_video(engine, storage, mp4_bytes)
    sha = hashlib.sha256(mp4_bytes).hexdigest()
    publication_id = seed_legacy_publication(engine, artifact_id=production.video, sha256=sha)
    with engine.begin() as conn:
        document = tiktok_export.manual_document(conn, storage.store(), production.video, "tiktok")
    with engine.begin() as conn, pytest.raises(ConflictError) as blocked:
        tiktok_export.start_manual_export(
            conn,
            artifact_id=production.video,
            destination_id="tiktok",
            video_id=VIDEO,
            document=document,
            actor=OWNER,
        )
    assert blocked.value.code == "tiktok.api_publication_active"
    assert blocked.value.details["publication_id"] == str(publication_id)
    assert rows(engine, "SELECT 1 FROM tiktok_manual_export") == []


# --- media grants ----------------------------------------------------------------------------


def test_media_route_serves_granted_bytes_with_range_expiry_and_revocation(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    sha = hashlib.sha256(mp4_bytes).hexdigest()
    media = Media(engine, storage)
    connect_account(engine)
    production = with_video(engine, storage, mp4_bytes)
    publication_id = seed_legacy_publication(engine, artifact_id=production.video, sha256=sha)
    full = media.get(MEDIA_PATH)
    assert full.status_code == 200
    assert full.headers["content-type"] == "video/mp4"
    assert full.headers["content-length"] == str(len(mp4_bytes))
    assert full.headers["accept-ranges"] == "bytes"
    assert full.headers["cache-control"] == "no-store"
    assert hashlib.sha256(full.content).hexdigest() == sha
    head = media.get(MEDIA_PATH, headers={"Range": "bytes=0-99"})
    assert head.status_code == 206
    assert head.headers["content-range"] == f"bytes 0-99/{len(mp4_bytes)}"
    assert len(head.content) == 100 and head.content == mp4_bytes[:100]
    tail = media.get(MEDIA_PATH, headers={"Range": "bytes=-64"})
    assert tail.status_code == 206 and tail.content == mp4_bytes[-64:]
    bad = media.get(MEDIA_PATH, headers={"Range": "bytes=99999999-100000000"})
    assert bad.status_code == 416
    assert bad.headers["content-range"] == f"bytes */{len(mp4_bytes)}"
    assert media.client.head(MEDIA_PATH).status_code == 200
    assert media.client.post(MEDIA_PATH).status_code == 405
    assert media.get("/tiktok-media/" + "x" * 40 + ".mp4").status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tiktok_grant SET expires_at = :e WHERE publication_id = :p"),
            {"e": datetime.now(UTC) - timedelta(seconds=1), "p": publication_id},
        )
    assert media.get(MEDIA_PATH).status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tiktok_grant SET expires_at = :e WHERE publication_id = :p"),
            {"e": datetime.now(UTC) + timedelta(hours=1), "p": publication_id},
        )
    assert media.get(MEDIA_PATH).status_code == 200
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tiktok_grant SET revoked_at = :r WHERE publication_id = :p"),
            {"r": datetime.now(UTC), "p": publication_id},
        )
    assert media.get(MEDIA_PATH).status_code == 404


def test_media_route_refuses_a_grant_whose_artifact_changed_or_moved(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    sha = hashlib.sha256(mp4_bytes).hexdigest()
    media = Media(engine, storage)
    connect_account(engine)
    production = with_video(engine, storage, mp4_bytes)
    seed_legacy_publication(engine, artifact_id=production.video, sha256=sha)
    assert media.get(MEDIA_PATH).status_code == 200
    assert media.get("/tiktok-media/" + "b" * 40 + ".mp4").status_code == 404
    assert media.get("/tiktok-media/short.mp4").status_code == 404
    assert media.get("/tiktok-media/%2e%2e%2fsecret.mp4").status_code in (400, 404)
    with engine.begin() as conn:
        original = conn.execute(
            text("SELECT sha256, state, storage_provider FROM artifact WHERE id = :a"),
            {"a": production.video},
        ).one()
        conn.execute(
            text("UPDATE artifact SET sha256 = :s WHERE id = :a"),
            {"s": "0" * 64, "a": production.video},
        )
    assert media.get(MEDIA_PATH).status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET sha256 = :s, state = 'VALIDATED' WHERE id = :a"),
            {"s": original.sha256, "a": production.video},
        )
    assert media.get(MEDIA_PATH).status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE artifact SET state = 'PROMOTED', storage_provider = 'elsewhere' "
                "WHERE id = :a"
            ),
            {"a": production.video},
        )
    assert media.get(MEDIA_PATH).status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET storage_provider = :p WHERE id = :a"),
            {"p": original.storage_provider, "a": production.video},
        )
    assert media.get(MEDIA_PATH).status_code == 200


# --- migration, boundaries, and the owner preview helper -------------------------------------


def test_upgrade_from_0044_keeps_active_instagram_data_and_downgrade_is_clean(
    empty_database_url: str,
) -> None:
    config = alembic_config(empty_database_url)
    alembic_command.upgrade(config, "0044")
    eng = make_engine(empty_database_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO publishing_account "
                    "(id, platform, label, remote_id, handle, verified_at) "
                    "VALUES ('ig-main', 'instagram', 'Instagram', '17841400000000001', "
                    "'ig', now())"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO publishing_destination "
                    "(id, platform, brand_id, label, enabled, account_id) "
                    "VALUES ('ig', 'instagram', 'youtube', 'IG', true, 'ig-main')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO credential (name, ciphertext, key_id, updated_by) "
                    "VALUES ('account:ig-main', :c, 'k1', 'test')"
                ),
                {"c": b"x" * 40},
            )
        alembic_command.upgrade(config, "head")
        with eng.connect() as conn:
            accounts = conn.execute(
                text("SELECT id, platform, token_version, permissions FROM publishing_account")
            ).all()
            assert [(r.id, r.platform, r.token_version, r.permissions) for r in accounts] == [
                ("ig-main", "instagram", 0, {})
            ]
            dest = conn.execute(
                text("SELECT id, platform, account_id FROM publishing_destination")
            ).all()
            assert [(r.id, r.platform, r.account_id) for r in dest] == [
                ("ig", "instagram", "ig-main")
            ]
            assert conn.execute(text("SELECT count(*) FROM tiktok_snapshot")).scalar_one() == 0
            assert conn.execute(text("SELECT count(*) FROM tiktok_grant")).scalar_one() == 0
        alembic_command.downgrade(config, "0044")
        with eng.connect() as conn:
            assert (
                conn.execute(
                    text("SELECT count(*) FROM publishing_account WHERE platform = 'instagram'")
                ).scalar_one()
                == 1
            )
            assert (
                conn.execute(text("SELECT count(*) FROM publishing_destination")).scalar_one() == 1
            )
            assert conn.execute(text("SELECT to_regclass('tiktok_grant')")).scalar_one() is None
    finally:
        eng.dispose()


def test_downgrade_from_0045_refuses_while_tiktok_data_exists(empty_database_url: str) -> None:
    config = alembic_config(empty_database_url)
    alembic_command.upgrade(config, "head")
    eng = make_engine(empty_database_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO publishing_account (id, platform, label) "
                    "VALUES ('tt-main', 'tiktok', 'TikTok')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO publishing_destination (id, platform, brand_id, label) "
                    "VALUES ('tt', 'tiktok', 'youtube', 'TikTok')"
                )
            )
        with pytest.raises(RuntimeError, match="TikTok publishing data exists"):
            alembic_command.downgrade(config, "0044")
        with eng.connect() as conn:
            assert (
                conn.execute(
                    text("SELECT count(*) FROM publishing_account WHERE platform = 'tiktok'")
                ).scalar_one()
                == 1
            )
    finally:
        eng.dispose()


def test_tiktok_media_and_caption_boundaries_at_the_exact_limits() -> None:
    def probe(**changes: Any) -> tiktok.MediaProbe:
        base = dict(
            width=1080,
            height=1920,
            fps=Fraction(30),
            duration_ms=Decimal(4000),
            size_bytes=1000,
            has_audio=True,
            format_name="mp4",
        )
        base.update(changes)
        return tiktok.MediaProbe(**base)

    def codes(media: tiktok.MediaProbe, max_sec: int | None = 180) -> set[str]:
        return {i.code for i in tiktok.validate_media(media, max_video_post_duration_sec=max_sec)}

    assert tiktok.DURATION_TOO_SHORT in codes(probe(duration_ms=Decimal(2900)))
    assert codes(probe(duration_ms=Decimal(3000))) == set()
    assert codes(probe(duration_ms=Decimal(180000))) == set()
    assert tiktok.DURATION_EXCEEDED in codes(probe(duration_ms=Decimal(181000)))
    # A long video is not blocked by the 180-second default; the account maximum decides.
    assert codes(probe(duration_ms=Decimal(181000)), max_sec=600) == set()
    assert tiktok.DURATION_EXCEEDED in codes(probe(duration_ms=Decimal(600001)), max_sec=None)
    assert tiktok.ACCOUNT_LIMIT_UNAVAILABLE in codes(probe(), max_sec=None)
    assert tiktok.FPS_OUT_OF_RANGE in codes(probe(fps=Fraction(22)))
    assert tiktok.FPS_OUT_OF_RANGE in codes(probe(fps=Fraction(61)))
    assert codes(probe(fps=Fraction(23))) == set()
    assert codes(probe(fps=Fraction(60))) == set()
    assert tiktok.RESOLUTION_TOO_SMALL in codes(probe(width=359))
    assert tiktok.RESOLUTION_TOO_SMALL in codes(probe(height=359))
    assert tiktok.FILE_TOO_LARGE in codes(probe(size_bytes=1_000_000_001))
    assert codes(probe(size_bytes=1_000_000_000)) == set()
    assert tiktok.UNREADABLE in codes(probe(format_name="mov"))
    assert tiktok.AUDIO_MISSING in codes(probe(has_audio=False))
    found = tiktok.validate_media(probe(duration_ms=None, fps=None))
    assert [i.code for i in found] == [tiktok.FPS_OUT_OF_RANGE, tiktok.UNREADABLE]

    assert tiktok.validate_thumbnail_offset(None, Decimal(4000)) == []
    assert tiktok.validate_thumbnail_offset(0, Decimal(4000)) == []
    assert tiktok.validate_thumbnail_offset(3999, Decimal(4000)) == []
    assert [i.code for i in tiktok.validate_thumbnail_offset(4000, Decimal(4000))] == [
        tiktok.THUMBNAIL_OFFSET_OUT_OF_RANGE
    ]
    assert [i.code for i in tiktok.validate_thumbnail_offset(-1, Decimal(4000))] == [
        tiktok.THUMBNAIL_OFFSET_OUT_OF_RANGE
    ]

    emoji_caption = tiktok.caption(
        publish_metadata.Metadata(description="\U0001f600" * 1100, tags=()), [], None
    )
    assert tiktok.caption_length(emoji_caption) == 2200
    with pytest.raises(UnprocessableError) as too_long:
        tiktok.caption(
            publish_metadata.Metadata(description="a" + "\U0001f600" * 1100, tags=()), [], None
        )
    assert too_long.value.code == tiktok.CAPTION_TOO_LONG
    thirty = " ".join(f"@user{i}" for i in range(30))
    assert (
        tiktok.mention_count(
            tiktok.caption(publish_metadata.Metadata(description=thirty), [], None)
        )
        == 30
    )
    with pytest.raises(UnprocessableError) as mentions:
        tiktok.caption(publish_metadata.Metadata(description=thirty + " @over"), [], None)
    assert mentions.value.code == tiktok.MENTION_LIMIT

    plan = tiktok.TargetPlan(
        mode="public",
        caption="hello @user",
        brand_organic=True,
        branded_content=True,
        ai_generated=True,
        disable_comment=True,
        disable_duet=False,
        disable_stitch=True,
        thumbnail_offset_ms=0,
    )
    payload = tiktok.build_payload(
        REMOTE_ID, "https://media.example.invalid/tiktok-media/x.mp4", plan
    )
    assert set(payload) == {"business_id", "video_url", "post_info"}
    assert payload["business_id"] == REMOTE_ID
    assert payload["post_info"] == {
        "caption": "hello @user",
        "is_brand_organic": True,
        "is_branded_content": True,
        "is_ai_generated": True,
        "disable_comment": True,
        "disable_duet": False,
        "disable_stitch": True,
        "upload_to_draft": False,
        "thumbnail_offset": 0,
    }
    for unlisted in (
        "publish_at",
        "privacy_level",
        "is_aigc",
        "music_sound_info",
        "custom_thumbnail_url",
        "is_ads_only",
        "tto_invite_link",
        "location_id",
        "location_name",
    ):
        assert unlisted not in payload and unlisted not in payload["post_info"]
    draft = tiktok.build_payload(
        REMOTE_ID,
        "https://media.example.invalid/x.mp4",
        tiktok.TargetPlan(mode="draft", caption="ignored"),
    )
    assert draft["post_info"] == {"upload_to_draft": True}
    no_offset = tiktok.build_post_info(
        tiktok.TargetPlan(mode="public", caption="x", ai_generated=False)
    )
    assert "thumbnail_offset" not in no_offset
    assert tiktok.disable_flags(
        account_comment_disabled=True,
        account_duet_disabled=False,
        account_stitch_disabled=False,
        allow_comment=True,
        allow_duet=False,
        allow_stitch=True,
    ) == {"disable_comment": True, "disable_duet": True, "disable_stitch": False}


def _preview_tiktok(
    api: TestClient,
    production: Production,
    *,
    destination: str = "tiktok",
    **choice: Any,
) -> httpx.Response:
    return api.post(
        "/v1/owner/publication-plan/preview",
        json={
            "artifact_id": str(production.video),
            "target_plans": {destination: {"mode": "public", "ai_generated": False, **choice}},
        },
        headers=WRITE,
    )
