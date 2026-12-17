"""Owner OIDC login and short-lived server-side sessions."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import logging
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, cast
from urllib.parse import urlsplit

import httpx
import jwt
from fastapi import Depends, Header, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select, text

from ve_api.config import ApiSettings
from ve_persistence import audit
from ve_persistence.schema import owner_auth_rate, owner_login_flow, owner_session
from ve_shared.errors import VideoEnginesError

log = logging.getLogger(__name__)


class OwnerAuthError(VideoEnginesError):
    code = "auth.unauthorized"
    http_status = 401


class OwnerAuthUnavailableError(VideoEnginesError):
    code = "auth.not_configured"
    http_status = 503


class OwnerRateLimitedError(VideoEnginesError):
    code = "auth.rate_limited"
    http_status = 429


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _settings(request: Request) -> ApiSettings:
    settings: ApiSettings = request.app.state.settings
    if settings.owner_subject is None:
        raise OwnerAuthUnavailableError("Owner authentication is not configured")
    return settings


def _rate_limit(request: Request, name: str, limit: int) -> None:
    forwarded_ip = request.headers.get("x-ve-client-ip")
    try:
        ip = ipaddress.ip_address(forwarded_ip).compressed if forwarded_ip else None
    except ValueError:
        ip = None
    if ip is None:
        ip = request.client.host if request.client else "unknown"
    bucket = _sha(f"{name}:{ip}")
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    with request.app.state.engine.begin() as conn:
        row = conn.execute(
            text(
                "INSERT INTO owner_auth_rate (bucket, window_start, attempts) "
                "VALUES (:bucket, :now, 1) "
                "ON CONFLICT (bucket, window_start) DO UPDATE "
                "SET attempts = owner_auth_rate.attempts + 1 "
                "RETURNING attempts"
            ),
            {"bucket": bucket, "now": now},
        ).scalar_one()
        conn.execute(
            delete(owner_auth_rate).where(
                owner_auth_rate.c.window_start < now - timedelta(minutes=2)
            )
        )
    if row > limit:
        raise OwnerRateLimitedError("Too many authentication attempts")


def _is_remote(request: Request) -> bool:
    return request.headers.get("x-ve-remote-access", "").lower() == "required"


def _cloudflare_jwks(request: Request, issuer: str) -> dict[str, Any]:
    url = issuer.rstrip("/") + "/cdn-cgi/access/certs"
    cache = getattr(request.app.state, "owner_access_jwks_cache", None)
    if cache is None:
        cache = {}
        request.app.state.owner_access_jwks_cache = cache
    lock = getattr(request.app.state, "owner_access_jwks_lock", None)
    if lock is None:
        lock = threading.Lock()
        request.app.state.owner_access_jwks_lock = lock
    with lock:
        now = time.monotonic()
        cached = cache.get(url)
        if cached is not None and cached[0] > now:
            return cast(dict[str, Any], cached[1])
        response = httpx.get(url, timeout=5)
        response.raise_for_status()
        keys = cast(dict[str, Any], response.json())
        if not isinstance(keys, dict) or not isinstance(keys.get("keys"), list):
            raise ValueError("Cloudflare JWKS response is invalid")
        cache[url] = (now + 300, keys)
        return keys


def _require_remote_access(
    request: Request, settings: ApiSettings, assertion: str | None = None
) -> None:
    if not _is_remote(request):
        return
    assertion = assertion or request.headers.get("cf-access-jwt-assertion")
    issuer, audience = settings.cloudflare_access_issuer, settings.cloudflare_access_audience
    if not assertion or not issuer or not audience:
        raise OwnerAuthError("A configured Cloudflare Access assertion is required")
    try:
        verify_access_assertion(assertion, _cloudflare_jwks(request, issuer), issuer, audience)
    except (httpx.HTTPError, ValueError, KeyError, OwnerAuthError):
        raise OwnerAuthError("Cloudflare Access assertion is invalid") from None


async def _oidc(settings: ApiSettings) -> tuple[dict[str, Any], dict[str, Any]]:
    issuer = settings.oidc_issuer
    if issuer is None:
        raise OwnerAuthUnavailableError("OIDC issuer is not configured")
    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            response = await client.get(issuer.rstrip("/") + "/.well-known/openid-configuration")
            response.raise_for_status()
            metadata = response.json()
            if metadata.get("issuer", "").rstrip("/") != issuer.rstrip("/"):
                raise OwnerAuthError("OIDC issuer mismatch")
            for endpoint in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
                if urlsplit(metadata.get(endpoint, "")).scheme != "https":
                    raise OwnerAuthError("OIDC discovery contains a non-HTTPS endpoint")
            keys_response = await client.get(metadata["jwks_uri"])
            keys_response.raise_for_status()
            return metadata, keys_response.json()
    except OwnerAuthError:
        raise
    except (httpx.HTTPError, KeyError, ValueError):
        raise OwnerAuthUnavailableError(
            "OIDC provider is unavailable", code="auth.provider_unavailable"
        ) from None


def display_name_from(claims: dict[str, Any]) -> str | None:
    """The name authentik put in the ID token, or None when it is absent or unusable."""
    name = claims.get("name")
    if not isinstance(name, str):
        return None
    name = " ".join(name.split())
    return name if 1 <= len(name) <= 64 and name.isprintable() else None


def verify_id_token(
    token: str, jwks: dict[str, Any], settings: ApiSettings, nonce: str
) -> dict[str, Any]:
    issuer = settings.oidc_issuer
    client_id = settings.oidc_client_id
    if issuer is None or client_id is None:
        raise OwnerAuthUnavailableError("OIDC client is not configured")
    try:
        header = jwt.get_unverified_header(token)
        key_data = next(item for item in jwks["keys"] if item.get("kid") == header["kid"])
        signing_key = jwt.PyJWK.from_dict(key_data, algorithm="RS256").key
        claims = jwt.decode(
            token,
            signing_key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=client_id,
            options={"require": ["exp", "iat", "sub", "nonce"]},
        )
    except (jwt.PyJWTError, KeyError, StopIteration, ValueError):
        raise OwnerAuthError("ID token validation failed") from None
    if claims["nonce"] != nonce:
        raise OwnerAuthError(
            "ID token nonce does not match this login attempt",
            code="auth.nonce_mismatch",
        )
    if claims["sub"] != settings.owner_subject:
        # The subject is a stable identifier, not an email. Log only short hashes so an operator
        # can compare the issued identity with the configured owner without writing a personal
        # identifier to the log.
        log.warning(
            "owner subject mismatch received=%s configured=%s",
            _sha(str(claims["sub"]))[:12],
            _sha(str(settings.owner_subject))[:12],
        )
        raise OwnerAuthError(
            "OIDC identity is not the configured owner",
            code="auth.owner_mismatch",
        )
    return claims


def verify_access_assertion(token: str, jwks: dict[str, Any], issuer: str, audience: str) -> None:
    try:
        header = jwt.get_unverified_header(token)
        key = jwt.PyJWK.from_dict(
            next(item for item in jwks["keys"] if item.get("kid") == header["kid"])
        ).key
        jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=audience,
            options={"require": ["exp", "iat", "iss", "aud"]},
        )
    except (jwt.PyJWTError, KeyError, StopIteration, ValueError):
        raise OwnerAuthError("Cloudflare Access assertion is invalid") from None


async def login(request: Request) -> RedirectResponse:
    settings = _settings(request)
    _require_remote_access(request, settings)
    _rate_limit(request, "login", 10)
    metadata, _ = await _oidc(settings)
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier = _b64(secrets.token_bytes(32)) + _b64(secrets.token_bytes(16))
    redirect_uri = (
        settings.oidc_redirect_uri if _is_remote(request) else settings.oidc_lan_redirect_uri
    )
    if redirect_uri is None:
        raise OwnerAuthUnavailableError("Owner callback URI is not configured")
    with request.app.state.engine.begin() as conn:
        conn.execute(
            delete(owner_login_flow).where(
                owner_login_flow.c.created_at < datetime.now(UTC) - timedelta(minutes=10)
            )
        )
        conn.execute(
            owner_login_flow.insert().values(
                state_sha256=_sha(state),
                nonce=nonce,
                code_verifier=verifier,
                redirect_uri=redirect_uri,
            )
        )
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    params = {
        "client_id": settings.oidc_client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    response = RedirectResponse(
        str(httpx.URL(metadata["authorization_endpoint"]).copy_merge_params(params)),
        status_code=302,
    )
    response.set_cookie(
        "ve_owner_login_state",
        state,
        max_age=600,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return response


async def callback(request: Request, code: str, state: str) -> RedirectResponse:
    settings = _settings(request)
    _require_remote_access(request, settings)
    _rate_limit(request, "callback", 20)
    if not code or not state:
        raise OwnerAuthError("Missing authorization response")
    browser_state = request.cookies.get("ve_owner_login_state")
    if not browser_state or not secrets.compare_digest(browser_state, state):
        raise OwnerAuthError("Login state does not match this browser")
    with request.app.state.engine.begin() as conn:
        flow = conn.execute(
            delete(owner_login_flow)
            .where(owner_login_flow.c.state_sha256 == _sha(state))
            .returning(
                owner_login_flow.c.nonce,
                owner_login_flow.c.code_verifier,
                owner_login_flow.c.redirect_uri,
            )
        ).one_or_none()
    if flow is None:
        raise OwnerAuthError("Login state is invalid or already used")
    metadata, jwks = await _oidc(settings)
    client_id = settings.oidc_client_id
    client_secret = settings.oidc_client_secret
    if client_id is None or client_secret is None:
        raise OwnerAuthUnavailableError("OIDC client is not configured")
    async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
        try:
            token_response = await client.post(
                metadata["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": flow.redirect_uri,
                    "code_verifier": flow.code_verifier,
                },
                auth=httpx.BasicAuth(client_id, client_secret.get_secret_value()),
            )
            token_response.raise_for_status()
        except httpx.HTTPError:
            raise OwnerAuthUnavailableError(
                "OIDC token exchange failed", code="auth.provider_unavailable"
            ) from None
    try:
        token = token_response.json()["id_token"]
    except (ValueError, KeyError, TypeError):
        raise OwnerAuthUnavailableError(
            "OIDC provider returned an invalid token response", code="auth.provider_unavailable"
        ) from None
    claims = verify_id_token(token, jwks, settings, flow.nonce)
    token_cookie, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(seconds=settings.owner_session_seconds)
    with request.app.state.engine.begin() as conn:
        conn.execute(
            owner_session.insert().values(
                token_sha256=_sha(token_cookie),
                csrf_sha256=_sha(csrf),
                subject=claims["sub"],
                display_name=display_name_from(claims),
                expires_at=expires,
            )
        )
    # The dashboard, served on the same origin as the API.
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        "ve_owner_session",
        token_cookie,
        max_age=settings.owner_session_seconds,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        "ve_owner_csrf",
        csrf,
        max_age=settings.owner_session_seconds,
        httponly=False,
        secure=True,
        samesite="lax",
        path="/",
    )
    response.delete_cookie("ve_owner_login_state", path="/")
    return response


@dataclass(frozen=True)
class Owner:
    subject: str
    display_name: str | None = None

    @property
    def actor(self) -> audit.Actor:
        return audit.Actor("user", self.subject)


def current_owner(
    request: Request,
    origin: Annotated[str | None, Header()] = None,
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    cf_access_jwt_assertion: Annotated[str | None, Header()] = None,
) -> Owner:
    settings = _settings(request)
    session_token = request.cookies.get("ve_owner_session")
    if not session_token:
        raise OwnerAuthError("Owner session is required")
    with request.app.state.engine.connect() as conn:
        session = conn.execute(
            select(owner_session).where(
                owner_session.c.token_sha256 == _sha(session_token),
                owner_session.c.expires_at > datetime.now(UTC),
            )
        ).one_or_none()
    if session is None or session.subject != settings.owner_subject:
        raise OwnerAuthError("Owner session is invalid or expired")
    _require_remote_access(request, settings, cf_access_jwt_assertion)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        lan_callback = urlsplit(settings.oidc_lan_redirect_uri or "")
        lan_origin = f"{lan_callback.scheme}://{lan_callback.netloc}"
        if (
            origin not in {settings.owner_public_origin, lan_origin}
            or not x_csrf_token
            or _sha(x_csrf_token) != session.csrf_sha256
        ):
            raise OwnerAuthError("Origin or CSRF token is invalid")
    return Owner(session.subject, session.display_name)


CurrentOwner = Annotated[Owner, Depends(current_owner)]
