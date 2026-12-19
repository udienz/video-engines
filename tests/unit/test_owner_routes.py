from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from ve_api.owner_auth import (
    Owner,
    OwnerAuthError,
    OwnerAuthUnavailableError,
    callback,
    current_owner,
    display_name_from,
    login,
)
from ve_api.routes import owner_session, router


def _request(
    *,
    owner_subject="owner-subject",
    host="lan.internal",
    headers=(),
    cookies=None,
    method="GET",
    scheme="https",
):
    app = SimpleNamespace(
        state=SimpleNamespace(
            settings=SimpleNamespace(
                owner_subject=owner_subject,
                oidc_configured=owner_subject is not None,
                production=False,
                environment="preprod",
                owner_public_origin="https://video.example",
                oidc_lan_redirect_uri="https://lan.internal:8443/api/v1/owner/callback",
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
        "method": method,
        "scheme": scheme,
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


class _SessionConnection:
    def __init__(self, subject: str = "owner-subject", csrf: str = "csrf-token") -> None:
        self.subject = subject
        self.csrf = csrf
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def execute(self, *_):
        self.calls += 1
        if self.calls % 2 == 1:
            row = SimpleNamespace(
                subject=self.subject,
                display_name=None,
                csrf_sha256=hashlib.sha256(self.csrf.encode()).hexdigest(),
                expires_at=datetime.now(UTC),
                method="oidc",
                auth_at=datetime.now(UTC),
            )
            return SimpleNamespace(one_or_none=lambda: row)
        user = {
            "subject": self.subject,
            "kind": "oidc",
            "issuer": "https://auth.example/application/o/video-engines/",
            "login": None,
            "display_name": None,
            "role": "owner",
            "status": "active",
            "password_hash": None,
            "expires_at": None,
        }
        return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: user))


class _SessionEngine:
    def __init__(self, subject: str = "owner-subject", csrf: str = "csrf-token") -> None:
        self.connection = _SessionConnection(subject, csrf)

    def connect(self):
        return self.connection


def _dependency_calls(dependant):
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from _dependency_calls(dependency)


def test_every_owner_data_route_uses_owner_auth_dependency():
    protected = [
        route
        for route in router.routes
        if route.path.startswith("/v1/owner/")
        and route.path
        not in {
            "/v1/owner/login",
            "/v1/owner/login/password",
            "/v1/owner/callback",
            # Public on purpose: the sign-in screen marks a rehearsal before anyone signs in.
            "/v1/owner/environment",
        }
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


def test_remote_listener_requires_configured_cloudflare_assertion():
    request = _request(host="ingress", headers=[(b"x-ve-remote-access", b"required")])
    request.cookies["ve_owner_session"] = "session-token"
    request.app.state.engine = _SessionEngine()
    with pytest.raises(OwnerAuthError, match="Cloudflare Access assertion is required"):
        current_owner(request)


def test_remote_listener_rejects_assertion_when_access_validation_is_unconfigured():
    request = _request(
        host="ingress",
        headers=[
            (b"x-ve-remote-access", b"required"),
            (b"cf-access-jwt-assertion", b"bad"),
        ],
    )
    request.cookies["ve_owner_session"] = "session-token"
    request.app.state.engine = _SessionEngine()
    request.app.state.settings.cloudflare_access_issuer = None
    request.app.state.settings.cloudflare_access_audience = None
    with pytest.raises(OwnerAuthError, match="Cloudflare Access assertion is required"):
        current_owner(request)


@pytest.mark.parametrize("host", ["video.example.", "ingress"])
def test_remote_listener_requires_access_independent_of_host(host: str) -> None:
    request = _request(
        host=host,
        headers=[(b"x-ve-remote-access", b"required")],
        cookies={"ve_owner_session": "session-token"},
    )
    request.app.state.engine = _SessionEngine()

    with pytest.raises(OwnerAuthError, match="Cloudflare Access assertion is required"):
        current_owner(request)


def test_lan_write_accepts_configured_https_origin_behind_http_proxy() -> None:
    csrf = "csrf-token"
    request = _request(
        host="lan.internal:8443",
        headers=[(b"origin", b"https://lan.internal:8443")],
        cookies={"ve_owner_session": "session-token"},
        method="POST",
        scheme="http",
    )
    request.app.state.engine = _SessionEngine(csrf=csrf)

    owner = current_owner(request, origin="https://lan.internal:8443", x_csrf_token=csrf)

    assert owner.subject == "owner-subject"


@pytest.mark.parametrize(
    ("origin", "csrf"),
    [
        (None, "csrf-token"),
        ("https://attacker.example", "csrf-token"),
        ("https://lan.internal:8443", None),
        ("https://lan.internal:8443", "wrong"),
    ],
)
def test_owner_write_rejects_missing_or_wrong_origin_and_csrf(origin: str | None, csrf: str | None):
    request = _request(
        host="lan.internal:8443",
        cookies={"ve_owner_session": "session-token"},
        method="POST",
        scheme="http",
    )
    request.app.state.engine = _SessionEngine()

    with pytest.raises(OwnerAuthError):
        current_owner(request, origin=origin, x_csrf_token=csrf)


def test_access_jwks_is_not_downloaded_without_an_owner_session(monkeypatch) -> None:
    calls = 0

    def fake_get(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"keys": []})

    monkeypatch.setattr("ve_api.owner_auth.httpx.get", fake_get)
    monkeypatch.setattr("ve_api.owner_auth.verify_access_assertion", lambda *_: None)
    request = _request(
        host="ingress",
        headers=[
            (b"x-ve-remote-access", b"required"),
            (b"cf-access-jwt-assertion", b"signed-token"),
        ],
    )

    with pytest.raises(OwnerAuthError, match="Owner session is required"):
        current_owner(request, cf_access_jwt_assertion="signed-token")

    assert calls == 0


def test_access_jwks_is_cached_for_authenticated_requests(monkeypatch) -> None:
    calls = 0

    def fake_get(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"keys": []})

    monkeypatch.setattr("ve_api.owner_auth.httpx.get", fake_get)
    monkeypatch.setattr("ve_api.owner_auth.verify_access_assertion", lambda *_: None)
    request = _request(
        host="ingress",
        headers=[
            (b"x-ve-remote-access", b"required"),
            (b"cf-access-jwt-assertion", b"signed-token"),
        ],
        cookies={"ve_owner_session": "session-token"},
    )
    request.app.state.engine = _SessionEngine()

    current_owner(request, cf_access_jwt_assertion="signed-token")
    current_owner(request, cf_access_jwt_assertion="signed-token")

    assert calls == 1


def test_owner_api_documentation_uses_ingress_routes_and_a_protected_write_probe() -> None:
    runbook = Path(__file__).resolve().parents[2] / "docs/architecture/owner-api.md"
    text = runbook.read_text().split("## Owner authentication smoke checks", 1)[1]

    assert "/api/v1/owner/login" in text
    assert "/api/v1/owner/session" in text
    assert "POST /api/v1/owner/workflows" in text
    assert "GET /v1/owner/workflows" not in text


@pytest.mark.parametrize(
    ("claim", "shown"),
    [
        ("Ada Owner", "Ada Owner"),
        ("  Ada \t  Owner\n", "Ada Owner"),
        ("Ä" * 64, "Ä" * 64),
        ("Ä" * 65, None),
        ("", None),
        ("   ", None),
        ("Ada\x00Owner", None),
        ("Ada\u200bOwner", None),
        (None, None),
        (42, None),
        (["Ada"], None),
    ],
)
def test_the_name_comes_from_the_id_token_only_when_it_is_usable(claim, shown):
    claims = {"sub": "owner-subject"} if claim is None else {"sub": "owner-subject", "name": claim}
    assert display_name_from(claims) == shown


def test_the_session_names_the_owner_from_authentik_else_from_the_setting():
    request = _request(cookies={"ve_owner_csrf": "csrf-cookie"})
    request.app.state.settings.owner_display_name = "Pemilik"

    named = owner_session(request, Owner("owner-subject", "Ada Owner"))
    unnamed = owner_session(request, Owner("owner-subject", None))

    assert named.display_name == "Ada Owner"
    assert unnamed.display_name == "Pemilik"
