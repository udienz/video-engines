"""Per-account dashboard preferences (decision K-E3, E3-02).

The language follows the account: this module stores it on
``owner_preference`` keyed by the OIDC subject, so a second browser or another device reads the
same choice. The allowed values are served with the reply, so the selector never hardcodes a list
the server does not accept (RCV-01). The list views and the frame (theme, sidebar, menu) are on
``owner_view``.

A missing row is not an error: it means the account never chose, and the reply carries the
deployment default instead.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import Connection, delete, select
from sqlalchemy.dialects.postgresql import insert

from ve_api.owner_auth import CurrentOwner
from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit
from ve_persistence.schema import OWNER_LOCALES, owner_preference, owner_view

router = APIRouter(prefix="/v1/owner", tags=["owner-preferences"])

# The deployment default (decision K-E3): English. An account that never chose gets ``en``; a
# stored Indonesian choice stays as it is.
DEFAULT_LOCALE = "en"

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


def owner_locale(conn: Connection, subject: str) -> str:
    """The language this account reads, for messages the server writes."""
    stored = conn.execute(
        select(owner_preference.c.locale).where(owner_preference.c.subject == subject)
    ).scalar_one_or_none()
    return str(stored or DEFAULT_LOCALE)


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


# The dashboard lists that remember their view, and the page sizes they offer.
ViewId = Literal[
    "studio_videos",
    "inventory",
    "inventory_videos",
    "demands",
    "jobs",
    "artifacts",
    "visual_assets",
    "visual_queue",
    "calendar_events",
    "calendar_schedules",
    "calendar_fired",
    "calendar_manual",
    "calendar_publications",
    "studio_held",
    "studio_production",
    "studio_cost_days",
    "studio_cost_presets",
    "studio_cost_usual",
]
PageSize = Literal[25, 50, 100]
PAGE_SIZES: tuple[int, ...] = (25, 50, 100)
_Key = Annotated[str, StringConstraints(max_length=32, pattern="^[a-z_]+$")]
_Value = Annotated[str, StringConstraints(max_length=100)]


class ViewSettings(BaseModel):
    """How one list is shown. Every field has a default, and an all-default view is not stored."""

    model_config = ConfigDict(extra="forbid")

    hidden_columns: list[_Key] = Field(default_factory=list, max_length=12)
    page_size: PageSize | None = Field(default=None, description="Null: the list's own default")
    sort: _Key | None = Field(default=None, description="Null: the list's own order")
    order: Literal["asc", "desc"] = "desc"
    filters: dict[_Key, _Value] = Field(default_factory=dict, max_length=8)


class Views(BaseModel):
    views: dict[str, ViewSettings]
    page_sizes: list[int]


@router.get("/views")
def read_views(request: Request, who: CurrentOwner) -> Views:
    with request.app.state.engine.connect() as conn:
        rows = conn.execute(
            select(owner_view.c.view, owner_view.c.settings).where(
                owner_view.c.subject == who.subject, owner_view.c.view != SHELL
            )
        ).all()
    views = {}
    for row in rows:
        try:
            views[row.view] = ViewSettings.model_validate(row.settings)
        except ValidationError:
            continue  # A retired shape means the defaults, never an error on every page.
    return Views(views=views, page_sizes=list(PAGE_SIZES))


@router.put("/views/{view}")
def write_view(
    request: Request, view: ViewId, body: ViewSettings, who: CurrentOwner
) -> ViewSettings:
    mine = (owner_view.c.subject == who.subject) & (owner_view.c.view == view)
    with request.app.state.engine.begin() as conn:
        before = conn.execute(select(owner_view.c.settings).where(mine)).scalar_one_or_none()
        after = None if body == ViewSettings() else body.model_dump()
        if before == after:
            return body
        if after is None:
            conn.execute(delete(owner_view).where(mine))
        else:
            conn.execute(
                insert(owner_view)
                .values(subject=who.subject, view=view, settings=after)
                .on_conflict_do_update(
                    index_elements=[owner_view.c.subject, owner_view.c.view],
                    set_={"settings": after, "updated_at": datetime.now(UTC)},
                )
            )
        audit.record(
            conn,
            actor=who.actor,
            action="owner.view.updated",
            entity_type="owner_preference",
            entity_id=who.subject,
            before={"view": view, "settings": before},
            after={"view": view, "settings": after},
        )
    return body


# The dashboard frame: theme, folded sidebar and hidden menu entries. It is one more stored view of
# the account, under a name no list uses.
SHELL = "shell"
# Settings is never here: it is where a hidden entry is brought back.
HIDEABLE_MENU: tuple[str, ...] = (
    "ringkasan",
    "jobs",
    "studio",
    "kalender",
    "inventaris",
    "visual-assets",
    "graph",
    "workers",
    "artifacts",
    "qc",
    "audit",
)
MenuId = Literal[HIDEABLE_MENU]  # type: ignore[valid-type]


class ShellSettings(BaseModel):
    """Null means never chosen: the dashboard keeps what this browser already does."""

    theme: Literal["auto", "light", "dark"] | None = None
    sidebar: Literal["open", "folded"] | None = None
    hidden_menu: list[str] = Field(default_factory=list)


class Shell(ShellSettings):
    hideable: list[str]


class ShellPatch(BaseModel):
    """Only the fields that are sent change."""

    model_config = ConfigDict(extra="forbid")

    theme: Literal["auto", "light", "dark"] | None = None
    sidebar: Literal["open", "folded"] | None = None
    hidden_menu: list[MenuId] = Field(default_factory=list, max_length=len(HIDEABLE_MENU))


def _stored_shell(settings: object) -> ShellSettings:
    try:
        stored = ShellSettings.model_validate(settings or {})
    except ValidationError:
        return ShellSettings()
    # A retired menu entry is forgotten.
    stored.hidden_menu = [item for item in stored.hidden_menu if item in HIDEABLE_MENU]
    return stored


@router.get("/shell")
def read_shell(request: Request, who: CurrentOwner) -> Shell:
    with request.app.state.engine.connect() as conn:
        settings = conn.execute(
            select(owner_view.c.settings).where(
                owner_view.c.subject == who.subject, owner_view.c.view == SHELL
            )
        ).scalar_one_or_none()
    return Shell(**_stored_shell(settings).model_dump(), hideable=list(HIDEABLE_MENU))


@router.patch("/shell")
def write_shell(request: Request, body: ShellPatch, who: CurrentOwner) -> Shell:
    mine = (owner_view.c.subject == who.subject) & (owner_view.c.view == SHELL)
    with request.app.state.engine.begin() as conn:
        before = _stored_shell(
            conn.execute(select(owner_view.c.settings).where(mine).with_for_update()).scalar()
        )
        after = ShellSettings(**{**before.model_dump(), **body.model_dump(exclude_unset=True)})
        if after != before:
            conn.execute(
                insert(owner_view)
                .values(subject=who.subject, view=SHELL, settings=after.model_dump())
                .on_conflict_do_update(
                    index_elements=[owner_view.c.subject, owner_view.c.view],
                    set_={"settings": after.model_dump(), "updated_at": datetime.now(UTC)},
                )
            )
            audit.record(
                conn,
                actor=who.actor,
                action="owner.preference.updated",
                entity_type="owner_preference",
                entity_id=who.subject,
                before=before.model_dump(),
                after=after.model_dump(),
            )
    return Shell(**after.model_dump(), hideable=list(HIDEABLE_MENU))
