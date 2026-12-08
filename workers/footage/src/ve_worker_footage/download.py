"""Download one hit's file from a provider host, and nothing else.

The worker holds no provider key and no database or store credential: it only fetches public CDN
links the control plane found. It still refuses a URL that is not HTTPS or whose host is not one
the claim named for that provider, follows no redirect, and stops at the size limit. The control
plane checks the bytes again; this is the first fence, not the only one.
"""

from __future__ import annotations

from collections.abc import Collection
from urllib.parse import urlsplit

import httpx

TIMEOUT = httpx.Timeout(15.0, read=30.0)

RATE_LIMITED = "footage.rate_limited"
PROVIDER_ERROR = "footage.provider_error"


class DownloadError(Exception):
    """A download failed for a reason worth reporting. ``code`` is a stable footage code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def fetch(
    http: httpx.Client, urls: Collection[str], hosts: Collection[str], limit: int
) -> bytes | None:
    """The first rendition that fits ``limit`` bytes, or None when none does."""
    for url in urls:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in hosts:
            continue
        try:
            with http.stream("GET", url, timeout=TIMEOUT, follow_redirects=False) as response:
                if response.status_code == 429:
                    raise DownloadError(RATE_LIMITED, "The provider limits how often it is called")
                if response.status_code != 200:
                    continue
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > limit:
                    continue
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > limit:
                        break
                else:
                    return bytes(body)
        except httpx.HTTPError:
            raise DownloadError(PROVIDER_ERROR, "The provider did not answer") from None
    return None
