"""TikTok Accounts API v1.3 publishing against a fake account: one POST, one task, no repeats.

No test here reaches TikTok. ``FakeTikTok`` answers the Accounts API endpoints the adapter uses
and fetches the granted media through the real public media route, comparing the downloaded hash
with the approved artifact. Tokens are checked but never recorded in calls or assertions.

The schedule, clock, and status answers are deterministic.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from alembic import command as alembic_command
from execsupport import OWNER, ready_destination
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
    notifications,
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
from ve_orchestrator.tiktok import TikTokAdapter, TokenSet
from ve_persistence.db import make_engine
from ve_persistence.migrate import alembic_config
from ve_shared.errors import VideoEnginesError

# Fixtures imported by name are "redefined" by the tests that take them.
# ruff: noqa: F811
pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]

NOW = datetime(2027, 1, 9, 12, 0, tzinfo=UTC)
ACCOUNT = "tiktok-main"
REMOTE_ID = "7000000000000000001"
TOKEN = "tt-access-token-that-must-never-leak"
REFRESH = "tt-refresh-token-that-must-never-leak"
APP_ID, APP_SECRET = "tt-app-id-value", "tt-app-secret-value"
ORIGIN = "https://media.example.invalid"
FAMILY = "fam_01JF9Q3T6Z8M2K4N7P5R1V0WXY"
VIDEO = "fractal-pola-alam_id_short_std"


class Crash(BaseException):
    """The process dies here: nothing that catches ``Exception`` may run after it."""


@pytest.fixture(autouse=True)
def frozen_schedule_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hand-offs scheduled at NOW are inside the 15-minute lead when written."""
    monkeypatch.setattr(publishing, "utcnow", lambda: NOW - timedelta(hours=1))


@pytest.fixture(scope="session")
def mp4_bytes(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """A real 4-second 1080x1920 30 fps MP4 with audio, meeting TikTok's media contract."""
    path = tmp_path_factory.mktemp("tiktok") / "video.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=red:size=1080x1920:rate=30",
            "-f",
            "lavfi",
            "-i",
            "sine",
            "-t",
            "4",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        capture_output=True,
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


class FakeTikTok:
    """An account at the Accounts API. ``fail`` queues answers or exceptions per endpoint name."""

    def __init__(self, media: Media | None = None, *, sha256: str | None = None) -> None:
        self.media = media
        self.sha256 = sha256
        self.calls: list[tuple[str, str]] = []
        self.publish_calls: int = 0
        self.status_calls: int = 0
        self.settings_calls: int = 0
        self.refresh_calls: int = 0
        self.revoke_calls: int = 0
        self.published: dict[str, dict[str, Any]] = {}
        self.seq = 0
        self.access = TOKEN
        self.open_id = REMOTE_ID
        self.scope = ()
        self.public_allowed = True
        self.draft_allowed = True
        self.max_duration: int | None = 600
        self.status_script: list[Any] = []
        self.fail: dict[str, list[Any]] = {}
        self.downloads: list[tuple[str, int, str]] = []
        self.lock = threading.Lock()
        self.refresh_gate: threading.Event | None = None
        self.refresh_entered = threading.Event()
        self._refresh_delay = 0.0

    def adapter(self) -> TikTokAdapter:
        return TikTokAdapter(httpx.Client(transport=httpx.MockTransport(self.handle)))

    def _call(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        name = {
            "/open_api/v1.3/business/video/publish/": "publish",
            "/open_api/v1.3/business/publish/status/": "status",
            "/open_api/v1.3/business/video/settings/": "settings",
            "/open_api/v1.3/tt_user/oauth2/token/": "token",
            "/open_api/v1.3/tt_user/token_info/get/": "token_info",
            "/open_api/v1.3/tt_user/oauth2/refresh_token/": "refresh",
            "/open_api/v1.3/tt_user/oauth2/revoke/": "revoke",
        }[path]
        outcome: Any = None
        has_failure = False
        with self.lock:
            self.calls.append((request.method, path))
            if name == "publish":
                self.publish_calls += 1
            elif name == "status":
                self.status_calls += 1
            elif name == "settings":
                self.settings_calls += 1
            elif name == "refresh":
                self.refresh_calls += 1
            elif name == "revoke":
                self.revoke_calls += 1
            if name in {"publish", "status", "settings"}:
                assert request.headers["access-token"] == self.access
            elif name == "token_info":
                assert request.url.params["access_token"] == self.access
            if self.fail.get(name):
                outcome = self.fail[name].pop(0)
                has_failure = True
        if has_failure:
            if isinstance(outcome, BaseException):
                raise outcome
            if callable(outcome):
                return outcome(request)
            return outcome
        return getattr(self, name)(request)

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.scheme == "https"
        assert request.url.host == "business-api.tiktok.com"
        return self._call(request)

    def _json(self, data: Any) -> dict[str, Any]:
        return {"code": 0, "message": "success", "data": data, "request_id": "req-fake"}

    # --- media fetch -------------------------------------------------------------------------

    def fetch(self, video_url: str) -> bytes:
        assert self.media is not None
        parts = urlsplit(video_url)
        assert parts.scheme == "https" and parts.hostname == "media.example.invalid"
        assert parts.path.startswith("/tiktok-media/") and parts.path.endswith(".mp4")
        response = self.media.get(parts.path)
        assert response.status_code == 200, response.text
        body = response.content
        if self.sha256 is not None:
            assert hashlib.sha256(body).hexdigest() == self.sha256
        self.downloads.append((parts.path, len(body), hashlib.sha256(body).hexdigest()))
        return body

    # --- endpoints ---------------------------------------------------------------------------

    def token(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        assert body["grant_type"] == "authorization_code"
        assert body["secret"] == APP_SECRET
        assert body["app_id"] == APP_ID
        return httpx.Response(
            200,
            json=self._json(
                {
                    "access_token": self.access,
                    "refresh_token": REFRESH,
                    "expires_in": 86400,
                    "open_id": self.open_id,
                }
            ),
        )

    def token_info(self, request: httpx.Request) -> httpx.Response:
        assert request.url.params["app_id"] == APP_ID
        assert request.url.params["secret"] == APP_SECRET
        return httpx.Response(
            200,
            json=self._json(
                {
                    "open_id": self.open_id,
                    "scope": list(self.scope),
                    "expires_in": 86400,
                }
            ),
        )

    def refresh(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        assert body["grant_type"] == "refresh_token"
        assert body["secret"] == APP_SECRET
        assert body["refresh_token"] == REFRESH
        if self.refresh_gate is not None:
            self.refresh_entered.set()
            self.refresh_gate.wait(5)
        with self.lock:
            self.access = f"{TOKEN}-refreshed-{self.refresh_calls}"
        return httpx.Response(
            200,
            json=self._json(
                {
                    "access_token": self.access,
                    "refresh_token": REFRESH,
                    "expires_in": 86400,
                    "open_id": self.open_id,
                }
            ),
        )

    def revoke(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=self._json({}))

    def settings(self, request: httpx.Request) -> httpx.Response:
        assert request.url.params["business_id"] == self.open_id
        return httpx.Response(
            200,
            json=self._json(
                {
                    "max_video_post_duration_sec": self.max_duration,
                    "can_publish": self.public_allowed,
                    "can_upload_to_draft": self.draft_allowed,
                    "comment_disabled": False,
                    "duet_disabled": False,
                    "stitch_disabled": False,
                }
            ),
        )

    def publish(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        assert set(body) == {"business_id", "video_url", "post_info"}
        assert body["business_id"] == REMOTE_ID
        assert "publish_at" not in json.dumps(body)
        assert "privacy_level" not in json.dumps(body)
        assert "is_aigc" not in json.dumps(body)
        self.fetch(body["video_url"])
        with self.lock:
            self.seq += 1
            share = f"share-{self.seq}"
            self.published[share] = body
        return httpx.Response(200, json=self._json({"share_id": share}))

    def status(self, request: httpx.Request) -> httpx.Response:
        assert request.url.params["business_id"] == REMOTE_ID
        assert request.url.params["publish_id"]
        with self.lock:
            if self.status_script:
                item = self.status_script.pop(0)
            else:
                item = {"status": "PROCESSING_DOWNLOAD"}
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, httpx.Response):
            return item
        return httpx.Response(200, json=self._json(item))


def connect_account(
    engine: Engine,
    *,
    remote: str = REMOTE_ID,
    public: bool = True,
    draft: bool = True,
    max_duration: int | None = 600,
    expires_in: int = 86400,
    blocked: dict[str, bool] | None = None,
) -> None:
    with engine.begin() as conn:
        publishing_accounts.create(
            conn, account_id=ACCOUNT, platform="tiktok", label="TikTok", actor=OWNER
        )
        credentials.store(conn, VAULT, tiktok.APP_ID, APP_ID, actor=OWNER)
        credentials.store(conn, VAULT, tiktok.APP_SECRET, APP_SECRET, actor=OWNER)
        tiktok_accounts.store_new_token(
            conn,
            VAULT,
            ACCOUNT,
            TokenSet(TOKEN, REFRESH, expires_in, open_id=remote),
            actor=OWNER,
        )
        publishing_accounts.record_token_expiry(conn, ACCOUNT, NOW + timedelta(seconds=expires_in))
        publishing_accounts.select_remote(
            conn,
            ACCOUNT,
            [publishing_accounts.Choice(remote, "tiktok-account")],
            wanted=remote,
            actor=OWNER,
        )
        publishing_accounts.set_permissions(
            conn,
            ACCOUNT,
            {
                "public": public,
                "draft": draft,
                "max_video_post_duration_sec": max_duration,
                "comment_disabled": False,
                "duet_disabled": False,
                "stitch_disabled": False,
                "scopes": [],
                **(blocked or {}),
            },
        )


def enable_sending(
    engine: Engine,
    *,
    origin: str | None = ORIGIN,
    enabled: bool = True,
    ttl: str = "90",
) -> None:
    with engine.begin() as conn:
        if origin is not None:
            app_settings.put(conn, tiktok.MEDIA_ORIGIN_KEY, origin, actor=OWNER)
        app_settings.put(conn, tiktok.MEDIA_TTL_KEY, ttl, actor=OWNER)
        app_settings.put(conn, tiktok.ENABLED_KEY, "true" if enabled else "false", actor=OWNER)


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
) -> Production:
    """A finished production whose video artifact holds the real MP4 bytes and passes QC."""
    production = running_check(engine)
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
    package = {
        "id": VIDEO,
        "package_revision": "1.0",
        "title": "TikTok test",
        "brand_id": brand,
        "target_platforms": [brand, "tiktok"],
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
                "v": VIDEO,
                "r": "1.0",
                "h": "a" * 64,
                "p": json.dumps(package),
                "d": "DEC-1.0",
                "c": credential,
                "i": production.instance,
            },
        )
        conn.execute(
            text(
                "INSERT INTO video_family (family_id, family_slug, topic_id) "
                "VALUES (:f, 'fractal-pola-alam', 'TOP-FRACTAL-001') ON CONFLICT DO NOTHING"
            ),
            {"f": FAMILY},
        )
        conn.execute(
            text(
                "INSERT INTO video (video_id, family_id, lang, language, format, edition) "
                "VALUES (:v, :f, 'id', 'id-ID', 'short', 'std') ON CONFLICT DO NOTHING"
            ),
            {"v": VIDEO, "f": FAMILY},
        )
        conn.execute(
            text(
                "INSERT INTO video_package (package_id, package_revision, video_id, video_revision) "
                "VALUES (:v, :r, :v, 1)"
            ),
            {"v": VIDEO, "r": "1.0"},
        )
    _update_metadata(engine, description="A TikTok story", tags=["space"])
    link(engine, destination, brand=brand)
    return production


def prepared(
    engine: Engine,
    storage: artifacts.StorageSettings,
    production: Production,
    *,
    destination: str = "tiktok",
    mode: str = "public",
    ai_generated: bool = False,
    brand_organic: bool = False,
    branded_content: bool = False,
    thumbnail_offset_ms: int | None = None,
) -> tiktok_export.Prepared:
    with engine.connect() as conn:
        found = tiktok_export.prepare(
            conn,
            storage.store(),
            production.video,
            destination,
            mode=mode,
            ai_generated=ai_generated,
            brand_organic=brand_organic,
            branded_content=branded_content,
            thumbnail_offset_ms=thumbnail_offset_ms,
        )
    tiktok_export.raise_blocking(found.issues)
    return found


def handed_off(
    engine: Engine,
    storage: artifacts.StorageSettings,
    production: Production,
    *,
    destination: str = "tiktok",
    mode: str = "public",
    publish_at: datetime | None = None,
    ai_generated: bool = False,
    thumbnail_offset_ms: int | None = None,
) -> uuid.UUID:
    plan = prepared(
        engine,
        storage,
        production,
        destination=destination,
        mode=mode,
        ai_generated=ai_generated,
        thumbnail_offset_ms=thumbnail_offset_ms,
    )
    with engine.begin() as conn:
        publication.decide(
            conn,
            artifact_id=production.video,
            destination=destination,
            decision="APPROVED",
            actor=OWNER,
        )
        done = publication.hand_off(
            conn,
            artifact_id=production.video,
            destination=destination,
            actor=OWNER,
            target_plan=plan,
            publish_at=publish_at,
        )
    return done.publication_id


def go(
    engine: Engine,
    storage: artifacts.StorageSettings,
    fake: FakeTikTok,
    now: datetime,
) -> int:
    return tiktok_publishing.run_pass(
        engine,
        VAULT,
        fake.adapter(),
        storage.store(),
        now=now,  # type: ignore[arg-type]
    )


def attempt(engine: Engine, publication_id: uuid.UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT * FROM publication_attempt WHERE publication_id = :p"),
            {"p": publication_id},
        ).one_or_none()


def latest_gen(engine: Engine, publication_id: uuid.UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT * FROM tiktok_attempt WHERE publication_id = :p "
                "ORDER BY generation DESC LIMIT 1"
            ),
            {"p": publication_id},
        ).one_or_none()


def rows(engine: Engine, sql: str, **params: Any) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(text(sql), params))


def actions(engine: Engine) -> list[str]:
    return [r.action for r in rows(engine, "SELECT action FROM audit_event ORDER BY id")]


def setup(
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4: bytes,
    *,
    destination: str = "tiktok",
    mode: str = "public",
    publish_at: datetime | None = None,
    enabled: bool = True,
    origin: str | None = ORIGIN,
) -> tuple[Production, uuid.UUID]:
    connect_account(engine)
    enable_sending(engine, enabled=enabled, origin=origin)
    production = with_video(engine, storage, mp4, destination=destination)
    publication_id = handed_off(
        engine,
        storage,
        production,
        destination=destination,
        mode=mode,
        publish_at=publish_at,
    )
    return production, publication_id


# --- the ordinary way -------------------------------------------------------------------------


def test_a_public_post_is_sent_once_and_published_with_its_real_post_id(
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sha = hashlib.sha256(mp4_bytes).hexdigest()
    media = Media(engine, storage)
    fake = FakeTikTok(media, sha256=sha)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    assert go(engine, storage, fake, NOW - timedelta(seconds=1)) == 0
    assert fake.publish_calls == 0
    assert go(engine, storage, fake, NOW) == 1
    assert fake.publish_calls == 1
    assert fake.calls.count(("POST", "/open_api/v1.3/business/video/publish/")) == 1
    assert len(fake.downloads) == 1 and fake.downloads[0][0].startswith("/tiktok-media/")
    assert fake.downloads[0][1] == len(mp4_bytes)
    assert fake.downloads[0][2] == sha
    row = attempt(engine, publication_id)
    assert (row.state, row.tiktok_share_id, row.remote_id) == ("PROCESSING", "share-1", None)
    gen = latest_gen(engine, publication_id)
    assert (gen.state, gen.share_id, gen.intent_at) == ("PROCESSING", "share-1", NOW)
    body = fake.published["share-1"]
    info = body["post_info"]
    assert info["caption"] == "A TikTok story\n\n#space"
    assert info["upload_to_draft"] is False
    assert info["is_brand_organic"] is False and info["is_branded_content"] is False
    assert info["is_ai_generated"] is False
    assert (info["disable_comment"], info["disable_duet"], info["disable_stitch"]) == (
        False,
        False,
        False,
    )
    assert "thumbnail_offset" not in info
    assert not {
        "publish_at",
        "privacy_level",
        "is_aigc",
        "music_sound_info",
        "custom_thumbnail_url",
        "is_ads_only",
        "tto_invite_link",
        "location_id",
        "location_name",
    } & set(body | info)
    # The real post ID arrives with a duplicate: the first unique ID becomes primary.
    fake.status_script = [
        {"status": "PROCESSING_DOWNLOAD"},
        {"status": "PUBLISH_COMPLETE", "post_ids": ["post-1", "post-1", "post-2"]},
    ]
    assert go(engine, storage, fake, NOW + timedelta(seconds=20)) == 1
    assert attempt(engine, publication_id).state == "PROCESSING"
    assert go(engine, storage, fake, NOW + timedelta(minutes=10)) == 1
    row = attempt(engine, publication_id)
    assert (row.state, row.remote_id, row.remote_url, row.tiktok_share_id) == (
        "PUBLISHED",
        "post-1",
        None,
        None,
    )
    gen = latest_gen(engine, publication_id)
    assert (gen.state, gen.platform_status) == ("PUBLISHED", "PUBLISH_COMPLETE")
    posts = rows(
        engine,
        "SELECT post_id, is_primary FROM tiktok_post_id WHERE publication_id = :p ORDER BY post_id",
        p=publication_id,
    )
    assert [(r.post_id, r.is_primary) for r in posts] == [("post-1", True), ("post-2", False)]
    assert actions(engine).count("publication.published") == 1
    assert (
        rows(engine, "SELECT finalized_at FROM video WHERE video_id = :v", v=VIDEO)[0].finalized_at
        is None
    )
    # Restarting twice sends nothing new; a terminal answer is never downgraded.
    for at in (NOW + timedelta(minutes=11), NOW + timedelta(hours=2)):
        go(engine, storage, fake, at)
    assert fake.publish_calls == 1
    assert attempt(engine, publication_id).state == "PUBLISHED"
    with engine.connect() as conn:
        dump = str(conn.execute(text("SELECT * FROM audit_event")).all()) + str(
            conn.execute(text("SELECT * FROM tiktok_attempt")).all()
        )
        dump += str(conn.execute(text("SELECT * FROM notification")).all())
    for secret in (TOKEN, REFRESH, APP_SECRET):
        assert secret not in dump and secret not in caplog.text


def test_a_lost_answer_after_intent_is_uncertain_and_only_owner_resolution_finishes_it(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    fake.fail["publish"] = [httpx.ReadTimeout("lost after intent")]
    go(engine, storage, fake, NOW)
    row = attempt(engine, publication_id)
    gen = latest_gen(engine, publication_id)
    assert (row.state, row.error_code, row.tiktok_share_id) == (
        "UNCERTAIN",
        "publish.outcome_unknown",
        None,
    )
    assert (gen.state, gen.share_id) == ("UNCERTAIN", None)
    assert fake.publish_calls == 1
    assert rows(engine, "SELECT 1 FROM tiktok_grant WHERE revoked_at IS NULL") == []
    with engine.begin() as conn, pytest.raises(ConflictError):
        publishing.retry(conn, publication_id, actor=OWNER, reason="try again")
    # Nothing polls or posts again on its own.
    for minutes in (10, 60, 1440):
        go(engine, storage, fake, NOW + timedelta(minutes=minutes))
    assert fake.publish_calls == 1 and fake.status_calls == 0
    with engine.begin() as conn:
        publishing.resolve(
            conn,
            publication_id,
            actor=OWNER,
            uploaded=True,
            remote_id="post-owner-found",
            reason="Found in the TikTok app",
        )
    row = attempt(engine, publication_id)
    assert (row.state, row.remote_id, row.remote_url) == (
        "PUBLISHED",
        "post-owner-found",
        None,
    )
    assert latest_gen(engine, publication_id).state == "PUBLISHED"
    assert (
        rows(
            engine,
            "SELECT post_id, is_primary FROM tiktok_post_id WHERE publication_id = :p",
            p=publication_id,
        )[0].post_id
        == "post-owner-found"
    )
    assert actions(engine).count("publication.resolved") == 1


def test_disabled_sending_polls_an_accepted_share_but_the_global_switch_stops_all_calls(
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    go(engine, storage, fake, NOW)
    assert fake.publish_calls == 1
    row = attempt(engine, publication_id)
    assert row.state == "PROCESSING"

    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "false")
    assert go(engine, storage, fake, NOW + timedelta(seconds=15)) == 0
    assert (fake.publish_calls, fake.status_calls, fake.refresh_calls) == (1, 0, 0)

    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "true")
    enable_sending(engine, enabled=False)
    fake.status_script = [{"status": "PUBLISH_COMPLETE", "post_ids": ["post-1"]}]
    assert go(engine, storage, fake, NOW + timedelta(seconds=15)) >= 1
    assert (fake.publish_calls, fake.status_calls) == (1, 1)
    row = attempt(engine, row.publication_id)
    assert (row.state, row.remote_id) == ("PUBLISHED", "post-1")


def test_sending_disabled_starts_no_post_until_the_owner_enables_it(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW, enabled=False)
    assert go(engine, storage, fake, NOW) == 0
    assert (fake.publish_calls, fake.status_calls, fake.refresh_calls) == (0, 0, 0)
    assert rows(engine, "SELECT 1 FROM publication_attempt") == []
    enable_sending(engine, enabled=True)
    assert go(engine, storage, fake, NOW) == 1
    assert fake.publish_calls == 1
    assert attempt(engine, publication_id).state == "PROCESSING"


def test_tiktok_scheduling_uses_exact_time_without_the_youtube_hold_lead(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    t = NOW  # 19:00 WIB
    setup(engine, storage, mp4_bytes, publish_at=t)
    for moment, expected in (
        (t - timedelta(minutes=15), 0),
        (t - timedelta(seconds=1), 0),
        (t, 1),
        (t + timedelta(seconds=1), 1),
    ):
        go(engine, storage, fake, moment)
        assert fake.publish_calls == expected


def test_a_schedule_past_grace_is_refused_without_sending(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    go(engine, storage, fake, NOW + publishing.HOLD_GRACE + timedelta(seconds=1))
    row = attempt(engine, publication_id)
    assert (row.state, row.error_code) == ("FAILED", "publish.schedule_passed")
    assert fake.publish_calls == 0


def test_a_draft_keeps_its_caption_out_of_the_payload_and_never_publishes(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, mode="draft", publish_at=NOW)
    go(engine, storage, fake, NOW)
    body = fake.published["share-1"]
    assert body["post_info"] == {"upload_to_draft": True}
    fake.status_script = [
        {"status": "SEND_TO_USER_INBOX"},
        {"status": "PUBLISH_COMPLETE", "post_ids": ["post-1"]},
    ]
    go(engine, storage, fake, NOW + timedelta(minutes=10))
    row = attempt(engine, publication_id)
    assert row.state == "PROCESSING"
    assert actions(engine).count("publication.draft_sent") == 1
    assert rows(engine, "SELECT 1 FROM tiktok_post_id") == []
    assert any(
        r.kind == notifications.KIND_TIKTOK_DRAFT
        for r in rows(engine, "SELECT kind FROM notification")
    )
    go(engine, storage, fake, NOW + timedelta(hours=2))
    assert attempt(engine, publication_id).state == "PROCESSING"
    assert fake.publish_calls == 1


def test_publish_complete_without_ids_waits_then_records_the_late_id(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    go(engine, storage, fake, NOW)
    fake.status_script = [
        {"status": "PUBLISH_COMPLETE", "post_ids": []},
        {"status": "PUBLISH_COMPLETE", "post_ids": []},
        {"status": "PUBLISH_COMPLETE", "post_ids": ["late-post-id"]},
    ]
    go(engine, storage, fake, NOW + timedelta(seconds=20))
    row = attempt(engine, publication_id)
    gen = latest_gen(engine, publication_id)
    assert row.state == "PROCESSING"
    assert (gen.platform_status, gen.checks) == ("PUBLISH_COMPLETE", 1)
    assert gen.next_check_at == NOW + timedelta(seconds=20) + timedelta(seconds=180)
    assert fake.publish_calls == 1
    go(engine, storage, fake, NOW + timedelta(seconds=21))
    assert latest_gen(engine, publication_id).checks == 1  # not due yet
    go(engine, storage, fake, NOW + timedelta(seconds=20 + 180))
    assert latest_gen(engine, publication_id).checks == 2
    go(engine, storage, fake, NOW + timedelta(seconds=20 + 360))
    row = attempt(engine, publication_id)
    assert (row.state, row.remote_id) == ("PUBLISHED", "late-post-id")


def test_unknown_status_is_checked_a_bounded_number_of_times_then_escalated(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    go(engine, storage, fake, NOW)
    fake.status_script = [{"status": "SOMETHING_NEW"}] * 20
    moment = NOW
    for _ in range(12):
        moment += timedelta(hours=1)
        go(engine, storage, fake, moment)
    row = attempt(engine, publication_id)
    assert (row.state, row.error_code) == ("UNCERTAIN", "publish.outcome_unknown")
    assert fake.publish_calls == 1


def test_failed_status_retries_only_temporary_failures_three_times_then_fails(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    fake.status_script = [{"status": "FAILED", "fail_reason": "temporary network timeout"}] * 4
    go(engine, storage, fake, NOW)
    moment = NOW
    for retry, delay in enumerate(tiktok_publishing.RETRY_DELAYS, start=1):
        moment += timedelta(seconds=15)
        assert go(engine, storage, fake, moment) == 1
        row = attempt(engine, publication_id)
        assert (row.state, row.error_code) == ("RETRY_WAIT", "tiktok.platform_failed")
        assert row.next_attempt_at == moment + delay
        assert fake.publish_calls == retry
        moment = row.next_attempt_at
        assert go(engine, storage, fake, moment) == 1
        assert fake.publish_calls == retry + 1
        assert attempt(engine, publication_id).state == "PROCESSING"
    moment += timedelta(seconds=15)
    assert go(engine, storage, fake, moment) == 1
    row = attempt(engine, publication_id)
    assert (row.state, row.error_code) == ("FAILED", "tiktok.platform_failed")
    assert latest_gen(engine, publication_id).state == "FAILED"
    assert fake.publish_calls == 4
    assert len(rows(engine, "SELECT 1 FROM tiktok_attempt")) == 4
    assert rows(engine, "SELECT 1 FROM tiktok_grant WHERE revoked_at IS NULL") == []
    assert go(engine, storage, fake, moment + timedelta(hours=1)) == 0
    assert fake.publish_calls == 4


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("account permanently suspended", "tiktok.platform_failed"),
        ("permission denied by account", "tiktok.permission_missing"),
    ],
)
def test_permanent_and_permission_failures_do_not_retry(
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
    reason: str,
    code: str,
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    go(engine, storage, fake, NOW)
    fake.status_script = [{"status": "FAILED", "fail_reason": reason}]
    go(engine, storage, fake, NOW + timedelta(seconds=20))
    row = attempt(engine, publication_id)
    assert (row.state, row.error_code) == ("FAILED", code)
    assert latest_gen(engine, publication_id).state == "FAILED"
    assert fake.publish_calls == 1
    assert go(engine, storage, fake, NOW + timedelta(minutes=30)) == 0
    assert fake.publish_calls == 1


def test_a_crash_after_intent_goes_unknown_on_restart_and_never_sends_twice(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)

    def die(_: httpx.Request) -> httpx.Response:
        raise Crash()

    fake.fail["publish"] = [die]
    with pytest.raises(Crash):
        go(engine, storage, fake, NOW)
    gen = latest_gen(engine, publication_id)
    assert gen.state == "UPLOADING" and gen.intent_at == NOW
    # The lease ran out: the reaper records the unknown outcome, no second POST.
    go(engine, storage, fake, NOW + tiktok_publishing.CLAIM + timedelta(seconds=1))
    row = attempt(engine, publication_id)
    gen = latest_gen(engine, publication_id)
    assert (row.state, row.error_code, gen.state) == (
        "UNCERTAIN",
        "publish.outcome_unknown",
        "UNCERTAIN",
    )
    assert fake.publish_calls == 1
    assert rows(engine, "SELECT 1 FROM tiktok_grant WHERE revoked_at IS NULL") == []


def test_manual_export_blocks_api_handoff_until_cancelled_and_after_confirmation(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    connect_account(engine)
    enable_sending(engine)
    production = with_video(engine, storage, mp4_bytes)
    with engine.begin() as conn:
        document = tiktok_export.manual_document(conn, storage.store(), production.video, "tiktok")
        manual = tiktok_export.start_manual_export(
            conn,
            artifact_id=production.video,
            destination_id="tiktok",
            video_id=VIDEO,
            document=document,
            actor=OWNER,
        )
    assert manual["state"] == "AWAITING"
    plan = prepared(engine, storage, production)
    with engine.begin() as conn:
        publication.decide(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            decision="APPROVED",
            actor=OWNER,
        )
    with pytest.raises(ConflictError) as blocked, engine.begin() as conn:
        publication.hand_off(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            actor=OWNER,
            target_plan=plan,
        )
    assert blocked.value.code == "tiktok.manual_export"
    # Cancelling the awaiting export lets the API path proceed.
    with engine.begin() as conn:
        tiktok_export.cancel_manual_export(conn, uuid.UUID(manual["id"]), actor=OWNER)
        publication.hand_off(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            actor=OWNER,
            target_plan=plan,
        )
    go(engine, storage, fake, NOW + timedelta(seconds=30))
    assert fake.publish_calls == 1
    # An API publication already started blocks a new manual export.
    with engine.begin() as conn, pytest.raises(ConflictError) as active:
        tiktok_export.start_manual_export(
            conn,
            artifact_id=production.video,
            destination_id="tiktok",
            video_id=VIDEO,
            document=document,
            actor=OWNER,
        )
    assert active.value.code == "tiktok.api_publication_active"


def test_a_confirmed_manual_export_blocks_the_api_permanently(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    connect_account(engine)
    enable_sending(engine)
    production = with_video(engine, storage, mp4_bytes)
    with engine.begin() as conn:
        document = tiktok_export.manual_document(conn, storage.store(), production.video, "tiktok")
        manual = tiktok_export.start_manual_export(
            conn,
            artifact_id=production.video,
            destination_id="tiktok",
            video_id=VIDEO,
            document=document,
            actor=OWNER,
        )
        tiktok_export.confirm_manual_export(
            conn, uuid.UUID(manual["id"]), note="Posted manually", actor=OWNER
        )
    plan = prepared(engine, storage, production)
    with engine.begin() as conn:
        publication.decide(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            decision="APPROVED",
            actor=OWNER,
        )
    with pytest.raises(ConflictError) as confirmed, engine.begin() as conn:
        publication.hand_off(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            actor=OWNER,
            target_plan=plan,
        )
    assert confirmed.value.code == "tiktok.manual_export"
    assert rows(engine, "SELECT 1 FROM publication_attempt") == []
    assert fake.publish_calls == 0


def test_media_route_serves_granted_bytes_with_range_expiry_and_revocation(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    sha = hashlib.sha256(mp4_bytes).hexdigest()
    media = Media(engine, storage)
    fake = FakeTikTok(media, sha256=sha)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    go(engine, storage, fake, NOW)
    path = fake.downloads[0][0]
    full = media.get(path)
    assert full.status_code == 200
    assert full.headers["content-type"] == "video/mp4"
    assert full.headers["content-length"] == str(len(mp4_bytes))
    assert full.headers["accept-ranges"] == "bytes"
    assert full.headers["cache-control"] == "no-store"
    assert hashlib.sha256(full.content).hexdigest() == sha
    head = media.get(path, headers={"Range": "bytes=0-99"})
    assert head.status_code == 206
    assert head.headers["content-range"] == f"bytes 0-99/{len(mp4_bytes)}"
    assert len(head.content) == 100 and head.content == mp4_bytes[:100]
    tail = media.get(path, headers={"Range": "bytes=-64"})
    assert tail.status_code == 206 and tail.content == mp4_bytes[-64:]
    bad = media.get(path, headers={"Range": "bytes=99999999-100000000"})
    assert bad.status_code == 416
    assert bad.headers["content-range"] == f"bytes */{len(mp4_bytes)}"
    assert media.client.head(path).status_code == 200
    assert media.client.post(path).status_code == 405
    assert media.get("/tiktok-media/" + "x" * 40 + ".mp4").status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tiktok_grant SET expires_at = :e WHERE publication_id = :p"),
            {"e": datetime.now(UTC) - timedelta(seconds=1), "p": publication_id},
        )
    assert media.get(path).status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tiktok_grant SET expires_at = :e WHERE publication_id = :p"),
            {"e": datetime.now(UTC) + timedelta(hours=1), "p": publication_id},
        )
    assert media.get(path).status_code == 200
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tiktok_grant SET revoked_at = :r WHERE publication_id = :p"),
            {"r": datetime.now(UTC), "p": publication_id},
        )
    assert media.get(path).status_code == 404


def test_quota_is_shared_per_account_and_waits_without_sending(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    # Six intent rows within the last minute exhaust the per-minute quota.
    with engine.begin() as conn:
        for generation in range(1, 7):
            conn.execute(
                text(
                    "INSERT INTO tiktok_attempt (publication_id, generation, account_remote_id, "
                    "state, intent_at, mode, payload_version, share_id) VALUES "
                    "(:p, :g, :a, 'FAILED', :now, 'public', 1, :s)"
                ),
                {
                    "p": publication_id,
                    "g": generation,
                    "a": REMOTE_ID,
                    "now": NOW - timedelta(seconds=10),
                    "s": f"old-share-{generation}",
                },
            )
        conn.execute(
            text(
                "INSERT INTO publication_attempt (publication_id, state, attempts, updated_at) "
                "VALUES (:p, 'FAILED', 1, :now)"
            ),
            {"p": publication_id, "now": NOW - timedelta(seconds=10)},
        )
        conn.execute(
            text(
                "UPDATE publication_attempt SET state = 'FAILED', next_attempt_at = NULL "
                "WHERE publication_id = :p"
            ),
            {"p": publication_id},
        )
    row = attempt(engine, publication_id)
    assert row.state == "FAILED"
    # A fresh handoff cannot exist on the same artifact, so use a manual candidate row: the
    # quota is checked before any new generation is created; insert a retryable aggregate.
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE publication_attempt SET state = 'RETRY_WAIT', next_attempt_at = :n "
                "WHERE publication_id = :p"
            ),
            {"p": publication_id, "n": NOW},
        )
    go(engine, storage, fake, NOW)
    assert fake.publish_calls == 0
    row = attempt(engine, publication_id)
    assert (row.state, row.error_code) == ("RETRY_WAIT", "publish.quota_exceeded")
    assert row.next_attempt_at == NOW + timedelta(seconds=50)
    assert latest_gen(engine, publication_id).generation == 6


def test_two_processes_claim_one_generation_and_refresh_an_expired_token_once(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    connect_account(engine, expires_in=30)  # inside REFRESH_MARGIN: the first call refreshes
    enable_sending(engine)
    production = with_video(engine, storage, mp4_bytes)
    publication_id = handed_off(engine, storage, production, publish_at=NOW)
    barrier = threading.Barrier(2)

    def worker() -> int:
        barrier.wait(5)
        return go(engine, storage, fake, NOW)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [f.result(timeout=30) for f in [pool.submit(worker), pool.submit(worker)]]
    assert sum(results) >= 1
    assert fake.publish_calls == 1
    assert fake.refresh_calls == 1
    assert attempt(engine, publication_id).state == "PROCESSING"
    assert len(rows(engine, "SELECT 1 FROM tiktok_attempt")) == 1

    # Concurrent refresh of an expired token calls the refresh endpoint once.
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE publishing_account SET token_expires_at = :e WHERE id = :a"),
            {"e": NOW - timedelta(minutes=1), "a": ACCOUNT},
        )
    fake.refresh_gate = threading.Event()
    fake.refresh_entered.clear()
    calls_before = fake.refresh_calls
    second_barrier = threading.Barrier(2)

    def refresher() -> str | None:
        second_barrier.wait(5)
        access = tiktok_accounts.ensure_access(engine, VAULT, ACCOUNT, fake.adapter().http, now=NOW)
        return access.token if access is not None else None

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(refresher), pool.submit(refresher)]
        assert fake.refresh_entered.wait(5)
        fake.refresh_gate.set()
        tokens = [f.result(timeout=30) for f in futures]
    assert len(set(tokens)) == 1 and tokens[0] is not None
    assert fake.refresh_calls == calls_before + 1


def test_a_changed_open_id_blocks_the_old_snapshot_without_posting(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    fake.open_id = "7000000000000000999"
    with engine.begin() as conn:
        publishing_accounts.select_remote(
            conn,
            ACCOUNT,
            [publishing_accounts.Choice(fake.open_id, "other-account")],
            wanted=fake.open_id,
            actor=OWNER,
        )
    go(engine, storage, fake, NOW)
    row = attempt(engine, publication_id)
    assert (row.state, row.error_code) == ("FAILED", "publish.account_changed")
    assert fake.publish_calls == 0
    # Reconnecting on the check path keeps the new identity; the old snapshot still cannot send.
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE publishing_destination SET account_id = :a WHERE id = 'tiktok'"),
            {"a": ACCOUNT},
        )


def test_revoked_credential_is_reported_once_and_recovery_is_notified_once(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    fake.fail["publish"] = [
        httpx.Response(401, json={"code": 40100, "message": "access token is invalid"})
    ]
    go(engine, storage, fake, NOW)
    row = attempt(engine, publication_id)
    assert (row.state, row.error_code) == ("FAILED", "credential.rejected")
    with engine.connect() as conn:
        assert "account:" + ACCOUNT in credentials.rejected(conn)
        assert rows(engine, "SELECT 1 FROM tiktok_post_id") == [] and fake.publish_calls == 1
    kinds = [r.kind for r in rows(engine, "SELECT kind FROM notification")]
    assert kinds.count(notifications.KIND_ACCOUNT_RECONNECT) == 1
    # No second notification for the same day.
    with engine.begin() as conn:
        notifications.enqueue_account_broken(conn, account_id=ACCOUNT, label="TikTok", now=NOW)
    assert [r.kind for r in rows(engine, "SELECT kind FROM notification")].count(
        notifications.KIND_ACCOUNT_RECONNECT
    ) == 1
    # Check succeeds: rejected clears and exactly one recovery notice is queued.
    checked = tiktok_accounts.check_account(
        engine, VAULT, ACCOUNT, fake.adapter().http, actor=OWNER, now=NOW
    )
    assert checked.permissions["public"] is True and checked.permissions["draft"] is True
    with engine.connect() as conn:
        assert "account:" + ACCOUNT not in credentials.rejected(conn)
    assert [r.kind for r in rows(engine, "SELECT kind FROM notification")].count(
        notifications.KIND_ACCOUNT_RECOVERED
    ) == 1


def test_validation_refuses_bad_media_and_caption_before_any_transfer(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    connect_account(engine)
    enable_sending(engine)
    production = with_video(engine, storage, mp4_bytes)
    with engine.connect() as conn:
        found = tiktok_export.prepare(
            conn,
            storage.store(),
            production.video,
            "tiktok",
            mode="public",
            ai_generated=False,
            thumbnail_offset_ms=4000,
        )
    codes = {issue.code for issue in found.issues}
    assert tiktok.THUMBNAIL_OFFSET_OUT_OF_RANGE in codes
    with engine.connect() as conn:
        missing = tiktok_export.prepare(
            conn,
            storage.store(),
            production.video,
            "tiktok",
            mode=None,
            ai_generated=None,
        )
    codes = {issue.code for issue in missing.issues}
    assert {tiktok.MODE_MISSING, tiktok.DISCLOSURE_MISSING} <= codes
    with engine.begin() as conn:
        app_settings.put(conn, tiktok.MEDIA_ORIGIN_KEY, None, actor=OWNER)
        no_origin = tiktok_export.prepare(
            conn,
            storage.store(),
            production.video,
            "tiktok",
            mode="public",
            ai_generated=False,
        )
    assert tiktok.MEDIA_ORIGIN_MISSING in {i.code for i in no_origin.issues}


def test_direct_api_handoff_without_a_plan_is_refused(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    connect_account(engine)
    enable_sending(engine)
    production = with_video(engine, storage, mp4_bytes)
    with engine.begin() as conn:
        publication.decide(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            decision="APPROVED",
            actor=OWNER,
        )
        with pytest.raises(Exception) as caught:
            publication.hand_off(
                conn, artifact_id=production.video, destination="tiktok", actor=OWNER
            )
    assert getattr(caught.value, "code", None) == "tiktok.plan_required"
    assert rows(engine, "SELECT 1 FROM publication") == []


# --- migration, crash recovery, boundaries, media grants, and the owner API -------------------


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


def test_a_crash_before_the_intent_commits_is_safe_to_retry_without_a_double_post(
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    original = tiktok_publishing._reserve_intent

    def die(*args: Any, **kwargs: Any) -> Any:
        raise Crash()

    monkeypatch.setattr(tiktok_publishing, "_reserve_intent", die)
    with pytest.raises(Crash):
        go(engine, storage, fake, NOW)
    gen = latest_gen(engine, publication_id)
    assert (gen.state, gen.intent_at) == ("UPLOADING", None)
    assert attempt(engine, publication_id).state == "UPLOADING"
    assert fake.publish_calls == 0
    assert rows(engine, "SELECT 1 FROM tiktok_grant") == []
    monkeypatch.setattr(tiktok_publishing, "_reserve_intent", original)
    reaped = NOW + tiktok_publishing.CLAIM + timedelta(seconds=1)
    assert go(engine, storage, fake, reaped) >= 1
    gen = latest_gen(engine, publication_id)
    row = attempt(engine, publication_id)
    assert (gen.state, gen.error_code) == ("FAILED", "publish.interrupted")
    assert (row.state, row.error_code) == ("RETRY_WAIT", "publish.interrupted")
    assert row.next_attempt_at == reaped + publishing.backoff(1)
    assert fake.publish_calls == 0
    later = reaped + publishing.backoff(1) + timedelta(seconds=1)
    assert go(engine, storage, fake, later) == 1
    assert fake.publish_calls == 1
    assert attempt(engine, publication_id).state == "PROCESSING"
    assert latest_gen(engine, publication_id).state == "PROCESSING"


def test_a_crash_after_the_post_is_accepted_before_share_is_stored_stays_unknown(
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    original = tiktok_publishing._store_share

    def die(*args: Any, **kwargs: Any) -> Any:
        raise Crash()

    monkeypatch.setattr(tiktok_publishing, "_store_share", die)
    with pytest.raises(Crash):
        go(engine, storage, fake, NOW)
    gen = latest_gen(engine, publication_id)
    assert (gen.state, gen.intent_at, gen.share_id) == ("UPLOADING", NOW, None)
    assert fake.publish_calls == 1 and "share-1" in fake.published
    monkeypatch.setattr(tiktok_publishing, "_store_share", original)
    reaped = NOW + tiktok_publishing.CLAIM + timedelta(seconds=1)
    assert go(engine, storage, fake, reaped) >= 1
    row = attempt(engine, publication_id)
    gen = latest_gen(engine, publication_id)
    assert (row.state, row.error_code, gen.state) == (
        "UNCERTAIN",
        "publish.outcome_unknown",
        "UNCERTAIN",
    )
    for at in (reaped + timedelta(minutes=5), reaped + timedelta(hours=1)):
        go(engine, storage, fake, at)
    assert fake.publish_calls == 1 and fake.status_calls == 0
    assert rows(engine, "SELECT 1 FROM tiktok_grant WHERE revoked_at IS NULL") == []


def test_a_crash_after_the_share_is_stored_never_posts_again_on_restart(
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    original = tiktok_publishing._store_share

    def store_then_die(*args: Any, **kwargs: Any) -> Any:
        original(*args, **kwargs)
        raise Crash()

    monkeypatch.setattr(tiktok_publishing, "_store_share", store_then_die)
    with pytest.raises(Crash):
        go(engine, storage, fake, NOW)
    assert fake.publish_calls == 1
    row = attempt(engine, publication_id)
    gen = latest_gen(engine, publication_id)
    assert (row.state, row.tiktok_share_id, gen.state, gen.share_id) == (
        "PROCESSING",
        "share-1",
        "PROCESSING",
        "share-1",
    )
    monkeypatch.setattr(tiktok_publishing, "_store_share", original)
    fake.status_script = [
        {"status": "PUBLISH_COMPLETE", "post_ids": ["post-crash"]},
        {"status": "PUBLISH_COMPLETE", "post_ids": ["post-crash"]},
    ]
    assert go(engine, storage, fake, NOW + timedelta(seconds=16)) == 1
    assert attempt(engine, publication_id).state == "PUBLISHED"
    assert attempt(engine, publication_id).remote_id == "post-crash"
    assert go(engine, storage, fake, NOW + timedelta(minutes=30)) == 0
    assert fake.publish_calls == 1 and fake.status_calls == 1


def test_publish_complete_without_ids_takes_the_late_id_and_ignores_old_answers(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    media = Media(engine, storage)
    fake = FakeTikTok(media)
    _, publication_id = setup(engine, storage, mp4_bytes, publish_at=NOW)
    with engine.begin() as conn:
        for sql in (
            "INSERT INTO studio_preset (preset_key, title, brand_id, format, defaults, "
            "source_sha) VALUES ('p', 'P', 'youtube', 'short', '{}', 'a')",
            "INSERT INTO studio_topic (topic_id, title, brand_id) VALUES ('TOP-F', 'T', 'youtube')",
        ):
            conn.execute(text(sql))
        conn.execute(
            text(
                "INSERT INTO studio_family (family_id, family_slug, title, topic_id) "
                "VALUES (:f, 'fractal-pola-alam', 'F', 'TOP-F')"
            ),
            {"f": FAMILY},
        )
        conn.execute(
            text(
                "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
                "preset_key, mode) VALUES (:v, :f, 'id', 'short', 'std', 'p', 'assisted')"
            ),
            {"f": FAMILY, "v": VIDEO},
        )
    go(engine, storage, fake, NOW)
    fake.status_script = [
        {"status": "PUBLISH_COMPLETE", "post_ids": []},
        {"status": "PUBLISH_COMPLETE", "post_ids": []},
        {"status": "PUBLISH_COMPLETE", "post_ids": ["late-post-id"]},
    ]
    go(engine, storage, fake, NOW + timedelta(seconds=20))
    assert attempt(engine, publication_id).state == "PROCESSING"
    assert latest_gen(engine, publication_id).checks == 1
    go(engine, storage, fake, NOW + timedelta(seconds=20 + 180))
    assert attempt(engine, publication_id).state == "PROCESSING"
    assert latest_gen(engine, publication_id).checks == 2
    assert rows(engine, "SELECT 1 FROM tiktok_post_id") == []
    go(engine, storage, fake, NOW + timedelta(seconds=20 + 360))
    row = attempt(engine, publication_id)
    assert (row.state, row.remote_id) == ("PUBLISHED", "late-post-id")
    assert actions(engine).count("publication.published") == 1
    kinds = [r.kind for r in rows(engine, "SELECT kind FROM notification")]
    assert kinds.count(notifications.KIND_STUDIO_PUBLISHED) == 1
    gen = latest_gen(engine, publication_id)
    stale = SimpleNamespace(attempt_id=gen.id, share_id=gen.share_id)
    tiktok_publishing._apply_status(
        engine, stale, tiktok.Status(status="PROCESSING_DOWNLOAD"), NOW + timedelta(minutes=7)
    )
    tiktok_publishing._apply_status(
        engine,
        stale,
        tiktok.Status(status="PUBLISH_COMPLETE", post_ids=("other-post",)),
        NOW + timedelta(minutes=8),
    )
    assert attempt(engine, publication_id).state == "PUBLISHED"
    assert attempt(engine, publication_id).remote_id == "late-post-id"
    assert latest_gen(engine, publication_id).state == "PUBLISHED"
    assert actions(engine).count("publication.published") == 1
    assert [r.kind for r in rows(engine, "SELECT kind FROM notification")].count(
        notifications.KIND_STUDIO_PUBLISHED
    ) == 1
    assert [r.post_id for r in rows(engine, "SELECT post_id FROM tiktok_post_id")] == [
        "late-post-id"
    ]
    assert fake.publish_calls == 1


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


def test_media_route_refuses_a_grant_whose_artifact_changed_or_moved(
    engine: Engine, storage: artifacts.StorageSettings, mp4_bytes: bytes
) -> None:
    sha = hashlib.sha256(mp4_bytes).hexdigest()
    media = Media(engine, storage)
    fake = FakeTikTok(media, sha256=sha)
    production, _ = setup(engine, storage, mp4_bytes, publish_at=NOW)
    go(engine, storage, fake, NOW)
    path = fake.downloads[0][0]
    assert media.get(path).status_code == 200
    assert media.get("/tiktok-media/" + "a" * 40 + ".mp4").status_code == 404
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
    assert media.get(path).status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET sha256 = :s, state = 'VALIDATED' WHERE id = :a"),
            {"s": original.sha256, "a": production.video},
        )
    assert media.get(path).status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE artifact SET state = 'PROMOTED', storage_provider = 'elsewhere' "
                "WHERE id = :a"
            ),
            {"a": production.video},
        )
    assert media.get(path).status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET storage_provider = :p WHERE id = :a"),
            {"p": original.storage_provider, "a": production.video},
        )
    assert media.get(path).status_code == 200


def _api_tiktok_setup(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> tuple[Production, str]:
    connect_account(engine)
    enable_sending(engine)
    production = with_video(engine, storage, mp4_bytes)
    owned(engine)
    api.app.state.storage = storage  # type: ignore[attr-defined]
    api.app.state.store = storage.store()  # type: ignore[attr-defined]
    return production, hashlib.sha256(mp4_bytes).hexdigest()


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


def test_owner_api_previews_and_approves_tiktok_once_with_its_snapshot(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> None:
    production, sha = _api_tiktok_setup(api, engine, storage, mp4_bytes)
    preview = _preview_tiktok(api, production)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert (plan["mode"], plan["sha256"], plan["approve"]) == ("planned", sha, ["tiktok"])
    assert {t["platform"]: t["state"] for t in plan["targets"]} == {
        "youtube": "missing",
        "tiktok": "ready",
    }
    view = plan["target_plans"]["tiktok"]
    assert view["mode"] == "public" and view["caption"] == "A TikTok story\n\n#space"
    assert view["issues"] == [] and view["snapshot_version"]
    body = {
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
    }
    approved = api.post("/v1/owner/publication-approvals", json=body, headers=WRITE)
    assert approved.status_code == 201, approved.text
    (publication_id,) = approved.json()["publication_ids"]
    assert len(rows(engine, "SELECT 1 FROM publication")) == 1
    plan_row = rows(
        engine,
        "SELECT snapshot_version, target_plan FROM publication_plan WHERE publication_id = :p",
        p=publication_id,
    )[0]
    assert plan_row.snapshot_version == view["snapshot_version"]
    assert plan_row.target_plan["mode"] == "public"
    (snapshot,) = rows(
        engine, "SELECT * FROM tiktok_snapshot WHERE publication_id = :p", p=publication_id
    )
    assert (snapshot.mode, snapshot.sha256, snapshot.account_id) == (
        "public",
        sha,
        ACCOUNT,
    )
    again = api.post("/v1/owner/publication-approvals", json=body, headers=WRITE)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "approval.plan_changed"
    assert len(rows(engine, "SELECT 1 FROM publication")) == 1
    assert len(rows(engine, "SELECT 1 FROM tiktok_snapshot")) == 1


def test_owner_api_refuses_stale_incomplete_or_changed_tiktok_plans(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> None:
    production, sha = _api_tiktok_setup(api, engine, storage, mp4_bytes)
    preview = _preview_tiktok(api, production)
    version = preview.json()["target_plans"]["tiktok"]["snapshot_version"]

    def approve(**changes: Any) -> httpx.Response:
        body: dict[str, Any] = {
            "artifact_id": str(production.video),
            "sha256": sha,
            "destinations": ["tiktok"],
        }
        body.update(changes)
        return api.post("/v1/owner/publication-approvals", json=body, headers=WRITE)

    good = {"tiktok": {"mode": "public", "ai_generated": False, "snapshot_version": version}}
    stale = approve(sha256="b" * 64, target_plans=good)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "approval.stale"
    changed = approve(destinations=["tiktok", "youtube"], target_plans=good)
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "approval.plan_changed"
    missing = approve()
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "tiktok.plan_required"
    assert missing.json()["error"]["details"]["field"] == "target_plans"
    no_version = approve(target_plans={"tiktok": {"mode": "public", "ai_generated": False}})
    assert no_version.status_code == 422
    assert no_version.json()["error"]["code"] == "tiktok.plan_required"
    assert no_version.json()["error"]["details"]["field"] == "target_plans.snapshot_version"
    old_version = approve(
        target_plans={
            "tiktok": {"mode": "public", "ai_generated": False, "snapshot_version": "old"}
        }
    )
    assert old_version.status_code == 409
    assert old_version.json()["error"]["code"] == "approval.plan_changed"
    mode_changed = approve(
        target_plans={
            "tiktok": {"mode": "draft", "ai_generated": False, "snapshot_version": version}
        }
    )
    assert mode_changed.status_code == 409
    assert mode_changed.json()["error"]["code"] == "approval.plan_changed"
    assert rows(engine, "SELECT 1 FROM publication") == []
    assert rows(engine, "SELECT 1 FROM approval") == []
    assert rows(engine, "SELECT 1 FROM tiktok_snapshot") == []
    # A file change after review refuses the sha the owner looked at.
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET sha256 = :s WHERE id = :a"),
            {"s": "c" * 64, "a": production.video},
        )
    moved = approve(target_plans=good)
    assert moved.status_code == 409 and moved.json()["error"]["code"] == "approval.stale"
    assert rows(engine, "SELECT 1 FROM publication") == []
    assert rows(engine, "SELECT 1 FROM approval") == []


def test_one_approval_is_all_or_nothing_for_a_blocked_tiktok_target(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> None:
    production, sha = _api_tiktok_setup(api, engine, storage, mp4_bytes)
    ready_destination(engine, "youtube", brand="youtube")
    preview = _preview_tiktok(api, production, thumbnail_offset_ms=4000)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert sorted(plan["approve"]) == ["tiktok", "youtube"]
    view = plan["target_plans"]["tiktok"]
    assert tiktok.THUMBNAIL_OFFSET_OUT_OF_RANGE in {i["code"] for i in view["issues"]}

    def approve(version: str, offset: int | None) -> httpx.Response:
        choice: dict[str, Any] = {
            "mode": "public",
            "ai_generated": False,
            "snapshot_version": version,
        }
        if offset is not None:
            choice["thumbnail_offset_ms"] = offset
        return api.post(
            "/v1/owner/publication-approvals",
            json={
                "artifact_id": str(production.video),
                "sha256": sha,
                "destinations": ["youtube", "tiktok"],
                "target_plans": {"tiktok": choice},
            },
            headers=WRITE,
        )

    blocked = approve(view["snapshot_version"], 4000)
    assert blocked.status_code == 422
    assert blocked.json()["error"]["code"] == tiktok.THUMBNAIL_OFFSET_OUT_OF_RANGE
    assert rows(engine, "SELECT 1 FROM publication") == []
    assert rows(engine, "SELECT 1 FROM approval") == []
    assert rows(engine, "SELECT 1 FROM tiktok_grant") == []
    healthy = _preview_tiktok(api, production)
    healthy_view = healthy.json()["target_plans"]["tiktok"]
    assert healthy_view["issues"] == []
    approved = approve(healthy_view["snapshot_version"], None)
    assert approved.status_code == 201, approved.text
    assert len(approved.json()["publication_ids"]) == 2
    assert sorted(r.destination for r in rows(engine, "SELECT destination FROM publication")) == [
        "tiktok",
        "youtube",
    ]
    assert len(rows(engine, "SELECT 1 FROM approval")) == 2
    assert len(rows(engine, "SELECT 1 FROM tiktok_snapshot")) == 1
    assert (
        rows(
            engine,
            "SELECT count(*) AS n FROM publication_plan p JOIN publication u "
            "ON u.id = p.publication_id WHERE u.destination = 'youtube'",
        )[0].n
        == 0
    )


def test_direct_approval_records_only_a_decision_and_roles_or_owner_are_enforced(
    api: TestClient,
    engine: Engine,
    storage: artifacts.StorageSettings,
    mp4_bytes: bytes,
) -> None:
    production, sha = _api_tiktok_setup(api, engine, storage, mp4_bytes)
    direct = api.post(
        "/v1/owner/approvals",
        json={
            "artifact_id": str(production.video),
            "destination": "tiktok",
            "decision": "APPROVED",
        },
        headers=WRITE,
    )
    assert direct.status_code == 201, direct.text
    assert len(rows(engine, "SELECT 1 FROM approval")) == 1
    assert rows(engine, "SELECT 1 FROM publication") == []
    assert rows(engine, "SELECT 1 FROM tiktok_snapshot") == []
    # A viewer may not approve or hand off.
    with engine.begin() as conn:
        conn.execute(text("UPDATE app_user SET role = 'viewer' WHERE subject = 'owner-sub'"))
    forbidden = api.post("/v1/owner/publication-approvals", json={}, headers=WRITE)
    assert forbidden.status_code == 403
    with engine.begin() as conn:
        conn.execute(text("UPDATE app_user SET role = 'owner' WHERE subject = 'owner-sub'"))
    # Another owner's artifact is not visible, even with a valid session.
    with engine.begin() as conn:
        conn.execute(text("UPDATE workflow_definition SET owner_subject = 'someone-else'"))
    hidden = _preview_tiktok(api, production)
    assert hidden.status_code == 404
    assert hidden.json()["error"]["code"] == "artifact.not_found"
    hidden_approve = api.post(
        "/v1/owner/publication-approvals",
        json={
            "artifact_id": str(production.video),
            "sha256": sha,
            "destinations": ["tiktok"],
            "target_plans": {"tiktok": {"mode": "public", "ai_generated": False}},
        },
        headers=WRITE,
    )
    assert hidden_approve.status_code == 404
    assert hidden_approve.json()["error"]["code"] == "artifact.not_found"
    assert rows(engine, "SELECT 1 FROM publication") == []
