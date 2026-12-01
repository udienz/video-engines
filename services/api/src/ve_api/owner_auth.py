"""Owner OIDC login and short-lived server-side sessions."""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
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
        if claims["nonce"] != nonce or claims["sub"] != settings.owner_subject:
            raise OwnerAuthError("OIDC identity is not the configured owner")
        return claims
    except OwnerAuthError:
        raise
    except (jwt.PyJWTError, KeyError, StopIteration, ValueError):
        raise OwnerAuthError("ID token validation failed") from None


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
    _rate_limit(request, "login", 10)
    metadata, _ = await _oidc(settings)
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier = _b64(secrets.token_bytes(32)) + _b64(secrets.token_bytes(16))
    request_host = urlsplit(f"//{request.headers.get('host', '')}").hostname
    public_host = urlsplit(settings.owner_public_origin).hostname
    redirect_uri = (
        settings.oidc_redirect_uri
        if request_host == public_host
        else settings.oidc_lan_redirect_uri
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
        "scope": "openid",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return RedirectResponse(
        str(httpx.URL(metadata["authorization_endpoint"]).copy_merge_params(params)),
        status_code=302,
    )


async def callback(request: Request, code: str, state: str) -> RedirectResponse:
    settings = _settings(request)
    _rate_limit(request, "callback", 20)
    if not code or not state:
        raise OwnerAuthError("Missing authorization response")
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
                expires_at=expires,
            )
        )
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
    return response


@dataclass(frozen=True)
class Owner:
    subject: str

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
    public = urlsplit(settings.owner_public_origin)
    request_host = request.headers.get("host", "").split(":", 1)[0].lower()
    public_path = request_host == (public.hostname or "").lower()
    if public_path and not (
        cf_access_jwt_assertion
        and settings.cloudflare_access_issuer
        and settings.cloudflare_access_audience
    ):
        raise OwnerAuthError(
            "A configured Cloudflare Access assertion is required for the public origin"
        )
    if cf_access_jwt_assertion:
        if not settings.cloudflare_access_issuer or not settings.cloudflare_access_audience:
            raise OwnerAuthError("Cloudflare Access validation is not configured")
        try:
            jwks_uri = settings.cloudflare_access_issuer.rstrip("/") + "/cdn-cgi/access/certs"
            keys = httpx.get(jwks_uri, timeout=5).json()["keys"]
            verify_access_assertion(
                cf_access_jwt_assertion,
                {"keys": keys},
                settings.cloudflare_access_issuer,
                settings.cloudflare_access_audience,
            )
        except (httpx.HTTPError, ValueError, KeyError, OwnerAuthError):
            raise OwnerAuthError("Cloudflare Access assertion is invalid") from None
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
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        local_origin = f"{request.url.scheme}://{request_host}"
        if (
            origin not in {settings.owner_public_origin, local_origin}
            or not x_csrf_token
            or _sha(x_csrf_token) != session.csrf_sha256
        ):
            raise OwnerAuthError("Origin or CSRF token is invalid")
    return Owner(session.subject)


CurrentOwner = Annotated[Owner, Depends(current_owner)]
