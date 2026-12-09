"""Connect a destination to its platform account from the dashboard (Google, for YouTube).

Design: docs/architecture/publishing-adapters.md. The owner presses a button, signs in with Google,
and the refresh token goes straight into the vault as the destination's credential. The browser
never sees it. The flow uses a state value and PKCE, is single use, and expires after ten minutes.

Google accepts only a public address as redirect, and the owner session cookie belongs to the host
that serves the dashboard, so the flow must start from the public origin. Whether that origin is
behind Cloudflare Access or a plain reverse proxy makes no difference here.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import delete, insert

from ve_api.owner_auth import CurrentOwner
from ve_orchestrator import credentials, destinations
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.publishing import (
    GOOGLE_AUTH_URL,
    GOOGLE_TOKEN_URL,
    YOUTUBE_CLIENT_ID,
    YOUTUBE_CLIENT_SECRET,
    YOUTUBE_SCOPE,
    YOUTUBE_UPLOAD_SCOPE,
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


@router.post("/destinations/{destination_id}/connect")
def connect(request: Request, destination_id: str, who: CurrentOwner) -> ConnectReply:
    """Start the platform login for one destination. The browser then follows the address."""
    settings = request.app.state.settings
    public = (settings.owner_public_origin or "").rstrip("/")
    # CurrentOwner already checked the Origin of this write against the allowed ones.
    if not public or request.headers.get("origin") != public:
        raise ConflictError(
            "Connect from the public address: the platform accepts only that as its return address",
            code="oauth.use_public_origin",
        )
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
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        redirect_uri = public + CALLBACK_PATH
        conn.execute(
            delete(oauth_flow).where(
                oauth_flow.c.created_at < datetime.now(UTC) - timedelta(seconds=FLOW_SECONDS)
            )
        )
        conn.execute(
            insert(oauth_flow).values(
                state_sha256=_sha(state),
                destination_id=destination_id,
                owner_subject=who.subject,
                code_verifier=verifier,
                redirect_uri=redirect_uri,
            )
        )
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
                oauth_flow.c.owner_subject,
                oauth_flow.c.code_verifier,
                oauth_flow.c.redirect_uri,
                oauth_flow.c.created_at,
            )
        ).one_or_none()
    expired = datetime.now(UTC) - timedelta(seconds=FLOW_SECONDS)
    if flow is None or flow.owner_subject != who.subject or flow.created_at < expired:
        return RedirectResponse(FAILED, status_code=303)
    if error or not code:
        return RedirectResponse(DENIED, status_code=303)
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
