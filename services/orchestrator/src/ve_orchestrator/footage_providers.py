"""Stock photo and video providers for the footage service: search, then download one rendition.

Design: docs/decisions/mvp-footage-service.md. A key goes only to the provider's API host. No
error, return value, or log line carries a key or a URL that holds one: a failed request is
reported by code, never by the library's message, which can quote the URL.
"""

from __future__ import annotations

import hashlib
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

MAX_IMAGE_BYTES = 8 * 1024 * 1024  # the render bundle's limit for one picture
MAX_VIDEO_BYTES = 40 * 1024 * 1024  # the render bundle's limit for one clip (version 3)
DEFAULT_MIN_SECONDS = 3
DEFAULT_MAX_SECONDS = 60
PREFERRED_SIDE = 1080  # the shortest side a clip should have, to fill the picture area
PER_PAGE = 10
TIMEOUT = httpx.Timeout(15.0, read=30.0)

CREDENTIAL_MISSING = "footage.credential_missing"
RATE_LIMITED = "footage.rate_limited"
PROVIDER_ERROR = "footage.provider_error"


class ProviderError(Exception):
    """A provider call failed. ``code`` is a stable footage code; the message never has a key."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Hit:
    provider: str
    id: str
    page_url: str
    author: str
    license: str
    # Renditions to try, best first. Never stored or returned: a URL can expire.
    download_urls: tuple[str, ...]
    media_type: str = "photo"
    # What the provider says about a clip; the file's own values are read after the download.
    duration: float | None = None
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class Image:
    mime_type: str
    width: int
    height: int


@dataclass(frozen=True)
class Video:
    width: int
    height: int
    duration: float


class RateLimiter:
    """At most ``limit`` calls in any ``window`` seconds, for this process."""

    def __init__(
        self, limit: int, window: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window = window
        self.clock = clock
        self._calls: deque[float] = deque()

    def allow(self) -> bool:
        now = self.clock()
        while self._calls and now - self._calls[0] >= self.window:
            self._calls.popleft()
        if len(self._calls) >= self.limit:
            return False
        self._calls.append(now)
        return True


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _page_url(value: Any, domain: str) -> str | None:
    """The picture's page, without a query or fragment, and only on the provider's own site."""
    url = _text(value)
    if url is None:
        return None
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or not (host == domain or host.endswith("." + domain)):
        return None
    return f"https://{host}{parts.path}"


def _get_json(http: httpx.Client, url: str, **kwargs: Any) -> dict[str, Any]:
    try:
        response = http.get(url, timeout=TIMEOUT, **kwargs)
    except httpx.HTTPError:
        raise ProviderError(PROVIDER_ERROR, "The provider did not answer") from None
    if response.status_code == 429:
        raise ProviderError(RATE_LIMITED, "The provider limits how often it can be called")
    if response.status_code in (401, 403) or (
        response.status_code == 400 and "api key" in response.text.lower()
    ):
        raise ProviderError(CREDENTIAL_MISSING, "The provider refused the API key")
    if response.status_code != 200:
        raise ProviderError(PROVIDER_ERROR, f"The provider answered {response.status_code}")
    try:
        document = response.json()
    except ValueError:
        raise ProviderError(PROVIDER_ERROR, "The provider answer is not JSON") from None
    if not isinstance(document, dict):
        raise ProviderError(PROVIDER_ERROR, "The provider answer has an unexpected shape")
    return document


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _rendition_order(files: list[tuple[str, int, int]]) -> tuple[str, ...]:
    """Clip renditions to try: the one nearest the preferred size first, a bigger one before a
    smaller one, so a clip fills the picture area without being larger than it needs to be."""

    def rank(item: tuple[str, int, int]) -> tuple[int, int]:
        side = min(item[1], item[2])
        return (0 if side >= PREFERRED_SIDE else 1, abs(side - PREFERRED_SIDE))

    return tuple(url for url, _, _ in sorted(files, key=rank))


@dataclass
class Pexels:
    """https://www.pexels.com/api/documentation/. The key is the Authorization header."""

    http: httpx.Client
    limiter: RateLimiter
    name: str = "pexels"
    license_id: str = "pexels-license"
    download_hosts: frozenset[str] = frozenset({"images.pexels.com", "videos.pexels.com"})

    def cache_key(self, query: str, orientation: str, media_type: str = "photo") -> str:
        return _cache_key(self.name, query, orientation, media_type)

    def fetch(
        self, key: str, query: str, orientation: str, media_type: str = "photo"
    ) -> dict[str, Any]:
        if not self.limiter.allow():
            raise ProviderError(RATE_LIMITED, "The hourly call budget for Pexels is used")
        params: dict[str, Any] = {"query": query, "per_page": PER_PAGE}
        if orientation != "any":
            params["orientation"] = orientation
        return _get_json(
            self.http,
            "https://api.pexels.com/videos/search"
            if media_type == "video"
            else "https://api.pexels.com/v1/search",
            params=params,
            headers={"Authorization": key},
        )

    def hits(self, raw: dict[str, Any], media_type: str = "photo") -> list[Hit]:
        if media_type == "video":
            return self._video_hits(raw)
        found: list[Hit] = []
        for photo in raw.get("photos", []):
            if not isinstance(photo, dict) or not isinstance(photo.get("src"), dict):
                continue
            page = _page_url(photo.get("url"), "pexels.com")
            sources = [_text(photo["src"].get(name)) for name in ("large2x", "large")]
            urls = tuple(u for u in sources if u)
            if page is None or not urls or not isinstance(photo.get("id"), int):
                continue
            found.append(
                Hit(
                    self.name,
                    str(photo["id"]),
                    page,
                    _text(photo.get("photographer")) or "Unknown author",
                    self.license_id,
                    urls,
                )
            )
        return found

    def _video_hits(self, raw: dict[str, Any]) -> list[Hit]:
        found: list[Hit] = []
        for video in raw.get("videos", []):
            if not isinstance(video, dict) or not isinstance(video.get("video_files"), list):
                continue
            files: list[tuple[str, int, int]] = []
            for entry in video["video_files"]:
                if not isinstance(entry, dict) or entry.get("file_type") != "video/mp4":
                    continue
                link, width, height = (
                    _text(entry.get("link")),
                    entry.get("width"),
                    entry.get("height"),
                )
                if link and isinstance(width, int) and isinstance(height, int):
                    files.append((link, width, height))
            page = _page_url(video.get("url"), "pexels.com")
            duration = _number(video.get("duration"))
            if page is None or not files or not isinstance(video.get("id"), int) or not duration:
                continue
            user = video.get("user")
            best = max(files, key=lambda f: min(f[1], f[2]))
            found.append(
                Hit(
                    self.name,
                    str(video["id"]),
                    page,
                    (_text(user.get("name")) if isinstance(user, dict) else None)
                    or "Unknown author",
                    self.license_id,
                    _rendition_order(files),
                    "video",
                    duration,
                    best[1],
                    best[2],
                )
            )
        return found


@dataclass
class Pixabay:
    """https://pixabay.com/api/docs/. The key is a URL parameter, so a URL is never logged."""

    http: httpx.Client
    limiter: RateLimiter
    name: str = "pixabay"
    license_id: str = "pixabay-content-license"
    download_hosts: frozenset[str] = frozenset({"pixabay.com", "cdn.pixabay.com"})

    def cache_key(self, query: str, orientation: str, media_type: str = "photo") -> str:
        return _cache_key(self.name, query, orientation, media_type)

    def fetch(
        self, key: str, query: str, orientation: str, media_type: str = "photo"
    ) -> dict[str, Any]:
        if not self.limiter.allow():
            raise ProviderError(RATE_LIMITED, "The call budget for Pixabay is used")
        if media_type == "video":
            # The video endpoint has no orientation filter; the engine filters the hits.
            return _get_json(
                self.http,
                "https://pixabay.com/api/videos/",
                params={"key": key, "q": query, "per_page": PER_PAGE, "safesearch": "true"},
            )
        return _get_json(
            self.http,
            "https://pixabay.com/api/",
            params={
                "key": key,
                "q": query,
                "image_type": "photo",
                "orientation": {"portrait": "vertical", "landscape": "horizontal"}.get(
                    orientation, "all"
                ),
                "per_page": PER_PAGE,
                "safesearch": "true",
            },
        )

    def hits(self, raw: dict[str, Any], media_type: str = "photo") -> list[Hit]:
        found: list[Hit] = []
        for hit in raw.get("hits", []):
            if not isinstance(hit, dict):
                continue
            if media_type == "video":
                clip = self._video_hit(hit)
                if clip is not None:
                    found.append(clip)
                continue
            page = _page_url(hit.get("pageURL"), "pixabay.com")
            sources = [_text(hit.get(name)) for name in ("largeImageURL", "webformatURL")]
            urls = tuple(u for u in sources if u)
            if page is None or not urls or not isinstance(hit.get("id"), int):
                continue
            found.append(
                Hit(
                    self.name,
                    str(hit["id"]),
                    page,
                    _text(hit.get("user")) or "Unknown author",
                    self.license_id,
                    urls,
                )
            )
        return found

    def _video_hit(self, hit: dict[str, Any]) -> Hit | None:
        page = _page_url(hit.get("pageURL"), "pixabay.com")
        duration = _number(hit.get("duration"))
        renditions = hit.get("videos")
        if page is None or not duration or not isinstance(hit.get("id"), int):
            return None
        if not isinstance(renditions, dict):
            return None
        files: list[tuple[str, int, int]] = []
        for entry in renditions.values():
            if not isinstance(entry, dict):
                continue
            url, width, height = _text(entry.get("url")), entry.get("width"), entry.get("height")
            size = entry.get("size")
            if isinstance(size, int) and size > MAX_VIDEO_BYTES:
                continue
            if url and isinstance(width, int) and isinstance(height, int) and width and height:
                files.append((url, width, height))
        if not files:
            return None
        best = max(files, key=lambda f: min(f[1], f[2]))
        return Hit(
            self.name,
            str(hit["id"]),
            page,
            _text(hit.get("user")) or "Unknown author",
            self.license_id,
            _rendition_order(files),
            "video",
            duration,
            best[1],
            best[2],
        )


Provider = Pexels | Pixabay


def _cache_key(provider: str, query: str, orientation: str, media_type: str = "photo") -> str:
    # A photo key stays what it was, so the cache of stored photo answers still applies.
    text = (
        f"{query}\n{orientation}"
        if media_type == "photo"
        else f"{media_type}\n{query}\n{orientation}"
    )
    return f"{provider}:{hashlib.sha256(text.encode()).hexdigest()}"


# Where a footage worker may download from, per provider. The claim hands these to the worker.
DOWNLOAD_HOSTS = {
    "pexels": Pexels.download_hosts,
    "pixabay": Pixabay.download_hosts,
}


def default_providers(http: httpx.Client) -> dict[str, Provider]:
    """Pexels allows 200 calls an hour and Pixabay 100 a minute; each gets a margin."""
    return {
        "pexels": Pexels(http, RateLimiter(180, 3600)),
        "pixabay": Pixabay(http, RateLimiter(80, 60)),
    }


def download(
    http: httpx.Client, provider: Provider, hit: Hit, limit: int = MAX_IMAGE_BYTES
) -> bytes | None:
    """The first rendition that fits ``limit`` bytes, or None. Never leaves the provider's hosts.

    Redirects are not followed, so a redirect to another host is an answer we do not accept.
    """
    for url in hit.download_urls:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in provider.download_hosts:
            continue
        try:
            with http.stream("GET", url, timeout=TIMEOUT) as response:
                if response.status_code == 429:
                    raise ProviderError(
                        RATE_LIMITED, "The provider limits how often it can be called"
                    )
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
            raise ProviderError(PROVIDER_ERROR, "The provider did not answer") from None
    return None


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SOF = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})


def inspect_image(data: bytes) -> Image | None:
    """Type and size from the bytes themselves, not from a name or a header. None if not a
    PNG or JPEG the bundle accepts."""
    if data.startswith(PNG_SIGNATURE) and data[12:16] == b"IHDR" and len(data) >= 24:
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        return Image("image/png", width, height) if width and height else None
    if data.startswith(b"\xff\xd8\xff"):
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker == 0xFF:
                i += 1
            elif marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
                i += 2
            elif marker in JPEG_SOF:
                height = int.from_bytes(data[i + 5 : i + 7], "big")
                width = int.from_bytes(data[i + 7 : i + 9], "big")
                return Image("image/jpeg", width, height) if width and height else None
            else:
                i += 2 + int.from_bytes(data[i + 2 : i + 4], "big")
    return None


def inspect_video(data: bytes) -> Video | None:
    """Type, size, and length from the MP4 boxes themselves. None if this is not an MP4 with a
    video track and a length. A name or a header from the provider is never trusted."""
    if len(data) < 16 or data[4:8] != b"ftyp":
        return None

    def boxes(start: int, end: int) -> list[tuple[bytes, int, int]]:
        found: list[tuple[bytes, int, int]] = []
        at = start
        while at + 8 <= end:
            size = int.from_bytes(data[at : at + 4], "big")
            kind = data[at + 4 : at + 8]
            header = 8
            if size == 1 and at + 16 <= end:
                size = int.from_bytes(data[at + 8 : at + 16], "big")
                header = 16
            elif size == 0:
                size = end - at
            if size < header or at + size > end:
                break
            found.append((kind, at + header, at + size))
            at += size
        return found

    moov = next((b for b in boxes(0, len(data)) if b[0] == b"moov"), None)
    if moov is None:
        return None
    duration = width = height = None
    for kind, start, end in boxes(moov[1], moov[2]):
        if kind == b"mvhd" and end - start >= 32 and duration is None:
            version = data[start]
            if version == 1 and end - start >= 32:
                scale = int.from_bytes(data[start + 20 : start + 24], "big")
                ticks = int.from_bytes(data[start + 24 : start + 32], "big")
            else:
                scale = int.from_bytes(data[start + 12 : start + 16], "big")
                ticks = int.from_bytes(data[start + 16 : start + 20], "big")
            duration = ticks / scale if scale else None
        elif kind == b"trak" and width is None:
            for inner, istart, iend in boxes(start, end):
                if inner != b"tkhd":
                    continue
                offset = 88 if data[istart] == 1 else 76
                if iend - istart < offset + 8:
                    continue
                w = int.from_bytes(data[istart + offset : istart + offset + 4], "big") >> 16
                h = int.from_bytes(data[istart + offset + 4 : istart + offset + 8], "big") >> 16
                if w and h:
                    width, height = w, h
    if not duration or duration <= 0 or not width or not height:
        return None
    return Video(width, height, round(duration, 3))
