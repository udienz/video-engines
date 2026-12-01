from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ve_shared.errors import VideoEnginesError
from ve_shared.health import DependencyCheck, run_checks
from ve_shared.service import REQUEST_ID_HEADER, create_service_app


async def ok() -> None:
    return None


async def broken() -> None:
    raise ConnectionError("password=hunter2 refused")


async def slow() -> None:
    await asyncio.sleep(5)


def make_app(*checks: DependencyCheck) -> FastAPI:
    app = create_service_app(
        service="test", version="0.0.0", checks=checks, dependency_timeout_seconds=0.2
    )

    @app.get("/boom")
    async def boom() -> None:
        raise VideoEnginesError("Task is on HOLD", code="task.hold", http_status=409)

    @app.get("/crash")
    async def crash() -> None:
        raise RuntimeError("unexpected")

    @app.get("/items/{item_id}")
    async def item(item_id: int) -> dict[str, int]:
        return {"id": item_id}

    return app


def test_healthz_does_not_touch_dependencies() -> None:
    client = TestClient(make_app(DependencyCheck("db", broken)))
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_readyz_ok_when_all_checks_pass() -> None:
    client = TestClient(make_app(DependencyCheck("db", ok), DependencyCheck("redis", ok)))
    response = client.get("/readyz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert {c["name"] for c in body["checks"]} == {"db", "redis"}


def test_readyz_503_and_no_error_text_leak() -> None:
    client = TestClient(make_app(DependencyCheck("db", ok), DependencyCheck("redis", broken)))
    response = client.get("/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    failed = next(c for c in body["checks"] if c["name"] == "redis")
    assert failed["reason_code"] == "dependency.unavailable"
    assert failed["error_type"] == "ConnectionError"
    assert "hunter2" not in response.text


def test_readyz_times_out_slow_dependency() -> None:
    client = TestClient(make_app(DependencyCheck("db", slow)))
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"][0]["reason_code"] == "dependency.timeout"


async def test_checks_run_concurrently() -> None:
    results = await run_checks([DependencyCheck("a", slow), DependencyCheck("b", slow)], 0.2)
    assert all(r.reason_code == "dependency.timeout" for r in results)
    assert max(r.duration_ms for r in results) < 1000


def test_request_id_is_echoed_when_valid() -> None:
    client = TestClient(make_app())
    response = client.get("/healthz", headers={REQUEST_ID_HEADER: "req-12345678"})
    assert response.headers[REQUEST_ID_HEADER] == "req-12345678"


@pytest.mark.parametrize("bad", ["short", "has space here!", "x" * 200])
def test_invalid_request_id_is_replaced(bad: str) -> None:
    client = TestClient(make_app())
    response = client.get("/healthz", headers={REQUEST_ID_HEADER: bad})
    assert response.headers[REQUEST_ID_HEADER] != bad
    assert len(response.headers[REQUEST_ID_HEADER]) == 32


def test_domain_error_uses_stable_shape() -> None:
    client = TestClient(make_app())
    response = client.get("/boom", headers={REQUEST_ID_HEADER: "req-abcdefgh"})
    assert response.status_code == 409
    assert response.json() == {
        "error": {"code": "task.hold", "message": "Task is on HOLD", "details": {}},
        "request_id": "req-abcdefgh",
    }


def test_validation_and_not_found_errors_use_stable_shape() -> None:
    client = TestClient(make_app())
    invalid = client.get("/items/not-a-number")
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "request.invalid"
    missing = client.get("/nope")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "http.404"


def test_unhandled_error_returns_500_with_request_id() -> None:
    client = TestClient(make_app(), raise_server_exceptions=False)
    response = client.get("/crash", headers={REQUEST_ID_HEADER: "req-crash-001"})
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal.error"
    assert response.json()["request_id"] == "req-crash-001"
    assert "unexpected" not in response.text


def test_metrics_endpoint_serves_prometheus_text_with_service_info() -> None:
    from prometheus_client import CollectorRegistry, Counter

    extra = CollectorRegistry()
    Counter("ve_demo_total", "A demo counter", registry=extra).inc(3)
    app = create_service_app(
        service="demo", version="1.2.3", checks=[], dependency_timeout_seconds=1, registries=[extra]
    )
    response = TestClient(app).get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert 've_service_info{service="demo",version="1.2.3"} 1.0' in response.text
    assert "ve_demo_total 3.0" in response.text
    assert "/metrics" not in TestClient(app).get("/openapi.json").text  # not part of the public API
