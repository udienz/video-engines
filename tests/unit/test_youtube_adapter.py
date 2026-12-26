"""The YouTube adapter against a fake transport.

These tests prove the adapter follows the documented requests and maps each answer to a stable
code. They do not prove YouTube accepts them: it has never been run against YouTube itself.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from ve_orchestrator.publish_metadata import Metadata
from ve_orchestrator.publishing import (
    GOOGLE_TOKEN_URL,
    YOUTUBE_UPLOAD_URL,
    Options,
    Secrets,
    UploadError,
    Video,
    YouTubeAdapter,
)

SECRETS = Secrets(token="refresh-1", client_id="client-1", client_secret="secret-1")
OPTIONS = Options(privacy="private", category_id="27")
UPLOAD_LOCATION = "https://upload.example/session/abc"
BYTES = b"not really a video" * 100


@pytest.fixture
def video(tmp_path: Path) -> Video:
    path = tmp_path / "video.mp4"
    path.write_bytes(BYTES)
    return Video(path, "A title", Metadata())


def adapter(handler: Callable[[httpx.Request], httpx.Response]) -> YouTubeAdapter:
    return YouTubeAdapter(httpx.Client(transport=httpx.MockTransport(handler)))


def token_ok() -> httpx.Response:
    return httpx.Response(200, json={"access_token": "access-1", "expires_in": 3600})


def route(**answers: httpx.Response | Callable[[httpx.Request], httpx.Response]) -> Callable:
    """token, start, send: one answer for each of the three requests."""

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == GOOGLE_TOKEN_URL:
            kind = "token"
        elif request.url.host == "upload.example":
            kind = "send"
        else:
            kind = "start"
        answer = answers.get(kind)
        assert answer is not None, f"unexpected {kind} request"
        return answer(request) if callable(answer) else answer

    return handler


def started() -> httpx.Response:
    return httpx.Response(200, headers={"Location": UPLOAD_LOCATION})


def code_of(handler: Callable, video: Video) -> UploadError:
    with pytest.raises(UploadError) as caught:
        adapter(handler).upload(video, OPTIONS, SECRETS)
    return caught.value


def test_a_video_is_uploaded_with_the_documented_requests(video: Video) -> None:
    seen: list[httpx.Request] = []

    def record(answer: httpx.Response) -> Callable[[httpx.Request], httpx.Response]:
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if request.url.host == "upload.example":
                assert request.read() == BYTES
            return answer

        return handler

    handler = route(
        token=record(token_ok()),
        start=record(started()),
        send=record(httpx.Response(200, json={"id": "vid123"})),
    )
    remote = adapter(handler).upload(video, OPTIONS, SECRETS)

    assert (remote.id, remote.url) == ("vid123", "https://www.youtube.com/watch?v=vid123")
    token, start, send = seen
    assert parse_qs(token.read().decode()) == {
        "grant_type": ["refresh_token"],
        "refresh_token": ["refresh-1"],
        "client_id": ["client-1"],
        "client_secret": ["secret-1"],
    }
    assert str(start.url).startswith(YOUTUBE_UPLOAD_URL)
    assert start.url.params["uploadType"] == "resumable"
    assert start.url.params["part"] == "snippet,status"
    assert start.headers["authorization"] == "Bearer access-1"
    assert start.headers["x-upload-content-length"] == str(len(BYTES))
    body = start.read().decode()
    assert '"privacyStatus":"private"' in body.replace(" ", "")
    assert '"categoryId":"27"' in body.replace(" ", "")
    assert send.method == "PUT" and send.headers["content-length"] == str(len(BYTES))


def test_a_long_title_is_cut_to_what_youtube_allows(tmp_path: Path) -> None:
    path = tmp_path / "v.mp4"
    path.write_bytes(b"x")
    sent: list[str] = []

    def start(request: httpx.Request) -> httpx.Response:
        sent.append(request.read().decode())
        return started()

    handler = route(token=token_ok(), start=start, send=httpx.Response(200, json={"id": "v"}))
    adapter(handler).upload(Video(path, "t" * 300, Metadata()), OPTIONS, SECRETS)
    assert '"title":"' + "t" * 100 + '"' in sent[0].replace(" ", "")


@pytest.mark.parametrize(
    ("answer", "code", "retry", "rejects"),
    [
        (httpx.Response(400, json={"error": "invalid_grant"}), "credential.rejected", False, True),
        (
            httpx.Response(400, json={"error": "unauthorized_client"}),
            "credential.rejected",
            False,
            True,
        ),
        (
            httpx.Response(401, json={"error": "invalid_client"}),
            "publish.client_rejected",
            False,
            False,
        ),
        (httpx.Response(503), "publish.platform_unavailable", True, False),
        (httpx.Response(429), "publish.platform_unavailable", True, False),
        (
            httpx.Response(400, json={"error": "invalid_request"}),
            "publish.token_refused",
            False,
            False,
        ),
        (httpx.Response(200, json={}), "publish.token_refused", False, False),
    ],
)
def test_each_answer_to_the_token_request_has_one_code(
    video: Video, answer: httpx.Response, code: str, retry: bool, rejects: bool
) -> None:
    error = code_of(route(token=answer), video)
    assert (error.code, error.retry, error.rejects_credential) == (code, retry, rejects)


@pytest.mark.parametrize(
    ("answer", "code", "retry", "rejects"),
    [
        (httpx.Response(401), "credential.rejected", False, True),
        (
            httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}}),
            "publish.quota_exceeded",
            True,
            False,
        ),
        (
            httpx.Response(403, json={"error": {"errors": [{"reason": "uploadLimitExceeded"}]}}),
            "publish.quota_exceeded",
            True,
            False,
        ),
        (
            httpx.Response(403, json={"error": {"errors": [{"reason": "forbidden"}]}}),
            "publish.forbidden",
            False,
            False,
        ),
        (httpx.Response(400), "publish.invalid_request", False, False),
        (httpx.Response(500), "publish.platform_unavailable", True, False),
        (httpx.Response(200), "publish.platform_unavailable", True, False),  # no Location
    ],
)
def test_each_answer_to_the_start_request_has_one_code(
    video: Video, answer: httpx.Response, code: str, retry: bool, rejects: bool
) -> None:
    error = code_of(route(token=token_ok(), start=answer), video)
    assert (error.code, error.retry, error.rejects_credential) == (code, retry, rejects)


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(500), httpx.Response(200, json={}), httpx.Response(200, text="not json")],
)
def test_a_send_that_does_not_end_in_a_video_id_is_never_retried_by_itself(
    video: Video, answer: httpx.Response
) -> None:
    error = code_of(route(token=token_ok(), start=started(), send=answer), video)
    assert (error.code, error.retry) == ("publish.upload_interrupted", False)


def test_a_connection_lost_while_sending_is_never_retried_by_itself(video: Video) -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadError("connection reset", request=request)

    error = code_of(route(token=token_ok(), start=started(), send=broken), video)
    assert (error.code, error.retry) == ("publish.upload_interrupted", False)


def test_a_connection_lost_before_the_video_leaves_can_be_retried(video: Video) -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    assert code_of(route(token=broken), video).retry is True
    error = code_of(route(token=token_ok(), start=broken), video)
    assert (error.code, error.retry) == ("publish.network", True)


# --- the fields the owner agreed to (issue #136) --------------------------------------------


def sent_resource(video: Video, options: Options = OPTIONS) -> dict:
    import json

    sent: list[dict] = []

    def start(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.read()))
        return started()

    handler = route(token=token_ok(), start=start, send=httpx.Response(200, json={"id": "v"}))
    adapter(handler).upload(video, options, SECRETS)
    return sent[0]


def test_a_video_with_no_metadata_sends_only_the_title_category_and_privacy(video: Video) -> None:
    body = sent_resource(video)
    assert body == {
        "snippet": {"title": "A title", "categoryId": "27"},
        "status": {"privacyStatus": "private"},
    }


def test_every_agreed_field_is_sent_under_its_youtube_name(tmp_path: Path) -> None:
    path = tmp_path / "v.mp4"
    path.write_bytes(b"x")
    metadata = Metadata(
        description="About fractals",
        tags=("fractal", "math"),
        language="id",
        audio_language="id-ID",
        license="creative_commons",
        embeddable=True,
        public_stats_viewable=False,
        contains_synthetic_media=True,
        made_for_kids=False,
    )
    body = sent_resource(Video(path, "T", metadata), Options("unlisted", "22"))
    assert body["snippet"] == {
        "title": "T",
        "categoryId": "22",
        "description": "About fractals",
        "tags": ["fractal", "math"],
        "defaultLanguage": "id",
        "defaultAudioLanguage": "id-ID",
    }
    assert body["status"] == {
        "privacyStatus": "unlisted",
        "license": "creativeCommon",
        "embeddable": True,
        "publicStatsViewable": False,
        "containsSyntheticMedia": True,
        "selfDeclaredMadeForKids": False,
    }


def test_the_standard_license_is_youtubes_own(tmp_path: Path) -> None:
    path = tmp_path / "v.mp4"
    path.write_bytes(b"x")
    body = sent_resource(Video(path, "T", Metadata(license="standard")))
    assert body["status"]["license"] == "youtube"


def test_a_scheduled_video_is_private_until_youtube_publishes_it(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta, timezone

    path = tmp_path / "v.mp4"
    path.write_bytes(b"x")
    wib = timezone(timedelta(hours=7))
    when = datetime(2026, 12, 5, 19, 30, tzinfo=wib)
    body = sent_resource(Video(path, "T", Metadata(), when), Options("public", "27"))
    assert (
        body["status"]["privacyStatus"] == "private"
    )  # the setting says public; the schedule wins
    assert body["status"]["publishAt"] == "2026-12-05T12:30:00Z"
    assert when.astimezone(UTC).hour == 12


def thumbnail_handler(answer: httpx.Response, seen: list[httpx.Request]) -> Callable:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == GOOGLE_TOKEN_URL:
            return token_ok()
        seen.append(request)
        return answer

    return handler


def test_a_thumbnail_is_sent_to_the_thumbnail_endpoint(tmp_path: Path) -> None:
    image = tmp_path / "t.png"
    image.write_bytes(b"png-bytes")
    seen: list[httpx.Request] = []
    adapter(thumbnail_handler(httpx.Response(200, json={}), seen)).set_thumbnail(
        "vid9", image, "image/png", SECRETS
    )
    (request,) = seen
    assert request.url.path == "/upload/youtube/v3/thumbnails/set"
    assert request.url.params["videoId"] == "vid9"
    assert request.headers["content-type"] == "image/png"
    assert request.headers["authorization"] == "Bearer access-1"
    assert request.read() == b"png-bytes"


@pytest.mark.parametrize(
    ("status", "code", "retry", "rejects"),
    [
        (401, "credential.rejected", False, True),
        (403, "publish.thumbnail_forbidden", False, False),
        (404, "publish.thumbnail_not_ready", True, False),
        (400, "publish.thumbnail_not_ready", True, False),
        (503, "publish.thumbnail_not_ready", True, False),
        (413, "publish.thumbnail_refused", False, False),
    ],
)
def test_each_answer_to_the_thumbnail_request_has_one_code(
    tmp_path: Path, status: int, code: str, retry: bool, rejects: bool
) -> None:
    image = tmp_path / "t.png"
    image.write_bytes(b"x")
    with pytest.raises(UploadError) as caught:
        adapter(thumbnail_handler(httpx.Response(status), [])).set_thumbnail(
            "v", image, "image/png", SECRETS
        )
    error = caught.value
    assert (error.code, error.retry, error.rejects_credential) == (code, retry, rejects)


def test_category_translations_notification_and_playlist_reach_youtube(tmp_path: Path) -> None:
    path = tmp_path / "v.mp4"
    path.write_bytes(b"x")
    metadata = Metadata(
        language="id-ID",
        category_id="28",
        notify_subscribers=False,
        localizations={"en": {"title": "Why"}, "id": {"title": "own language"}},
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if str(request.url) == GOOGLE_TOKEN_URL:
            return token_ok()
        if request.url.host == "upload.example":
            return httpx.Response(200, json={"id": "v"})
        return started() if request.url.path.startswith("/upload") else httpx.Response(200, json={})

    youtube = adapter(handler)
    youtube.upload(Video(path, "T", metadata), OPTIONS, SECRETS)
    start = seen[1]
    assert start.url.params["part"] == "snippet,status,localizations"
    assert start.url.params["notifySubscribers"] == "false"
    body = json.loads(start.read())
    assert body["snippet"]["categoryId"] == "28"
    assert body["localizations"] == {"en": {"title": "Why", "description": ""}}

    youtube.add_to_playlist("v", "PL0123456789", SECRETS)
    assert json.loads(seen[-1].read())["snippet"] == {
        "playlistId": "PL0123456789",
        "resourceId": {"kind": "youtube#video", "videoId": "v"},
    }
