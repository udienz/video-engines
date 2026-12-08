"""The footage providers against a fake transport.

These tests prove the clients follow the documented requests, keep a key out of every error, and
accept only what the render bundle accepts. They do not prove Pexels or Pixabay accept the
requests: the clients have never been run against the real services.
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Callable

import httpx
import pytest

from ve_orchestrator import footage
from ve_orchestrator.footage_providers import (
    MAX_IMAGE_BYTES,
    MAX_VIDEO_BYTES,
    Hit,
    Pexels,
    Pixabay,
    ProviderError,
    RateLimiter,
    download,
    inspect_image,
    inspect_video,
)

KEY = "SECRET-KEY-VALUE"


def client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def png(width: int = 3, height: int = 2) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IEND", b"")


def mp4(width: int = 1920, height: int = 1080, seconds: float = 10.0) -> bytes:
    """The boxes of an MP4 that inspect_video reads, with no media inside."""

    def box(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", 8 + len(body)) + kind + body

    mvhd = struct.pack(">BxxxIIII", 0, 0, 0, 1000, round(seconds * 1000)).ljust(100, b"\x00")
    tkhd = (b"\x00" * 76 + struct.pack(">II", width << 16, height << 16)).ljust(84, b"\x00")
    return box(b"ftyp", b"isom\x00\x00\x02\x00") + box(
        b"moov", box(b"mvhd", mvhd) + box(b"trak", box(b"tkhd", tkhd))
    )


def jpeg(width: int = 640, height: int = 480) -> bytes:
    comment = b"\xff\xfe" + struct.pack(">H", 6) + b"abcd"
    frame = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + comment + frame + b"\xff\xd9"


PEXELS_ANSWER = {
    "photos": [
        {
            "id": 7,
            "width": 4000,
            "height": 6000,
            "url": "https://www.pexels.com/photo/abstract-7/?utm=x",
            "photographer": "Ada",
            "src": {
                "large2x": "https://images.pexels.com/photos/7/big.jpeg",
                "large": "https://images.pexels.com/photos/7/mid.jpeg",
            },
        },
        {"id": "bad", "url": "https://evil.example/photo/1", "src": {}},
    ]
}
PIXABAY_ANSWER = {
    "hits": [
        {
            "id": 9,
            "pageURL": "https://pixabay.com/photos/fractal-9/",
            "user": "Bob",
            "largeImageURL": "https://pixabay.com/get/big.jpg",
            "webformatURL": "https://cdn.pixabay.com/photo/small.jpg",
        },
        {"id": 10, "pageURL": "http://pixabay.com/photos/plain-10/", "largeImageURL": "x"},
    ]
}


def test_pexels_sends_the_key_in_a_header_and_never_in_the_url() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=PEXELS_ANSWER)

    provider = Pexels(client(handler), RateLimiter(10, 60))
    raw = provider.fetch(KEY, "fractal", "portrait")
    assert seen[0].headers["authorization"] == KEY
    assert KEY not in str(seen[0].url)
    assert seen[0].url.params["orientation"] == "portrait"
    (hit,) = provider.hits(raw)
    assert hit == Hit(
        "pexels",
        "7",
        "https://www.pexels.com/photo/abstract-7/",  # the query is dropped
        "Ada",
        "pexels-license",
        (
            "https://images.pexels.com/photos/7/big.jpeg",
            "https://images.pexels.com/photos/7/mid.jpeg",
        ),
    )


def test_any_orientation_sends_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "orientation" not in request.url.params
        return httpx.Response(200, json={"photos": []})

    Pexels(client(handler), RateLimiter(10, 60)).fetch(KEY, "x", "any")


def test_pixabay_sends_the_key_as_a_parameter_and_maps_the_orientation() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=PIXABAY_ANSWER)

    provider = Pixabay(client(handler), RateLimiter(10, 60))
    raw = provider.fetch(KEY, "fractal", "portrait")
    assert seen[0].url.params["key"] == KEY
    assert seen[0].url.params["orientation"] == "vertical"
    (hit,) = provider.hits(raw)  # the plain-http page is dropped
    assert (hit.id, hit.author, hit.license) == ("9", "Bob", "pixabay-content-license")


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (429, "", "footage.rate_limited"),
        (401, "", "footage.credential_missing"),
        (403, "", "footage.credential_missing"),
        (400, "[ERROR 400] Invalid API key", "footage.credential_missing"),
        (400, "bad request", "footage.provider_error"),
        (500, "", "footage.provider_error"),
    ],
)
def test_each_answer_maps_to_a_stable_code(status: int, body: str, code: str) -> None:
    provider = Pixabay(client(lambda r: httpx.Response(status, text=body)), RateLimiter(10, 60))
    with pytest.raises(ProviderError) as caught:
        provider.fetch(KEY, "x", "any")
    assert caught.value.code == code
    assert KEY not in caught.value.message


def test_a_network_failure_does_not_quote_the_url_or_the_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}")

    provider = Pixabay(client(handler), RateLimiter(10, 60))
    with pytest.raises(ProviderError) as caught:
        provider.fetch(KEY, "x", "any")
    assert caught.value.code == "footage.provider_error"
    assert KEY not in caught.value.message
    assert caught.value.__cause__ is None  # the original error text is dropped, not chained


def test_the_call_budget_is_enforced_before_any_request() -> None:
    calls = []
    provider = Pexels(
        client(lambda r: calls.append(r) or httpx.Response(200, json={"photos": []})),
        RateLimiter(1, 3600),
    )
    provider.fetch(KEY, "a", "any")
    with pytest.raises(ProviderError) as caught:
        provider.fetch(KEY, "b", "any")
    assert caught.value.code == "footage.rate_limited"
    assert len(calls) == 1


def test_the_rate_limiter_frees_a_slot_after_the_window() -> None:
    now = [0.0]
    limiter = RateLimiter(2, 10, clock=lambda: now[0])
    assert limiter.allow() and limiter.allow()
    assert not limiter.allow()
    now[0] = 10.0
    assert limiter.allow()


def hit(*urls: str) -> Hit:
    return Hit("pexels", "1", "https://www.pexels.com/photo/x-1/", "Ada", "pexels-license", urls)


def pexels(handler: Callable[[httpx.Request], httpx.Response]) -> Pexels:
    return Pexels(client(handler), RateLimiter(10, 60))


def test_download_returns_the_bytes_of_the_first_rendition_that_fits() -> None:
    provider = pexels(lambda r: httpx.Response(200, content=png()))
    assert download(provider.http, provider, hit("https://images.pexels.com/a.jpeg")) == png()


def test_download_skips_hosts_that_are_not_the_providers_and_plain_http() -> None:
    calls = []
    provider = pexels(lambda r: calls.append(r) or httpx.Response(200, content=png()))
    urls = ("https://evil.example/a.jpeg", "http://images.pexels.com/a.jpeg")
    assert download(provider.http, provider, hit(*urls)) is None
    assert calls == []


def test_download_does_not_follow_a_redirect_to_another_host() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://evil.example/a.jpeg"})

    provider = pexels(handler)
    assert download(provider.http, provider, hit("https://images.pexels.com/a.jpeg")) is None
    assert calls == ["images.pexels.com"]


def test_download_falls_back_to_a_smaller_rendition_when_the_first_is_too_large() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("big.jpeg"):
            return httpx.Response(200, content=b"x" * (MAX_IMAGE_BYTES + 1))
        return httpx.Response(200, content=png())

    provider = pexels(handler)
    urls = ("https://images.pexels.com/big.jpeg", "https://images.pexels.com/small.jpeg")
    assert download(provider.http, provider, hit(*urls)) == png()


def test_download_refuses_a_declared_size_above_the_limit() -> None:
    headers = {"content-length": str(MAX_IMAGE_BYTES + 1)}
    provider = pexels(lambda r: httpx.Response(200, headers=headers, content=b"x"))
    assert download(provider.http, provider, hit("https://images.pexels.com/a.jpeg")) is None


def test_download_reports_a_rate_limit() -> None:
    provider = pexels(lambda r: httpx.Response(429))
    with pytest.raises(ProviderError) as caught:
        download(provider.http, provider, hit("https://images.pexels.com/a.jpeg"))
    assert caught.value.code == "footage.rate_limited"


def test_inspect_reads_type_and_size_from_the_bytes() -> None:
    assert inspect_image(png(3, 2)) is not None
    image = inspect_image(png(3, 2))
    assert (image.mime_type, image.width, image.height) == ("image/png", 3, 2)  # type: ignore[union-attr]
    image = inspect_image(jpeg(640, 480))
    assert (image.mime_type, image.width, image.height) == ("image/jpeg", 640, 480)  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "data",
    [b"GIF89a" + b"\x00" * 30, b"<html>not an image</html>", b"", png(0, 5), jpeg(0, 5)],
    ids=["gif", "html", "empty", "zero-width-png", "zero-width-jpeg"],
)
def test_inspect_refuses_anything_the_bundle_does_not_accept(data: bytes) -> None:
    assert inspect_image(data) is None


def hits(*ids: str, provider: str = "pexels") -> list[Hit]:
    return [Hit(provider, i, "https://x.example/", "A", "l", ("u",)) for i in ids]


def test_interleave_takes_the_best_of_each_and_gives_a_tie_to_the_first_provider() -> None:
    order = footage._interleave([hits("a1", "a2", "a3"), hits("b1", "b2", provider="pixabay")])
    assert [h.id for h in order] == ["a1", "b1", "a2", "b2", "a3"]


def test_a_request_with_a_repeated_item_id_is_refused() -> None:
    item = {
        "id": "shot-1",
        "media_type": "photo",
        "queries": ["a"],
        "licenses": ["pexels-license"],
        "orientation": "any",
        "providers": ["pexels"],
    }
    document = {
        "schema_version": 1,
        "package_id": "P",
        "package_revision": "r1",
        "round": 0,
        "items": [item, dict(item)],
    }
    with pytest.raises(ValueError, match="unique"):
        footage.parse(document)
    document["items"] = [item]
    _, digest = footage.parse(document)
    assert len(digest) == 64


def test_inspect_video_reads_size_and_length_from_the_boxes() -> None:
    clip = inspect_video(mp4(1920, 1080, 12.5))
    assert (clip.width, clip.height, clip.duration) == (1920, 1080, 12.5)  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "data",
    [
        b"",
        png(3, 2),
        mp4(0, 1080),
        mp4(1920, 1080, 0),
        mp4()[:30],
        b"\x00\x00\x00\x10ftypisom" + b"\x00" * 40,
    ],
    ids=["empty", "png", "zero-width", "zero-length", "cut-short", "no-moov"],
)
def test_inspect_video_refuses_what_is_not_a_playable_mp4(data: bytes) -> None:
    assert inspect_video(data) is None


def test_pexels_video_search_uses_the_video_endpoint_and_keeps_the_mp4_renditions() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "videos": [
                    {
                        "id": 9,
                        "url": "https://www.pexels.com/video/v-9/",
                        "duration": 14,
                        "user": {"name": "Ana"},
                        "video_files": [
                            {
                                "link": "https://videos.pexels.com/a-sd.mp4",
                                "file_type": "video/mp4",
                                "width": 640,
                                "height": 360,
                            },
                            {
                                "link": "https://videos.pexels.com/a-hd.mp4",
                                "file_type": "video/mp4",
                                "width": 1920,
                                "height": 1080,
                            },
                            {
                                "link": "https://videos.pexels.com/a.webm",
                                "file_type": "video/webm",
                                "width": 1920,
                                "height": 1080,
                            },
                        ],
                    }
                ]
            },
        )

    provider = Pexels(client(handler), RateLimiter(10, 3600))
    found = provider.hits(provider.fetch(KEY, "sea", "landscape", "video"), "video")
    assert seen[0].url.path == "/videos/search"
    assert [(h.media_type, h.duration, h.author) for h in found] == [("video", 14.0, "Ana")]
    # The one nearest 1080 on its short side first, the smaller one after it, no webm.
    assert found[0].download_urls == (
        "https://videos.pexels.com/a-hd.mp4",
        "https://videos.pexels.com/a-sd.mp4",
    )


def test_pixabay_video_search_uses_the_video_endpoint_and_skips_a_rendition_too_large() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "id": 5,
                        "pageURL": "https://pixabay.com/videos/v-5/",
                        "user": "Bo",
                        "duration": 8,
                        "videos": {
                            "large": {
                                "url": "https://cdn.pixabay.com/v/large.mp4",
                                "width": 1920,
                                "height": 1080,
                                "size": 99 * 1024 * 1024,
                            },
                            "medium": {
                                "url": "https://cdn.pixabay.com/v/medium.mp4",
                                "width": 1280,
                                "height": 720,
                                "size": 5000000,
                            },
                        },
                    }
                ]
            },
        )

    provider = Pixabay(client(handler), RateLimiter(10, 60))
    found = provider.hits(provider.fetch(KEY, "sea", "landscape", "video"), "video")
    assert seen[0].url.path == "/api/videos/"
    assert found[0].download_urls == ("https://cdn.pixabay.com/v/medium.mp4",)


def test_a_photo_cache_key_is_unchanged_and_a_video_key_differs() -> None:
    provider = Pexels(client(lambda r: httpx.Response(200, json={})), RateLimiter(1, 1))
    assert provider.cache_key("a", "any") == provider.cache_key("a", "any", "photo")
    assert provider.cache_key("a", "any", "video") != provider.cache_key("a", "any")


def test_a_clip_download_may_be_larger_than_a_picture() -> None:
    body = b"x" * (MAX_IMAGE_BYTES + 1)
    provider = Pexels(client(lambda r: httpx.Response(200, content=body)), RateLimiter(1, 1))
    clip = Hit(
        "pexels",
        "1",
        "https://www.pexels.com/",
        "A",
        "l",
        ("https://videos.pexels.com/a.mp4",),
        "video",
    )
    assert download(provider.http, provider, clip) is None
    assert download(provider.http, provider, clip, MAX_VIDEO_BYTES) == body


def test_a_request_with_inverted_length_bounds_is_refused() -> None:
    item = {
        "id": "shot-1",
        "media_type": "video",
        "queries": ["a"],
        "licenses": ["pexels-license"],
        "orientation": "any",
        "providers": ["pexels"],
        "min_seconds": 30,
        "max_seconds": 10,
    }
    with pytest.raises(ValueError, match="min_seconds"):
        footage.parse(
            {
                "schema_version": 1,
                "package_id": "P",
                "package_revision": "r",
                "round": 0,
                "items": [item],
            }
        )


@pytest.mark.parametrize(
    ("width", "height", "orientation", "expected"),
    [
        (1080, 1920, "portrait", True),
        (1920, 1080, "portrait", False),
        (1920, 1080, "landscape", True),
        (1080, 1920, "landscape", False),
        (1080, 1080, "square", True),
        (1080, 1920, "any", True),
    ],
)
def test_requested_orientation_is_checked_against_downloaded_dimensions(
    width: int, height: int, orientation: str, expected: bool
) -> None:
    assert footage._orientation_matches(width, height, orientation) is expected
