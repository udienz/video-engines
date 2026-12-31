"""Connect to a platform from the dashboard: Google for a YouTube destination, Facebook Login for
Business for a shared Instagram account.

Design: docs/architecture/publishing-adapters.md. The owner presses a button, signs in with Google,
and the refresh token goes straight into the vault as the destination's credential. The browser
never sees it. The flow uses a state value and PKCE, is single use, and expires after ten minutes.
Meta documents no PKCE for this login, so there the state value and the app secret protect it.

The owner session cookie belongs to the host that serves the dashboard, so the flow returns to the
address it started from: the public origin when one is configured, otherwise the open address.
Google accepts an HTTPS name or this computer (localhost), never another IP address. Whether the
origin is behind Cloudflare Access or a plain reverse proxy makes no difference here.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import Connection, delete, insert

from ve_api.owner_auth import CurrentOwner
from ve_orchestrator import (
    credentials,
    destinations,
    instagram,
    publishing_accounts,
    tiktok,
    tiktok_accounts,
)
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.instagram import InstagramAdapter
from ve_orchestrator.publishing import (
    GOOGLE_AUTH_URL,
    GOOGLE_TOKEN_URL,
    YOUTUBE_CLIENT_ID,
    YOUTUBE_CLIENT_SECRET,
    YOUTUBE_SCOPE,
    YOUTUBE_UPLOAD_SCOPE,
    UploadError,
)
from ve_persistence.schema import oauth_flow
from ve_shared.errors import VideoEnginesError

router = APIRouter(prefix="/v1/owner", tags=["owner-configuration"])

FLOW_SECONDS = 600
CALLBACK_PATH = "/api/v1/owner/oauth/callback"
DONE = "/#/pengaturan/oauth-berhasil"
FAILED = "/#/pengaturan/oauth-gagal"
DENIED = "/#/pengaturan/oauth-ditolak"


class ConnectReply(BaseModel):
    authorization_url: str


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def http_client(request: Request) -> httpx.Client:
    factory: Callable[[], httpx.Client] = request.app.state.http_factory
    return factory()


def _named_or_local(origin: str) -> bool:
    """Whether a platform can take ``origin`` as a return address: this computer, or a name."""
    parts = urlsplit(origin)
    host = parts.hostname or ""
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return host == "localhost" or parts.scheme == "https"


def _public_origin(request: Request) -> str:
    """Where the platform sends the browser back: the configured address, else the open one."""
    settings = request.app.state.settings
    public = (settings.owner_public_origin or "").rstrip("/")
    # CurrentOwner already checked the Origin of this write against the allowed ones.
    origin = request.headers.get("origin") or ""
    if public and origin != public:
        raise ConflictError(
            "Connect from the public address: the platform accepts only that as its return address",
            code="oauth.use_public_origin",
        )
    if not _named_or_local(origin):
        raise ConflictError(
            f"The platform does not accept {origin} as its return address. Open the dashboard on "
            "the computer it runs on, at https://127.0.0.1 with the same port, and connect there",
            code="oauth.address_refused",
        )
    return origin


def _start(
    conn: Connection, who: CurrentOwner, redirect_uri: str, verifier: str, **target: str
) -> str:
    """Remember a login that starts now; returns the state value only its browser gets."""
    state = secrets.token_urlsafe(32)
    conn.execute(
        delete(oauth_flow).where(
            oauth_flow.c.created_at < datetime.now(UTC) - timedelta(seconds=FLOW_SECONDS)
        )
    )
    conn.execute(
        insert(oauth_flow).values(
            state_sha256=_sha(state),
            owner_subject=who.subject,
            code_verifier=verifier,
            redirect_uri=redirect_uri,
            **target,
        )
    )
    return state


@router.post("/destinations/{destination_id}/connect")
def connect(request: Request, destination_id: str, who: CurrentOwner) -> ConnectReply:
    """Start the platform login for one destination. The browser then follows the address."""
    public = _public_origin(request)
    vault = request.app.state.vault
    with request.app.state.engine.begin() as conn:
        found = destinations.get(conn, destination_id)
        if found.platform != "youtube":
            raise UnprocessableError(
                "Only YouTube destinations can be connected here",
                code="oauth.unsupported_platform",
            )
        client_id = credentials.read(conn, vault, YOUTUBE_CLIENT_ID)
        if client_id is None or credentials.read(conn, vault, YOUTUBE_CLIENT_SECRET) is None:
            raise ConflictError(
                "Enter the Google OAuth client ID and secret first", code="oauth.client_missing"
            )
        verifier, redirect_uri = secrets.token_urlsafe(48), public + CALLBACK_PATH
        state = _start(conn, who, redirect_uri, verifier, destination_id=destination_id)
    url = httpx.URL(GOOGLE_AUTH_URL).copy_merge_params(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": f"{YOUTUBE_UPLOAD_SCOPE} {YOUTUBE_SCOPE}",
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": _challenge(verifier),
            "code_challenge_method": "S256",
        }
    )
    return ConnectReply(authorization_url=str(url))


@router.get("/oauth/callback", include_in_schema=False)
def callback(
    request: Request,
    who: CurrentOwner,
    state: str = "",
    code: str = "",
    error: str = "",
) -> RedirectResponse:
    """Where the platform sends the browser back. Every outcome ends on the settings page."""
    with request.app.state.engine.begin() as conn:
        flow = conn.execute(
            delete(oauth_flow)
            .where(oauth_flow.c.state_sha256 == _sha(state))
            .returning(
                oauth_flow.c.destination_id,
                oauth_flow.c.account_id,
                oauth_flow.c.owner_subject,
                oauth_flow.c.code_verifier,
                oauth_flow.c.redirect_uri,
                oauth_flow.c.created_at,
            )
        ).one_or_none()
    expired = datetime.now(UTC) - timedelta(seconds=FLOW_SECONDS)
    if flow is None or flow.owner_subject != who.subject or flow.created_at < expired:
        return RedirectResponse(FAILED, status_code=303)
    public = (request.app.state.settings.owner_public_origin or "").rstrip("/")
    if public and flow.redirect_uri != public + CALLBACK_PATH:
        return RedirectResponse(FAILED, status_code=303)
    if error or not code:
        return RedirectResponse(DENIED, status_code=303)
    if flow.account_id is not None:
        connected = _connect_account(request, flow, code, who)
        return RedirectResponse(DONE if connected else FAILED, status_code=303)
    try:
        token = _exchange(request, flow, code)
        if token is None:
            return RedirectResponse(FAILED, status_code=303)
        with request.app.state.engine.begin() as conn:
            credentials.store(
                conn,
                request.app.state.vault,
                credentials.destination_credential_name(flow.destination_id),
                token,
                actor=who.actor,
            )
    except VideoEnginesError:
        # The key is missing or wrong: the owner learns it on the settings page.
        return RedirectResponse(FAILED, status_code=303)
    return RedirectResponse(DONE, status_code=303)


def _exchange(request: Request, flow: Any, code: str) -> str | None:
    """Trade the code for a refresh token, or ``None`` when Google does not give one."""
    with request.app.state.engine.connect() as conn:
        client_id = credentials.read(conn, request.app.state.vault, YOUTUBE_CLIENT_ID)
        client_secret = credentials.read(conn, request.app.state.vault, YOUTUBE_CLIENT_SECRET)
    if client_id is None or client_secret is None:
        return None
    try:
        with http_client(request) as client:
            response = client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": flow.redirect_uri,
                    "code_verifier": flow.code_verifier,
                },
            )
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        refresh = response.json().get("refresh_token")
    except (ValueError, AttributeError):
        return None
    return refresh.strip() if isinstance(refresh, str) and refresh.strip() else None


# --- a shared account (Instagram) ---------------------------------------------------------------


@router.post("/publishing-accounts/{account_id}/connect")
def connect_account(request: Request, account_id: str, who: CurrentOwner) -> ConnectReply:
    """Start the platform login for a shared account, chosen by the account's platform."""
    who.require_owner()
    public = _public_origin(request)
    vault = request.app.state.vault
    redirect_uri = public + CALLBACK_PATH
    with request.app.state.engine.begin() as conn:
        account = publishing_accounts.get(conn, account_id)
        if account.platform == tiktok.PLATFORM:
            tiktok_accounts.reject_native()
            app_id = credentials.read(conn, vault, tiktok.APP_ID)
            app_secret = credentials.read(conn, vault, tiktok.APP_SECRET)
            if app_id is None or app_secret is None:
                raise ConflictError(
                    "Enter the TikTok app ID and app secret first",
                    code="oauth.client_missing",
                )
            state = _start(conn, who, redirect_uri, "", account_id=account_id)
            return ConnectReply(
                authorization_url=tiktok.login_url(
                    app_id=app_id, redirect_uri=redirect_uri, state=state
                )
            )
        if account.platform != instagram.PLATFORM:
            raise UnprocessableError(
                "This account's platform has no login here", code="oauth.unsupported_platform"
            )
        app_id = credentials.read(conn, vault, instagram.APP_ID)
        config_id = credentials.read(conn, vault, instagram.LOGIN_CONFIG_ID)
        if (
            app_id is None
            or config_id is None
            or credentials.read(conn, vault, instagram.APP_SECRET) is None
        ):
            raise ConflictError(
                "Enter the Meta app ID, app secret and login configuration ID first",
                code="oauth.client_missing",
            )
        state = _start(conn, who, redirect_uri, "", account_id=account_id)
    return ConnectReply(
        authorization_url=instagram.login_url(
            app_id=app_id, config_id=config_id, redirect_uri=redirect_uri, state=state
        )
    )


def _connect_account(request: Request, flow: Any, code: str, who: CurrentOwner) -> bool:
    """Store the token and find out which account it is for. False: nothing was stored."""
    state = request.app.state
    try:
        with state.engine.connect() as conn:
            account = publishing_accounts.get(conn, flow.account_id)
        if account.platform == tiktok.PLATFORM:
            return _connect_tiktok(request, flow, code, who)
        return _connect_instagram(request, flow, code, who)
    except VideoEnginesError as exc:
        if getattr(exc, "code", None) == tiktok_accounts.NATIVE_DISABLED_CODE:
            raise
        return False


def _connect_tiktok(request: Request, flow: Any, code: str, who: CurrentOwner) -> bool:
    state = request.app.state
    tiktok_accounts.reject_native()
    try:
        with state.engine.connect() as conn:
            app_id = credentials.read(conn, state.vault, tiktok.APP_ID)
            app_secret = credentials.read(conn, state.vault, tiktok.APP_SECRET)
        if app_id is None or app_secret is None:
            return False
        with http_client(request) as client:
            token = tiktok.exchange_code(client, app_id=app_id, app_secret=app_secret, code=code)
            open_id = token.open_id
            if not open_id:
                try:
                    info = tiktok.token_info(
                        client,
                        app_id=app_id,
                        app_secret=app_secret,
                        access_token=token.access_token,
                    )
                except UploadError:
                    info = None
                open_id = info.open_id if info is not None else None
            scopes = token.scope
        with state.engine.begin() as conn:
            tiktok_accounts.store_new_token(
                conn, state.vault, flow.account_id, token, actor=who.actor
            )
            if open_id:
                publishing_accounts.select_remote(
                    conn,
                    flow.account_id,
                    [publishing_accounts.Choice(remote_id=open_id, handle=open_id)],
                    wanted=open_id,
                    actor=who.actor,
                )
                publishing_accounts.set_permissions(conn, flow.account_id, {"scopes": list(scopes)})
    except (VideoEnginesError, UploadError):
        return False
    return True


def _connect_instagram(request: Request, flow: Any, code: str, who: CurrentOwner) -> bool:
    state = request.app.state
    try:
        with state.engine.connect() as conn:
            app_id = credentials.read(conn, state.vault, instagram.APP_ID)
            app_secret = credentials.read(conn, state.vault, instagram.APP_SECRET)
        if app_id is None or app_secret is None:
            return False
        with http_client(request) as client:
            exchanged = instagram.exchange_code(
                client,
                app_id=app_id,
                app_secret=app_secret,
                redirect_uri=flow.redirect_uri,
                code=code,
            )
            if exchanged is None:
                return False
            token, lifetime = exchanged
            try:
                choices = InstagramAdapter(client).choices(token, app_secret)
            except UploadError:
                choices = []  # the token is good; the owner checks the account in Settings
        with state.engine.begin() as conn:
            credentials.store(
                conn,
                state.vault,
                credentials.account_credential_name(flow.account_id),
                token,
                actor=who.actor,
            )
            publishing_accounts.record_token_expiry(
                conn,
                flow.account_id,
                None if lifetime is None else datetime.now(UTC) + timedelta(seconds=lifetime),
            )
            publishing_accounts.select_remote(
                conn, flow.account_id, choices, wanted=None, actor=who.actor
            )
    except VideoEnginesError:
        return False
    return True
