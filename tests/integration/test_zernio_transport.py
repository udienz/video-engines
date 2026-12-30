"""Transport-level tests for the Zernio adapter and HTTPX streaming upload (no network)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from ve_orchestrator import zernio, zernio_transfer

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "zernio"
SECRET = "sk_test_canary_transport_secret"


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


def test_real_sdk_trace_endpoint_counts_headers_and_payload() -> None:
    page1 = load("accounts-list-page1.json")
    page2 = load("accounts-list-page2.json")
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        captured.append(
            {
                "method": request.method,
                "path": request.url.path,
                "query": dict(request.url.params),
                "headers": {key.lower(): value for key, value in request.headers.items()},
                "body": body,
            }
        )
        path = request.url.path
        if path == "/v2/profiles":
            return httpx.Response(200, json=load("profiles-list.json"))
        if path == "/v2/accounts":
            return httpx.Response(200, json=page1 if "cursor" not in request.url.params else page2)
        if path == "/v2/accounts/acc_tiktok_example/publishing-limits":
            return httpx.Response(200, json=load("publishing-limits.json"))
        if path == "/v2/media/uploads" and request.method == "POST":
            return httpx.Response(201, json=load("media-upload-create.json"))
        if path == "/v2/media/uploads/upload_example_01/complete":
            return httpx.Response(200, json=load("media-upload-complete.json"))
        if path == "/v2/posts/validations" and request.method == "POST":
            return httpx.Response(200, json=load("post-validation-ok.json"))
        if path == "/v2/posts" and request.method == "POST":
            return httpx.Response(202, json=load("post-create-202.json"))
        if path == "/v2/jobs/job_post_post_example_01":
            return httpx.Response(200, json=load("job-status.json"))
        if path == "/v2/posts/post_example_01":
            return httpx.Response(200, json=load("post-published.json"))
        raise AssertionError(f"unexpected {request.method} {request.url}")

    transport = RecordingTransport(handler)
    payload = load("publish-payload.json")
    with zernio.ZernioAdapter(SECRET, transport=transport) as adapter:
        assert [profile.id for profile in adapter.list_profiles()] == ["prof_example_01"]
        accounts = adapter.list_accounts()
        assert len(accounts) == 2
        adapter.get_publishing_limits("acc_tiktok_example")
        upload = adapter.create_media_upload(
            filename="neutral.mp4",
            content_type="video/mp4",
            size=2048,
            idempotency_key="persistent-upload-key",
        )
        assert upload.id == "upload_example_01"
        adapter.complete_media_upload("upload_example_01")
        validation = adapter.validate_post(payload)
        assert validation.valid is True
        created = adapter.create_post(payload, idempotency_key="persistent-post-key")
        assert created.http_status == 202
        assert created.job_id == "job_post_post_example_01"
        adapter.get_job("job_post_post_example_01")
        result = adapter.get_post("post_example_01")
        assert result.confirmed_public is True

    assert transport.closed
    counts: dict[tuple[str, str], int] = {}
    for entry in captured:
        key = (entry["method"], entry["path"])
        counts[key] = counts.get(key, 0) + 1
    assert counts == {
        ("GET", "/v2/profiles"): 1,
        ("GET", "/v2/accounts"): 2,
        ("GET", "/v2/accounts/acc_tiktok_example/publishing-limits"): 1,
        ("POST", "/v2/media/uploads"): 1,
        ("POST", "/v2/media/uploads/upload_example_01/complete"): 1,
        ("POST", "/v2/posts/validations"): 1,
        ("POST", "/v2/posts"): 1,
        ("GET", "/v2/jobs/job_post_post_example_01"): 1,
        ("GET", "/v2/posts/post_example_01"): 1,
    }
    assert len(captured) == 10
    for entry in captured:
        assert entry["headers"]["authorization"] == f"Bearer {SECRET}"
    accounts_queries = [entry["query"] for entry in captured if entry["path"] == "/v2/accounts"]
    assert accounts_queries[0]["platform"] == "tiktok"
    assert accounts_queries[1]["cursor"] == "cursor-page-2"
    post_create = next(e for e in captured if e["path"] == "/v2/posts" and e["method"] == "POST")
    assert json.loads(post_create["body"]) == payload
    assert post_create["headers"]["idempotency-key"] == "persistent-post-key"
    upload_create = next(e for e in captured if e["path"] == "/v2/media/uploads")
    assert upload_create["headers"]["idempotency-key"] == "persistent-upload-key"
    assert json.loads(upload_create["body"]) == {
        "filename": "neutral.mp4",
        "contentType": "video/mp4",
        "size": 2048,
    }
    validation = next(e for e in captured if e["path"] == "/v2/posts/validations")
    assert json.loads(validation["body"]) == payload
    get_post = next(e for e in captured if e["path"] == "/v2/posts/post_example_01")
    assert get_post["query"]["include"] == "platformOptions"
    assert payload["platforms"][0]["platformOptions"]["draft"] is False


@pytest.mark.parametrize("case", ["timeout", "rate_limited", "unavailable"])
def test_create_post_one_http_attempt_on_timeout_429_503(case: str) -> None:
    calls: list[httpx.Request] = []
    canary = "canary-token-in-raw-message https://signed.invalid/?sig=canary"
    if case == "timeout":

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            raise httpx.ReadTimeout(canary)
    else:
        status = 429 if case == "rate_limited" else 503
        code = "rate_limited" if status == 429 else "temporarily_unavailable"

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(
                status,
                json={
                    "error": {
                        "code": code,
                        "type": "api_error",
                        "message": canary,
                        "retryable": True,
                        "requestId": f"req_{case}",
                    }
                },
                headers={"Retry-After": "7"},
            )

    transport = RecordingTransport(handler)
    with (
        zernio.ZernioAdapter(SECRET, transport=transport) as adapter,
        pytest.raises(zernio.ZernioAdapterError) as caught,
    ):
        adapter.create_post(load("publish-payload.json"), idempotency_key="one-key")
    error = caught.value
    assert len(calls) == 1
    assert len(transport.requests) == 1
    assert transport.requests[0].headers["idempotency-key"] == "one-key"
    if case == "timeout":
        assert error.code == "zernio.timeout"
        assert error.uncertain is True
    elif case == "rate_limited":
        assert error.code == "zernio.rate_limited"
        assert error.uncertain is False
        assert error.retry_after == 7.0
    else:
        assert error.code == "zernio.unavailable"
        assert error.uncertain is True
    assert canary not in str(error)
    assert "canary" not in repr(error)
    assert transport.closed


class PutRecorder(httpx.BaseTransport):
    def __init__(
        self,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
        body: bytes = b"",
        error: Exception | None = None,
    ) -> None:
        self.status = status
        self.response_headers = headers or {}
        self.body = body
        self.error = error
        self.requests: list[dict[str, Any]] = []
        self.chunk_sizes: list[int] = []
        self.total = 0
        self.sha256 = ""
        self.closed = False

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        chunks: list[int] = []
        hasher = hashlib.sha256()
        total = 0
        for chunk in request.stream:
            chunks.append(len(chunk))
            total += len(chunk)
            hasher.update(chunk)
        self.chunk_sizes = chunks
        self.total = total
        self.sha256 = hasher.hexdigest()
        self.requests.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": {key.lower(): value for key, value in request.headers.items()},
                "chunk_count": len(chunks),
            }
        )
        if self.error is not None:
            raise self.error
        return httpx.Response(
            self.status, headers=self.response_headers, content=self.body, request=request
        )

    def close(self) -> None:
        self.closed = True


def synthetic_mp4(tmp_path: Path, size: int = 2_500_000) -> tuple[Path, int, str]:
    header = b"\x00\x00\x00\x18ftypmp42"
    pattern = bytes(range(256))
    body = (pattern * ((size - len(header)) // len(pattern) + 1))[: size - len(header)]
    data = header + body
    path = tmp_path / "synthetic.mp4"
    path.write_bytes(data)
    return path, len(data), hashlib.sha256(data).hexdigest()


def test_streaming_put_multiple_chunks_headers_and_receipt(tmp_path: Path) -> None:
    path, size, digest = synthetic_mp4(tmp_path)
    recorder = PutRecorder()
    signed_url = "https://storage.invalid/put/placeholder?sig=canary-query-token"
    receipt = zernio_transfer.upload_file_streaming(
        path,
        upload_url=signed_url,
        expected_size=size,
        expected_sha256=digest,
        lease_seconds=30,
        transport=recorder,
    )
    assert receipt.bytes_sent == size
    assert receipt.sha256 == digest
    assert len(recorder.chunk_sizes) >= 3
    assert max(recorder.chunk_sizes) <= zernio_transfer.CHUNK_BYTES
    assert recorder.total == size
    assert recorder.sha256 == digest
    assert recorder.closed is True
    assert len(recorder.requests) == 1
    request = recorder.requests[0]
    assert request["method"] == "PUT"
    assert request["url"] == signed_url
    assert request["headers"]["content-type"] == "video/mp4"
    assert request["headers"]["content-length"] == str(size)
    assert "authorization" not in request["headers"]
    assert "cookie" not in request["headers"]
    assert "canary" not in repr(receipt)
    assert "storage.invalid" not in repr(receipt)


def test_streaming_rejects_chunk_over_limit_and_never_reads_whole_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, size, digest = synthetic_mp4(tmp_path, size=100_000)
    recorder = PutRecorder()
    with pytest.raises(zernio_transfer.ZernioTransferError) as caught:
        zernio_transfer.upload_file_streaming(
            path,
            upload_url="https://storage.invalid/put/placeholder",
            expected_size=size,
            expected_sha256=digest,
            lease_seconds=30,
            chunk_size=zernio_transfer.CHUNK_BYTES + 1,
            transport=recorder,
        )
    assert caught.value.code == "zernio.transfer_invalid_arguments"
    assert recorder.requests == []

    def forbidden(self: Path) -> bytes:
        raise AssertionError("read_bytes must never be used")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    small = tmp_path / "small.mp4"
    data = b"mp4-stream-data" * 10
    small.write_bytes(data)
    recorder2 = PutRecorder()
    receipt = zernio_transfer.upload_file_streaming(
        small,
        upload_url="https://storage.invalid/put/placeholder",
        expected_size=len(data),
        expected_sha256=hashlib.sha256(data).hexdigest(),
        lease_seconds=30,
        transport=recorder2,
    )
    assert receipt.bytes_sent == len(data)
    assert len(recorder2.requests) == 1

    source = Path(zernio_transfer.__file__).read_text()
    assert "read_bytes" not in source
    assert "read_text" not in source
    assert "base64" not in source
    assert "b64encode" not in source


def test_redirects_not_followed_and_errors_do_not_leak_url_or_token(tmp_path: Path) -> None:
    path, size, digest = synthetic_mp4(tmp_path, size=10_000)
    signed_url = "https://storage.invalid/put/placeholder?sig=canary-signed-query"
    canary_location = "https://evil.invalid/redirect?sig=canary-location-token"
    redirect = PutRecorder(status=302, headers={"Location": canary_location})
    with pytest.raises(zernio_transfer.ZernioTransferError) as caught:
        zernio_transfer.upload_file_streaming(
            path,
            upload_url=signed_url,
            expected_size=size,
            expected_sha256=digest,
            lease_seconds=30,
            transport=redirect,
        )
    assert caught.value.code == "zernio.transfer_redirect_blocked"
    assert caught.value.status == 302
    assert len(redirect.requests) == 1
    assert "canary" not in str(caught.value)
    assert "canary" not in repr(caught.value)
    assert "storage.invalid" not in repr(caught.value)

    failure_body = b"canary-response-body-token https://storage.invalid/?sig=canary"
    server_error = PutRecorder(status=500, body=failure_body)
    with pytest.raises(zernio_transfer.ZernioTransferError) as caught:
        zernio_transfer.upload_file_streaming(
            path,
            upload_url=signed_url,
            expected_size=size,
            expected_sha256=digest,
            lease_seconds=30,
            transport=server_error,
        )
    assert caught.value.code == "zernio.transfer_http_error"
    assert caught.value.status == 500
    assert len(server_error.requests) == 1
    assert "canary" not in str(caught.value)
    assert "canary" not in repr(caught.value)

    timeout = PutRecorder(error=httpx.ReadTimeout(f"timeout at {signed_url}"))
    with pytest.raises(zernio_transfer.ZernioTransferError) as caught:
        zernio_transfer.upload_file_streaming(
            path,
            upload_url=signed_url,
            expected_size=size,
            expected_sha256=digest,
            lease_seconds=30,
            transport=timeout,
        )
    assert caught.value.code == "zernio.transfer_timeout"
    assert len(timeout.requests) == 1
    assert "canary" not in str(caught.value)
    assert "canary" not in repr(caught.value)
    assert caught.value.__suppress_context__ is True
    assert caught.value.__cause__ is None

    network = PutRecorder(error=httpx.ConnectError(f"failed {signed_url}"))
    with pytest.raises(zernio_transfer.ZernioTransferError) as caught:
        zernio_transfer.upload_file_streaming(
            path,
            upload_url=signed_url,
            expected_size=size,
            expected_sha256=digest,
            lease_seconds=30,
            transport=network,
        )
    assert caught.value.code == "zernio.transfer_network_error"
    assert "canary" not in repr(caught.value)
    assert caught.value.__suppress_context__ is True


def test_size_and_hash_mismatch_stop_before_complete_or_create(tmp_path: Path) -> None:
    path, size, digest = synthetic_mp4(tmp_path, size=50_000)
    url = "https://storage.invalid/put/placeholder"
    wrong_size_recorder = PutRecorder()
    with pytest.raises(zernio_transfer.ZernioTransferError) as caught:
        zernio_transfer.upload_file_streaming(
            path,
            upload_url=url,
            expected_size=size + 1,
            expected_sha256=digest,
            lease_seconds=30,
            transport=wrong_size_recorder,
        )
    assert caught.value.code == "zernio.transfer_size_mismatch"
    assert wrong_size_recorder.requests == []

    wrong_hash_recorder = PutRecorder()
    api_transport = RecordingTransport(lambda request: httpx.Response(500))
    with zernio.ZernioAdapter(SECRET, transport=api_transport) as adapter:
        with pytest.raises(zernio_transfer.ZernioTransferError) as caught:
            zernio_transfer.upload_file_streaming(
                path,
                upload_url=url,
                expected_size=size,
                expected_sha256="0" * 64,
                lease_seconds=30,
                transport=wrong_hash_recorder,
            )
        assert caught.value.code == "zernio.transfer_hash_mismatch"
        assert len(wrong_hash_recorder.requests) == 1
        assert api_transport.requests == []
        assert adapter is not None


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://storage.invalid/put/placeholder",
        "https://localhost/put/placeholder",
        "https://app.localhost/put/placeholder",
        "https://127.0.0.1/put/placeholder",
        "https://10.0.0.5/put/placeholder",
        "https://172.16.0.1/put/placeholder",
        "https://192.168.1.5/put/placeholder",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/put/placeholder",
        "https://[fe80::1]/put/placeholder",
        "https://user:password@storage.invalid/put/placeholder",
        "https://intranet/put/placeholder",
        "not-a-url",
    ],
)
def test_upload_url_validation_blocks_local_private_and_non_https(bad_url: str) -> None:
    with pytest.raises(zernio_transfer.ZernioTransferError) as caught:
        zernio_transfer.validate_upload_url(bad_url)
    assert caught.value.code == "zernio.transfer_invalid_url"
    assert bad_url not in str(caught.value)
    assert bad_url not in repr(caught.value)


def test_timeout_lease_and_client_flags() -> None:
    short = zernio_transfer.timeout_for_lease(2.0)
    assert short.connect <= 2.0 and short.read <= 2.0
    assert short.write <= 2.0 and short.pool <= 2.0
    long = zernio_transfer.timeout_for_lease(600.0)
    assert long.connect == 10.0
    assert long.read == 60.0
    assert long.write == 60.0
    for bad in (0, -1, True):
        with pytest.raises(zernio_transfer.ZernioTransferError):
            zernio_transfer.timeout_for_lease(bad)  # type: ignore[arg-type]
    transport = PutRecorder()
    client = zernio_transfer.build_transfer_client(lease_seconds=5, transport=transport)
    try:
        assert client.follow_redirects is False
        assert client.headers.get("authorization") is None
        assert "cookie" not in client.headers
    finally:
        client.close()
    assert transport.closed is True


def test_sources_have_no_mcp_legacy_or_env_fallbacks() -> None:
    adapter_source = Path(zernio.__file__).read_text()
    transfer_source = Path(zernio_transfer.__file__).read_text()
    for source in (adapter_source, transfer_source):
        for forbidden in ("mcp", "tiktokSettings", "/v1/media/presign", "wait_for_job"):
            assert forbidden.lower() not in source.lower()
        for env_name in ("ZERNIO_API_KEY", "LATE_API_KEY"):
            assert env_name not in source
    assert "validate_post" in adapter_source
    assert "max_retries" in adapter_source
    assert "Content-Type" in transfer_source
    assert "follow_redirects=False" in transfer_source
    assert "trust_env=False" in transfer_source


@pytest.mark.parametrize("status", [200, 403])
def test_no_signed_url_in_http_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    caplog.set_level("DEBUG")
    path, size, digest = synthetic_mp4(tmp_path, 900)
    try:
        zernio_transfer.upload_file_streaming(
            path,
            upload_url="https://storage.invalid/test?sig=secret-canary",
            expected_size=size,
            expected_sha256=digest,
            lease_seconds=10,
            transport=PutRecorder(status=status),
        )
    except zernio_transfer.ZernioTransferError as exc:
        assert exc.status == status == 403
    else:
        assert status == 200
    assert "secret-canary" not in caplog.text
    assert "storage.invalid" not in caplog.text


def test_block_mixed_private_dns_before_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import socket

    path, size, digest = synthetic_mp4(tmp_path, 900)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(2, 1, 6, "", (ip, 443)) for ip in ["8.8.8.8", "127.0.0.1"]],
    )
    monkeypatch.setattr(
        socket, "create_connection", lambda *a, **kw: pytest.fail("must reject before connecting")
    )
    with pytest.raises(zernio_transfer.ZernioTransferError, match="transfer_invalid_url"):
        zernio_transfer.upload_file_streaming(
            path,
            upload_url="https://storage.invalid/put",
            expected_size=size,
            expected_sha256=digest,
            lease_seconds=10,
        )
