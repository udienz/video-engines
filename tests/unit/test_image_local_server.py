from __future__ import annotations

import base64
import importlib.util
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType

import pytest

SERVER = Path(__file__).resolve().parents[2] / "services" / "image-local" / "server.py"
PNG = b"\x89PNG\r\n\x1a\n" + b"payload"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("image_local_server", SERVER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


server = load()


def build(
    engine,
    *,
    token: str = "secret",  # noqa: S107 - a test token
    ready: bool = True,
    stuck_seconds: int = 900,
    max_failures: int = 2,
):
    """A server around ``engine`` (a callable), optionally unloaded so /readyz is 503."""
    state = server.Engine(
        lambda: engine,
        max_failures=max_failures,
        stuck_seconds=stuck_seconds,
    )
    if ready:
        state.warm()
    return server.make_server(
        state,
        model_id="sd15-local",
        token=token,
        device="GPU",
        default_steps=20,
        host="127.0.0.1",
        port=0,
    )


def serve(httpd):
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd


@pytest.fixture()
def serving() -> object:
    calls: list[dict[str, object]] = []

    def engine(request: dict[str, object]) -> tuple[bytes, float]:
        calls.append(request)
        return PNG, 1.5

    httpd = serve(build(engine))
    try:
        yield httpd.server_address, calls
    finally:
        httpd.shutdown()
        httpd.server_close()


def call(
    address: tuple[str, int],
    path: str,
    body: dict[str, object] | None = None,
    token: str | None = "secret",  # noqa: S107
) -> tuple[int, dict[str, object]]:
    status, payload, _ = call_full(address, path, body, token)
    return status, payload


def call_full(
    address: tuple[str, int],
    path: str,
    body: dict[str, object] | None = None,
    token: str | None = "secret",  # noqa: S107
) -> tuple[int, dict[str, object], dict[str, str]]:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"http://{address[0]}:{address[1]}{path}", data=data)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    if token is not None:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:  # noqa: S310
            return reply.status, json.loads(reply.read()), dict(reply.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read()), dict(exc.headers)


def test_models_lists_the_configured_id(serving: object) -> None:
    address, _ = serving  # type: ignore[misc]
    status, body = call(address, "/v1/models")
    assert status == 200
    assert [model["id"] for model in body["data"]] == ["sd15-local"]  # type: ignore[index]


def test_models_advertise_portrait_and_landscape_sizes(serving: object) -> None:
    address, _ = serving  # type: ignore[misc]
    status, body = call(address, "/v1/models")
    assert status == 200
    sizes = body["data"][0]["capabilities"]["sizes"]  # type: ignore[index]
    assert {"512x512", "512x768", "768x512"} <= set(sizes)
    assert "576x1024" not in sizes  # too slow and over the memory cap on this GPU
    assert all(int(part) % 8 == 0 for size in sizes for part in size.split("x"))


def test_generation_returns_b64_png(serving: object) -> None:
    address, calls = serving  # type: ignore[misc]
    status, body = call(
        address,
        "/v1/images/generations",
        {"prompt": "a mountain lake", "size": "512x768", "steps": 10, "seed": 7},
    )
    assert status == 200
    assert body["output_format"] == "png"
    assert base64.b64decode(body["data"][0]["b64_json"]) == PNG  # type: ignore[index]
    assert calls == [
        {
            "prompt": "a mountain lake",
            "model": "",
            "width": 512,
            "height": 768,
            "steps": 10,
            "seed": 7,
        }
    ]


def test_generation_defaults_are_applied(serving: object) -> None:
    address, calls = serving  # type: ignore[misc]
    status, _ = call(address, "/v1/images/generations", {"prompt": "texture"})
    assert status == 200
    assert calls == [
        {"prompt": "texture", "model": "", "width": 512, "height": 512, "steps": 20, "seed": -1}
    ]


def test_missing_token_is_rejected(serving: object) -> None:
    address, calls = serving  # type: ignore[misc]
    status, body = call(address, "/v1/models", token=None)
    assert status == 401
    assert body["error"]["code"] == "unauthorized"  # type: ignore[index]
    assert calls == []


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({}, "invalid_prompt"),
        ({"prompt": "   "}, "invalid_prompt"),
        ({"prompt": "x" * 2001}, "invalid_prompt"),
        ({"prompt": "ok", "n": 2}, "unsupported_n"),
        ({"prompt": "ok", "response_format": "url"}, "unsupported_response_format"),
        ({"prompt": "ok", "size": "4096x4096"}, "invalid_size"),
        ({"prompt": "ok", "size": "513x512"}, "invalid_size"),
        ({"prompt": "ok", "size": "512"}, "invalid_size"),
        ({"prompt": "ok", "steps": 0}, "invalid_parameter"),
        ({"prompt": "ok", "steps": 51}, "invalid_parameter"),
        ({"prompt": "ok", "seed": -5}, "invalid_parameter"),
    ],
)
def test_generation_validation(serving: object, body: dict[str, object], code: str) -> None:
    address, calls = serving  # type: ignore[misc]
    status, reply = call(address, "/v1/images/generations", body)
    assert status == 400
    assert reply["error"]["code"] == code  # type: ignore[index]
    assert calls == []


def test_health_is_light_and_open(serving: object) -> None:
    address, calls = serving  # type: ignore[misc]
    status, body = call(address, "/healthz", token=None)
    assert status == 200
    assert body == {"status": "ok", "loaded": True, "busy": False, "ready": True, "failures": 0}
    status, body = call(address, "/readyz", token=None)
    assert status == 200
    assert body["status"] == "ok"  # type: ignore[index]
    assert calls == []


def test_engine_failure_is_a_500_without_details() -> None:
    def engine(_: dict[str, object]) -> tuple[bytes, float]:
        raise RuntimeError("C:/secret/path")

    httpd = serve(build(engine, token=""))
    try:
        status, body = call(
            httpd.server_address, "/v1/images/generations", {"prompt": "x"}, token=None
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert status == 500
    assert body["error"]["code"] == "generation_failed"  # type: ignore[index]
    assert "secret" not in json.dumps(body)


def test_second_request_while_busy_is_503_with_retry_after() -> None:
    started, release = threading.Event(), threading.Event()

    def engine(_: dict[str, object]) -> tuple[bytes, float]:
        started.set()
        release.wait(5)
        return PNG, 0.1

    httpd = serve(build(engine, token=""))
    thread = threading.Thread(
        target=call, args=(httpd.server_address, "/v1/images/generations", {"prompt": "one"}, None)
    )
    try:
        thread.start()
        assert started.wait(5)
        status, body, headers = call_full(
            httpd.server_address, "/v1/images/generations", {"prompt": "two"}, token=None
        )
        release.set()
        thread.join(5)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert status == 503
    assert body["error"]["code"] == "busy"  # type: ignore[index]
    assert int(headers["Retry-After"]) > 0


def test_not_ready_reports_503() -> None:
    httpd = serve(build(lambda _: (PNG, 0.1), token="", ready=False))
    try:
        assert call(httpd.server_address, "/readyz", token=None)[0] == 503
        assert call(httpd.server_address, "/healthz", token=None)[0] == 200
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_engine_is_replaced_after_repeated_failures() -> None:
    loaded: list[int] = []

    def factory() -> object:
        loaded.append(len(loaded))
        number = len(loaded)

        def engine(_: dict[str, object]) -> tuple[bytes, float]:
            if number == 1:
                raise RuntimeError("ErrorDeviceLost")
            return PNG, 0.1

        return engine

    state = server.Engine(factory, max_failures=2, stuck_seconds=900)
    assert not state.ready()  # nothing loaded yet
    for _ in range(2):
        with pytest.raises(RuntimeError):
            state.run({"prompt": "x"})
    assert state.status()["failures"] == 2
    image, _ = state.run({"prompt": "x"})
    assert image == PNG
    assert len(loaded) == 2  # a fresh pipeline after the second failure
    assert state.status()["failures"] == 0


def test_a_stuck_generation_makes_readyz_fail() -> None:
    release = threading.Event()

    def engine(_: dict[str, object]) -> tuple[bytes, float]:
        release.wait(5)
        return PNG, 0.1

    httpd = serve(build(engine, token="", stuck_seconds=1))
    thread = threading.Thread(
        target=call, args=(httpd.server_address, "/v1/images/generations", {"prompt": "x"}, None)
    )
    try:
        thread.start()
        time.sleep(1.2)
        status, body = call(httpd.server_address, "/readyz", token=None)
    finally:
        release.set()
        thread.join(5)
        httpd.shutdown()
        httpd.server_close()
    assert status == 503
    assert body["error"]["code"] == "not_ready"  # type: ignore[index]
