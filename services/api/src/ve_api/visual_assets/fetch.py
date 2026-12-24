"""One bounded HTTPS download from a public address, for URL imports.

The rules are the ones a server that fetches a URL the owner typed must keep: HTTPS only, no
credentials in the URL, every address the name resolves to must be public, every redirect is
checked again before it is followed, and the body is read until it is too large and then refused.
The connection is made to the validated address while the certificate is checked against the host
name, so a name that resolves twice cannot turn into a second, private address.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit


class DownloadError(ValueError):
    """The URL could not be fetched. ``code`` is stable and safe to show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class _PinnedConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, address: str, port: int, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._address = address

    def connect(self) -> None:
        sock = socket.create_connection((self._address, self.port), self.timeout)
        context = getattr(self, "_context", None) or ssl.create_default_context()
        self.sock = context.wrap_socket(sock, server_hostname=self.host)


def _public_addresses(host: str, port: int) -> list[str]:
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise DownloadError("visual.url_unresolved", "The address does not resolve") from exc
    addresses: list[str] = []
    for _, _, _, _, sockaddr in found:
        address = str(sockaddr[0])
        try:
            parsed = ipaddress.ip_address(address.split("%", 1)[0])
        except ValueError:
            continue
        if not parsed.is_global or parsed.is_multicast:
            raise DownloadError(
                "visual.url_private",
                "The address is not a public one, so the import does not fetch it",
            )
        addresses.append(address)
    if not addresses:
        raise DownloadError("visual.url_unresolved", "The address does not resolve")
    return addresses


@dataclass(frozen=True)
class Document:
    """A fetched document with the headers a discovery record keeps."""

    body: bytes
    final_url: str
    content_type: str
    etag: str | None


def download(
    url: str,
    *,
    limit: int,
    timeout: float,
    max_redirects: int,
) -> bytes:
    """Fetch a public HTTPS document no larger than ``limit`` bytes."""
    return download_document(url, limit=limit, timeout=timeout, max_redirects=max_redirects).body


DEFAULT_USER_AGENT = "video-engines-visual-assets/1"
# Kenney answers its download endpoint with 403 unless the request names the page it came from.
REFERERS = {"https://kenney.nl/download-link/": "https://kenney.nl/"}


def _referer(url: str) -> dict[str, str]:
    for start, page in REFERERS.items():
        if url.startswith(start):
            return {"Referer": page}
    return {}


def download_document(
    url: str,
    *,
    limit: int,
    timeout: float,
    max_redirects: int,
    user_agent: str = DEFAULT_USER_AGENT,
    headers: dict[str, str] | None = None,
) -> Document:
    """Fetch a public HTTPS document and keep the final URL, content type and ETag.

    ``user_agent`` and ``headers`` exist for a source whose terms ask to identify the client
    (Poly Haven does); every other caller keeps the default, so no request forgets to say what it
    is. The same HTTPS, address and redirect checks apply to every request.
    """
    current = url
    for _ in range(max_redirects + 1):
        parts = urlsplit(current)
        if parts.scheme != "https":
            raise DownloadError("visual.url_scheme", "Only an https URL can be imported")
        if parts.username or parts.password:
            raise DownloadError("visual.url_credentials", "A URL with credentials is refused")
        host = parts.hostname
        if not host:
            raise DownloadError("visual.url_unresolved", "The URL has no host name")
        port = parts.port or 443
        address = _public_addresses(host, port)[0]
        target = parts.path or "/"
        if parts.query:
            target = f"{target}?{parts.query}"
        try:
            connection = _PinnedConnection(host, address, port, timeout)
            connection.request(
                "GET",
                target,
                headers={
                    "User-Agent": user_agent,
                    "Accept": "*/*",
                    **_referer(current),
                    **(headers or {}),
                },
            )
            response = connection.getresponse()
            try:
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location:
                        raise DownloadError(
                            "visual.url_redirect", "The URL redirects without a location"
                        )
                    current = urljoin(current, location)
                    continue
                if response.status != 200:
                    raise DownloadError(
                        "visual.url_status",
                        f"The URL answered {response.status}, not 200",
                    )
                declared = response.getheader("Content-Length")
                if declared and declared.isdigit() and int(declared) > limit:
                    raise DownloadError(
                        "visual.url_too_large",
                        f"The file is larger than {limit} bytes",
                    )
                body = bytearray()
                while chunk := response.read(64 * 1024):
                    body.extend(chunk)
                    if len(body) > limit:
                        raise DownloadError(
                            "visual.url_too_large",
                            f"The file is larger than {limit} bytes",
                        )
                if not body:
                    raise DownloadError("visual.url_empty", "The URL returned no bytes")
                return Document(
                    body=bytes(body),
                    final_url=current,
                    content_type=response.getheader("Content-Type") or "",
                    etag=response.getheader("ETag"),
                )
            finally:
                response.close()
                connection.close()
        except DownloadError:
            raise
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            raise DownloadError(
                "visual.url_unreachable", f"The download failed: {type(exc).__name__}"
            ) from exc
    raise DownloadError("visual.url_redirect", "The URL redirects in a loop")
