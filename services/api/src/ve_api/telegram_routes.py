"""Owner-side Telegram linking (APO-02).

The dashboard creates a one-time code; the owner sends it to the bot as ``/link CODE``. The
identity records and the button tokens live in the database, so revoking a link takes effect on
the next tap without touching the bot configuration.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ve_api import telegram_control
from ve_api.owner_auth import CurrentOwner
from ve_orchestrator.errors import NotFoundError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

router = APIRouter(prefix="/v1/owner/telegram", tags=["owner-telegram"])


class LinkCode(BaseModel):
    code: str
    command: str = Field(description="Send this to the bot in the owner chat")
    expires_at: datetime


class Links(BaseModel):
    telegram_user_ids: list[int]


@router.post("/link-code", status_code=201)
def create_link_code(request: Request, who: CurrentOwner) -> LinkCode:
    who.require_owner()
    now = utcnow()
    with request.app.state.engine.begin() as conn:
        code, expires = telegram_control.create_link_code(conn, who.subject, now=now)
        audit.record(
            conn,
            actor=who.actor,
            action="telegram.link_code.created",
            entity_type="app_user",
            entity_id=who.subject,
            after={"expires_at": expires.isoformat()},
        )
    return LinkCode(code=code, command=f"/link {code}", expires_at=expires)


@router.get("")
def list_links(request: Request, who: CurrentOwner) -> Links:
    who.require_owner()
    with request.app.state.engine.connect() as conn:
        return Links(telegram_user_ids=telegram_control.links(conn, who.subject))


@router.delete("/{telegram_user_id}", status_code=204)
def revoke_link(request: Request, telegram_user_id: int, who: CurrentOwner) -> None:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        if not telegram_control.unlink(conn, who.subject, telegram_user_id, actor=who.actor):
            raise NotFoundError(
                "This Telegram account is not linked to you", code="telegram.link_not_found"
            )
