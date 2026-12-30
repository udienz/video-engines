"""Streaming HTTPX upload to a Zernio presigned storage URL.

The presigned URL comes from the SDK adapter; it never carries the API key. A fresh HTTPX
client is used with TLS verification, no redirects, no environment proxy/auth and no cookie
or Authorization header. Errors expose only stable codes, never the signed URL or body.
"""

from __future__ import annotations

import hashlib
import ipaddress
import math
import re
import socket
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

CHUNK_BYTES = 1024 * 1024
MAX_CHUNK_BYTES = CHUNK_BYTES
CONTENT_TYPE = "video/mp4"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal")


class ZernioTransferError(Exception):
    """Sanitized upload transfer failure."""

    def __init__(self, code: str, *, status: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.status = status

    def __repr__(self) -> str:
        return f"ZernioTransferError(code={self.code!r}, status={self.status!r})"


@dataclass(frozen=True)
class UploadReceipt:
    bytes_sent: int
    sha256: str


def validate_upload_url(url: str) -> str:
    """Allow only HTTPS URLs whose host is not local, private, link-local or special IP."""
    try:
        parts = urlsplit(url)
        if parts.port not in (None, 443) or parts.fragment or "\\" in url:
            raise ZernioTransferError("zernio.transfer_invalid_url")
        host = (parts.hostname or "").rstrip(".").lower()
    except ValueError:
        raise ZernioTransferError("zernio.transfer_invalid_url") from None
    if parts.scheme != "https" or not host or parts.username is not None or parts.password:
        raise ZernioTransferError("zernio.transfer_invalid_url")
    if host == "localhost" or host.endswith(_LOCAL_SUFFIXES) or "." not in host:
        raise ZernioTransferError("zernio.transfer_invalid_url")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return url
    if not address.is_global:
        raise ZernioTransferError("zernio.transfer_invalid_url")
    return url


def timeout_for_lease(lease_seconds: float) -> httpx.Timeout:
    """Timeouts for each HTTPX phase, never longer than the remaining lease."""
    if (
        isinstance(lease_seconds, bool)
        or not isinstance(lease_seconds, (int, float))
        or not math.isfinite(lease_seconds)
        or lease_seconds <= 0
    ):
        raise ZernioTransferError("zernio.transfer_invalid_arguments")
    lease = float(lease_seconds)
    return httpx.Timeout(
        connect=min(10.0, lease),
        read=min(60.0, lease),
        write=min(60.0, lease),
        pool=min(10.0, lease),
    )


def build_transfer_client(
    *,
    lease_seconds: float,
    transport: httpx.BaseTransport | None = None,
) -> httpx.Client:
    """Separate client: TLS on, redirects off, no environment auth/cookies."""
    return httpx.Client(
        transport=transport,
        verify=True,
        follow_redirects=False,
        trust_env=False,
        timeout=timeout_for_lease(lease_seconds),
        headers={"Accept": "*/*"},
    )


def upload_file_streaming(
    path: Path,
    *,
    upload_url: str,
    expected_size: int,
    expected_sha256: str,
    lease_seconds: float,
    chunk_size: int = CHUNK_BYTES,
    transport: httpx.BaseTransport | None = None,
) -> UploadReceipt:
    """PUT ``path`` in bounded chunks and verify byte count and SHA-256 before returning."""
    url = validate_upload_url(upload_url)
    if (
        isinstance(chunk_size, bool)
        or not isinstance(chunk_size, int)
        or chunk_size <= 0
        or chunk_size > MAX_CHUNK_BYTES
    ):
        raise ZernioTransferError("zernio.transfer_invalid_arguments")
    if not isinstance(expected_size, int) or isinstance(expected_size, bool) or expected_size <= 0:
        raise ZernioTransferError("zernio.transfer_invalid_arguments")
    digest_expected = expected_sha256.lower() if isinstance(expected_sha256, str) else ""
    if not _SHA256.match(digest_expected):
        raise ZernioTransferError("zernio.transfer_invalid_arguments")
    timeout_for_lease(lease_seconds)
    deadline = time.monotonic() + float(lease_seconds)
    file_path = Path(path)
    try:
        handle = file_path.open("rb")
    except OSError:
        raise ZernioTransferError("zernio.transfer_file_error") from None
    with handle:
        try:
            actual_size = file_path.stat().st_size
        except OSError:
            raise ZernioTransferError("zernio.transfer_file_error") from None
        if actual_size != expected_size:
            raise ZernioTransferError("zernio.transfer_size_mismatch")
        hasher = hashlib.sha256()
        sent = 0

        def chunks() -> Iterator[bytes]:
            nonlocal sent
            while True:
                if time.monotonic() >= deadline:
                    raise ZernioTransferError("zernio.transfer_timeout")
                block = handle.read(chunk_size)
                if not block:
                    return
                hasher.update(block)
                sent += len(block)
                yield block

        try:
            target = httpx.URL(url)
            host = target.raw_host.decode("ascii")
            if transport is None:
                # Pin the validated address so a second lookup cannot rebind to a private IP.
                answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
                addresses = [ipaddress.ip_address(answer[4][0]) for answer in answers]
                if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
                    raise ZernioTransferError("zernio.transfer_invalid_url")
                target = target.copy_with(host=str(addresses[0]))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ZernioTransferError("zernio.transfer_timeout")
            # The high-level client logs signed URLs at INFO and handles cookies and redirects.
            request = httpx.Request(
                "PUT",
                target,
                headers={
                    "Host": host,
                    "Content-Type": CONTENT_TYPE,
                    "Content-Length": str(expected_size),
                },
                content=chunks(),
                extensions={
                    "sni_hostname": host,
                    "timeout": timeout_for_lease(remaining).as_dict(),
                },
            )
            with transport or httpx.HTTPTransport(
                verify=True, trust_env=False, retries=0
            ) as sender:
                response = sender.handle_request(request)
                try:
                    status = response.status_code
                    if 300 <= status < 400:
                        raise ZernioTransferError("zernio.transfer_redirect_blocked", status=status)
                    if not 200 <= status < 300:
                        raise ZernioTransferError("zernio.transfer_http_error", status=status)
                finally:
                    # No response body is needed. Never drain an unbounded stream.
                    response.close()
            if time.monotonic() >= deadline:
                raise ZernioTransferError("zernio.transfer_timeout")
        except ZernioTransferError:
            raise
        except httpx.TimeoutException:
            raise ZernioTransferError("zernio.transfer_timeout") from None
        except httpx.HTTPError:
            raise ZernioTransferError("zernio.transfer_network_error") from None
        except OSError:
            raise ZernioTransferError("zernio.transfer_file_error") from None
        if sent != expected_size:
            raise ZernioTransferError("zernio.transfer_size_mismatch")
        digest = hasher.hexdigest()
        if digest != digest_expected:
            raise ZernioTransferError("zernio.transfer_hash_mismatch")
        return UploadReceipt(bytes_sent=sent, sha256=digest)
