"""Owner API authorization and revision preconditions against PostgreSQL."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from ve_api import owner_auth
from ve_api.app import create_app
from ve_api.config import ApiSettings
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence.schema import owner_login_flow, owner_session

pytestmark = pytest.mark.integration


def _settings(database_url: str) -> ApiSettings:
    return ApiSettings(
        database_url=database_url,
        owner_subject="owner-sub",
        oidc_issuer="https://auth.example/application/o/video-engines/",
        oidc_client_id="video-engines",
        oidc_client_secret="test-secret",
        oidc_redirect_uri="https://video.example/api/v1/owner/callback",
        oidc_lan_redirect_uri="https://lan.internal:8443/api/v1/owner/callback",
        owner_public_origin="https://video.example",
        cloudflare_access_issuer="https://team.cloudflareaccess.com",
        cloudflare_access_audience="access-tag",
    )


def _register_owner_session(
    engine: Engine,
    token: str,
    csrf: str,
    *,
    subject: str = "owner-sub",
    expires_at: datetime | None = None,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            owner_session.insert().values(
                token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                csrf_sha256=hashlib.sha256(csrf.encode()).hexdigest(),
                subject=subject,
                expires_at=expires_at or datetime.now(UTC) + timedelta(hours=1),
            )
        )


def test_owner_draft_etag_creation_update_and_stale_conflict(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> None:
    settings = _settings(fresh_database_url)
    with TestClient(
        create_app(settings, StorageSettings(dir=tmp_path / "store")),
        base_url="https://lan.internal:8443",
    ) as client:
        session, csrf = "test-session-token", "test-csrf-token"
        with engine.begin() as conn:
            conn.execute(
                owner_session.insert().values(
                    token_sha256=hashlib.sha256(session.encode()).hexdigest(),
                    csrf_sha256=hashlib.sha256(csrf.encode()).hexdigest(),
                    subject="owner-sub",
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                )
            )
        client.cookies.set("ve_owner_session", session, domain="lan.internal", path="/")
        client.cookies.set("ve_owner_csrf", csrf, domain="lan.internal", path="/")
        headers = {"Origin": "https://lan.internal:8443", "X-CSRF-Token": csrf}

        created = client.post(
            "/v1/owner/workflows",
            json={"key": "owner-demo", "display_name": "Owner demo"},
            headers=headers,
        )
        assert created.status_code == 201
        workflow_id = created.json()["workflow_id"]

        draft = {"schema_version": 1, "name": "draft"}
        created_draft = client.put(
            f"/v1/owner/workflows/{workflow_id}/draft",
            json=draft,
            headers={**headers, "If-Match": "*"},
        )
        assert created_draft.status_code == 200
        assert created_draft.headers["ETag"] == '"1"'

        read = client.get(f"/v1/owner/workflows/{workflow_id}/draft")
        assert read.status_code == 200
        assert read.headers["ETag"] == '"1"'
        assert read.json()["payload"] == draft

        stale = client.put(
            f"/v1/owner/workflows/{workflow_id}/draft",
            json=draft,
            headers={**headers, "If-Match": '"0"'},
        )
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "draft.revision_conflict"

        updated = client.put(
            f"/v1/owner/workflows/{workflow_id}/draft",
            json={**draft, "name": "updated"},
            headers={**headers, "If-Match": '"1"'},
        )
        assert updated.status_code == 200
        assert updated.headers["ETag"] == '"2"'


def test_owner_writes_accept_the_configured_lan_origin_behind_http_caddy(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> None:
    session, csrf = "lan-session", "lan-csrf"
    _register_owner_session(engine, session, csrf)
    client = TestClient(
        create_app(_settings(fresh_database_url), StorageSettings(dir=tmp_path / "store")),
        base_url="http://lan.internal:8443",
    )
    client.cookies.set("ve_owner_session", session, domain="lan.internal", path="/")
    client.cookies.set("ve_owner_csrf", csrf, domain="lan.internal", path="/")

    response = client.post(
        "/v1/owner/workflows",
        json={"key": "lan-origin", "display_name": "LAN origin"},
        headers={"Origin": "https://lan.internal:8443", "X-CSRF-Token": csrf},
    )

    assert response.status_code == 201, response.text


@pytest.mark.parametrize(
    ("origin", "csrf"),
    [
        (None, "valid-csrf"),
        ("https://attacker.example", "valid-csrf"),
        ("https://lan.internal:8443", None),
        ("https://lan.internal:8443", "wrong-csrf"),
    ],
)
def test_owner_write_rejects_invalid_origin_or_csrf(
    fresh_database_url: str,
    engine: Engine,
    tmp_path: Path,
    origin: str | None,
    csrf: str | None,
) -> None:
    session, csrf_cookie = "csrf-session", "valid-csrf"
    _register_owner_session(engine, session, csrf_cookie)
    client = TestClient(
        create_app(_settings(fresh_database_url), StorageSettings(dir=tmp_path / "store")),
        base_url="https://lan.internal:8443",
    )
    client.cookies.set("ve_owner_session", session, domain="lan.internal", path="/")
    headers = {"X-CSRF-Token": csrf} if csrf is not None else {}
    if origin is not None:
        headers["Origin"] = origin

    response = client.post(
        "/v1/owner/workflows",
        json={"key": "csrf-check", "display_name": "CSRF check"},
        headers=headers,
    )

    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "auth.unauthorized"


@pytest.mark.parametrize(
    ("subject", "expires_at"),
    [
        ("owner-sub", datetime.now(UTC) - timedelta(seconds=1)),
        ("another-sub", datetime.now(UTC) + timedelta(hours=1)),
    ],
)
def test_owner_session_requires_current_subject_and_unexpired_session(
    fresh_database_url: str,
    engine: Engine,
    tmp_path: Path,
    subject: str,
    expires_at: datetime,
) -> None:
    token, csrf = "invalid-session", "session-csrf"
    _register_owner_session(engine, token, csrf, subject=subject, expires_at=expires_at)
    client = TestClient(
        create_app(_settings(fresh_database_url), StorageSettings(dir=tmp_path / "store")),
        base_url="https://lan.internal:8443",
    )
    client.cookies.set("ve_owner_session", token, domain="lan.internal", path="/")
    client.cookies.set("ve_owner_csrf", csrf, domain="lan.internal", path="/")

    response = client.get("/v1/owner/session")

    assert response.status_code == 401


def test_duplicate_owner_workflow_key_returns_structured_conflict(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> None:
    session, csrf = "duplicate-session", "duplicate-csrf"
    _register_owner_session(engine, session, csrf)
    client = TestClient(
        create_app(_settings(fresh_database_url), StorageSettings(dir=tmp_path / "store")),
        base_url="https://lan.internal:8443",
        raise_server_exceptions=False,
    )
    client.cookies.set("ve_owner_session", session, domain="lan.internal", path="/")
    headers = {"Origin": "https://lan.internal:8443", "X-CSRF-Token": csrf}
    body = {"key": "duplicate-key", "display_name": "Duplicate"}
    assert client.post("/v1/owner/workflows", json=body, headers=headers).status_code == 201

    duplicate = client.post("/v1/owner/workflows", json=body, headers=headers)

    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["code"] == "workflow.key_conflict"


def test_owner_login_rate_limit_uses_forwarded_client_ip(
    fresh_database_url: str, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(fresh_database_url)

    async def fake_oidc(_settings):
        return ({"authorization_endpoint": "https://auth.example/authorize"}, {"keys": []})

    monkeypatch.setattr(owner_auth, "_oidc", fake_oidc)
    client = TestClient(
        create_app(settings, StorageSettings(dir=tmp_path / "store")), follow_redirects=False
    )
    for _ in range(10):
        response = client.get("/v1/owner/login", headers={"X-VE-Client-IP": "192.0.2.10"})
        assert response.status_code == 302

    limited = client.get("/v1/owner/login", headers={"X-VE-Client-IP": "192.0.2.10"})
    other_ip = client.get("/v1/owner/login", headers={"X-VE-Client-IP": "192.0.2.11"})

    assert limited.status_code == 429
    assert other_ip.status_code == 302, other_ip.text


def test_owner_login_flow_binds_state_to_browser_and_redirects_to_api_session(
    fresh_database_url: str,
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk.update(kid="fake-owner-key", use="sig", alg="RS256")
    metadata = {
        "issuer": "https://auth.example/application/o/video-engines/",
        "authorization_endpoint": "https://auth.example/authorize",
        "token_endpoint": "https://auth.example/token",
        "jwks_uri": "https://auth.example/jwks",
    }
    settings = _settings(fresh_database_url)

    async def fake_oidc(_settings):
        return metadata, {"keys": [jwk]}

    monkeypatch.setattr(owner_auth, "_oidc", fake_oidc)

    class FakeResponse:
        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            return None

        def json(self):
            return self.body

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, _url, *, data, auth):
            assert data["grant_type"] == "authorization_code"
            assert auth is not None
            assert data["code_verifier"] == flow.code_verifier
            claims = {
                "iss": metadata["issuer"],
                "aud": "video-engines",
                "sub": "owner-sub",
                "name": "  Ada   Owner ",
                "nonce": flow.nonce,
                "iat": datetime.now(UTC),
                "exp": datetime.now(UTC) + timedelta(minutes=5),
            }
            token = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": jwk["kid"]})
            return FakeResponse({"id_token": token})

    monkeypatch.setattr(owner_auth.httpx, "AsyncClient", lambda **_: FakeClient())
    monkeypatch.setattr(
        owner_auth.httpx, "get", lambda *_args, **_kwargs: FakeResponse({"keys": []})
    )
    monkeypatch.setattr(owner_auth, "verify_access_assertion", lambda *_: None)
    client = TestClient(
        create_app(settings, StorageSettings(dir=tmp_path / "store")),
        base_url="https://ingress:8444",
        follow_redirects=False,
    )
    remote_headers = {
        "X-VE-Remote-Access": "required",
        "Cf-Access-Jwt-Assertion": "signed-access-token",
    }

    started = client.get("/v1/owner/login", headers=remote_headers)
    authorization = parse_qs(urlsplit(started.headers["location"]).query)
    state = authorization["state"][0]
    assert authorization["redirect_uri"] == [settings.oidc_redirect_uri]
    assert authorization["scope"] == ["openid profile email"]
    assert started.cookies["ve_owner_login_state"] == state
    assert "ve_owner_login_state=" in started.headers["set-cookie"]
    assert "httponly" in started.headers["set-cookie"].lower()
    with engine.connect() as conn:
        flow = conn.execute(
            select(owner_login_flow).where(
                owner_login_flow.c.state_sha256 == hashlib.sha256(state.encode()).hexdigest()
            )
        ).one()

    client.cookies.clear()
    client.cookies.set("ve_owner_login_state", "wrong-browser-state", path="/")
    wrong_browser = client.get(
        "/v1/owner/callback",
        params={"code": "fake-code", "state": state},
        headers=remote_headers,
    )
    # The callback answers a browser, so a failure goes back to the sign-in screen with the reason
    # code instead of leaving the owner on a page of JSON (A8).
    assert wrong_browser.status_code == 303
    assert wrong_browser.headers["location"] == "/#/masuk?error=auth.unauthorized"
    with engine.connect() as conn:
        assert (
            conn.execute(
                select(owner_login_flow.c.state_sha256).where(
                    owner_login_flow.c.state_sha256 == hashlib.sha256(state.encode()).hexdigest()
                )
            ).one_or_none()
            is not None
        )
    client.cookies.clear()
    client.cookies.set("ve_owner_login_state", state, path="/")

    callback = client.get(
        "/v1/owner/callback",
        params={"code": "fake-code", "state": state},
        headers=remote_headers,
    )

    assert callback.status_code == 303
    assert callback.headers["location"] == "/"
    assert "ve_owner_session=" in callback.headers["set-cookie"]
    with engine.connect() as conn:
        assert conn.execute(select(owner_session.c.display_name)).scalar_one() == "Ada Owner"
    signed_in = client.get("/v1/owner/session", headers=remote_headers)
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["display_name"] == "Ada Owner"
    # The sign-in screen marks a rehearsal and says how long a session lasts, before anyone signs in.
    environment = client.get("/v1/owner/environment")
    assert environment.status_code == 200, environment.text
    assert environment.json()["environment"] == "dev"
    assert environment.json()["production"] is False
    assert environment.json()["session_seconds"] > 0
    assert any(
        value.startswith("ve_owner_login_state=") and "max-age=0" in value.lower()
        for value in callback.headers.get_list("set-cookie")
    )
    client.cookies.clear()
    client.cookies.set("ve_owner_login_state", state, path="/")
    replay = client.get(
        "/v1/owner/callback",
        params={"code": "fake-code", "state": state},
        headers=remote_headers,
    )
    assert replay.status_code == 303
    assert replay.headers["location"].startswith("/#/masuk?error=")
