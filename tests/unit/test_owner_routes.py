from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from ve_api.owner_auth import (
    OwnerAuthError,
    OwnerAuthUnavailableError,
    callback,
    current_owner,
    login,
)
from ve_api.routes import router


def _request(*, owner_subject="owner-subject", host="lan.internal", headers=(), cookies=None):
    app = SimpleNamespace(
        state=SimpleNamespace(
            settings=SimpleNamespace(
                owner_subject=owner_subject,
                owner_public_origin="https://video.example",
                cloudflare_access_issuer="https://team.cloudflareaccess.com",
                cloudflare_access_audience="access-app",
            ),
            engine=None,
        )
    )
    request_headers = [(b"host", host.encode()), *headers]
    cookie_header = "; ".join(f"{key}={value}" for key, value in (cookies or {}).items())
    if cookie_header:
        request_headers.append((b"cookie", cookie_header.encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": "/v1/owner/session",
        "raw_path": b"/v1/owner/session",
        "query_string": b"",
        "headers": request_headers,
        "client": ("192.0.2.1", 1234),
        "server": (host, 443),
        "root_path": "",
        "app": app,
    }
    return Request(scope)


def _dependency_calls(dependant):
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from _dependency_calls(dependency)


def test_every_owner_data_route_uses_owner_auth_dependency():
    protected = [
        route
        for route in router.routes
        if route.path.startswith("/v1/owner/")
        and route.path not in {"/v1/owner/login", "/v1/owner/callback"}
    ]
    assert len(protected) >= 8
    assert all(current_owner in set(_dependency_calls(route.dependant)) for route in protected)


def test_every_owner_route_rejects_when_auth_is_unconfigured():
    with pytest.raises(OwnerAuthUnavailableError) as exc:
        current_owner(_request(owner_subject=None))
    assert exc.value.http_status == 503
    assert exc.value.code == "auth.not_configured"


def test_login_and_callback_reject_when_auth_is_unconfigured():
    request = _request(owner_subject=None)
    with pytest.raises(OwnerAuthUnavailableError):
        asyncio.run(login(request))
    with pytest.raises(OwnerAuthUnavailableError):
        asyncio.run(callback(request, code="code", state="state"))


def test_owner_routes_reject_missing_session():
    with pytest.raises(OwnerAuthError) as exc:
        current_owner(_request())
    assert exc.value.http_status == 401
    assert exc.value.code == "auth.unauthorized"


def test_public_origin_requires_configured_cloudflare_assertion():
    request = _request(host="video.example")
    with pytest.raises(OwnerAuthError, match="Cloudflare Access assertion is required"):
        current_owner(request)


def test_public_origin_rejects_assertion_when_access_validation_is_unconfigured():
    request = _request(host="video.example", headers=[(b"cf-access-jwt-assertion", b"bad")])
    request.app.state.settings.cloudflare_access_issuer = None
    request.app.state.settings.cloudflare_access_audience = None
    with pytest.raises(OwnerAuthError, match="Cloudflare Access assertion is required"):
        current_owner(request)
