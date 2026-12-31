"""Uploading approved handoffs, the platform login, and the retry of a failed upload (issue #131)."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from execsupport import promoted_artifact
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text
from test_managed_configuration import KEY, OWNER, SECRET, _intake, add
from test_owner_api import _settings
from test_publication_gate import report, running_check

from ve_api import auth_state, owner_auth
from ve_api.app import create_app
from ve_orchestrator import app_settings, credentials, destinations, publication, publishing
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.publishing import Options, Remote, Secrets, UploadError, Video
from ve_orchestrator.vault import Vault
from ve_persistence import audit
from ve_persistence.schema import owner_session

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
VAULT = Vault(KEY)


class FakeStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.images: dict[str, Path] = {}

    def readable_path(self, key: str) -> Path:
        return self.images.get(key, self.path)


class FakeAdapter:
    """Records what it was asked and answers from a script."""

    platform = "youtube"

    def __init__(
        self,
        *outcomes: Remote | UploadError | Exception,
        thumbnails: tuple[UploadError | None, ...] = (),
    ) -> None:
        self.outcomes = list(outcomes)
        self.thumbnail_outcomes = list(thumbnails)
        self.calls: list[tuple[Video, Options, Secrets]] = []
        self.thumbnail_calls: list[tuple[str, Path, str]] = []
        self.playlist_calls: list[tuple[str, str]] = []
        self.playlist_outcomes: list[UploadError | None] = []

    def set_thumbnail(self, remote_id: str, path: Path, media_type: str, secrets: Secrets) -> None:
        self.thumbnail_calls.append((remote_id, path, media_type))
        outcome = self.thumbnail_outcomes.pop(0) if self.thumbnail_outcomes else None
        if outcome is not None:
            raise outcome

    def add_to_playlist(self, remote_id: str, playlist_id: str, secrets: Secrets) -> None:
        self.playlist_calls.append((remote_id, playlist_id))
        outcome = self.playlist_outcomes.pop(0) if self.playlist_outcomes else None
        if outcome is not None:
            raise outcome

    def upload(self, video: Video, options: Options, secrets: Secrets) -> Remote:
        self.calls.append((video, options, secrets))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def store(tmp_path: Path) -> FakeStore:
    path = tmp_path / "video.mp4"
    path.write_bytes(b"video")
    return FakeStore(path)


def instance_of(engine: Engine, production: Any) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT t.workflow_instance_id FROM artifact a "
                "JOIN task_attempt s ON s.id = a.produced_by_attempt_id "
                "JOIN task_instance t ON t.id = s.task_id WHERE a.id = :a"
            ),
            {"a": production.video},
        ).scalar_one()


def approved(
    engine: Engine,
    destination: str = "youtube-science",
    platform: str = "youtube",
    *,
    package: dict[str, Any] | None = None,
    assets: list[dict[str, Any]] | None = None,
    defaults: dict[str, Any] | None = None,
    hand_off: bool = True,
    binding: bool = False,
) -> Any:
    """An approved output, handed off unless told not to. The destination is ready."""
    production = running_check(engine)
    production.complete(report(production.video))
    if package is not None or assets is not None:
        _intake(engine, instance_of(engine, production), package or {}, assets)
    add(engine, destination, platform=platform)
    with engine.begin() as conn:
        if binding:
            conn.execute(
                text(
                    "INSERT INTO zernio_binding (destination_id, brand_id, profile_id, account_id) "
                    "VALUES (:d, 'science', :p, :a)"
                ),
                {"d": destination, "p": f"prof-{destination}", "a": f"acc-{destination}"},
            )
        destinations.change(conn, destination, actor=OWNER, enabled=True, defaults=defaults or None)
        credentials.store(conn, VAULT, f"destination:{destination}", SECRET, actor=OWNER)
        credentials.store(conn, VAULT, publishing.YOUTUBE_CLIENT_ID, "client-1", actor=OWNER)
        credentials.store(conn, VAULT, publishing.YOUTUBE_CLIENT_SECRET, "secret-1", actor=OWNER)
        publication.decide(
            conn,
            artifact_id=production.video,
            destination=destination,
            decision="APPROVED",
            actor=OWNER,
        )
        if hand_off:
            done = publication.hand_off(
                conn, artifact_id=production.video, destination=destination, actor=OWNER
            )
            production.publication_id = done.publication_id
    return production


def handoff(engine: Engine, destination: str = "youtube-science", platform: str = "youtube") -> Any:
    """An approved and handed-off output, the destination enabled with a credential on file."""
    return approved(engine, destination, platform)


def attempt(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM publication_attempt")).one_or_none()


def run(engine: Engine, adapter: FakeAdapter, store: FakeStore, at: datetime = NOW) -> int:
    return publishing.run_pass(engine, VAULT, {"youtube": adapter}, store, now=at)  # type: ignore[dict-item,arg-type]


def actions(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT action FROM audit_event ORDER BY id")).all()
    return [r.action for r in rows]


# --- the pass --------------------------------------------------------------------------------


def test_an_approved_handoff_is_uploaded_once_with_its_credentials(
    engine: Engine, store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    handoff(engine)
    adapter = FakeAdapter(Remote("vid1", "https://www.youtube.com/watch?v=vid1"))
    with monkeypatch.context() as disabled:
        disabled.setenv("VE_PUBLISHING_ENABLED", "false")
        assert run(engine, adapter, store) == 0
        assert not adapter.calls and not adapter.thumbnail_calls
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM publication_attempt")).scalar_one() == 0
    assert run(engine, adapter, store) == 1
    row = attempt(engine)
    assert (row.state, row.remote_id, row.error_code) == ("PUBLISHED", "vid1", None)
    ((video, options, secrets),) = adapter.calls
    assert video.path == store.path and video.title
    assert (options.privacy, options.category_id) == ("private", "27")
    assert (secrets.token, secrets.client_id, secrets.client_secret) == (
        SECRET,
        "client-1",
        "secret-1",
    )
    assert run(engine, adapter, store) == 0  # nothing to do the second time
    assert "publication.published" in actions(engine)


def test_nothing_in_the_audit_trail_or_the_attempt_carries_a_credential(
    engine: Engine, store: FakeStore
) -> None:
    handoff(engine)
    run(engine, FakeAdapter(Remote("vid1", "https://y/vid1")), store)
    with engine.connect() as conn:
        dump = str(conn.execute(text("SELECT * FROM audit_event")).all())
        dump += str(conn.execute(text("SELECT * FROM publication_attempt")).all())
    assert SECRET not in dump and "secret-1" not in dump


def test_the_dashboard_options_reach_the_adapter(engine: Engine, store: FakeStore) -> None:
    handoff(engine)
    with engine.begin() as conn:
        app_settings.put(conn, "publish.youtube.privacy", "unlisted", actor=OWNER)
        app_settings.put(conn, "publish.youtube.category_id", "22", actor=OWNER)
    adapter = FakeAdapter(Remote("v", "https://y/v"))
    run(engine, adapter, store)
    assert (adapter.calls[0][1].privacy, adapter.calls[0][1].category_id) == ("unlisted", "22")
    with engine.begin() as conn, pytest.raises(Exception, match="valid"):
        app_settings.put(conn, "publish.youtube.privacy", "everyone", actor=OWNER)


def test_a_failure_before_the_upload_waits_and_then_tries_again(
    engine: Engine, store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    handoff(engine)
    adapter = FakeAdapter(
        UploadError("publish.platform_unavailable", retry=True), Remote("vid2", "https://y/vid2")
    )
    run(engine, adapter, store)
    row = attempt(engine)
    assert (row.state, row.error_code, row.attempts) == (
        "RETRY_WAIT",
        "publish.platform_unavailable",
        1,
    )
    assert row.next_attempt_at == NOW + timedelta(seconds=publishing.BACKOFF_BASE_SECONDS)
    assert run(engine, adapter, store, NOW + timedelta(seconds=30)) == 0  # too early
    with monkeypatch.context() as disabled:
        disabled.setenv("VE_PUBLISHING_ENABLED", "false")
        assert run(engine, adapter, store, NOW + timedelta(seconds=61)) == 0
        assert len(adapter.calls) == 1
        assert attempt(engine).state == "RETRY_WAIT"
    assert run(engine, adapter, store, NOW + timedelta(seconds=61)) == 1
    row = attempt(engine)
    assert (row.state, row.remote_id, row.attempts) == ("PUBLISHED", "vid2", 2)


def test_a_disabled_deployment_makes_no_outbound_call_on_any_path(
    engine: Engine, store: FakeStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The switch sits before the work, not after it: queued, retried and thumbnail paths all stop."""
    thumbnail_setup(engine, store, tmp_path)
    adapter = FakeAdapter(
        UploadError("publish.rejected"),
        UploadError("publish.rejected"),
        Remote("vid", "https://y/vid"),
        thumbnails=(UploadError("publish.thumbnail_rejected"),),
    )
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "true")
    run(engine, adapter, store)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE publication_attempt SET next_attempt_at = :t, thumbnail_state = 'PENDING'"
            ),
            {"t": NOW - timedelta(minutes=5)},
        )
    sent = (list(adapter.calls), list(adapter.thumbnail_calls))
    with monkeypatch.context() as disabled:
        disabled.setenv("VE_PUBLISHING_ENABLED", "false")
        assert run(engine, adapter, store, NOW) == 0
        assert run(engine, adapter, store, NOW + timedelta(hours=1)) == 0
        assert (adapter.calls, adapter.thumbnail_calls) == sent
        with engine.begin() as conn, pytest.raises(ConflictError) as refusal:
            publishing.retry(conn, handoff_id(engine), actor=OWNER, reason="test")
        assert refusal.value.code == "publication.disabled"
        with engine.begin() as conn, pytest.raises(ConflictError) as refusal:
            publishing.retry_thumbnail(conn, handoff_id(engine), actor=OWNER, reason="test")
        assert refusal.value.code == "publication.disabled"


def test_retries_stop_after_the_limit_and_the_owner_is_told(
    engine: Engine, store: FakeStore
) -> None:
    handoff(engine)
    adapter = FakeAdapter(*[UploadError("publish.quota_exceeded", retry=True)] * 5)
    at = NOW
    for _ in range(publishing.MAX_ATTEMPTS):
        run(engine, adapter, store, at)
        at += timedelta(hours=2)
    row = attempt(engine)
    assert (row.state, row.error_code, row.attempts) == (
        "FAILED",
        "publish.quota_exceeded",
        publishing.MAX_ATTEMPTS,
    )
    with engine.connect() as conn:
        (note,) = conn.execute(text("SELECT kind, payload FROM notification")).all()
    assert note.kind == "publication.failed"
    assert note.payload["error_code"] == "publish.quota_exceeded"
    assert SECRET not in str(note.payload)


def test_an_interrupted_upload_is_not_retried_by_itself(engine: Engine, store: FakeStore) -> None:
    handoff(engine)
    adapter = FakeAdapter(UploadError("publish.upload_interrupted"))
    run(engine, adapter, store)
    assert attempt(engine).state == "UNCERTAIN"
    assert run(engine, adapter, store, NOW + timedelta(days=1)) == 0
    assert len(adapter.calls) == 1


def test_a_refused_credential_marks_the_destination_and_a_new_one_clears_it(
    engine: Engine, store: FakeStore
) -> None:
    handoff(engine)
    run(engine, FakeAdapter(UploadError("credential.rejected", rejects_credential=True)), store)
    assert attempt(engine).error_code == "credential.rejected"
    with engine.begin() as conn:
        assert destinations.get(conn, "youtube-science").readiness == "credential_rejected"
        assert "credential.rejected" in [
            r.action for r in conn.execute(text("SELECT action FROM audit_event"))
        ]
    with engine.begin() as conn:
        credentials.store(conn, VAULT, "destination:youtube-science", "new-token", actor=OWNER)
        assert destinations.get(conn, "youtube-science").readiness == "ready"


def test_a_destination_the_platform_refused_is_not_ready_for_another_approval(
    engine: Engine, store: FakeStore
) -> None:
    handoff(engine)
    run(engine, FakeAdapter(UploadError("credential.rejected", rejects_credential=True)), store)
    with engine.begin() as conn, pytest.raises(ConflictError) as caught:
        destinations.require_ready(conn, "youtube-science")
    assert caught.value.code == "destination.credential_rejected"


def test_missing_client_credentials_fail_the_upload_without_calling_the_platform(
    engine: Engine, store: FakeStore
) -> None:
    handoff(engine)
    with engine.begin() as conn:
        credentials.clear(conn, publishing.YOUTUBE_CLIENT_SECRET, actor=OWNER)
    adapter = FakeAdapter()
    run(engine, adapter, store)
    assert attempt(engine).error_code == "publish.credential_missing"
    assert adapter.calls == []


def test_an_unreadable_file_and_an_unexpected_error_get_their_own_codes(
    engine: Engine, store: FakeStore
) -> None:
    handoff(engine)
    run(engine, FakeAdapter(FileNotFoundError("gone")), store)
    assert attempt(engine).error_code == "publish.artifact_unreadable"


def test_a_platform_without_an_adapter_is_left_alone(engine: Engine, store: FakeStore) -> None:
    # A row made before the platform was withdrawn: hand_off no longer creates one.
    production = approved(engine, "tiktok-science", platform="tiktok", hand_off=False, binding=True)
    with engine.begin() as conn:
        approval = conn.execute(
            text(
                "SELECT id FROM approval WHERE artifact_id = :a "
                "AND destination = 'tiktok-science' ORDER BY id DESC LIMIT 1"
            ),
            {"a": production.video},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO publication (approval_id, artifact_id, destination, created_by) "
                "VALUES (:a, :v, 'tiktok-science', 'someone')"
            ),
            {"a": approval, "v": production.video},
        )
    adapter = FakeAdapter()
    assert run(engine, adapter, store) == 0
    assert attempt(engine) is None


def test_without_a_key_nothing_is_uploaded(engine: Engine, store: FakeStore) -> None:
    handoff(engine)
    adapter = FakeAdapter()
    assert publishing.run_pass(engine, None, {"youtube": adapter}, store, now=NOW) == 0  # type: ignore[dict-item,arg-type]
    assert adapter.calls == [] and attempt(engine) is None


def test_an_upload_that_never_reported_back_is_taken_as_lost(
    engine: Engine, store: FakeStore
) -> None:
    production = handoff(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publication_attempt (publication_id, state, updated_at) "
                "VALUES (:p, 'UPLOADING', :t)"
            ),
            {"p": production.publication_id, "t": NOW - timedelta(days=1)},
        )
    adapter = FakeAdapter()
    run(engine, adapter, store)
    row = attempt(engine)
    assert (row.state, row.error_code) == ("UNCERTAIN", "publish.upload_interrupted")
    assert adapter.calls == []


def test_the_database_refuses_a_published_attempt_without_a_video_id(engine: Engine) -> None:
    production = handoff(engine)
    with engine.begin() as conn, pytest.raises(Exception, match="remote_id_iff_published"):
        conn.execute(
            text(
                "INSERT INTO publication_attempt (publication_id, state) VALUES (:p, 'PUBLISHED')"
            ),
            {"p": production.publication_id},
        )


def test_a_failed_thumbnail_is_notified_apart_and_the_owner_may_try_it_again(
    engine: Engine, store: FakeStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    thumbnail_setup(engine, store, tmp_path)
    adapter = FakeAdapter(
        Remote("vid1", "https://y/vid1"),
        thumbnails=(
            UploadError("publish.thumbnail_forbidden"),
            UploadError("publish.thumbnail_forbidden"),
            None,
        ),
    )
    run(engine, adapter, store)
    published = handoff_id(engine)
    with monkeypatch.context() as disabled:
        disabled.setenv("VE_PUBLISHING_ENABLED", "false")
        with engine.begin() as conn, pytest.raises(ConflictError) as refusal:
            publishing.retry_thumbnail(conn, published, actor=OWNER, reason="test")
        assert refusal.value.code == "publication.disabled"
    with engine.begin() as conn:
        publishing.retry_thumbnail(conn, published, actor=OWNER, reason="verified the channel")
    assert attempt(engine).thumbnail_state == "PENDING"
    later = datetime.now(UTC) + timedelta(seconds=5)
    with monkeypatch.context() as disabled:
        disabled.setenv("VE_PUBLISHING_ENABLED", "false")
        assert run(engine, adapter, store, later) == 0
        assert attempt(engine).thumbnail_state == "PENDING"
        assert len(adapter.thumbnail_calls) == 1
    run(engine, adapter, store, later)
    with engine.begin() as conn:
        publishing.retry_thumbnail(conn, published, actor=OWNER, reason="again")
    run(engine, adapter, store, later + timedelta(minutes=1))
    row = attempt(engine)
    assert (row.state, row.thumbnail_state, row.thumbnail_error) == ("PUBLISHED", "SET", None)
    with engine.connect() as conn:
        kinds = conn.execute(text("SELECT kind FROM notification ORDER BY id")).scalars().all()
        reasons = (
            conn.execute(
                text(
                    "SELECT reason FROM audit_event "
                    "WHERE action = 'publication.thumbnail_retried' ORDER BY id"
                )
            )
            .scalars()
            .all()
        )
    # Each final failure is its own message, although both ran out at the same attempt count.
    assert kinds == ["publication.thumbnail_failed", "publication.thumbnail_failed"]
    assert reasons == ["verified the channel", "again"]
    with engine.begin() as conn, pytest.raises(ConflictError):
        publishing.retry_thumbnail(conn, published, actor=OWNER, reason="x")


def test_an_upload_that_fails_again_after_each_retry_is_notified_each_time(
    engine: Engine, store: FakeStore
) -> None:
    production = handoff(engine)
    adapter = FakeAdapter(*[UploadError("publish.rejected")] * 3)
    run(engine, adapter, store)
    for minute in (1, 2):
        with engine.begin() as conn:
            publishing.retry(conn, production.publication_id, actor=OWNER, reason="again")
        run(engine, adapter, store, datetime.now(UTC) + timedelta(minutes=minute))
    with engine.connect() as conn:
        sent = conn.execute(
            text("SELECT count(*) FROM notification WHERE kind = 'publication.failed'")
        ).scalar_one()
    assert sent == 3


def test_the_owner_may_retry_only_a_failed_upload_and_it_is_audited(
    engine: Engine, store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    production = handoff(engine)
    adapter = FakeAdapter(UploadError("publish.rejected"), Remote("v", "https://y/v"))
    with engine.begin() as conn, pytest.raises(NotFoundError):
        publishing.retry(conn, production.publication_id, actor=OWNER, reason="x")
    run(engine, adapter, store)
    with monkeypatch.context() as disabled:
        disabled.setenv("VE_PUBLISHING_ENABLED", "false")
        with engine.begin() as conn, pytest.raises(ConflictError) as refusal:
            publishing.retry(conn, production.publication_id, actor=OWNER, reason="test")
        assert refusal.value.code == "publication.disabled"
    with engine.begin() as conn:
        publishing.retry(conn, production.publication_id, actor=OWNER, reason="checked the channel")
    assert attempt(engine).state == "RETRY_WAIT"
    with engine.connect() as conn:
        event = conn.execute(
            text("SELECT reason FROM audit_event WHERE action = 'publication.retried'")
        ).scalar_one()
    assert event == "checked the channel"
    assert run(engine, adapter, store, datetime.now(UTC) + timedelta(seconds=5)) == 1
    assert attempt(engine).state == "PUBLISHED"
    with engine.begin() as conn, pytest.raises(ConflictError) as caught:
        publishing.retry(conn, production.publication_id, actor=OWNER, reason="again")
    assert caught.value.code == "publication.not_failed"


# --- the owner API ---------------------------------------------------------------------------

ORIGIN = "https://video.example"
SESSION, CSRF = "publishing-session", "publishing-csrf"
REMOTE = {"x-ve-remote-access": "required"}
WRITE = {"Origin": ORIGIN, "X-CSRF-Token": CSRF, **REMOTE}


@pytest.fixture
def api(
    fresh_database_url: str, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """The owner API reached from the public address. Cloudflare Access is covered elsewhere."""
    monkeypatch.setattr(owner_auth, "_require_remote_access", lambda *args, **kwargs: None)
    with engine.begin() as conn:
        conn.execute(
            owner_session.insert().values(
                token_sha256=hashlib.sha256(SESSION.encode()).hexdigest(),
                csrf_sha256=hashlib.sha256(CSRF.encode()).hexdigest(),
                subject="owner-sub",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
    settings = _settings(fresh_database_url).model_copy(update={"credential_key": KEY})
    app = create_app(settings, StorageSettings(dir=tmp_path / "store"))
    with TestClient(app, base_url=ORIGIN) as client:
        client.cookies.set("ve_owner_session", SESSION, domain="video.example", path="/")
        client.cookies.set("ve_owner_csrf", CSRF, domain="video.example", path="/")
        yield client


def google(token_answer: httpx.Response, seen: list[httpx.Request]) -> Any:
    def factory() -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return token_answer

        return httpx.Client(transport=httpx.MockTransport(handler))

    return factory


def prepare_connection(api: TestClient, engine: Engine, *, destination: bool = True) -> None:
    if destination:
        add(engine, "youtube-science")
    for name, value in (("youtube.client_id", "client-1"), ("youtube.client_secret", "secret-1")):
        api.put(f"/v1/owner/credentials/{name}", json={"value": value}, headers=WRITE)


def start(api: TestClient) -> dict[str, list[str]]:
    reply = api.post("/v1/owner/destinations/youtube-science/connect", headers=WRITE)
    assert reply.status_code == 200, reply.text
    return parse_qs(urlsplit(reply.json()["authorization_url"]).query)


def test_connecting_a_destination_stores_the_refresh_token_without_showing_it(
    api: TestClient, engine: Engine
) -> None:
    prepare_connection(api, engine)
    query = start(api)
    assert query["client_id"] == ["client-1"] and query["access_type"] == ["offline"]
    assert query["scope"] == [f"{publishing.YOUTUBE_UPLOAD_SCOPE} {publishing.YOUTUBE_SCOPE}"]
    assert query["redirect_uri"] == [f"{ORIGIN}/api/v1/owner/oauth/callback"]
    assert query["code_challenge_method"] == ["S256"] and query["prompt"] == ["consent"]
    seen: list[httpx.Request] = []
    api.app.state.http_factory = google(  # type: ignore[attr-defined]
        httpx.Response(200, json={"access_token": "a", "refresh_token": "refresh-xyz"}), seen
    )
    done = api.get(
        "/v1/owner/oauth/callback",
        params={"code": "auth-code", "state": query["state"][0]},
        headers=REMOTE,
        follow_redirects=False,
    )
    assert (done.status_code, done.headers["location"]) == (303, "/#/pengaturan/oauth-berhasil")
    form = parse_qs(seen[0].read().decode())
    assert form["code"] == ["auth-code"] and form["grant_type"] == ["authorization_code"]
    verifier = form["code_verifier"][0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert challenge.decode() == query["code_challenge"][0]
    with engine.connect() as conn:
        assert credentials.read(conn, VAULT, "destination:youtube-science") == "refresh-xyz"
        dump = str(conn.execute(text("SELECT * FROM audit_event")).all())
    assert "refresh-xyz" not in dump and "refresh-xyz" not in done.text
    states = api.get("/v1/owner/destinations", headers=REMOTE).json()
    assert states[0]["credential_updated_at"] is not None


@pytest.mark.parametrize(
    ("origin", "accepted"),
    [
        ("https://127.0.0.1:8443", True),
        ("https://localhost:8443", True),
        ("https://videos.example", True),
        ("https://192.168.1.20:8443", False),  # Google takes no other IP address
        ("http://videos.example", False),
    ],
)
def test_without_a_public_address_the_login_returns_to_the_open_one(
    api: TestClient, engine: Engine, origin: str, accepted: bool
) -> None:
    prepare_connection(api, engine)
    app: Any = api.app
    app.state.settings = app.state.settings.model_copy(update={"owner_public_origin": None})
    with engine.begin() as conn:
        auth_state.set_password_enabled(conn, True, actor=audit.Actor("user", "owner-sub"))
    headers = {
        "Origin": origin,
        "Host": urlsplit(origin).netloc,
        "X-CSRF-Token": CSRF,
        "Cookie": f"ve_owner_session={SESSION}; ve_owner_csrf={CSRF}",
    }
    reply = api.post("/v1/owner/destinations/youtube-science/connect", headers=headers)
    if not accepted:
        assert (reply.status_code, reply.json()["error"]["code"]) == (409, "oauth.address_refused")
        assert "https://127.0.0.1" in reply.json()["error"]["message"]
        return
    query = parse_qs(urlsplit(reply.json()["authorization_url"]).query)
    assert query["redirect_uri"] == [f"{origin}/api/v1/owner/oauth/callback"]
    app.state.http_factory = google(httpx.Response(200, json={"refresh_token": "r"}), [])
    done = api.get(
        "/v1/owner/oauth/callback",
        params={"code": "c", "state": query["state"][0]},
        headers=headers,
        follow_redirects=False,
    )
    assert done.headers["location"].endswith("oauth-berhasil")


def test_a_login_works_once_and_only_for_the_owner_who_started_it(
    api: TestClient, engine: Engine
) -> None:
    prepare_connection(api, engine)
    state = start(api)["state"][0]
    api.app.state.http_factory = google(  # type: ignore[attr-defined]
        httpx.Response(200, json={"refresh_token": "r"}), []
    )
    params = {"code": "c", "state": state}
    first = api.get(
        "/v1/owner/oauth/callback", params=params, headers=REMOTE, follow_redirects=False
    )
    again = api.get(
        "/v1/owner/oauth/callback", params=params, headers=REMOTE, follow_redirects=False
    )
    assert first.headers["location"].endswith("oauth-berhasil")
    assert again.headers["location"].endswith("oauth-gagal")
    other = api.get(
        "/v1/owner/oauth/callback",
        params={"code": "c", "state": "never-issued"},
        headers=REMOTE,
        follow_redirects=False,
    )
    assert other.headers["location"].endswith("oauth-gagal")


@pytest.mark.parametrize(
    ("params", "answer", "target"),
    [
        (
            {"error": "access_denied"},
            httpx.Response(200, json={"refresh_token": "r"}),
            "oauth-ditolak",
        ),
        ({"code": "c"}, httpx.Response(400, json={"error": "invalid_grant"}), "oauth-gagal"),
        ({"code": "c"}, httpx.Response(200, json={"access_token": "only"}), "oauth-gagal"),
    ],
)
def test_every_failed_login_ends_on_the_settings_page_and_stores_nothing(
    api: TestClient, engine: Engine, params: dict[str, str], answer: httpx.Response, target: str
) -> None:
    prepare_connection(api, engine)
    state = start(api)["state"][0]
    api.app.state.http_factory = google(answer, [])  # type: ignore[attr-defined]
    done = api.get(
        "/v1/owner/oauth/callback",
        params={**params, "state": state},
        headers=REMOTE,
        follow_redirects=False,
    )
    assert done.headers["location"].endswith(target)
    with engine.connect() as conn:
        assert credentials.read(conn, VAULT, "destination:youtube-science") is None


def test_the_login_cannot_start_without_the_client_or_from_another_origin(
    api: TestClient, engine: Engine
) -> None:
    add(engine, "youtube-science")
    add(engine, "tiktok-science", platform="tiktok")
    refused = api.post("/v1/owner/destinations/youtube-science/connect", headers=WRITE)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "oauth.client_missing")
    prepare_connection(api, engine, destination=False)
    lan = {"Origin": "https://lan.internal:8443", "X-CSRF-Token": CSRF}
    from_lan = api.post("/v1/owner/destinations/youtube-science/connect", headers=lan)
    assert from_lan.json()["error"]["code"] == "oauth.use_public_origin"
    other = api.post("/v1/owner/destinations/tiktok-science/connect", headers=WRITE)
    assert other.json()["error"]["code"] == "oauth.unsupported_platform"
    assert api.post("/v1/owner/destinations/nope/connect", headers=WRITE).status_code == 404


def test_the_login_works_from_the_public_origin_without_any_remote_marker(
    api: TestClient, engine: Engine
) -> None:
    """A host behind a plain reverse proxy strips the remote marker (no Cloudflare Access)."""
    prepare_connection(api, engine)
    plain = {"Origin": ORIGIN, "X-CSRF-Token": CSRF}
    reply = api.post("/v1/owner/destinations/youtube-science/connect", headers=plain)
    assert reply.status_code == 200, reply.text
    query = parse_qs(urlsplit(reply.json()["authorization_url"]).query)
    assert query["redirect_uri"] == [f"{ORIGIN}/api/v1/owner/oauth/callback"]
    api.app.state.http_factory = google(  # type: ignore[attr-defined]
        httpx.Response(200, json={"refresh_token": "r"}), []
    )
    done = api.get(
        "/v1/owner/oauth/callback",
        params={"code": "c", "state": query["state"][0]},
        follow_redirects=False,
    )
    assert (done.status_code, done.headers["location"]) == (303, "/#/pengaturan/oauth-berhasil")


def test_the_review_shows_the_upload_and_the_owner_retries_a_failed_one(
    api: TestClient, engine: Engine, store: FakeStore
) -> None:
    production = handoff(engine)
    with engine.begin() as conn:  # the API shows the owner's own work
        conn.exec_driver_sql("UPDATE workflow_definition SET owner_subject = 'owner-sub'")
    run(engine, FakeAdapter(UploadError("publish.upload_interrupted")), store)
    (review,) = api.get("/v1/owner/reviews", headers=REMOTE).json()["items"]
    (published,) = review["publications"]
    assert (published["upload_state"], published["error_code"]) == (
        "UNCERTAIN",
        "publish.upload_interrupted",
    )
    early = api.post(
        f"/v1/owner/publications/{production.publication_id}/retry",
        json={"reason": "too soon"},
        headers=WRITE,
    )
    assert early.status_code == 409  # the owner says what the channel shows first
    no_id = api.post(
        f"/v1/owner/publications/{production.publication_id}/resolve",
        json={"reason": "found", "uploaded": True},
        headers=WRITE,
    )
    assert no_id.status_code == 422
    resolved = api.post(
        f"/v1/owner/publications/{production.publication_id}/resolve",
        json={"uploaded": False},  # the choice is the answer; prose is optional (PUB-04)
        headers=WRITE,
    )
    assert resolved.status_code == 204
    assert attempt(engine).state == "FAILED"
    with engine.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT reason FROM audit_event WHERE action = 'publication.resolved' "
                    "ORDER BY id DESC LIMIT 1"
                )
            ).scalar_one()
            == "Owner found no video on the channel"
        )
    retried = api.post(
        f"/v1/owner/publications/{production.publication_id}/retry", json={}, headers=WRITE
    )
    assert retried.status_code == 204
    assert attempt(engine).state == "RETRY_WAIT"
    unknown = api.post(
        "/v1/owner/publications/00000000-0000-0000-0000-000000000000/retry",
        json={"reason": "x"},
        headers=WRITE,
    )
    assert unknown.status_code == 404


def test_the_settings_for_a_video_are_listed_and_checked(api: TestClient) -> None:
    rows = {r["key"]: r for r in api.get("/v1/owner/managed-settings", headers=REMOTE).json()}
    assert rows["publish.youtube.privacy"]["group"] == "Publikasi"
    bad = api.put(
        "/v1/owner/managed-settings/publish.youtube.privacy",
        json={"value": "everyone"},
        headers=WRITE,
    )
    assert bad.status_code == 422
    good = api.put(
        "/v1/owner/managed-settings/publish.youtube.privacy",
        json={"value": "unlisted"},
        headers=WRITE,
    )
    assert good.status_code == 204


# --- the fields agreed with the owner (issue #136) -------------------------------------------

PACKAGE = {
    "brand_id": "science",
    "description": "From the handoff",
    "tags": ["fractal"],
    "language": "id",
    "license": "standard",
}


def sent_to_adapter(engine: Engine, store: FakeStore, production: Any = None) -> Video:
    adapter = FakeAdapter(Remote("v", "https://y/v"))
    run(engine, adapter, store)
    return adapter.calls[0][0]


def plan(
    engine: Engine, production: Any, overrides: dict[str, Any], publish_at: Any = None
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publication_plan (publication_id, overrides, publish_at, created_by) "
                "VALUES (:p, CAST(:o AS jsonb), :t, 'owner-sub')"
            ),
            {"p": production.publication_id, "o": json.dumps(overrides), "t": publish_at},
        )


def test_the_adapter_gets_the_handoffs_values_then_the_owners_edits_then_the_defaults(
    engine: Engine, store: FakeStore
) -> None:
    production = approved(
        engine,
        package=PACKAGE,
        defaults={"license": "creative_commons", "embeddable": True, "made_for_kids": False},
        hand_off=False,
    )
    with engine.begin() as conn:
        done = publication.hand_off(
            conn, artifact_id=production.video, destination="youtube-science", actor=OWNER
        )
    production.publication_id = done.publication_id
    plan(engine, production, {"description": "Edited by the owner", "embeddable": False})
    metadata = sent_to_adapter(engine, store).metadata
    assert metadata.description == "Edited by the owner\n\n#fractal"  # plus a hashtag
    assert metadata.tags == ("fractal",) and metadata.language == "id"  # the handoff
    assert metadata.license == "standard"  # the handoff beats the destination's default
    assert metadata.embeddable is False  # the owner beats the destination's default
    assert metadata.made_for_kids is False  # only the destination has it
    assert metadata.public_stats_viewable is None  # nowhere: not sent


def test_a_production_without_a_package_sends_only_the_destinations_defaults(
    engine: Engine, store: FakeStore
) -> None:
    approved(engine, defaults={"made_for_kids": True})
    assert sent_to_adapter(engine, store).metadata.made_for_kids is True


def test_a_scheduled_handoff_reaches_the_adapter_with_its_time(
    engine: Engine, store: FakeStore
) -> None:
    production = approved(engine, hand_off=True)
    plan(engine, production, {}, NOW + timedelta(days=2))
    assert sent_to_adapter(engine, store).publish_at == NOW + timedelta(days=2)


def test_a_time_that_has_passed_by_the_upload_fails_instead_of_publishing_now(
    engine: Engine, store: FakeStore
) -> None:
    production = approved(engine)
    plan(engine, production, {}, NOW - timedelta(minutes=1))
    adapter = FakeAdapter()
    run(engine, adapter, store)
    assert attempt(engine).error_code == "publish.schedule_passed"
    assert adapter.calls == []


def test_a_retry_can_bring_a_new_time_and_then_the_upload_goes_ahead(
    engine: Engine, store: FakeStore
) -> None:
    production = approved(engine)
    plan(engine, production, {}, NOW - timedelta(minutes=1))
    run(engine, FakeAdapter(), store)
    later = datetime.now(UTC) + timedelta(days=1)
    with engine.begin() as conn:
        publishing.retry(
            conn, production.publication_id, actor=OWNER, reason="new time", publish_at=later
        )
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT publish_at FROM publication_plan")).scalar_one()
    assert stored == later
    adapter = FakeAdapter(Remote("v", "https://y/v"))
    assert run(engine, adapter, store, datetime.now(UTC) + timedelta(seconds=5)) == 1
    assert attempt(engine).state == "PUBLISHED"


def test_the_schedule_is_checked(engine: Engine) -> None:
    for bad, code in (
        (datetime.now() + timedelta(days=1), "schedule.no_zone"),
        (datetime.now(UTC) + timedelta(minutes=5), "schedule.too_soon"),
        (datetime.now(UTC) - timedelta(days=1), "schedule.too_soon"),
    ):
        with pytest.raises(Exception) as caught:
            publishing.check_schedule(bad)
        assert caught.value.code == code  # type: ignore[attr-defined]
    ok = datetime.now(UTC) + timedelta(hours=1)
    assert publishing.check_schedule(ok) == ok


def handoff_id(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(text("SELECT publication_id FROM publication_attempt")).scalar_one()


def thumbnail_setup(
    engine: Engine, store: FakeStore, tmp_path: Path, defaults: dict[str, Any] | None = None
) -> Any:
    image = tmp_path / "thumb.png"
    image.write_bytes(b"png")
    artifact_id = promoted_artifact(engine, "media.image")
    with engine.begin() as conn:
        key = conn.execute(
            text("SELECT object_key FROM artifact WHERE id = :a"), {"a": artifact_id}
        ).scalar_one()
        conn.execute(
            text("UPDATE artifact SET media_type = 'image/png' WHERE id = :a"), {"a": artifact_id}
        )
    store.images[key] = image
    return approved(
        engine,
        package=PACKAGE,
        assets=[{"asset_id": "THUMB", "artifact_id": str(artifact_id), "role": "thumbnail"}],
        defaults=defaults,
    )


def test_a_video_joins_its_playlist_after_a_retry_and_a_switched_off_thumbnail_is_not_set(
    engine: Engine, store: FakeStore, tmp_path: Path
) -> None:
    thumbnail_setup(
        engine, store, tmp_path, defaults={"playlist_id": "PL0123456789", "thumbnail": False}
    )
    adapter = FakeAdapter(Remote("vid1", "https://y/vid1"))
    adapter.playlist_outcomes = [UploadError("publish.platform_unavailable", retry=True)]
    run(engine, adapter, store)
    assert attempt(engine).playlist_state == "PENDING"
    run(engine, adapter, store, NOW + timedelta(hours=1))
    assert attempt(engine).playlist_state == "ADDED"
    assert adapter.playlist_calls == [("vid1", "PL0123456789")] * 2
    assert (attempt(engine).thumbnail_state, adapter.thumbnail_calls) == (None, [])
    assert "publication.playlist_added" in actions(engine)


def test_a_thumbnail_asset_is_set_after_the_upload(
    engine: Engine, store: FakeStore, tmp_path: Path
) -> None:
    thumbnail_setup(engine, store, tmp_path)
    adapter = FakeAdapter(Remote("vid1", "https://y/vid1"))
    run(engine, adapter, store)
    assert attempt(engine).thumbnail_state in ("SET", "PENDING")
    assert [(c[0], c[2]) for c in adapter.thumbnail_calls] == [("vid1", "image/png")]
    assert attempt(engine).thumbnail_state == "SET"
    assert run(engine, adapter, store) == 0 and len(adapter.thumbnail_calls) == 1


def test_a_thumbnail_that_is_not_ready_is_tried_again_and_the_video_stays_published(
    engine: Engine, store: FakeStore, tmp_path: Path
) -> None:
    thumbnail_setup(engine, store, tmp_path)
    adapter = FakeAdapter(
        Remote("vid1", "https://y/vid1"),
        thumbnails=(UploadError("publish.thumbnail_not_ready", retry=True), None),
    )
    run(engine, adapter, store)
    row = attempt(engine)
    assert (row.state, row.thumbnail_state, row.thumbnail_error) == (
        "PUBLISHED",
        "PENDING",
        "publish.thumbnail_not_ready",
    )
    assert run(engine, adapter, store, NOW + timedelta(seconds=30)) == 0  # too early
    run(engine, adapter, store, NOW + timedelta(minutes=5))
    row = attempt(engine)
    assert (row.thumbnail_state, row.thumbnail_error, row.thumbnail_attempts) == ("SET", None, 2)


def test_a_thumbnail_that_fails_for_good_is_reported_but_never_unpublishes_the_video(
    engine: Engine, store: FakeStore, tmp_path: Path
) -> None:
    thumbnail_setup(engine, store, tmp_path)
    adapter = FakeAdapter(
        Remote("vid1", "https://y/vid1"),
        thumbnails=(UploadError("publish.thumbnail_forbidden"),),
    )
    run(engine, adapter, store)
    row = attempt(engine)
    assert (row.state, row.thumbnail_state, row.thumbnail_error) == (
        "PUBLISHED",
        "FAILED",
        "publish.thumbnail_forbidden",
    )
    with engine.connect() as conn:
        (note,) = conn.execute(text("SELECT payload FROM notification")).all()
    assert note.payload["error_code"] == "publish.thumbnail_forbidden"


def test_a_handoff_without_a_thumbnail_has_no_thumbnail_step(
    engine: Engine, store: FakeStore
) -> None:
    approved(engine, package=PACKAGE)
    adapter = FakeAdapter(Remote("v", "https://y/v"))
    run(engine, adapter, store)
    assert attempt(engine).thumbnail_state is None and adapter.thumbnail_calls == []


# --- the owner API for these fields ----------------------------------------------------------


def hand_off_body(production: Any, **extra: Any) -> dict[str, Any]:
    return {"artifact_id": str(production.video), "destination": "youtube-science", **extra}


def owned(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE workflow_definition SET owner_subject = 'owner-sub'")


def _update_metadata(engine: Engine, **fields: Any) -> None:
    """What intake records when editorial resubmits a revision with other publication metadata."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO intake_metadata_update (intake_record_id, metadata, content_sha256, "
                "submitted_by) SELECT id, CAST(:m AS jsonb), :h, 'service:test' FROM intake_record"
            ),
            {"m": json.dumps(fields), "h": "0" * 64},
        )


def test_the_newest_metadata_change_reaches_the_adapter_and_the_review_but_the_owner_still_wins(
    api: TestClient, engine: Engine, store: FakeStore
) -> None:
    production = approved(engine, package=PACKAGE, hand_off=False)
    owned(engine)
    _update_metadata(engine, description="First correction", tags=["one"])
    _update_metadata(engine, description="Second correction")  # the latest row wins, per field
    reply = api.post(
        "/v1/owner/publications",
        json=hand_off_body(production, overrides={"tags": ["owner"]}),
        headers=WRITE,
    )
    assert reply.status_code == 201, reply.text
    (review,) = api.get("/v1/owner/reviews", headers=REMOTE).json()["items"]
    assert review["publish_metadata"]["description"] == "Second correction"
    metadata = sent_to_adapter(engine, store).metadata
    assert metadata.description == "Second correction\n\n#owner"  # newest change, plus a hashtag
    assert metadata.tags == ("owner",)  # the owner's edit over both
    assert metadata.license == "standard"  # untouched fields keep the package's value


def test_the_handoff_carries_the_owners_edits_and_a_schedule(
    api: TestClient, engine: Engine
) -> None:
    production = approved(engine, package=PACKAGE, hand_off=False)
    owned(engine)
    when = datetime.now(UTC) + timedelta(days=1)
    reply = api.post(
        "/v1/owner/publications",
        json=hand_off_body(
            production,
            overrides={"description": "Edited", "tags": ["a", "b"], "embeddable": False},
            publish_at=when.isoformat(),
        ),
        headers=WRITE,
    )
    assert reply.status_code == 201, reply.text
    with engine.connect() as conn:
        row = conn.execute(text("SELECT overrides, publish_at FROM publication_plan")).one()
    assert row.overrides == {"description": "Edited", "tags": ["a", "b"], "embeddable": False}
    assert abs((row.publish_at - when).total_seconds()) < 1
    (review,) = api.get("/v1/owner/reviews", headers=REMOTE).json()["items"]
    assert review["publish_metadata"]["description"] == "From the handoff"
    assert review["has_thumbnail"] is False
    assert review["publications"][0]["publish_at"] is not None


def test_one_click_approval_and_handoff_records_both(api: TestClient, engine: Engine) -> None:
    """New: the dashboard's Setujui & serahkan (REVIEW-01); one transaction, both records."""
    production = approved(engine, package=PACKAGE, hand_off=False)
    owned(engine)
    reply = api.post(
        "/v1/owner/publications",
        json=hand_off_body(production, approve=True, reason="Looks right"),
        headers=WRITE,
    )
    assert reply.status_code == 201, reply.text
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM publication WHERE artifact_id = :a"),
                {"a": production.video},
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text(
                    "SELECT reason FROM audit_event WHERE action = 'approval.decided' "
                    "ORDER BY id DESC LIMIT 1"
                )
            ).scalar_one()
            == "Looks right"
        )


def test_a_refused_handoff_undoes_the_approval_given_with_it(
    api: TestClient, engine: Engine
) -> None:
    """New: a refused plan leaves no half-done approval behind (REVIEW-01)."""
    production = approved(engine, package=PACKAGE, hand_off=False)
    owned(engine)
    with engine.connect() as conn:
        before = conn.execute(
            text("SELECT count(*) FROM approval WHERE artifact_id = :a"),
            {"a": production.video},
        ).scalar_one()
    reply = api.post(
        "/v1/owner/publications",
        json=hand_off_body(production, approve=True, publish_at="2020-01-01T00:00:00Z"),
        headers=WRITE,
    )
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "schedule.too_soon"
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM approval WHERE artifact_id = :a"),
                {"a": production.video},
            ).scalar_one()
            == before
        )
        assert (
            conn.execute(
                text("SELECT count(*) FROM publication WHERE artifact_id = :a"),
                {"a": production.video},
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        ({"publish_at": "2020-01-01T00:00:00Z"}, "schedule.too_soon"),
        ({"overrides": {"license": "mit"}}, "request.invalid"),  # refused by the request model
        ({"overrides": {"tags": ["a", "a"]}}, "metadata.invalid"),
    ],
)
def test_a_refused_plan_undoes_the_whole_handoff(
    api: TestClient, engine: Engine, extra: dict[str, Any], code: str
) -> None:
    production = approved(engine, package=PACKAGE, hand_off=False)
    owned(engine)
    reply = api.post(
        "/v1/owner/publications", json=hand_off_body(production, **extra), headers=WRITE
    )
    assert reply.status_code == 422 and reply.json()["error"]["code"] == code
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM publication")).scalar_one() == 0


def test_a_time_without_a_zone_or_an_unknown_field_is_refused(
    api: TestClient, engine: Engine
) -> None:
    production = approved(engine, package=PACKAGE, hand_off=False)
    owned(engine)
    naive = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None).isoformat()
    assert (
        api.post(
            "/v1/owner/publications",
            json=hand_off_body(production, publish_at=naive),
            headers=WRITE,
        ).status_code
        == 422
    )
    assert (
        api.post(
            "/v1/owner/publications",
            json=hand_off_body(production, overrides={"made_for_kids": True}),
            headers=WRITE,
        ).status_code
        == 422
    )


def test_destination_defaults_are_edited_validated_and_removed(
    api: TestClient, engine: Engine
) -> None:
    add(engine, "youtube-science")
    patch = lambda body: api.patch(  # noqa: E731
        "/v1/owner/destinations/youtube-science", json=body, headers=WRITE
    )
    done = patch({"defaults": {"license": "creative_commons", "made_for_kids": False}})
    assert done.json()["defaults"] == {"license": "creative_commons", "made_for_kids": False}
    assert patch({"defaults": {"embeddable": True}}).json()["defaults"] == {
        "license": "creative_commons",
        "made_for_kids": False,
        "embeddable": True,
    }
    removed = patch({"defaults": {"license": None}})
    assert removed.json()["defaults"] == {"made_for_kids": False, "embeddable": True}
    assert patch({"defaults": {"tags": ["x"]}}).status_code == 422
    assert patch({"defaults": {"license": "mit"}}).status_code == 422
    assert api.get("/v1/owner/destinations", headers=REMOTE).json()[0]["defaults"] == {
        "made_for_kids": False,
        "embeddable": True,
    }


def test_a_retry_with_a_new_time_goes_through_the_api(
    api: TestClient, engine: Engine, store: FakeStore
) -> None:
    production = approved(engine)
    owned(engine)
    plan(engine, production, {}, NOW - timedelta(minutes=1))
    run(engine, FakeAdapter(), store)
    later = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    ok = api.post(
        f"/v1/owner/publications/{production.publication_id}/retry",
        json={"reason": "new time", "publish_at": later},
        headers=WRITE,
    )
    assert ok.status_code == 204
    soon = api.post(
        f"/v1/owner/publications/{production.publication_id}/retry",
        json={"reason": "again", "publish_at": "2020-01-01T00:00:00Z"},
        headers=WRITE,
    )
    assert soon.status_code in (409, 422)


# --- from the code review of 2026-12-02 -------------------------------------------------------

OTHER_KEY = Vault(SecretStr(base64.urlsafe_b64encode(bytes([9]) * 32).decode()))


def notifications(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(text("SELECT kind, payload FROM notification")))


def test_a_thumbnail_whose_credentials_do_not_open_fails_instead_of_blocking_the_pass(
    engine: Engine, store: FakeStore, tmp_path: Path
) -> None:
    thumbnail_setup(engine, store, tmp_path)
    adapter = FakeAdapter(
        Remote("vid1", "https://y/vid1"),
        thumbnails=(UploadError("publish.thumbnail_not_ready", retry=True),),
    )
    run(engine, adapter, store)
    assert attempt(engine).thumbnail_state == "PENDING"
    with engine.begin() as conn:  # the token is now sealed under a key nobody has
        credentials.store(conn, OTHER_KEY, "destination:youtube-science", "x", actor=OWNER)
    assert run(engine, adapter, store, NOW + timedelta(minutes=10)) == 1  # does not raise
    row = attempt(engine)
    assert (row.state, row.thumbnail_state, row.thumbnail_error) == (
        "PUBLISHED",
        "FAILED",
        "publish.credential_missing",
    )
    assert [n.payload["error_code"] for n in notifications(engine)] == [
        "publish.credential_missing"
    ]


def test_a_malformed_thumbnail_asset_costs_only_the_thumbnail(
    engine: Engine, store: FakeStore
) -> None:
    approved(
        engine,
        package=PACKAGE,
        assets=[
            {"asset_id": "T", "artifact_id": "not-a-uuid", "role": "thumbnail"},
            {"asset_id": "U", "role": "thumbnail"},
        ],
    )
    adapter = FakeAdapter(Remote("vid1", "https://y/vid1"))
    run(engine, adapter, store)
    row = attempt(engine)
    assert (row.state, row.remote_id, row.thumbnail_state) == ("PUBLISHED", "vid1", None)
    assert adapter.thumbnail_calls == []


def test_a_lost_upload_tells_the_owner_to_check_the_channel(
    engine: Engine, store: FakeStore
) -> None:
    production = handoff(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publication_attempt (publication_id, state, updated_at) "
                "VALUES (:p, 'UPLOADING', :t)"
            ),
            {"p": production.publication_id, "t": NOW - timedelta(days=1)},
        )
    run(engine, FakeAdapter(), store)
    (note,) = notifications(engine)
    assert note.kind == "publication.failed"
    assert note.payload["error_code"] == "publish.upload_interrupted"


def test_a_rekey_locks_the_credentials_it_reads_before_it_changes_them(engine: Engine) -> None:
    """Without the lock, a credential saved between the read and the write is overwritten.

    The race cannot be timed in a test, so this checks the statement: the first one that reads the
    credentials must take their row locks.
    """
    from sqlalchemy import event

    with engine.begin() as conn:
        credentials.store(conn, VAULT, "notify.webhook_url", "https://old.example", actor=OWNER)
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        with engine.begin() as conn:
            credentials.rekey(conn, VAULT, OTHER_KEY, actor=OWNER)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    reads = [s for s in statements if s.lstrip().upper().startswith("SELECT") and "credential" in s]
    assert reads and "FOR UPDATE" in reads[0].upper()


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["refresh_token"]),
        httpx.Response(200, json={"refresh_token": "   "}),
    ],
)
def test_a_reply_from_google_that_is_not_a_token_ends_on_the_settings_page(
    api: TestClient, engine: Engine, answer: httpx.Response
) -> None:
    prepare_connection(api, engine)
    state = start(api)["state"][0]
    api.app.state.http_factory = google(answer, [])  # type: ignore[attr-defined]
    done = api.get(
        "/v1/owner/oauth/callback",
        params={"code": "c", "state": state},
        headers=REMOTE,
        follow_redirects=False,
    )
    assert (done.status_code, done.headers["location"]) == (303, "/#/pengaturan/oauth-gagal")


def test_a_login_that_cannot_be_stored_ends_on_the_settings_page_too(
    api: TestClient, engine: Engine
) -> None:
    prepare_connection(api, engine)
    state = start(api)["state"][0]
    api.app.state.http_factory = google(  # type: ignore[attr-defined]
        httpx.Response(200, json={"refresh_token": "r"}), []
    )
    api.app.state.vault = OTHER_KEY  # type: ignore[attr-defined]  # the key changed meanwhile
    done = api.get(
        "/v1/owner/oauth/callback",
        params={"code": "c", "state": state},
        headers=REMOTE,
        follow_redirects=False,
    )
    assert (done.status_code, done.headers["location"]) == (303, "/#/pengaturan/oauth-gagal")


def test_a_pasted_credential_is_trimmed_and_an_unusable_one_is_refused(
    api: TestClient, engine: Engine
) -> None:
    def put(value: str) -> int:
        return api.put(
            "/v1/owner/credentials/notify.webhook_url", json={"value": value}, headers=WRITE
        ).status_code

    assert put("  https://hook.example/x\n") == 204
    with engine.connect() as conn:
        assert credentials.read(conn, VAULT, "notify.webhook_url") == "https://hook.example/x"
    assert put("   \n") == 422
    assert put("") == 422
    assert put("x" * 8001) == 422
    assert put("é" * 4001) == 422  # 8002 bytes
    assert put("é" * 4000) == 204  # 8000 bytes


def test_the_youtube_settings_show_the_values_that_apply_when_nothing_is_stored(
    api: TestClient,
) -> None:
    def rows() -> dict[str, Any]:
        return {r["key"]: r for r in api.get("/v1/owner/managed-settings", headers=REMOTE).json()}

    first = rows()
    assert (
        first["publish.youtube.privacy"]["environment"],
        first["publish.youtube.privacy"]["effective"],
    ) == (
        "private",
        "private",
    )
    assert first["publish.youtube.category_id"]["effective"] == "27"
    api.put(
        "/v1/owner/managed-settings/publish.youtube.privacy",
        json={"value": "unlisted"},
        headers=WRITE,
    )
    changed = rows()["publish.youtube.privacy"]
    assert (changed["environment"], changed["stored"], changed["effective"]) == (
        "private",
        "unlisted",
        "unlisted",
    )


@pytest.mark.parametrize("raw", ["inf", "nan", "1e999"])
def test_an_execution_value_that_is_not_finite_is_a_422_not_a_500(
    api: TestClient, raw: str
) -> None:
    reply = api.put(
        "/v1/owner/managed-settings/exec.lease_seconds", json={"value": raw}, headers=WRITE
    )
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "setting.invalid"


def test_the_review_list_keeps_one_video_one_output_or_the_studio_ones(
    api: TestClient, engine: Engine
) -> None:
    production = approved(engine, package=PACKAGE, hand_off=False)
    owned(engine)

    def ids(**query: Any) -> list[str | None]:
        reply = api.get("/v1/owner/reviews", params=query, headers=REMOTE)
        assert reply.status_code == 200, reply.text
        return [item["studio_video_id"] for item in reply.json()["items"]]

    assert ids(studio=False) == [None] and ids(studio=True) == []
    assert ids(artifact_id=str(production.video)) == [None]
    assert ids(artifact_id="00000000-0000-0000-0000-000000000000") == []
    assert ids(video_id="ph_id_short_std") == []
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO video_family (family_id, family_slug, topic_id) "
                "VALUES ('fam_01M9J3QWCD4WAD6FKB613Q5R90', 'ph', 'TOP-X');"
                "INSERT INTO video (video_id, family_id, lang, language, format, edition) "
                "VALUES ('ph_id_short_std', 'fam_01M9J3QWCD4WAD6FKB613Q5R90', 'id', 'id', 'short', 'std');"
                "INSERT INTO video_package (package_id, package_revision, video_id, "
                "video_revision) VALUES ('PH-X-001', '1.0', 'ph_id_short_std', 1)"
            )
        )
    assert ids(video_id="ph_id_short_std") == [None]
    # Studio sends a package under the Video's ID; then the output belongs to the Studio page.
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_preset (preset_key, title, brand_id, format, defaults, "
                "source_sha) VALUES ('p', 'P', 'science', 'short', '{}', 'a');"
                "INSERT INTO studio_topic (topic_id, title, brand_id) VALUES ('TOP-X', 'T', 's');"
                "INSERT INTO studio_family (family_id, family_slug, title, topic_id) "
                "VALUES ('fam_01M9J3QWCD4WAD6FKB613Q5R90', 'ph', 'Ph', 'TOP-X');"
                "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
                "preset_key, mode) VALUES ('PH-X-001', 'fam_01M9J3QWCD4WAD6FKB613Q5R90', 'id', 'short', 'std', 'p', "
                "'assisted')"
            )
        )
    assert ids(studio=True) == ["PH-X-001"] and ids(studio=False) == []
    # The scenes that show another scene's picture come with it, from the package that was sent.
    borrowed = {"scene_ids": ["S3"], "total": 4, "look_first": True}
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_gate (video_id, video_revision, gate, status, report) VALUES "
                "('PH-X-001', 1, 'pre_handoff', 'auto', jsonb_build_object('borrowed', "
                "CAST(:b AS jsonb)))"
            ),
            {"b": json.dumps(borrowed)},
        )
    (item,) = api.get("/v1/owner/reviews", headers=REMOTE).json()["items"]
    assert item["borrowed_pictures"] == borrowed
    with engine.begin() as conn:
        conn.execute(text("UPDATE studio_video SET owner = 'git'"))
    assert ids(studio=True) == [] and ids(studio=False) == [None]
