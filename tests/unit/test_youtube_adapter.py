"""The YouTube adapter against a fake transport.

These tests prove the adapter follows the documented requests and maps each answer to a stable
code. They do not prove YouTube accepts them: it has never been run against YouTube itself.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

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
    return Video(path, "A title")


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
    adapter(handler).upload(Video(path, "t" * 300), OPTIONS, SECRETS)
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
