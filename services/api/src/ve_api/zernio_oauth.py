"""Owner routes for Zernio TikTok OAuth connect, callback, recheck, and status."""

from __future__ import annotations

import hashlib
from typing import Any, Literal

from fastapi import APIRouter, Path, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from ve_api.owner_auth import CurrentOwner
from ve_orchestrator import zernio_oauth as oauth

router = APIRouter(prefix="/v1/owner/zernio", tags=["owner-zernio-oauth"])


class ConnectIn(BaseModel):
    action: Literal["connect", "reconnect"] = "connect"
    profile_id: str | None = Field(default=None, min_length=1, max_length=200)


class RecheckIn(BaseModel):
    destination_id: str | None = Field(default=None, max_length=63)


def _transport(request: Request) -> Any:
    return getattr(request.app.state, "zernio_transport", None)


def _session_ref(request: Request) -> str:
    token = request.cookies.get("ve_owner_session") or ""
    return hashlib.sha256(token.encode()).hexdigest()


def _environment(request: Request) -> str:
    settings = request.app.state.settings
    return str(getattr(settings, "environment", "development"))


@router.post("/destinations/{destination_id}/connect")
def start_zernio_oauth(
    request: Request,
    who: CurrentOwner,
    body: ConnectIn | None = None,
    destination_id: str = Path(min_length=1, max_length=63),
) -> dict[str, Any]:
    """Start an explicit connect/reconnect; returns a validated HTTPS authUrl when needed."""
    owner = who.require_owner()
    settings = request.app.state.settings
    return oauth.start_connect(
        request.app.state.engine,
        getattr(request.app.state, "vault", None),
        destination_id,
        owner_subject=owner.subject,
        session_ref=_session_ref(request),
        environment=_environment(request),
        owner_public_origin=getattr(settings, "owner_public_origin", None),
        action=(body.action if body is not None else "connect"),
        profile_id=(body.profile_id if body is not None else None),
        transport=_transport(request),
    )


@router.get("/oauth/callback")
def zernio_oauth_callback(
    request: Request,
    who: CurrentOwner,
    state: str | None = None,
    connectionId: str | None = None,  # noqa: N803
) -> RedirectResponse:
    """Verify the callback server-side and redirect to a clean Studio URL with no query."""
    owner = who.require_owner()
    result = oauth.handle_callback(
        request.app.state.engine,
        getattr(request.app.state, "vault", None),
        owner_subject=owner.subject,
        session_ref=_session_ref(request),
        state=state,
        connection_id=connectionId,
        transport=_transport(request),
    )
    studio_url = (
        result.get("studio_url")
        or str(getattr(request.app.state.settings, "owner_public_origin", "")).rstrip("/") + "/"
    )
    return RedirectResponse(
        url=studio_url,
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.post("/oauth/recheck")
def recheck_zernio_oauth(
    request: Request,
    who: CurrentOwner,
    body: RecheckIn | None = None,
) -> dict[str, Any]:
    """Read-only refresh of a stored transaction; never creates a new connection."""
    owner = who.require_owner()
    return oauth.recheck(
        request.app.state.engine,
        getattr(request.app.state, "vault", None),
        owner_subject=owner.subject,
        destination_id=body.destination_id if body is not None else None,
        transport=_transport(request),
    )


@router.get("/oauth/status")
def zernio_oauth_status(
    request: Request,
    response: Response,
    who: CurrentOwner,
    destination_id: str | None = None,
) -> dict[str, Any]:
    """Local stored transaction status only; zero provider calls."""
    owner = who.require_owner()
    response.headers["Cache-Control"] = "no-store"
    return oauth.status(
        request.app.state.engine,
        owner_subject=owner.subject,
        destination_id=destination_id,
        environment=_environment(request),
    )
