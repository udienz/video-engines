"""Owner routes for Zernio profile discovery, explicit profile creation, and binding."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Path, Request
from pydantic import BaseModel, Field

from ve_api.owner_auth import CurrentOwner
from ve_orchestrator import zernio_profiles as profiles

router = APIRouter(prefix="/v1/owner/zernio", tags=["owner-zernio-profiles"])


class CheckIn(BaseModel):
    destination_id: str | None = Field(default=None, max_length=80)


class ProfileCreateIn(BaseModel):
    name: str = Field(default=profiles.DEFAULT_PROFILE_NAME, min_length=1, max_length=80)


class BindingIn(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)
    account_id: str = Field(min_length=1, max_length=200)


def _transport(request: Request) -> Any:
    # Production has no attribute and uses the SDK's normal HTTP transport; tests inject a
    # MockTransport here so no real request can leave the process.
    return getattr(request.app.state, "zernio_transport", None)


@router.get("/status")
def zernio_status(
    request: Request,
    who: CurrentOwner,
    destination_id: str | None = None,
) -> dict[str, Any]:
    """Local configuration status only; no provider call and no secret."""
    who.require_owner()
    return profiles.status(
        request.app.state.engine,
        getattr(request.app.state, "vault", None),
        destination_id=destination_id,
    )


@router.get("/profiles/check")
def check_zernio_profiles_get(
    request: Request,
    who: CurrentOwner,
    destination_id: str | None = None,
) -> dict[str, Any]:
    """Read-only connection check: list profiles/accounts/limits; never POSTs."""
    who.require_owner()
    return profiles.check_profiles(
        request.app.state.engine,
        getattr(request.app.state, "vault", None),
        transport=_transport(request),
        destination_id=destination_id,
    )


@router.post("/profiles/check")
def check_zernio_profiles_post(
    request: Request,
    body: CheckIn,
    who: CurrentOwner,
) -> dict[str, Any]:
    who.require_owner()
    return profiles.check_profiles(
        request.app.state.engine,
        getattr(request.app.state, "vault", None),
        transport=_transport(request),
        destination_id=body.destination_id,
    )


@router.post("/profiles", status_code=201)
def create_zernio_profile(
    request: Request,
    body: ProfileCreateIn,
    who: CurrentOwner,
) -> dict[str, Any]:
    """Explicit owner action. Reuses the persisted idempotency key on retries/double clicks."""
    who.require_owner()
    return profiles.create_profile(
        request.app.state.engine,
        getattr(request.app.state, "vault", None),
        name=body.name,
        transport=_transport(request),
        actor=who.actor,
    )


@router.post("/destinations/{destination_id}/binding")
def bind_zernio_destination(
    request: Request,
    body: BindingIn,
    who: CurrentOwner,
    destination_id: str = Path(min_length=1, max_length=63),
) -> dict[str, Any]:
    """Verify profile+account via read-only calls, then save the destination binding."""
    who.require_owner()
    return profiles.save_binding(
        request.app.state.engine,
        getattr(request.app.state, "vault", None),
        destination_id,
        profile_id=body.profile_id,
        account_id=body.account_id,
        transport=_transport(request),
        actor=who.actor,
    )
