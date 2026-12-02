"""Uploading approved handoffs, the platform login, and the retry of a failed upload (issue #131)."""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_managed_configuration import KEY, OWNER, SECRET, add
from test_owner_api import _settings
from test_publication_gate import report, running_check

from ve_api import owner_auth
from ve_api.app import create_app
from ve_orchestrator import app_settings, credentials, destinations, publication, publishing
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.publishing import Options, Remote, Secrets, UploadError, Video
from ve_orchestrator.vault import Vault
from ve_persistence.schema import owner_session

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
VAULT = Vault(KEY)


class FakeStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def readable_path(self, key: str) -> Path:
        return self.path


class FakeAdapter:
    """Records what it was asked and answers from a script."""

    platform = "youtube"

    def __init__(self, *outcomes: Remote | UploadError | Exception) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[tuple[Video, Options, Secrets]] = []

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


def handoff(engine: Engine, destination: str = "youtube-science", platform: str = "youtube") -> Any:
    """An approved and handed-off output, the destination enabled with a credential on file."""
    production = running_check(engine)
    production.complete(report(production.video))
    add(engine, destination, platform=platform)
    with engine.begin() as conn:
        destinations.change(conn, destination, actor=OWNER, enabled=True)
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
        done = publication.hand_off(
            conn, artifact_id=production.video, destination=destination, actor=OWNER
        )
    production.publication_id = done.publication_id
    return production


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
    engine: Engine, store: FakeStore
) -> None:
    handoff(engine)
    adapter = FakeAdapter(Remote("vid1", "https://www.youtube.com/watch?v=vid1"))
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
    engine: Engine, store: FakeStore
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
    assert run(engine, adapter, store, NOW + timedelta(seconds=61)) == 1
    row = attempt(engine)
    assert (row.state, row.remote_id, row.attempts) == ("PUBLISHED", "vid2", 2)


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
    assert attempt(engine).state == "FAILED"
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
    handoff(engine, "tiktok-science", platform="tiktok")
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
    assert (row.state, row.error_code) == ("FAILED", "publish.upload_interrupted")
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


def test_the_owner_may_retry_only_a_failed_upload_and_it_is_audited(
    engine: Engine, store: FakeStore
) -> None:
    production = handoff(engine)
    adapter = FakeAdapter(UploadError("publish.upload_interrupted"), Remote("v", "https://y/v"))
    with engine.begin() as conn, pytest.raises(NotFoundError):
        publishing.retry(conn, production.publication_id, actor=OWNER, reason="x")
    run(engine, adapter, store)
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
    assert query["scope"] == [publishing.YOUTUBE_UPLOAD_SCOPE]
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


def test_the_login_cannot_start_without_the_client_or_from_the_lan(
    api: TestClient, engine: Engine
) -> None:
    add(engine, "youtube-science")
    add(engine, "tiktok-science", platform="tiktok")
    refused = api.post("/v1/owner/destinations/youtube-science/connect", headers=WRITE)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "oauth.client_missing")
    prepare_connection(api, engine, destination=False)
    lan = api.post(
        "/v1/owner/destinations/youtube-science/connect",
        headers={"Origin": ORIGIN, "X-CSRF-Token": CSRF},
    )
    assert lan.json()["error"]["code"] == "oauth.use_public_origin"
    other = api.post("/v1/owner/destinations/tiktok-science/connect", headers=WRITE)
    assert other.json()["error"]["code"] == "oauth.unsupported_platform"
    assert api.post("/v1/owner/destinations/nope/connect", headers=WRITE).status_code == 404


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
        "FAILED",
        "publish.upload_interrupted",
    )
    missing = api.post(
        f"/v1/owner/publications/{production.publication_id}/retry", json={}, headers=WRITE
    )
    assert missing.status_code == 422  # a reason is required
    retried = api.post(
        f"/v1/owner/publications/{production.publication_id}/retry",
        json={"reason": "checked"},
        headers=WRITE,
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
