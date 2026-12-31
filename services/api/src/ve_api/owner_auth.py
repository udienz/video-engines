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
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import Connection, Engine, delete, select, text, update

from ve_api import auth_state
from ve_api.config import ApiSettings
from ve_api.passwords import hash_password, needs_rehash, verify_password
from ve_orchestrator import app_settings
from ve_persistence import audit
from ve_persistence.schema import (
    app_invitation,
    app_user,
    owner_auth_rate,
    owner_login_flow,
    owner_session,
)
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


class OwnerForbiddenError(VideoEnginesError):
    code = "auth.forbidden"
    http_status = 403


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _settings(request: Request) -> ApiSettings:
    settings: ApiSettings = request.app.state.settings
    return settings


def _oidc_configured(settings: ApiSettings) -> bool:
    configured = getattr(settings, "oidc_configured", None)
    if configured is not None:
        return bool(configured)
    return settings.owner_subject is not None


def _require_oidc_settings(settings: ApiSettings) -> None:
    if not _oidc_configured(settings):
        raise OwnerAuthUnavailableError("OIDC sign-in is not configured on this host")


def _any_method_configured(request: Request, settings: ApiSettings) -> bool:
    if _oidc_configured(settings):
        return True
    engine = getattr(request.app.state, "engine", None)
    if engine is None:
        return False
    try:
        with engine.connect() as conn:
            return bool(auth_state.password_enabled(conn, settings))
    except Exception:
        return False


def rate_limit(request: Request, name: str, limit: int, *, per_ip: bool = True) -> None:
    forwarded_ip = request.headers.get("x-ve-client-ip")
    try:
        ip = ipaddress.ip_address(forwarded_ip).compressed if forwarded_ip else None
    except ValueError:
        ip = None
    if ip is None:
        ip = request.client.host if request.client else "unknown"
    bucket = _sha(f"{name}:{ip}" if per_ip else name)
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
    # Membership is resolved against this deployment's user registry by the caller, using the
    # validated issuer and subject. A valid token alone grants nothing.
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


def with_owner_choice(engine: Engine, settings: ApiSettings) -> ApiSettings:
    """The settings with the login length the owner chose in the dashboard, read at each login."""
    with engine.connect() as conn:
        seconds = app_settings.session_seconds(conn, settings.owner_session_seconds)
    return settings.model_copy(update={"owner_session_seconds": seconds})


def _session_seconds(settings: ApiSettings) -> int:
    return settings.owner_session_seconds


def start_session(
    engine: Engine,
    settings: ApiSettings,
    *,
    subject: str,
    display_name: str | None,
    method: str,
) -> tuple[str, str]:
    """Create a short-lived server-side session and return its cookie token and CSRF token."""
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    expires = now + timedelta(seconds=_session_seconds(settings))
    with engine.begin() as conn:
        conn.execute(delete(owner_session).where(owner_session.c.expires_at < now))
        conn.execute(
            owner_session.insert().values(
                token_sha256=_sha(token),
                csrf_sha256=_sha(csrf),
                subject=subject,
                display_name=display_name,
                method=method,
                auth_at=now,
                expires_at=expires,
            )
        )
    return token, csrf


def set_session_cookies(response: Response, settings: ApiSettings, token: str, csrf: str) -> None:
    max_age = _session_seconds(settings)
    response.set_cookie(
        "ve_owner_session",
        token,
        max_age=max_age,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        "ve_owner_csrf",
        csrf,
        max_age=max_age,
        httponly=False,
        secure=True,
        samesite="lax",
        path="/",
    )


def resolve_oidc_membership(
    conn: Connection, settings: ApiSettings, claims: dict[str, Any]
) -> dict[str, Any]:
    """Map a validated OIDC identity to an active member, redeeming a pending invitation.

    Unknown, disabled, archived, expired or wrong-issuer identities are refused even with a valid
    token. An invitation is consumed atomically by ``DELETE ... RETURNING``, so it is single-use
    and cannot be replayed or transferred to another identity.
    """
    issuer = settings.oidc_issuer
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject or issuer is None:
        raise OwnerAuthError("OIDC identity is missing a subject", code="auth.user_not_member")
    now = datetime.now(UTC)
    user = conn.execute(select(app_user).where(app_user.c.subject == subject)).mappings().first()
    if user is not None:
        if user["kind"] != "oidc" or user["issuer"] != issuer:
            raise OwnerAuthError(
                "OIDC identity is bound to a different issuer",
                code="auth.user_not_member",
            )
        if user["status"] != "active":
            raise OwnerAuthError("This account is not active", code="auth.user_not_active")
        if user["expires_at"] is not None and user["expires_at"] <= now:
            raise OwnerAuthError("This account membership has expired", code="auth.user_not_active")
        member = dict(user)
        fresh_name = display_name_from(claims)
        if fresh_name and fresh_name != member.get("display_name"):
            # Keep the registry label in step with what the identity provider now reports.
            conn.execute(
                update(app_user)
                .where(app_user.c.subject == subject)
                .values(display_name=fresh_name)
            )
            member["display_name"] = fresh_name
        return member

    email = claims.get("email")
    verified = claims.get("email_verified", True)
    if not isinstance(email, str) or not email or verified is False:
        raise OwnerAuthError(
            "This identity is not a member of this deployment",
            code="auth.user_not_member",
        )
    invitation = (
        conn.execute(
            delete(app_invitation)
            .where(
                app_invitation.c.issuer == issuer,
                app_invitation.c.email == email.lower(),
                app_invitation.c.redeemed_at.is_(None),
                app_invitation.c.expires_at > now,
            )
            .returning(
                app_invitation.c.role,
                app_invitation.c.display_name,
                app_invitation.c.created_by,
                app_invitation.c.expires_at,
            )
        )
        .mappings()
        .first()
    )
    if invitation is None:
        raise OwnerAuthError(
            "This identity is not a member of this deployment",
            code="auth.user_not_member",
        )
    display_name = (
        display_name_from(claims) or invitation["display_name"] or email.split("@")[0][:64]
    )
    role = invitation["role"]
    expires_at = invitation["expires_at"] if role == "test" else None
    conn.execute(
        app_user.insert().values(
            subject=subject,
            kind="oidc",
            issuer=issuer,
            login=None,
            display_name=display_name,
            role=role,
            status="active",
            expires_at=expires_at,
            created_by=invitation["created_by"],
        )
    )
    audit.record(
        conn,
        actor=audit.Actor("system", "invitation"),
        action="auth.invitation_redeemed",
        entity_type="user",
        entity_id=subject,
        after={"role": role, "issuer": issuer},
    )
    return {
        "subject": subject,
        "display_name": display_name,
        "role": role,
        "status": "active",
        "expires_at": expires_at,
    }


async def login(request: Request) -> RedirectResponse:
    settings = _settings(request)
    _require_oidc_settings(settings)
    _require_remote_access(request, settings)
    rate_limit(request, "login", 10)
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
        "scope": "openid profile email",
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
    _require_oidc_settings(settings)
    _require_remote_access(request, settings)
    rate_limit(request, "callback", 20)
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
    with request.app.state.engine.begin() as conn:
        member = resolve_oidc_membership(conn, settings, claims)
        conn.execute(
            update(app_user)
            .where(app_user.c.subject == member["subject"])
            .values(last_login_at=datetime.now(UTC))
        )
        audit.record(
            conn,
            actor=audit.Actor("user", member["subject"]),
            action="auth.login_succeeded",
            entity_type="user",
            entity_id=member["subject"],
            reason_code="auth.oidc",
        )
    settings = with_owner_choice(request.app.state.engine, settings)
    session_token, csrf = start_session(
        request.app.state.engine,
        settings,
        subject=member["subject"],
        display_name=member.get("display_name"),
        method="oidc",
    )
    # The dashboard, served on the same origin as the API.
    response = RedirectResponse("/", status_code=303)
    set_session_cookies(response, settings, session_token, csrf)
    response.delete_cookie("ve_owner_login_state", path="/")
    return response


@dataclass(frozen=True)
class Owner:
    subject: str
    display_name: str | None = None
    role: str = "owner"
    method: str = "oidc"
    auth_at: datetime | None = None
    login: str | None = None

    @property
    def actor(self) -> audit.Actor:
        return audit.Actor("user", self.subject)

    def require_role(self, *roles: str) -> Owner:
        if self.role not in roles:
            raise OwnerForbiddenError("This account is not allowed to perform that action")
        return self

    def require_owner(self) -> Owner:
        return self.require_role("owner")

    def require_recent_auth(self) -> Owner:
        if not auth_state.is_recent_auth(self.auth_at):
            raise OwnerForbiddenError(
                "Sign in again before making this change",
                code="auth.recent_auth_required",
            )
        return self


def password_login(request: Request, login: str, password: str) -> Response:
    """Sign in a local password account. Generic failures, no account existence leak."""
    settings = _settings(request)
    with request.app.state.engine.connect() as conn:
        if not auth_state.password_enabled(conn, settings):
            raise OwnerAuthError(
                "Password sign-in is not enabled on this host",
                code="auth.password_disabled",
                http_status=403,
            )
    rate_limit(request, "password", 10)
    rate_limit(request, "password-account", 20, per_ip=False)
    key = login.strip().lower()
    with request.app.state.engine.connect() as conn:
        user = (
            conn.execute(
                select(app_user).where(app_user.c.login == key, app_user.c.kind == "local")
            )
            .mappings()
            .first()
        )
    now = datetime.now(UTC)
    password_hash = user["password_hash"] if user is not None else None
    ok = verify_password(password_hash, password)
    if user is not None and (
        user["status"] != "active" or (user["expires_at"] is not None and user["expires_at"] <= now)
    ):
        ok = False
    if not ok or user is None:
        with request.app.state.engine.begin() as conn:
            audit.record(
                conn,
                actor=audit.Actor("user", key or "unknown"),
                action="auth.login_failed",
                entity_type="user",
                entity_id=key or "unknown",
                reason_code="auth.invalid_credentials",
            )
        raise OwnerAuthError(
            "The login or passphrase is incorrect", code="auth.invalid_credentials"
        )
    with request.app.state.engine.begin() as conn:
        values: dict[str, Any] = {"last_login_at": now}
        if password_hash and needs_rehash(password_hash):
            values["password_hash"] = hash_password(password)
            values["password_updated_at"] = now
        conn.execute(update(app_user).where(app_user.c.subject == user["subject"]).values(**values))
        audit.record(
            conn,
            actor=audit.Actor("user", user["subject"]),
            action="auth.login_succeeded",
            entity_type="user",
            entity_id=user["subject"],
            reason_code="auth.password",
        )
    settings = with_owner_choice(request.app.state.engine, settings)
    token, csrf = start_session(
        request.app.state.engine,
        settings,
        subject=user["subject"],
        display_name=user["display_name"],
        method="password",
    )
    response = Response(status_code=204)
    set_session_cookies(response, settings, token, csrf)
    return response


def current_owner(
    request: Request,
    origin: Annotated[str | None, Header()] = None,
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    cf_access_jwt_assertion: Annotated[str | None, Header()] = None,
) -> Owner:
    settings = _settings(request)
    if not _any_method_configured(request, settings):
        raise OwnerAuthUnavailableError("Owner authentication is not configured")
    session_token = request.cookies.get("ve_owner_session")
    if not session_token:
        raise OwnerAuthError("Owner session is required")
    now = datetime.now(UTC)
    with request.app.state.engine.connect() as conn:
        session = conn.execute(
            select(owner_session).where(
                owner_session.c.token_sha256 == _sha(session_token),
                owner_session.c.expires_at > now,
            )
        ).one_or_none()
        if session is None:
            raise OwnerAuthError("Owner session is invalid or expired")
        user = (
            conn.execute(select(app_user).where(app_user.c.subject == session.subject))
            .mappings()
            .first()
        )
        password_still_enabled = (
            auth_state.password_enabled(conn, settings) if session.method == "password" else True
        )
    if user is None or user["status"] != "active":
        raise OwnerAuthError("This account is not active")
    if user["expires_at"] is not None and user["expires_at"] <= now:
        raise OwnerAuthError("This account membership has expired")
    if user["role"] == "test" and settings.production:
        raise OwnerAuthError("Test memberships are not valid on production")
    if session.method == "password" and not password_still_enabled:
        # The method was disabled after this session opened; reject it on every request.
        raise OwnerAuthError("Password sign-in was disabled", code="auth.password_disabled")
    _require_remote_access(request, settings, cf_access_jwt_assertion)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        lan_callback = urlsplit(settings.oidc_lan_redirect_uri or "")
        lan_origin = f"{lan_callback.scheme}://{lan_callback.netloc}"
        allowed = {settings.owner_public_origin, lan_origin}
        host = request.headers.get("host")
        if origin and host and urlsplit(origin).netloc == host:
            allowed.add(origin)
        if origin not in allowed or not x_csrf_token or _sha(x_csrf_token) != session.csrf_sha256:
            raise OwnerAuthError("Origin or CSRF token is invalid")
        if user["role"] in {"viewer", "test"}:
            raise OwnerForbiddenError("This account may only read")
    return Owner(
        session.subject,
        user["display_name"] or session.display_name,
        user["role"],
        session.method,
        session.auth_at,
        user["login"],
    )


CurrentOwner = Annotated[Owner, Depends(current_owner)]


def require_owner(who: CurrentOwner) -> Owner:
    return who.require_owner()


OwnerOnly = Annotated[Owner, Depends(require_owner)]
