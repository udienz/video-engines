"""The dedicated vision route: its probe image, schema and safe error mapping."""

# ruff: noqa: S311 -- deterministic seeded RNG exercises the probe fixtures

from __future__ import annotations

import base64
import io
import json
import random

import httpx
import pytest
from PIL import Image

from ve_api import vision_routes
from ve_api.visual_assets import router_client
from ve_api.visual_assets.router_client import RouterError

CANDIDATE = vision_routes.Candidate(
    base_url="https://vision.invalid/v1",
    model="vision/model",
    api_key="sk-vision-probe-key",
    source="dedicated",
)


def _answer(content: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status,
        json={"choices": [{"message": {"content": content}}], "model": "actual"},
    )


def test_the_probe_is_a_deterministic_three_shape_jpeg() -> None:
    probe = vision_routes.build_probe(random.Random(11))
    same = vision_routes.build_probe(random.Random(11))
    assert probe.expected == same.expected
    assert probe.jpeg == same.jpeg
    assert probe.jpeg[:2] == b"\xff\xd8"
    assert len(probe.expected) == 3 and len(set(probe.expected)) == 3
    image = Image.open(io.BytesIO(probe.jpeg))
    assert (image.format, image.size, image.mode) == ("JPEG", (384, 256), "RGB")
    pixels = image.convert("RGB")
    for index, (_, color) in enumerate(probe.expected):
        cx = 64 + 128 * index
        left, right = cx - 30, cx + 30
        best = None
        for x in range(left, right, 2):
            for y in range(98, 158, 2):
                pixel = pixels.getpixel((x, y))
                distance = sum(
                    (pixel[channel] - vision_routes.COLOR_RGB[color][channel]) ** 2
                    for channel in range(3)
                )
                if best is None or distance < best:
                    best = distance
        assert best is not None and best < 4 * 60**2
    corner = pixels.getpixel((4, 4))
    assert min(corner) > 235


def test_the_probe_samples_three_distinct_pairs() -> None:
    samples = [vision_routes.build_probe(random.Random(seed)).expected for seed in range(80)]
    allowed = set(vision_routes.PROBE_COMBOS)
    assert all(len(set(expected)) == 3 for expected in samples)
    assert all(pair in allowed for expected in samples for pair in expected)
    assert len(set(samples)) > 40
    # A pair set can repeat a colour or a shape; sampling shapes and colours separately cannot.
    assert any(len({color for _, color in expected}) < 3 for expected in samples)
    assert any(len({shape for shape, _ in expected}) < 3 for expected in samples)


def test_the_probe_request_carries_the_jpeg_schema_and_no_answer() -> None:
    probe = vision_routes.build_probe(random.Random(5))
    expected = [{"shape": shape, "color": color} for shape, color in probe.expected]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _answer(json.dumps({"shapes": expected}))

    vision_routes.run_probe(CANDIDATE, rng=random.Random(5), transport=httpx.MockTransport(handler))
    assert len(seen) == 1
    request = seen[0]
    assert str(request.url) == "https://vision.invalid/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-vision-probe-key"
    body = json.loads(request.content)
    assert body["model"] == "vision/model"
    assert body["stream"] is False
    assert 512 <= body["max_tokens"] <= 1024
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    schema = body["response_format"]["json_schema"]["schema"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["shapes"]["minItems"] == 3
    assert schema["properties"]["shapes"]["maxItems"] == 3
    shape = schema["$defs"]["ProbeShape"]
    assert shape["properties"]["shape"]["enum"] == list(vision_routes.SHAPES)
    assert shape["properties"]["color"]["enum"] == list(vision_routes.COLORS)
    assert body["messages"][0]["role"] == "system"
    content = body["messages"][1]["content"]
    assert content[0] == {"type": "text", "text": json.dumps(vision_routes.PROBE_PAYLOAD)}
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    jpeg = base64.b64decode(content[1]["image_url"]["url"].split(",", 1)[1])
    decoded = Image.open(io.BytesIO(jpeg))
    assert (decoded.format, decoded.size, decoded.mode) == ("JPEG", (384, 256), "RGB")
    for pair in probe.expected:
        for value in pair:
            assert value not in content[0]["text"]


def test_a_wrong_image_answer_fails_and_is_not_retried() -> None:
    probe = vision_routes.build_probe(random.Random(9))
    wrong = [{"shape": shape, "color": color} for shape, color in reversed(probe.expected)]
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _answer(json.dumps({"shapes": wrong}))

    with pytest.raises(RouterError) as caught:
        vision_routes.run_probe(
            CANDIDATE, rng=random.Random(9), transport=httpx.MockTransport(handler)
        )
    assert caught.value.code == "vision.image_check_failed"
    assert calls == 1


def test_bad_json_uses_the_single_attempt_budget() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _answer("not json")

    with pytest.raises(RouterError) as caught:
        vision_routes.run_probe(
            CANDIDATE, rng=random.Random(1), transport=httpx.MockTransport(handler)
        )
    assert vision_routes.vision_error_code(caught.value) == "vision.invalid_response"
    assert calls == 1


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (
            httpx.Response(400, json={"error": "bad request sk-vision-probe-key"}),
            "vision.http_error",
        ),
        (httpx.Response(401, json={}), "vision.key_rejected"),
        (httpx.Response(403, json={}), "vision.key_rejected"),
        (httpx.Response(404, json={}), "vision.model_unavailable"),
        (httpx.Response(408, json={}), "vision.timeout"),
        (httpx.Response(425, json={}), "vision.timeout"),
        (httpx.Response(429, json={}), "vision.rate_limited"),
        (httpx.Response(500, json={}), "vision.http_error"),
        (httpx.Response(501, json={}), "vision.http_error"),
        (httpx.Response(503, json={}), "vision.http_error"),
        (
            httpx.Response(200, content=b"x" * (router_client.MAX_RESPONSE_BYTES + 1)),
            "vision.output_too_large",
        ),
    ],
)
def test_probe_failures_map_to_safe_vision_codes(answer: httpx.Response, expected: str) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return answer

    with pytest.raises(RouterError) as caught:
        vision_routes.run_probe(
            CANDIDATE, rng=random.Random(2), transport=httpx.MockTransport(handler)
        )
    assert vision_routes.vision_error_code(caught.value) == expected
    assert calls == 1
    assert "sk-vision-probe-key" not in caught.value.code


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (httpx.ReadTimeout("slow"), "vision.timeout"),
        (httpx.ConnectError("down"), "vision.unreachable"),
    ],
)
def test_probe_network_failures_are_safe_and_single_attempt(
    exception: Exception, expected: str
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise exception

    with pytest.raises(RouterError) as caught:
        vision_routes.run_probe(
            CANDIDATE, rng=random.Random(3), transport=httpx.MockTransport(handler)
        )
    assert vision_routes.vision_error_code(caught.value) == expected
    assert calls == 1


def test_known_router_codes_map_to_safe_vision_codes() -> None:
    cases = [
        (RouterError("acquire.router_unconfigured", "x"), "vision.unconfigured"),
        (RouterError("acquire.router_timeout", "x"), "vision.timeout"),
        (RouterError("acquire.router_unreachable", "x"), "vision.unreachable"),
        (RouterError("acquire.router_rate_limited", "x"), "vision.rate_limited"),
        (RouterError("acquire.router_unavailable", "x"), "vision.http_error"),
        (RouterError("acquire.output_schema", "x"), "vision.invalid_response"),
        (RouterError("acquire.output_too_large", "x"), "vision.output_too_large"),
        (RouterError("vision.key_unreadable", "x"), "vision.key_unreadable"),
        (RouterError("vision.image_check_failed", "x"), "vision.image_check_failed"),
        (RouterError("acquire.router_http", "x", {"status": 401}), "vision.key_rejected"),
        (RouterError("acquire.router_http", "x", {"status": 403}), "vision.key_rejected"),
        (RouterError("acquire.router_http", "x", {"status": 404}), "vision.model_unavailable"),
        (RouterError("acquire.router_http", "x", {"status": 429}), "vision.rate_limited"),
        (RouterError("acquire.router_http", "x", {"status": 408}), "vision.timeout"),
        (RouterError("acquire.router_http", "x", {"status": 425}), "vision.timeout"),
        (RouterError("acquire.router_http", "x", {"status": 400}), "vision.http_error"),
        (RouterError("acquire.router_http", "x", {"status": 502}), "vision.http_error"),
    ]
    for error, expected in cases:
        assert vision_routes.vision_error_code(error) == expected


def test_image_list_errors_and_limits() -> None:
    assert vision_routes.list_error_code("image.unreachable") == "vision.unreachable"
    assert vision_routes.list_error_code("image.key_rejected") == "vision.key_rejected"
    assert vision_routes.list_error_code("image.http_error") == "vision.http_error"
    assert vision_routes.list_error_code("image.bad_response") == "vision.invalid_response"
    assert vision_routes.list_error_code("image.model_not_image") == "vision.model_unavailable"
    assert vision_routes.list_error_code("image.something_else") == "vision.http_error"
    assert vision_routes.KEY_LIMIT == (8000 - 51 - 2 * 200 - 100) // 2
    url = "https://example.invalid/" + '"' * (200 - len("https://example.invalid/v1")) + "v1"
    assert len(url) == 200
    key = '"' * vision_routes.KEY_LIMIT
    payload = vision_routes._stored_payload(url, "m" * 100, key)
    assert len(payload.encode()) <= vision_routes.MAX_VALUE_BYTES
