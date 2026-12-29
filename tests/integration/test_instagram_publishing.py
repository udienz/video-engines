"""Instagram Reels against a fake Meta: one public post whatever fails, and nothing public early.

No test here reaches Meta. ``Meta`` keeps the containers and posts a real account would, so a test
can ask how many posts exist after a crash instead of trusting our own record of it.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from execsupport import OWNER
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_managed_configuration import KEY, add
from test_media_protection import (
    copy_of,
    protect,
    run_protection,
    save_logo,
    storage,  # noqa: F401
)
from test_publication_gate import Production, running_check
from test_publishing import (
    ORIGIN,
    REMOTE,
    VAULT,
    WRITE,
    FakeAdapter,
    FakeStore,
    _update_metadata,
    actions,
    api,  # noqa: F401
    owned,
    run,
    store,  # noqa: F401
)
from test_video_finality import VIDEO, of_video, ready

from ve_api import video_protection
from ve_artifacts import object_key
from ve_orchestrator import (
    credentials,
    description_footer,
    destinations,
    instagram,
    notifications,
    publication,
    publish_metadata,
    publishing,
    publishing_accounts,
    staged,
)
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.footage_credits import Credit
from ve_orchestrator.instagram import InstagramAdapter
from ve_orchestrator.publishing import Remote, UploadError
from ve_orchestrator.publishing_accounts import Choice
from ve_shared import media_fetch

# Fixtures imported by name are "redefined" by the tests that take them.
# ruff: noqa: F811
pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
USER = "17841400000000001"
TOKEN, APP_SECRET = "meta-token-value", "meta-app-secret-value"
CDN_HOST = "cdn.example"
Answer = Callable[[], httpx.Response]


def mp4(seconds: float) -> bytes:
    """A faststart MP4 head whose moov/mvhd carries ``seconds``."""
    timescale = 1000
    body = b"\x00" * 12 + struct.pack(">II", timescale, round(seconds * timescale))
    body += b"\x00" * 80
    mvhd = struct.pack(">I4s", 8 + len(body), b"mvhd") + body
    moov = struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd
    return struct.pack(">I4s4sI", 16, b"ftyp", b"isom", 0) + moov


def refusal(code: int, subcode: int | None = None, status: int = 400) -> httpx.Response:
    error = {"message": f"no {TOKEN}", "code": code, "error_subcode": subcode}
    return httpx.Response(status, json={"error": error})


class Crash(BaseException):
    """The process dies here: nothing that catches ``Exception`` may run after it."""


class Meta:
    """An account at Meta. ``fail`` queues an answer, or an exception, for the next such call."""

    def __init__(self) -> None:
        self.now = NOW
        self.containers: dict[str, dict[str, Any]] = {}
        self.posts: list[dict[str, Any]] = []
        self.calls: list[str] = []
        self.fail: dict[str, list[Any]] = {}
        self.lost: list[Any] = []  # publish carries the request out, then answers this
        self.new_status = "FINISHED"
        self.dead_direct = False  # direct upload containers fail like Meta now does on long clips
        self.video_seconds = 10.0
        self.media_broken = False
        self.used, self.total = 0, 100
        self.pages = [{"id": "1", "instagram_business_account": {"id": USER, "username": "ig"}}]

    def adapter(self) -> InstagramAdapter:
        return InstagramAdapter(self.client())

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        name = self.name(request)
        self.calls.append(name)
        if self.fail.get(name):
            outcome = self.fail[name].pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        return getattr(self, name)(request)

    def name(self, request: httpx.Request) -> str:
        assert request.url.scheme == "https"
        if request.url.host == CDN_HOST:
            return "video"
        path = request.url.path.split("/")[2:]
        if request.url.host == instagram.UPLOAD_HOST:
            assert request.headers["authorization"] == f"OAuth {TOKEN}"
            return "send"
        assert request.url.host == "graph.facebook.com"
        if path[0] == "oauth":
            return "token"
        tail = path[-1]
        if request.method == "POST":
            return {"media": "create", "media_publish": "publish"}[tail]
        known = {"accounts": "accounts", "content_publishing_limit": "limit", "media": "search"}
        if tail in known:
            return known[tail]
        if tail in self.containers:
            return "status"
        if "media_url" in request.url.params.get("fields", ""):
            return "media_url"
        return "permalink"

    @staticmethod
    def form(request: httpx.Request) -> dict[str, str]:
        return {k: v[0] for k, v in parse_qs(request.read().decode(), True).items()}

    def token(self, request: httpx.Request) -> httpx.Response:
        assert request.url.params["client_secret"] == APP_SECRET
        if request.url.params.get("grant_type") != "fb_exchange_token":
            return httpx.Response(200, json={"access_token": "short", "expires_in": 3600})
        assert request.url.params["fb_exchange_token"] == "short"
        return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 5_184_000})

    def accounts(self, request: httpx.Request) -> httpx.Response:
        assert len(request.url.params["appsecret_proof"]) == 64
        return httpx.Response(200, json={"data": self.pages})

    def limit(self, request: httpx.Request) -> httpx.Response:
        row = {"quota_usage": self.used, "config": {"quota_total": self.total}}
        return httpx.Response(200, json={"data": [row]})

    def create(self, request: httpx.Request) -> httpx.Response:
        id_ = f"9{len(self.containers) + 1}"
        form = self.form(request)
        container: dict[str, Any] = {**form, "status": self.new_status, "bytes": b""}
        if self.dead_direct and "video_url" not in form:
            container["status"] = "IN_PROGRESS"
            container["video_status"] = {
                "uploading_phase": {"status": "error", "bytes_transferred": 0},
                "processing_phase": {"status": "not_started"},
            }
        self.containers[id_] = container
        return httpx.Response(200, json={"id": id_})

    def send(self, request: httpx.Request) -> httpx.Response:
        data = request.read()
        assert request.headers["file_size"] == str(len(data))
        self.containers[request.url.path.split("/")[-1]]["bytes"] = data
        return httpx.Response(200, json={"success": True})

    def status(self, request: httpx.Request) -> httpx.Response:
        found = self.containers[request.url.path.split("/")[-1]]
        code = found["status"]
        answer: dict[str, Any] = {
            "id": "x",
            "status": found.get("status_text", code),
            "status_code": code[:11],
        }
        if "video_status" in found:
            answer["video_status"] = found["video_status"]
        return httpx.Response(200, json=answer)

    def publish(self, request: httpx.Request) -> httpx.Response:
        container = self.containers[self.form(request)["creation_id"]]
        container["status"] = "PUBLISHED"
        id_ = f"18{len(self.posts) + 1}"
        self.posts.append(
            {
                "id": id_,
                "caption": container["caption"],
                "permalink": f"https://www.instagram.com/reel/R{id_}/",
                "timestamp": self.now.strftime("%Y-%m-%dT%H:%M:%S+0000"),
                "media_product_type": "REELS",
            }
        )
        if self.lost:
            outcome = self.lost.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        return httpx.Response(200, json={"id": id_})

    def search(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": self.posts})

    def permalink(self, request: httpx.Request) -> httpx.Response:
        id_ = request.url.path.split("/")[-1]
        return httpx.Response(200, json=next(p for p in self.posts if p["id"] == id_))

    def media_url(self, request: httpx.Request) -> httpx.Response:
        if self.media_broken:
            return refusal(100)
        id_ = request.url.path.split("/")[-1]
        return httpx.Response(200, json={"id": id_, "media_url": f"https://{CDN_HOST}/{id_}.mp4"})

    def video(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=mp4(self.video_seconds))


@pytest.fixture
def meta() -> Meta:
    return Meta()


def connect_account(engine: Engine, account: str = "ig-main", remote: str = USER) -> None:
    with engine.begin() as conn:
        publishing_accounts.create(
            conn, account_id=account, platform="instagram", label=account, actor=OWNER
        )
        name = credentials.account_credential_name(account)
        credentials.store(conn, VAULT, name, TOKEN, actor=OWNER)
        credentials.store(conn, VAULT, instagram.APP_SECRET, APP_SECRET, actor=OWNER)
        publishing_accounts.select_remote(
            conn, account, [Choice(remote, account)], wanted=None, actor=OWNER
        )


def link(
    engine: Engine, destination: str = "ig", brand: str = "youtube", account: str = "ig-main"
) -> None:
    add(engine, destination, platform="instagram", brand=brand)
    with engine.begin() as conn:
        destinations.change(conn, destination, actor=OWNER, enabled=True, account_id=account)


def handed_off(
    engine: Engine, *, publish_at: datetime | None = None, youtube: bool = False
) -> Production:
    """A finished video of a brand that has both platforms, approved for Instagram."""
    ready(engine)
    connect_account(engine)
    link(engine)
    production = of_video(engine, running_check(engine))
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE artifact SET provenance = provenance || "
                "'{\"duration_seconds\": 10.0}'::jsonb WHERE id = :a"
            ),
            {"a": production.video},
        )
    _update_metadata(engine, description="A story", tags=["space"])
    with engine.begin() as conn:
        for destination in ("youtube", "ig") if youtube else ("ig",):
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
            if publish_at is not None:
                conn.execute(
                    text(
                        "INSERT INTO publication_plan (publication_id, publish_at, created_by) "
                        "VALUES (:p, :t, 'owner') ON CONFLICT (publication_id) "
                        "DO UPDATE SET publish_at = :t"
                    ),
                    {"p": done.publication_id, "t": publish_at},
                )
    return production


def go(
    engine: Engine,
    meta: Meta,
    store: FakeStore,
    minutes: float = 0,
    fallback: Callable[[str], str] | None = None,
) -> Any:
    """One pass that many minutes later; returns the attempt."""
    meta.now = NOW + timedelta(minutes=minutes)
    staged.run_pass(
        engine,
        VAULT,
        meta.adapter(),
        store,
        now=meta.now,
        fallback_url=fallback,  # type: ignore[arg-type]
    )
    return reel(engine)


def reel(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT t.* FROM publication_attempt t "
                "JOIN publication p ON p.id = t.publication_id WHERE p.destination LIKE 'ig%'"
            )
        ).one_or_none()


# --- the ordinary way -------------------------------------------------------------------------


def test_a_reel_is_prepared_then_published_once_and_leaks_nothing(
    engine: Engine, meta: Meta, store: FakeStore, caplog: pytest.LogCaptureFixture
) -> None:
    handed_off(engine)
    row = go(engine, meta, store)
    assert (row.state, row.container_id, row.account_remote_id) == ("PROCESSING", "91", USER)
    assert row.publish_requested_at is None and meta.posts == []
    sent = meta.containers["91"]
    assert sent["bytes"] == b"video"
    assert (sent["media_type"], sent["upload_type"]) == ("REELS", "resumable")
    assert (sent["share_to_feed"], sent["caption"]) == ("true", "A story\n\n#space")
    # Nothing that would need a public address of our storage, and none of what we left out.
    assert not {"video_url", "cover_url", "collaborators", "location_id"} & set(sent)

    assert go(engine, meta, store, 0.5).state == "PROCESSING"  # not due yet
    assert "publish" not in meta.calls
    row = go(engine, meta, store, 1)
    assert (row.state, row.remote_id) == ("PUBLISHED", "181")
    assert row.remote_url == "https://www.instagram.com/reel/R181/"
    for minutes in (2, 60, 3000):
        go(engine, meta, store, minutes)
    assert len(meta.posts) == 1
    steps = [a for a in actions(engine) if a.startswith("publication.")]
    assert steps.index("publication.publish_requested") < steps.index("publication.published")
    with engine.connect() as conn:
        written = str(conn.execute(text("SELECT * FROM audit_event")).all()) + str(row)
    for secret in (TOKEN, APP_SECRET):
        assert secret not in written and secret not in caplog.text


def test_an_upload_meta_keeps_processing_is_not_sent_again(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    handed_off(engine)
    meta.fail["send"] = [
        httpx.Response(
            400,
            json={
                "debug_info": {
                    "retriable": False,
                    "type": "ProcessingFailedError",
                    "message": "Request processing failed",
                }
            },
        )
    ]
    meta.fail["status"] = [
        httpx.Response(
            200,
            json={
                "id": "x",
                "status": "Error: Media upload has failed with error code 2207077",
                "status_code": "ERROR",
            },
        )
    ]
    row = go(engine, meta, store)
    assert (row.state, row.container_id) == ("PROCESSING", "91")
    assert meta.calls.count("create") == 1 and meta.calls.count("send") == 1
    row = go(engine, meta, store, 1)
    assert (row.state, row.remote_id) == ("PUBLISHED", "181")
    assert len(meta.posts) == 1 and len(meta.containers) == 1


@pytest.mark.parametrize("top", ["IN_PROGRESS", "FINISHED"])
def test_a_container_whose_video_status_failed_is_not_left_processing(
    engine: Engine, meta: Meta, store: FakeStore, top: str
) -> None:
    handed_off(engine)
    assert go(engine, meta, store).state == "PROCESSING"
    meta.containers["91"]["status"] = top
    meta.containers["91"]["video_status"] = {
        "uploading_phase": {"status": "error", "bytes_transferred": 0},
        "processing_phase": {"status": "not_started"},
    }
    row = go(engine, meta, store, 1)
    assert (row.state, row.error_code) == ("RETRY_WAIT", "publish.processing_failed")
    assert meta.posts == []


def test_a_dead_direct_upload_falls_back_to_a_signed_source_url(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    production = handed_off(engine)
    meta.dead_direct = True
    meta.fail["send"] = [
        httpx.Response(
            400,
            json={"debug_info": {"retriable": False, "type": "ProcessingFailedError"}},
        )
    ]
    links: list[str] = []

    def fallback(artifact_id: str) -> str:
        links.append(artifact_id)
        return f"https://video.example/api/v1/owner/publishing/instagram/source/{artifact_id}.mp4"

    row = go(engine, meta, store, fallback=fallback)
    # The 400 answer is checked at once against video_status: no two-hour wait for a dead container.
    assert (row.state, row.error_code) == ("RETRY_WAIT", "publish.processing_failed")
    assert links == [] and meta.calls.count("send") == 1
    row = go(engine, meta, store, 1, fallback=fallback)
    assert row.state == "PROCESSING" and row.container_id == "92"
    assert links == [str(production.video)]
    assert meta.containers["92"]["video_url"] == (
        f"https://video.example/api/v1/owner/publishing/instagram/source/{production.video}.mp4"
    )
    assert "upload_type" not in meta.containers["92"]
    assert meta.calls.count("send") == 1  # the fallback does not upload the bytes ourselves
    row = go(engine, meta, store, 2, fallback=fallback)
    assert (row.state, row.remote_id) == ("PUBLISHED", "181")
    assert len(meta.posts) == 1


def test_status_before_meta_knows_the_media_type_is_not_a_failure(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    handed_off(engine)
    assert go(engine, meta, store).state == "PROCESSING"
    # Both the video_status and the plain status call answer 2207065 until Meta knows the type.
    meta.fail["status"] = [refusal(400, 2207065), refusal(400, 2207065)]
    row = go(engine, meta, store, 1)
    assert (row.state, row.error_code) == ("PROCESSING", "publish.not_ready")
    assert meta.posts == []
    row = go(engine, meta, store, 2)
    assert row.state == "PUBLISHED"
    assert len(meta.posts) == 1


def test_a_container_error_masked_by_video_status_is_seen(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    handed_off(engine)
    assert go(engine, meta, store).state == "PROCESSING"
    meta.containers["91"]["status"] = "ERROR"
    meta.containers["91"]["status_text"] = "Error: Media upload has failed with error code 2207077"
    meta.fail["status"] = [refusal(400, 2207065)]
    row = go(engine, meta, store, 1)
    assert (row.state, row.container_id, row.error_code) == (
        "PROCESSING",
        "91",
        "publish.processing_failed",
    )
    assert meta.calls.count("status") == 2
    assert meta.posts == []
    # The same container can still finish; wait for it instead of spending another attempt.
    meta.containers["91"]["status"] = "FINISHED"
    row = go(engine, meta, store, 2)
    assert (row.state, row.remote_id) == ("PUBLISHED", "181")
    assert len(meta.posts) == 1 and len(meta.containers) == 1


def test_nothing_is_sent_while_publishing_is_off(
    engine: Engine, meta: Meta, store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    handed_off(engine)
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "false")
    assert go(engine, meta, store) is None and meta.calls == []


@pytest.mark.parametrize("broken", ["youtube", "instagram"])
def test_one_platform_failing_leaves_the_other_alone(
    engine: Engine, meta: Meta, store: FakeStore, broken: str
) -> None:
    production = handed_off(engine, youtube=True)
    if broken == "instagram":
        meta.fail["create"] = [refusal(100)]
        youtube: Any = Remote("yt-1", "https://www.youtube.com/watch?v=yt-1")
    else:
        youtube = UploadError("publish.invalid_request")
    go(engine, meta, store)
    run(engine, FakeAdapter(youtube), store, NOW)
    go(engine, meta, store, 1)
    states = {
        r.destination: r.state
        for r in production.rows(
            "SELECT p.destination, t.state FROM publication p "
            "JOIN publication_attempt t ON t.publication_id = p.id"
        )
    }
    good, bad = ("youtube", "ig") if broken == "instagram" else ("ig", "youtube")
    assert states == {good: "PUBLISHED", bad: "FAILED"}


# --- never twice ------------------------------------------------------------------------------


@pytest.mark.parametrize("call", ["limit", "create", "send"])
@pytest.mark.parametrize(
    "outcome", [httpx.ReadTimeout("x"), httpx.Response(500), refusal(2, status=500)]
)
def test_what_fails_before_the_request_to_publish_starts_over(
    engine: Engine, meta: Meta, store: FakeStore, call: str, outcome: Any
) -> None:
    handed_off(engine)
    meta.fail[call] = [outcome]
    assert go(engine, meta, store).state == "RETRY_WAIT"
    go(engine, meta, store, 60)
    assert go(engine, meta, store, 62).state == "PUBLISHED"
    assert len(meta.posts) == 1


@pytest.mark.parametrize("call", ["create", "send"])
def test_a_crash_while_uploading_starts_over_after_the_lease(
    engine: Engine, meta: Meta, store: FakeStore, call: str
) -> None:
    handed_off(engine)
    meta.fail[call] = [Crash()]
    with pytest.raises(Crash):
        go(engine, meta, store)
    # The lease is measured on the row's own clock.
    with engine.begin() as conn:
        conn.execute(text("UPDATE publication_attempt SET updated_at = :n"), {"n": NOW})
    assert go(engine, meta, store, 30).state == "UPLOADING"
    assert go(engine, meta, store, 200).state == "RETRY_WAIT"
    go(engine, meta, store, 300)
    assert go(engine, meta, store, 302).state == "PUBLISHED"
    assert len(meta.posts) == 1


def test_a_truncated_post_is_flagged_for_the_owner(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    """Meta published a 1 s copy of a 10 s video and called the container FINISHED."""
    handed_off(engine)
    assert go(engine, meta, store).state == "PROCESSING"
    meta.video_seconds = 1.0
    row = go(engine, meta, store, 1)
    assert (row.state, row.error_code) == ("UNCERTAIN", "publish.truncated_media")
    assert row.publish_requested_at is not None and len(meta.posts) == 1
    steps = [a for a in actions(engine) if a.startswith("publication.")]
    assert "publication.media_truncated" in steps and "publication.published" not in steps


def test_a_post_whose_duration_cannot_be_read_yet_is_checked_again(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    handed_off(engine)
    go(engine, meta, store)
    meta.media_broken = True
    row = go(engine, meta, store, 1)
    assert (row.state, row.error_code) == ("PROCESSING", "publish.media_unverified")
    assert len(meta.posts) == 1 and meta.calls.count("publish") == 1
    meta.media_broken = False
    row = go(engine, meta, store, 2)
    assert (row.state, row.remote_id) == ("PUBLISHED", "181")
    assert meta.calls.count("publish") == 1 and len(meta.posts) == 1


@pytest.mark.parametrize(
    "outcome",
    [
        Crash(),
        httpx.ReadTimeout("x"),
        httpx.RemoteProtocolError("x"),
        httpx.Response(502),
        httpx.Response(200, text="<html>"),
        refusal(1),
        refusal(2, status=500),
    ],
)
def test_a_post_whose_answer_was_lost_is_found_and_not_repeated(
    engine: Engine, meta: Meta, store: FakeStore, outcome: Any
) -> None:
    handed_off(engine)
    go(engine, meta, store)
    # Somebody else's Reel of the same day is not taken for ours.
    meta.posts.append(
        {
            "id": "777",
            "caption": "another",
            "timestamp": "2026-12-09T12:01:00+0000",
            "media_product_type": "REELS",
        }
    )
    meta.lost = [outcome]
    if isinstance(outcome, Crash):
        with pytest.raises(Crash):
            go(engine, meta, store, 1)
    else:
        row = go(engine, meta, store, 1)
        assert (row.state, row.error_code) == ("PROCESSING", "publish.outcome_unknown")
    assert reel(engine).publish_requested_at is not None
    row = go(engine, meta, store, 20)
    assert (row.state, row.remote_id) == ("PUBLISHED", "182")
    assert meta.calls.count("publish") == 1 and len(meta.posts) == 2


def test_a_failure_long_after_the_container_never_posts_again(
    engine: Engine, meta: Meta, store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scheduled post is published hours after its container was made: recording it fails."""
    handed_off(engine, publish_at=NOW + timedelta(hours=5))
    go(engine, meta, store, 60 * 5 - 10)

    def broken(*args: Any) -> None:
        raise RuntimeError("the database is away")

    with monkeypatch.context() as patched:
        patched.setattr(staged, "_published", broken)
        row = go(engine, meta, store, 60 * 8)
    assert row.state == "PROCESSING" and row.publish_requested_at is not None
    assert go(engine, meta, store, 60 * 8 + 20).state == "PUBLISHED"
    assert len(meta.posts) == 1 and len(meta.containers) == 1


def test_an_answer_nobody_can_confirm_goes_to_the_owner(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    production = handed_off(engine)
    go(engine, meta, store)
    meta.fail["publish"] = [httpx.ReadTimeout("x")]  # lost on the way there: there is no post
    for minutes in range(1, 60):
        row = go(engine, meta, store, minutes)
    assert (row.state, row.error_code) == ("UNCERTAIN", "publish.outcome_unknown")
    assert meta.calls.count("publish") == 1
    # A plain retry is refused; the owner says whether the post is there.
    with engine.begin() as conn, pytest.raises(ConflictError):
        publishing.retry(conn, row.publication_id, actor=OWNER, reason="again")
    assert production.rows("SELECT finalized_at FROM video")[0].finalized_at is None


def test_an_expired_container_after_a_lost_answer_proves_there_is_no_post(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    handed_off(engine)
    go(engine, meta, store)
    meta.fail["publish"] = [httpx.ReadTimeout("x")]
    go(engine, meta, store, 1)
    meta.containers["91"]["status"] = "EXPIRED"
    assert go(engine, meta, store, 4).state == "RETRY_WAIT"
    go(engine, meta, store, 60)
    assert go(engine, meta, store, 62).state == "PUBLISHED"
    assert (len(meta.posts), len(meta.containers)) == (1, 2)


# --- what Meta says no to ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "state", "code"),
    [
        (refusal(9, 2207042, 403), "PROCESSING", "publish.quota_exceeded"),
        (refusal(9007, 2207027), "PROCESSING", "publish.not_ready"),
        (refusal(24, 2207008), "RETRY_WAIT", "publish.container_gone"),
        (refusal(25, 2207050, 403), "FAILED", "publish.account_restricted"),
        (refusal(100), "FAILED", "publish.invalid_request"),
        (refusal(190, 463, 401), "FAILED", "credential.rejected"),
    ],
)
def test_a_clear_no_to_publishing_leaves_no_doubt(
    engine: Engine, meta: Meta, store: FakeStore, answer: Any, state: str, code: str
) -> None:
    handed_off(engine)
    go(engine, meta, store)
    meta.fail["publish"] = [answer]
    row = go(engine, meta, store, 1)
    assert (row.state, row.error_code, row.publish_requested_at) == (state, code, None)
    if state != "FAILED":
        for minutes in (60, 62, 60 * 7, 60 * 7 + 2):
            row = go(engine, meta, store, minutes)
        assert row.state == "PUBLISHED" and len(meta.posts) == 1


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ("ERROR", "publish.processing_failed"),
        ("EXPIRED", "publish.container_gone"),
        ("IN_PROGRESS", "publish.processing_timeout"),
    ],
)
def test_a_container_that_never_gets_ready_is_replaced(
    engine: Engine, meta: Meta, store: FakeStore, status: str, code: str
) -> None:
    handed_off(engine)
    meta.new_status = status
    go(engine, meta, store)
    if status == "ERROR":
        meta.containers["91"]["status_text"] = (
            "Error: Media upload has failed with error code 2207077"
        )
    row = go(engine, meta, store, 1)
    if status in ("IN_PROGRESS", "ERROR"):
        assert row.state == "PROCESSING"
        row = go(engine, meta, store, 125)
    assert (row.state, row.error_code) == ("RETRY_WAIT", code)
    meta.new_status = "FINISHED"
    go(engine, meta, store, 300)
    assert go(engine, meta, store, 302).state == "PUBLISHED"


def test_retries_end(engine: Engine, meta: Meta, store: FakeStore) -> None:
    handed_off(engine)
    meta.fail["create"] = [httpx.Response(503) for _ in range(50)]
    for hours in range(100):
        row = go(engine, meta, store, 60 * hours)
    assert (row.state, row.attempts) == ("FAILED", publishing.MAX_ATTEMPTS)


def test_a_refused_token_stops_both_brands_until_the_owner_connects_again(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    handed_off(engine)
    link(engine, "ig-science", "science")
    meta.fail["create"] = [refusal(190, 460, 401)]
    assert go(engine, meta, store).error_code == "credential.rejected"
    with engine.begin() as conn:
        found = {d.id: d.readiness for d in destinations.list_all(conn)}
        assert found["ig"] == found["ig-science"] == "credential_rejected"
        assert found["youtube"] == "ready"
        credentials.store(conn, VAULT, "account:ig-main", TOKEN, actor=OWNER)
        assert destinations.get(conn, "ig-science").readiness == "ready"


def test_a_signed_link_serves_only_one_promoted_artifact_for_a_short_time(
    api: TestClient, engine: Engine
) -> None:
    store = api.app.state.store
    store.initialize()
    artifact_id = uuid4()
    upload = store.upload(100)
    upload.write(b"video-bytes")
    measured = upload.seal()
    key = object_key(artifact_id)
    upload.commit(key)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO artifact (id, artifact_type, media_type, state, storage_provider, "
                "object_key, size_bytes, sha256, promoted_at) VALUES (:i, 'media.video', "
                "'video/mp4', 'PROMOTED', :p, :k, :s, :h, now())"
            ),
            {
                "i": artifact_id,
                "p": api.app.state.storage.provider,
                "k": key,
                "s": measured.size_bytes,
                "h": measured.sha256,
            },
        )
    secret = KEY.get_secret_value()
    now = int(datetime.now(UTC).timestamp())
    api.cookies.clear()  # a platform fetcher has no owner session
    path = "/v1/owner/publishing/instagram/source"
    token = media_fetch.mint(secret, str(artifact_id), now + 60)
    reply = api.get(f"{path}/{token}.mp4")
    assert reply.status_code == 200 and reply.content == b"video-bytes"
    assert reply.headers["content-type"].startswith("video/mp4")
    assert reply.headers["content-disposition"].startswith("inline")
    assert reply.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in reply.headers["content-security-policy"]
    partial = api.get(f"{path}/{token}.mp4", headers={"Range": "bytes=1-3"})
    assert (partial.status_code, partial.content) == (206, b"ide")
    expired = media_fetch.mint(secret, str(artifact_id), now - 1)
    assert api.get(f"{path}/{expired}.mp4").status_code == 404
    forged = media_fetch.mint("another-key", str(artifact_id), now + 60)
    assert api.get(f"{path}/{forged}.mp4").status_code == 404
    unknown = media_fetch.mint(secret, str(uuid4()), now + 60)
    assert api.get(f"{path}/{unknown}.mp4").status_code == 404
    assert api.get(f"{path}/{token}").status_code == 404
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET state = 'QUARANTINED' WHERE id = :i"), {"i": artifact_id}
        )
    assert api.get(f"{path}/{token}.mp4").status_code == 404
    assert media_fetch.open(secret, media_fetch.mint(secret, str(artifact_id), now + 60), now) == (
        str(artifact_id)
    )


def test_the_owner_is_asked_to_connect_again_before_and_after_a_login_ends(
    engine: Engine,
) -> None:
    ready(engine)
    connect_account(engine)
    link(engine)
    now = datetime.now(UTC)

    def ask(ends: datetime) -> list[str]:
        with engine.begin() as conn:
            publishing_accounts.record_token_expiry(conn, "ig-main", ends)
            for _ in range(2):  # one message per event, however often it is looked at
                notifications.enqueue_account_reconnect(conn, now=now)
            return [
                notifications.format_message(r.kind, r.payload, "https://d.example")
                for r in conn.execute(text("SELECT kind, payload FROM notification ORDER BY id"))
                if r.kind == notifications.KIND_ACCOUNT_RECONNECT
            ]

    assert ask(now + timedelta(days=30)) == []
    assert "ends soon" in ask(now + timedelta(days=3))[-1]
    with engine.begin() as conn:
        assert destinations.get(conn, "ig").readiness == "ready"
    sent = ask(now - timedelta(minutes=1))
    assert len(sent) == 2 and "has ended" in sent[-1] and TOKEN not in "".join(sent)
    with engine.begin() as conn:
        assert destinations.get(conn, "ig").readiness == "credential_rejected"


def test_the_limit_of_the_account_is_the_one_meta_reports(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    handed_off(engine)
    meta.used = meta.total = 50
    row = go(engine, meta, store)
    assert (row.state, row.error_code) == ("RETRY_WAIT", "publish.quota_exceeded")
    assert meta.containers == {}
    meta.used = 49
    go(engine, meta, store, 60 * 7)
    # It filled up while the container was being prepared: wait with the same container.
    meta.used = 50
    assert go(engine, meta, store, 60 * 7 + 1).error_code == "publish.quota_exceeded"
    meta.used = 0
    assert go(engine, meta, store, 60 * 9).state == "PUBLISHED"
    assert len(meta.containers) == 1


def test_a_container_of_another_account_is_never_published(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    handed_off(engine)
    go(engine, meta, store)
    with engine.begin() as conn:
        publishing_accounts.select_remote(
            conn, "ig-main", [Choice("222", "other")], wanted="222", actor=OWNER
        )
    row = go(engine, meta, store, 1)
    assert (row.state, row.error_code) == ("RETRY_WAIT", "publish.account_changed")
    assert meta.posts == []


# --- a chosen time ----------------------------------------------------------------------------


def test_a_schedule_is_kept_here_and_nothing_is_public_before_it(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    handed_off(engine, publish_at=NOW + timedelta(hours=5))
    assert go(engine, meta, store) is None and meta.calls == []
    row = go(engine, meta, store, 60 * 5 - 10)  # prepared shortly before
    assert row.state == "PROCESSING"
    assert go(engine, meta, store, 60 * 5 - 5).state == "PROCESSING"
    assert meta.posts == []
    assert go(engine, meta, store, 60 * 5 + 1).state == "PUBLISHED"


def test_a_schedule_missed_by_a_day_is_not_sent_by_itself(
    engine: Engine, meta: Meta, store: FakeStore
) -> None:
    handed_off(engine, publish_at=NOW + timedelta(hours=5))
    row = go(engine, meta, store, 60 * 30)
    assert (row.state, row.error_code) == ("FAILED", "publish.schedule_passed")
    assert meta.calls == []


# --- the caption ------------------------------------------------------------------------------

FOOTER = {"text": "", "links": [{"label": "YouTube", "url": "https://www.youtube.com/@example"}]}


def metadata(description: str, tags: list[str] | None = None) -> publish_metadata.Metadata:
    return publish_metadata.resolve(None, {"description": description, "tags": tags or []}, {})


def test_a_long_description_is_shortened_and_credits_and_links_are_not() -> None:
    credits = [
        Credit("pexels", f"Name {n}", "Pexels License", f"https://example.org/{n}")
        for n in range(8)
    ]
    made = instagram.caption(metadata("word " * 1000, ["Space", "Moon"]), credits, FOOTER)
    assert instagram.caption_length(made) <= instagram.CAPTION_CHARS
    assert made.startswith("word word") and "word…" in made
    assert "Name 7" in made and "https://www.youtube.com/@example" in made
    # An emoji counts twice, so the limit holds however Instagram counts it.
    assert instagram.caption_length(instagram.shorten("😀" * 2000, 100)) <= 100


def test_hashtags_come_from_the_tags_and_stay_within_the_limit() -> None:
    made = instagram.caption(metadata("Text #Moon", ["moon", "deep space", "!!"]), [], None)
    assert made == "Text #Moon\n\n#deepspace"
    many = instagram.caption(metadata("T", [f"tag{n}" for n in range(60)]), [], None)
    assert many.count("#") == instagram.CAPTION_HASHTAGS


# --- the account in the dashboard -------------------------------------------------------------


def account_ready(api: TestClient, meta: Meta) -> dict[str, list[str]]:
    for name, value in (
        ("meta.app_id", "123"),
        ("meta.app_secret", APP_SECRET),
        ("meta.login_config_id", "456"),
    ):
        reply = api.put(f"/v1/owner/credentials/{name}", json={"value": value}, headers=WRITE)
        assert reply.status_code < 300, reply.text
    body = {"id": "ig-main", "platform": "instagram", "label": "Main"}
    assert api.post("/v1/owner/publishing-accounts", json=body, headers=WRITE).status_code == 201
    api.app.state.http_factory = meta.client  # type: ignore[attr-defined]
    reply = api.post("/v1/owner/publishing-accounts/ig-main/connect", headers=WRITE)
    assert reply.status_code == 200, reply.text
    parts = urlsplit(reply.json()["authorization_url"])
    assert parts.hostname == "www.facebook.com" and APP_SECRET not in reply.text
    return parse_qs(parts.query)


def come_back(api: TestClient, **params: str) -> str:
    reply = api.get(
        "/v1/owner/oauth/callback", params=params, headers=REMOTE, follow_redirects=False
    )
    assert TOKEN not in str(reply.headers)
    return str(reply.headers["location"])


def test_one_login_serves_two_brands(api: TestClient, engine: Engine, meta: Meta) -> None:
    query = account_ready(api, meta)
    assert query["config_id"] == ["456"]
    assert query["redirect_uri"] == [f"{ORIGIN}/api/v1/owner/oauth/callback"]
    state = query["state"][0]
    assert come_back(api, code="c", state=state).endswith("oauth-berhasil")
    assert come_back(api, code="c", state=state).endswith("oauth-gagal")  # works once

    for brand in ("science", "storytelling"):
        body = {
            "id": f"ig-{brand}",
            "platform": "instagram",
            "brand_id": brand,
            "label": brand,
            "account_id": "ig-main",
        }
        made = api.post("/v1/owner/destinations", json=body, headers=WRITE)
        assert made.status_code == 201, made.text
        api.patch(f"/v1/owner/destinations/ig-{brand}", json={"enabled": True}, headers=WRITE)
    found = api.get("/v1/owner/destinations", headers=REMOTE).json()
    assert {d["readiness"] for d in found} == {"ready"}
    reply = api.get("/v1/owner/publishing-accounts", headers=REMOTE)
    (account,) = reply.json()
    assert (account["state"], account["handle"], account["remote_id"]) == ("ready", "ig", USER)
    assert account["destinations"] == ["ig-science", "ig-storytelling"]
    expires = datetime.fromisoformat(account["token_expires_at"])
    assert expires - datetime.now(UTC) > timedelta(days=59) and TOKEN not in reply.text
    with engine.connect() as conn:
        assert credentials.read(conn, VAULT, "account:ig-main") == TOKEN  # the 60-day one

    own = api.put(
        "/v1/owner/destinations/ig-science/credential", json={"value": "x"}, headers=WRITE
    )
    assert own.json()["error"]["code"] == "destination.uses_account"
    used = api.delete("/v1/owner/publishing-accounts/ig-main", headers=WRITE)
    assert used.json()["error"]["code"] == "account.in_use"
    off = api.post("/v1/owner/publishing-accounts/ig-main/disconnect", headers=WRITE).json()
    assert (off["state"], off["remote_id"]) == ("disconnected", None)
    found = api.get("/v1/owner/destinations", headers=REMOTE).json()
    assert {d["readiness"] for d in found} == {"credential_missing"}


def test_the_owner_picks_when_a_login_reaches_several_accounts(
    api: TestClient, engine: Engine, meta: Meta
) -> None:
    def check(**body: str) -> Any:
        path = "/v1/owner/publishing-accounts/ig-main/check"
        return api.post(path, json=body, headers=WRITE).json()

    meta.pages.append({"id": "2", "instagram_business_account": {"id": "222", "username": "b"}})
    state = account_ready(api, meta)["state"][0]
    assert come_back(api, code="c", state=state).endswith("oauth-berhasil")
    found = check()
    assert found["account"]["state"] == "choose"
    assert [c["handle"] for c in found["choices"]] == ["b", "ig"]
    assert check(remote_id="999")["error"]["code"] == "account.choice_unknown"
    assert check(remote_id="222")["account"]["handle"] == "b"
    assert check()["account"]["remote_id"] == "222"  # a later check keeps the choice

    meta.pages = []
    assert check()["error"]["code"] == "account.none_found"
    meta.fail["accounts"] = [refusal(190, 463, 401)]
    assert check()["error"]["code"] == "credential.rejected"
    (account,) = api.get("/v1/owner/publishing-accounts", headers=REMOTE).json()
    assert account["state"] == "rejected"


def test_a_login_without_a_token_stores_nothing(
    api: TestClient, engine: Engine, meta: Meta
) -> None:
    state = account_ready(api, meta)["state"][0]
    meta.fail["token"] = [refusal(100)]
    assert come_back(api, code="c", state=state).endswith("oauth-gagal")
    (account,) = api.get("/v1/owner/publishing-accounts", headers=REMOTE).json()
    assert account["state"] == "disconnected"


# --- a video that is already on YouTube -------------------------------------------------------


def test_a_published_video_goes_to_instagram_only_when_the_owner_asks(
    api: TestClient,
    engine: Engine,
    storage: Any,
    meta: Meta,
    store: FakeStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Published before protection and before Instagram, as the videos on PROD were.
    monkeypatch.setattr(video_protection, "PASS_SECONDS", 3600)
    api.app.state.storage = storage  # type: ignore[attr-defined]
    ready(engine)
    master = of_video(engine, running_check(engine))
    owned(engine)
    master.decide()
    master.hand_off()
    run(engine, FakeAdapter(Remote("yt-1", "https://www.youtube.com/watch?v=yt-1")), store, NOW)
    before = master.rows("SELECT * FROM artifact WHERE id = :a", a=master.video)
    monkeypatch.setenv("VE_MEDIA_PROTECTION", "1")
    connect_account(engine)
    link(engine)
    with engine.begin() as conn:
        description_footer.save(
            conn,
            text="",
            links=[],
            profiles=[("youtube", "YouTube", "https://www.youtube.com/@example")],
            actor=OWNER,
        )

    def others() -> Any:
        return api.get(f"/v1/owner/videos/{VIDEO}/other-platforms", headers=REMOTE).json()

    assert others()["protection"] == "waiting_logo"
    save_logo(engine, storage)
    # No backfill: the automatic pass does not touch a published video, and nothing is queued.
    assert protect(engine, storage) == 0
    assert publication.auto_pass(engine) == 0
    assert go(engine, meta, store) is None and meta.calls == []
    found = others()
    assert (found["protection"], found["review_artifact_id"]) == ("needed", None)
    assert [(t["destination_id"], t["state"]) for t in found["targets"]] == [("ig", "ready")]

    asked = api.post(f"/v1/owner/protection/sources/{master.video}", headers=WRITE)
    assert asked.status_code < 300, asked.text
    assert others()["protection"] == "running"
    (planned,) = master.rows(
        "SELECT object_key FROM artifact WHERE artifact_type = 'protection.plan'"
    )
    # The brand publishes to Instagram, so the copy is made to its file rules.
    assert '"delivery":"instagram"' in storage.store().readable_path(planned.object_key).read_text()
    copy = copy_of(master, run_protection(engine, storage))
    protect(engine, storage)
    found = others()
    assert (found["protection"], found["review_artifact_id"]) == ("ready", str(copy.video))
    # The new check and the new approval are separate from the ones of the YouTube upload.
    assert go(engine, meta, store) is None
    (item,) = api.get(f"/v1/owner/reviews?artifact_id={copy.video}", headers=REMOTE).json()["items"]
    assert item["protection"]["state"] == "protected"
    plan = api.get(f"/v1/owner/publication-plan?artifact_id={copy.video}", headers=REMOTE).json()
    assert plan["approve"] == ["ig"]
    body = {"artifact_id": str(copy.video), "sha256": plan["sha256"], "destinations": ["ig"]}
    approved = api.post("/v1/owner/publication-approvals", json=body, headers=WRITE)
    assert approved.status_code == 201, approved.text

    go(engine, meta, store)
    assert go(engine, meta, store, 1).state == "PUBLISHED"
    (target,) = [t for t in plan["targets"] if t["platform"] == "instagram"]
    assert meta.posts[0]["caption"] == target["caption"]  # what the owner saw is what went out
    assert others()["targets"][0]["state"] == "done"
    assert master.rows("SELECT * FROM artifact WHERE id = :a", a=master.video) == before
    assert len(master.rows("SELECT * FROM publication WHERE destination = 'youtube'")) == 1
