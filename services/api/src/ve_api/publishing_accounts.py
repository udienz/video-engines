"""Shared publishing accounts in the dashboard: one Instagram login for several destinations.

Design: docs/architecture/publishing-adapters.md. The login itself starts in ``ve_api.oauth``. No
response carries the token; an account shows only whether one is on file and what it reaches.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection

from ve_api.managed import Identifier, Label
from ve_api.oauth import http_client
from ve_api.owner_auth import CurrentOwner
from ve_orchestrator import credentials, instagram, publishing_accounts, tiktok, tiktok_accounts
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.instagram import InstagramAdapter
from ve_orchestrator.publishing import UploadError
from ve_persistence.schema import ACCOUNT_PLATFORMS

router = APIRouter(prefix="/v1/owner", tags=["owner-configuration"])

AccountPlatform = Literal[ACCOUNT_PLATFORMS]  # type: ignore[valid-type]


class AccountOut(BaseModel):
    id: str
    platform: AccountPlatform
    label: str
    # "choose": the login reaches several accounts, or none was confirmed yet.
    state: Literal["ready", "disconnected", "rejected", "expired", "choose"]
    handle: str | None
    remote_id: str | None
    verified_at: datetime | None
    token_expires_at: datetime | None
    destinations: list[str]
    permissions: dict[str, Any] = {}


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Identifier
    platform: AccountPlatform
    label: Label


class AccountCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The platform account to use, when the login reaches more than one.
    remote_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,128}$")] | None = None


class AccountChoice(BaseModel):
    remote_id: str
    handle: str


class AccountChecked(BaseModel):
    account: AccountOut
    choices: list[AccountChoice]


def _out(found: publishing_accounts.Account) -> AccountOut:
    state: Literal["ready", "disconnected", "rejected", "expired", "choose"] = "ready"
    if not found.connected:
        state = "disconnected"
    elif found.rejected:
        state = "rejected"
    elif found.token_expires_at is not None and found.token_expires_at <= datetime.now(UTC):
        state = "expired"
    elif found.remote_id is None:
        state = "choose"
    return AccountOut(
        id=found.id,
        platform=found.platform,
        label=found.label,
        state=state,
        handle=found.handle,
        remote_id=found.remote_id,
        verified_at=found.verified_at,
        token_expires_at=found.token_expires_at,
        destinations=list(found.destinations),
        permissions=found.permissions,
    )


@router.get("/publishing-accounts")
def list_accounts(request: Request, who: CurrentOwner) -> list[AccountOut]:
    with request.app.state.engine.connect() as conn:
        return [_out(a) for a in publishing_accounts.list_all(conn)]


@router.post("/publishing-accounts", status_code=201)
def create_account(request: Request, body: AccountCreate, who: CurrentOwner) -> AccountOut:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        return _out(
            publishing_accounts.create(
                conn, account_id=body.id, platform=body.platform, label=body.label, actor=who.actor
            )
        )


@router.delete("/publishing-accounts/{account_id}", status_code=204)
def remove_account(request: Request, account_id: Identifier, who: CurrentOwner) -> None:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        publishing_accounts.remove(conn, account_id, actor=who.actor)


@router.post("/publishing-accounts/{account_id}/disconnect")
def disconnect_account(request: Request, account_id: Identifier, who: CurrentOwner) -> AccountOut:
    """Forget the token here, and withdraw the permission at the platform when it offers that."""
    who.require_owner()
    state = request.app.state
    with state.engine.connect() as conn:
        account = publishing_accounts.get(conn, account_id)
    if account.platform == tiktok.PLATFORM:
        tiktok_accounts.reject_native()
        with http_client(request) as client:
            tiktok_accounts.disconnect(
                state.engine, state.vault, account_id, client, actor=who.actor
            )
    with state.engine.begin() as conn:
        if account.platform == tiktok.PLATFORM:
            return _out(publishing_accounts.get(conn, account_id))
        return _out(publishing_accounts.disconnect(conn, account_id, actor=who.actor))


def _token(conn: Connection, request: Request, account_id: str) -> tuple[str, str]:
    vault = request.app.state.vault
    publishing_accounts.get(conn, account_id)
    token = credentials.read(conn, vault, credentials.account_credential_name(account_id))
    app_secret = credentials.read(conn, vault, instagram.APP_SECRET)
    if token is None or app_secret is None:
        raise ConflictError("Connect this account first", code="account.not_connected")
    return token, app_secret


@router.post("/publishing-accounts/{account_id}/check")
def check_account(
    request: Request, account_id: Identifier, body: AccountCheck, who: CurrentOwner
) -> AccountChecked:
    """Ask the platform what this login can publish to, and record or change the account used."""
    who.require_owner()
    engine = request.app.state.engine
    with engine.connect() as conn:
        platform = publishing_accounts.get(conn, account_id).platform
    if platform == tiktok.PLATFORM:
        tiktok_accounts.reject_native()
        with http_client(request) as client:
            checked = tiktok_accounts.check_account(
                engine, request.app.state.vault, account_id, client, actor=who.actor
            )
        with engine.connect() as conn:
            found = publishing_accounts.get(conn, account_id)
        return AccountChecked(
            account=_out(found),
            choices=[AccountChoice(remote_id=checked.remote_id, handle=checked.handle or "")],
        )
    with engine.connect() as conn:
        token, app_secret = _token(conn, request, account_id)
    try:
        with http_client(request) as client:
            choices = InstagramAdapter(client).choices(token, app_secret)
    except UploadError as exc:
        if exc.rejects_credential:
            with engine.begin() as conn:
                credentials.mark_rejected(
                    conn, credentials.account_credential_name(account_id), actor=who.actor
                )
        raise ConflictError("The platform did not accept the check", code=exc.code) from None
    if not choices:
        raise ConflictError(
            "This login reaches no Instagram account. Link a professional Instagram account to a "
            "Facebook Page, then connect again and select both",
            code="account.none_found",
        )
    with engine.begin() as conn:
        found = publishing_accounts.select_remote(
            conn, account_id, choices, wanted=body.remote_id, actor=who.actor
        )
    return AccountChecked(
        account=_out(found),
        choices=[AccountChoice(remote_id=c.remote_id, handle=c.handle) for c in choices],
    )
