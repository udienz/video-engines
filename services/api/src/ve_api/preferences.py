"""Per-account dashboard preferences (decision K-E3, E3-02).

The theme stays in the browser, but the language follows the account: this module stores it on
``owner_preference`` keyed by the OIDC subject, so a second browser or another device reads the
same choice. The allowed values are served with the reply, so the selector never hardcodes a list
the server does not accept (RCV-01).

A missing row is not an error: it means the account never chose, and the reply carries the
deployment default instead.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from ve_api.owner_auth import CurrentOwner
from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit
from ve_persistence.schema import OWNER_LOCALES, owner_preference

router = APIRouter(prefix="/v1/owner", tags=["owner-preferences"])

# The deployment default. It is ``id`` while the dashboard's copy is Indonesian; E3-02 flips it
# to ``en`` when the English catalogs land, without touching any stored choice.
DEFAULT_LOCALE = "id"

Locale = Literal[OWNER_LOCALES]  # type: ignore[valid-type]


class Preferences(BaseModel):
    model_config = ConfigDict(json_schema_extra={"locale": "the stored or default locale"})

    locale: str
    default: str
    options: list[str]
    updated_at: datetime | None = Field(
        default=None, description="When this account last chose; null while it never did"
    )


class PreferenceIn(BaseModel):
    locale: str = Field(description="One of the options the reply lists")


def _reply(locale: str, updated_at: datetime | None) -> Preferences:
    return Preferences(
        locale=locale, default=DEFAULT_LOCALE, options=list(OWNER_LOCALES), updated_at=updated_at
    )


@router.get("/preferences")
def read_preferences(request: Request, who: CurrentOwner) -> Preferences:
    with request.app.state.engine.connect() as conn:
        row = conn.execute(
            select(owner_preference.c.locale, owner_preference.c.updated_at).where(
                owner_preference.c.subject == who.subject
            )
        ).first()
    return _reply(row.locale, row.updated_at) if row else _reply(DEFAULT_LOCALE, None)


@router.put("/preferences")
def write_preferences(request: Request, body: PreferenceIn, who: CurrentOwner) -> Preferences:
    if body.locale not in OWNER_LOCALES:
        raise UnprocessableError(
            "That locale is not one of the dashboard catalogs",
            code="preference.locale_invalid",
            details={"field": "locale", "value": body.locale, "allowed": list(OWNER_LOCALES)},
        )
    with request.app.state.engine.begin() as conn:
        before = conn.execute(
            select(owner_preference.c.locale).where(owner_preference.c.subject == who.subject)
        ).scalar_one_or_none()
        row = conn.execute(
            insert(owner_preference)
            .values(subject=who.subject, locale=body.locale)
            .on_conflict_do_update(
                index_elements=[owner_preference.c.subject],
                set_={"locale": body.locale, "updated_at": datetime.now(UTC)},
            )
            .returning(owner_preference.c.locale, owner_preference.c.updated_at)
        ).one()
        audit.record(
            conn,
            actor=who.actor,
            action="owner.preference.updated",
            entity_type="owner_preference",
            entity_id=who.subject,
            before={"locale": before or DEFAULT_LOCALE},
            after={"locale": row.locale},
        )
    return _reply(row.locale, row.updated_at)
