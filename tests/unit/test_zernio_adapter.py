"""Unit tests for the thin Zernio adapter (no network; fake HTTPX transport)."""

from __future__ import annotations

import inspect
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx
import pytest

from ve_orchestrator import zernio

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "zernio"
SECRET = "sk_test_canary_adapter_secret"
API = "https://api.zernio.com/v2"


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


class RecordingTransport(httpx.BaseTransport):
    def __init__(self, responder: Callable[[httpx.Request], httpx.Response]) -> None:
        self._responder = responder
        self.requests: list[httpx.Request] = []
        self.closed = False

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        return self._responder(request)

    def close(self) -> None:
        self.closed = True


def respond(status: int = 200, body: object = None, headers: dict[str, str] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        content = json.dumps(body if body is not None else {}).encode()
        return httpx.Response(
            status, content=content, headers={"Content-Type": "application/json", **(headers or {})}
        )

    return handler


def make_adapter(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[zernio.ZernioAdapter, RecordingTransport]:
    transport = RecordingTransport(handler)
    return zernio.ZernioAdapter(SECRET, transport=transport), transport


def test_locked_sdk_version_and_signatures() -> None:
    assert version("zernio-sdk") == "1.6.483"
    from zernio import Zernio
    from zernio.v2 import ZernioV2Error

    assert ZernioV2Error is zernio.ZernioV2Error
    client = Zernio(api_key=SECRET, v2={"timeout": 15, "max_retries": 0})
    methods = {
        "profiles.list_profiles": client.v2.profiles.list_profiles,
        "profiles.create_profile": client.v2.profiles.create_profile,
        "connections.create_connection": client.v2.connections.create_connection,
        "connections.get_connection": client.v2.connections.get_connection,
        "connections.complete_connection": client.v2.connections.complete_connection,
        "accounts.list_accounts": client.v2.accounts.list_accounts,
        "accounts.get_publishing_limits": client.v2.accounts.get_publishing_limits,
        "media.create_media_upload": client.v2.media.create_media_upload,
        "media.complete_media_upload": client.v2.media.complete_media_upload,
        "posts.validate_post": client.v2.posts.validate_post,
        "posts.create_post": client.v2.posts.create_post,
        "posts.get_post": client.v2.posts.get_post,
        "jobs.get_job": client.v2.jobs.get_job,
    }
    for name, method in methods.items():
        signature = inspect.signature(method)
        assert any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in signature.parameters.values()
        ), name
    assert "query" in inspect.signature(client.v2.posts.get_post).parameters
    source = Path(zernio.__file__).read_text()
    for forbidden in ("wait_for_job", "client.posts", "/v1/media/presign", "tiktokSettings", "mcp"):
        assert forbidden not in source.lower()
    for env_name in ("ZERNIO_API_KEY", "LATE_API_KEY"):
        assert env_name not in source


def test_build_client_disables_retries_and_rejects_blank_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    class FakeZernio:
        def __init__(self, **kwargs: Any) -> None:
            calls.append(kwargs)

    monkeypatch.setattr(zernio, "Zernio", FakeZernio)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    zernio.build_client(SECRET, transport=transport)
    assert calls == [
        {
            "api_key": SECRET,
            "v2": {"timeout": 15, "max_retries": 0},
            "transport": transport,
        }
    ]
    monkeypatch.setenv("ZERNIO_API_KEY", "sk_test_env_fallback")
    monkeypatch.setenv("LATE_API_KEY", "sk_test_env_fallback_two")
    for blank in ("", "   ", "\t"):
        with pytest.raises(ValueError, match=r"zernio\.credential_missing"):
            zernio.build_client(blank)
        with pytest.raises(ValueError, match=r"zernio\.credential_missing"):
            zernio.ZernioAdapter(blank)
    assert len(calls) == 1
    zernio.build_client("sk_test_explicit", transport=transport)
    assert calls[-1]["api_key"] == "sk_test_explicit"


def test_list_profiles_pagination_and_empty() -> None:
    pages = [
        {
            "data": [{"id": "prof_1", "name": "One", "timezone": "Asia/Jakarta"}],
            "pagination": {"hasMore": True, "nextCursor": "cursor-profiles"},
        },
        {
            "data": [{"id": "prof_2", "name": "Two"}],
            "pagination": {"hasMore": False, "nextCursor": None},
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = pages[0] if "cursor" not in request.url.params else pages[1]
        return httpx.Response(200, json=body)

    with make_adapter(handler)[0] as adapter:
        profiles = adapter.list_profiles()
    assert [profile.id for profile in profiles] == ["prof_1", "prof_2"]
    assert isinstance(profiles[0], zernio.Profile)

    empty, transport = make_adapter(
        respond(200, {"data": [], "pagination": {"hasMore": False, "nextCursor": None}})
    )
    with empty:
        assert empty.list_profiles() == []
    assert len(transport.requests) == 1
    assert transport.closed

    malformed, _ = make_adapter(respond(200, {"data": []}))
    with malformed, pytest.raises(zernio.ZernioAdapterError) as caught:
        malformed.list_profiles()
    assert caught.value.code == "zernio.invalid_response"

    repeated, _ = make_adapter(
        respond(
            200,
            {
                "data": [],
                "pagination": {"hasMore": True, "nextCursor": "loop"},
            },
        )
    )
    with repeated, pytest.raises(zernio.ZernioAdapterError) as caught:
        repeated.list_profiles()
    assert caught.value.code == "zernio.invalid_response"


def test_list_accounts_pagination_two_similar_accounts_and_platform_filter() -> None:
    page1 = load("accounts-list-page1.json")
    page2 = load("accounts-list-page2.json")

    def handler(request: httpx.Request) -> httpx.Response:
        body = page1 if "cursor" not in request.url.params else page2
        return httpx.Response(200, json=body)

    adapter, transport = make_adapter(handler)
    with adapter:
        accounts = adapter.list_accounts()
    assert [account.id for account in accounts] == [
        "acc_tiktok_example",
        "acc_tiktok_example_two",
    ]
    assert accounts[0].username != accounts[1].username
    assert len(transport.requests) == 2
    assert transport.requests[0].url.params["platform"] == "tiktok"
    assert transport.requests[1].url.params["cursor"] == "cursor-page-2"
    assert transport.requests[0].headers["Authorization"] == f"Bearer {SECRET}"


def test_profile_connection_calls_use_sdk_and_idempotency_header() -> None:
    profile = {"id": "prof_new", "name": "Owner Choice"}
    connection = load("connection-connected.json")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/profiles" and request.method == "POST":
            return httpx.Response(201, json=profile)
        if request.url.path == "/v2/connections" and request.method == "POST":
            return httpx.Response(201, json=connection)
        if request.url.path == "/v2/connections/conn_example_01" and request.method == "GET":
            return httpx.Response(200, json=connection)
        if request.url.path == "/v2/connections/conn_example_01/complete":
            return httpx.Response(200, json=connection)
        raise AssertionError(request.url)

    adapter, transport = make_adapter(handler)
    with adapter:
        created = adapter.create_profile("Owner Choice", idempotency_key="key-profile-1")
        connected = adapter.create_connection(
            profile_id="prof_example_01",
            redirect_url="https://studio.example.invalid/oauth/callback",
            reconnect_account_id="acc_tiktok_example",
            idempotency_key="key-conn-1",
        )
        fetched = adapter.get_connection("conn_example_01")
        completed = adapter.complete_connection(
            "conn_example_01", option_ids=["option-page-1"]
        )
        with pytest.raises(ValueError, match=r"zernio\.idempotency_key_missing"):
            adapter.create_profile("Again", idempotency_key=" ")
        with pytest.raises(ValueError, match=r"zernio\.option_ids_missing"):
            adapter.complete_connection("conn_example_01", option_ids=[])
    assert created.id == "prof_new"
    assert connected.account_ids == ("acc_tiktok_example",)
    assert fetched.status == "connected"
    assert completed.profile_id == "prof_example_01"
    assert transport.requests[0].headers["idempotency-key"] == "key-profile-1"
    assert json.loads(transport.requests[0].content) == {"name": "Owner Choice"}
    connection_body = json.loads(transport.requests[1].content)
    assert connection_body == {
        "platform": "tiktok",
        "profileId": "prof_example_01",
        "scopes": ["posting"],
        "redirectUrl": "https://studio.example.invalid/oauth/callback",
        "reconnectAccountId": "acc_tiktok_example",
    }
    assert transport.requests[1].headers["idempotency-key"] == "key-conn-1"
    assert json.loads(transport.requests[3].content) == {"optionIds": ["option-page-1"]}
    assert len(transport.requests) == 4


def test_limits_media_validation_create_job_and_get_post() -> None:
    created_201 = {
        "id": "post_example_01",
        "status": "scheduled",
        "platforms": [],
    }
    created_202 = load("post-create-202.json")
    published = load("post-published.json")
    state = {"post_calls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v2/accounts/acc_tiktok_example/publishing-limits":
            return httpx.Response(200, json=load("publishing-limits.json"))
        if path == "/v2/media/uploads" and request.method == "POST":
            return httpx.Response(201, json=load("media-upload-create.json"))
        if path == "/v2/media/uploads/upload_example_01/complete":
            return httpx.Response(200, json=load("media-upload-complete.json"))
        if path == "/v2/posts/validations":
            body = json.loads(request.content)
            if body == load("publish-payload.json"):
                return httpx.Response(200, json=load("post-validation-ok.json"))
            return httpx.Response(200, json=load("post-validation-failed.json"))
        if path == "/v2/posts" and request.method == "POST":
            state["post_calls"] += 1
            if state["post_calls"] == 1:
                return httpx.Response(201, json=created_201)
            return httpx.Response(202, json=created_202)
        if path == "/v2/jobs/job_post_post_example_01":
            return httpx.Response(200, json=load("job-status.json"))
        if path == "/v2/posts/post_example_01":
            return httpx.Response(200, json=published)
        if path == "/v2/posts/post_unconfirmed":
            body = dict(published)
            body["platforms"] = [
                {
                    "platform": "tiktok",
                    "accountId": "acc_tiktok_example",
                    "status": "published",
                    "platformPostId": "placeholder",
                    "publicPostUnconfirmed": True,
                    "deferral": {"reason": "tiktok_minute_cap"},
                }
            ]
            return httpx.Response(200, json=body)
        raise AssertionError(f"{request.method} {request.url}")

    adapter, transport = make_adapter(handler)
    payload = load("publish-payload.json")
    with adapter:
        limits = adapter.get_publishing_limits("acc_tiktok_example")
        upload = adapter.create_media_upload(
            filename="neutral.mp4",
            content_type="video/mp4",
            size=12345,
            idempotency_key="key-upload-1",
        )
        with pytest.raises(ValueError):
            adapter.create_media_upload(
                filename="x.mov",
                content_type="video/quicktime",
                size=10,
                idempotency_key="key-upload-2",
            )
        completed = adapter.complete_media_upload("upload_example_01")
        ok = adapter.validate_post(payload)
        failed = adapter.validate_post({"content": "bad"})
        first = adapter.create_post(payload, idempotency_key="key-post-1")
        second = adapter.create_post(payload, idempotency_key="key-post-1")
        job = adapter.get_job("job_post_post_example_01")
        post = adapter.get_post("post_example_01")
        unconfirmed = adapter.get_post("post_unconfirmed")

    assert limits.can_post_more is True
    assert limits.supports_public is True
    assert limits.max_video_duration_sec == 600
    assert upload.id == "upload_example_01"
    assert "storage.invalid" not in repr(upload)
    assert "media.zernio.com" not in repr(completed)
    assert upload.expires_in == 3600
    assert completed.status == "completed"
    assert ok.valid is True and ok.destinations[0].can_publish is True
    assert failed.valid is False and failed.issues[0].severity == "error"
    assert failed.destinations[0].can_publish is False
    assert first.http_status == 201 and first.job_id is None
    assert second.http_status == 202 and second.job_id == "job_post_post_example_01"
    assert job.status == "completed" and job.post_id == "post_example_01"
    assert post.confirmed_public is True and post.uncertain is False
    assert unconfirmed.confirmed_public is False and unconfirmed.uncertain is True
    assert unconfirmed.legs[0].deferral_reason == "tiktok_minute_cap"

    headers = {(r.method, r.url.path): r for r in transport.requests}
    post_requests = [r for r in transport.requests if r.url.path == "/v2/posts"]
    assert all(r.headers["idempotency-key"] == "key-post-1" for r in post_requests)
    assert all(json.loads(r.content) == payload for r in post_requests)
    upload_req = headers[("POST", "/v2/media/uploads")]
    assert upload_req.headers["idempotency-key"] == "key-upload-1"
    assert json.loads(upload_req.content) == {
        "filename": "neutral.mp4",
        "contentType": "video/mp4",
        "size": 12345,
    }
    assert headers[("GET", "/v2/posts/post_example_01")].url.params["include"] == "platformOptions"
    assert (
        headers[("GET", "/v2/accounts/acc_tiktok_example/publishing-limits")].url.params[
            "mediaType"
        ]
        == "video"
    )


@pytest.mark.parametrize(
    ("status", "provider_code", "expected", "uncertain"),
    [
        (400, "invalid_field_value", "zernio.invalid_request", False),
        (401, "invalid_credentials", "zernio.unauthorized", False),
        (402, "payment_required", "zernio.payment_required", False),
        (403, "insufficient_permissions", "zernio.forbidden", False),
        (404, "not_found", "zernio.not_found", False),
        (409, "duplicate_content", "zernio.conflict", False),
        (412, "account_scope_missing", "zernio.precondition_failed", False),
        (413, "payload_too_large", "zernio.too_large", False),
        (422, "account_restricted", "zernio.unprocessable", False),
        (429, "rate_limited", "zernio.rate_limited", False),
        (503, "temporarily_unavailable", "zernio.unavailable", True),
    ],
)
def test_mapped_errors_are_sanitized_and_single_attempt(
    status: int, provider_code: str, expected: str, uncertain: bool
) -> None:
    canary = "sk_canary_do_not_log https://signed.invalid/?sig=canary-query"
    envelope = {
        "error": {
            "code": provider_code,
            "type": "api_error",
            "message": canary,
            "retryable": status in (429, 503),
            "requestId": "req_canary_1",
            "accepted": ["content"],
        }
    }
    transport = RecordingTransport(
        lambda request: httpx.Response(
            status,
            json=envelope,
            headers={"Retry-After": "7", "x-request-id": "req_header"},
        )
    )
    with (
        zernio.ZernioAdapter(SECRET, transport=transport) as adapter,
        pytest.raises(zernio.ZernioAdapterError) as caught,
    ):
        adapter.create_post(load("publish-payload.json"), idempotency_key="key-1")
    error = caught.value
    assert error.code == expected
    assert error.status == status
    assert error.provider_code == provider_code
    assert error.request_id == "req_canary_1"
    assert error.uncertain is uncertain
    assert error.retry_after == 7.0
    assert error.accepted == ("content",)
    assert canary not in str(error)
    assert "canary" not in repr(error)
    assert len(transport.requests) == 1
    assert transport.requests[0].headers["idempotency-key"] == "key-1"


def test_timeout_and_malformed_create_are_uncertain() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("https://api.zernio.com/v2/posts?sig=canary")

    transport = RecordingTransport(timeout)
    with (
        zernio.ZernioAdapter(SECRET, transport=transport) as adapter,
        pytest.raises(zernio.ZernioAdapterError) as caught,
    ):
        adapter.create_post(load("publish-payload.json"), idempotency_key="key-timeout")
    assert caught.value.code == "zernio.timeout"
    assert caught.value.uncertain is True
    assert "canary" not in str(caught.value) and "canary" not in repr(caught.value)
    assert len(transport.requests) == 1

    malformed, transport2 = make_adapter(respond(200, {"unexpected": True}))
    with malformed, pytest.raises(zernio.ZernioAdapterError) as caught:
        malformed.create_post(load("publish-payload.json"), idempotency_key="key-bad-json")
    assert caught.value.code == "zernio.invalid_response"
    assert caught.value.uncertain is True
    assert len(transport2.requests) == 1


class FakeCredentials:
    def __init__(self, key: str | None) -> None:
        self.key = key
        self.calls = 0

    def api_key(self) -> str | None:
        self.calls += 1
        return self.key


def connection_handler(
    *,
    profiles: list[dict[str, Any]] | None = None,
    accounts: list[dict[str, Any]] | None = None,
    limits: dict[str, Any] | None = None,
    status_for: dict[str, int] | None = None,
) -> tuple[Callable[[httpx.Request], httpx.Response], list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.method == "GET"
        if status_for and request.url.path in status_for:
            status = status_for[request.url.path]
            return httpx.Response(
                status,
                json={
                    "error": {
                        "code": "canary_code",
                        "type": "api_error",
                        "message": "canary message",
                        "retryable": status in (429, 503),
                        "requestId": "req_check",
                    }
                },
                headers={"Retry-After": "3"},
            )
        if request.url.path == "/v2/profiles":
            body = profiles if profiles is not None else load("profiles-list.json")["data"]
            return httpx.Response(
                200,
                json={"data": body, "pagination": {"hasMore": False, "nextCursor": None}},
            )
        if request.url.path == "/v2/accounts":
            body = accounts if accounts is not None else load("accounts-list-page1.json")["data"]
            return httpx.Response(
                200,
                json={"data": body, "pagination": {"hasMore": False, "nextCursor": None}},
            )
        if request.url.path.endswith("/publishing-limits"):
            body = limits if limits is not None else load("publishing-limits.json")
            return httpx.Response(200, json=body)
        raise AssertionError(f"{request.method} {request.url}")

    return handler, seen


def test_check_connection_valid_public_and_separates_send_readiness() -> None:
    handler, seen = connection_handler()
    now = datetime(2026, 12, 30, 7, 15, tzinfo=UTC)
    result = zernio.check_connection(
        credentials=FakeCredentials(SECRET),
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=RecordingTransport(handler),
        now=now,
    )
    assert result.connection_valid is True
    assert result.send_ready is True
    assert "PUBLIC_TO_EVERYONE" in result.privacy_levels
    assert result.problems == ()
    assert result.checked_at == now and result.next_check_at is None
    assert all(request.method == "GET" for request in seen)
    assert not any("connections" in request.url.path for request in seen)
    assert not any(request.method == "POST" for request in seen)

    limited = load("publishing-limits.json")
    limited["canPostMore"] = False
    limited["privacyLevels"] = [{"value": "SELF_ONLY", "label": "Private"}]
    handler2, _ = connection_handler(limits=limited)
    result2 = zernio.check_connection(
        credentials=FakeCredentials(SECRET),
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=RecordingTransport(handler2),
        now=now,
    )
    assert result2.connection_valid is True
    assert result2.send_ready is False
    assert "zernio.posting_limit_reached" in result2.problems
    assert "zernio.public_mode_unavailable" in result2.problems
    assert result2.next_check_at == now + zernio.CHECK_RETRY_AFTER


def test_check_connection_rejects_missing_profile_account_mismatch_and_disconnect() -> None:
    now = datetime(2026, 12, 30, 7, 15, tzinfo=UTC)
    handler, seen = connection_handler()
    result = zernio.check_connection(
        credentials=FakeCredentials(SECRET),
        profile_id="prof_missing",
        account_id="acc_tiktok_example",
        transport=RecordingTransport(handler),
        now=now,
    )
    assert result.connection_valid is False
    assert result.problems == ("zernio.profile_not_found",)
    assert all(request.method == "GET" for request in seen)

    two = load("accounts-list-page1.json")["data"] + load("accounts-list-page2.json")["data"]
    handler2, _ = connection_handler(accounts=two)
    result2 = zernio.check_connection(
        credentials=FakeCredentials(SECRET),
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=RecordingTransport(handler2),
        now=now,
    )
    assert result2.connection_valid is True

    handler3, _ = connection_handler(accounts=two)
    result3 = zernio.check_connection(
        credentials=FakeCredentials(SECRET),
        profile_id="prof_example_01",
        account_id="acc_missing",
        transport=RecordingTransport(handler3),
        now=now,
    )
    assert result3.connection_valid is False
    assert result3.problems == ("zernio.account_not_found",)

    disconnected = dict(two[0], status="disconnected")
    handler4, _ = connection_handler(accounts=[disconnected])
    result4 = zernio.check_connection(
        credentials=FakeCredentials(SECRET),
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=RecordingTransport(handler4),
        now=now,
    )
    assert result4.connection_valid is False
    assert result4.problems == ("zernio.account_disconnected",)

    wrong_profile = dict(two[0], profileId="prof_other")
    handler5, _ = connection_handler(accounts=[wrong_profile])
    result5 = zernio.check_connection(
        credentials=FakeCredentials(SECRET),
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=RecordingTransport(handler5),
        now=now,
    )
    assert result5.problems == ("zernio.account_profile_mismatch",)

    wrong_platform = dict(two[0], platform="instagram")
    handler6, _ = connection_handler(accounts=[wrong_platform])
    result6 = zernio.check_connection(
        credentials=FakeCredentials(SECRET),
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=RecordingTransport(handler6),
        now=now,
    )
    assert result6.problems == ("zernio.platform_mismatch",)


def test_check_connection_empty_vault_never_uses_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZERNIO_API_KEY", "sk_test_env_canary")
    monkeypatch.setenv("LATE_API_KEY", "sk_test_env_canary_two")
    called: list[httpx.Request] = []

    def fail(request: httpx.Request) -> httpx.Response:
        called.append(request)
        raise AssertionError("no request allowed")

    credentials = FakeCredentials("")
    result = zernio.check_connection(
        credentials=credentials,
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=RecordingTransport(fail),
    )
    assert credentials.calls == 1
    assert result.connection_valid is False
    assert result.send_ready is False
    assert result.problems == ("zernio.credential_missing",)
    assert called == []


def test_check_connection_handles_401_and_402() -> None:
    now = datetime(2026, 12, 30, 7, 15, tzinfo=UTC)
    handler, _ = connection_handler(status_for={"/v2/accounts": 401})
    unauthorized = zernio.check_connection(
        credentials=FakeCredentials(SECRET),
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=RecordingTransport(handler),
        now=now,
    )
    assert unauthorized.connection_valid is False
    assert unauthorized.send_ready is False
    assert unauthorized.problems == ("zernio.unauthorized",)

    handler2, seen = connection_handler(
        status_for={"/v2/accounts/acc_tiktok_example/publishing-limits": 402}
    )
    payment = zernio.check_connection(
        credentials=FakeCredentials(SECRET),
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=RecordingTransport(handler2),
        now=now,
    )
    assert payment.connection_valid is True
    assert payment.send_ready is False
    assert payment.problems == ("zernio.payment_required",)
    assert payment.next_check_at == now + zernio.timedelta(seconds=3)
    assert all(request.method == "GET" for request in seen)


def test_module_source_avoids_forbidden_legacy_and_env_credentials() -> None:
    source = Path(zernio.__file__).read_text()
    for forbidden in (
        "wait_for_job",
        "tiktokSettings",
        "/v1/media/presign",
        "ZERNIO_API_KEY",
        "LATE_API_KEY",
        "import mcp",
        "from mcp",
    ):
        assert forbidden not in source
    assert "max_retries" in source
    assert "validate_post" in source
    assert os.path.basename(zernio.__file__) == "zernio.py"
