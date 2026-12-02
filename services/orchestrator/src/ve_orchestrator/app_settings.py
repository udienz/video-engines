"""Settings edited in the dashboard. The database wins; the environment is the initial value.

Design: docs/decisions/mvp-managed-configuration.md. Only keys listed in ``DEFINITIONS`` can
be stored, so a typo cannot create a setting nothing reads. Clearing a key returns to the
environment value.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from sqlalchemy import Connection, delete, func, select
from sqlalchemy.dialects.postgresql import insert

from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit
from ve_persistence.schema import app_setting

_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
_CHAT_ID = re.compile(r"^(-?[0-9]{1,20}|@[A-Za-z0-9_]{5,32})$")


def _identifier(value: str) -> bool:
    return bool(_IDENTIFIER.match(value))


def _chat_id(value: str) -> bool:
    return bool(_CHAT_ID.match(value))


def _web_url(value: str) -> bool:
    parts = urlsplit(value)
    return len(value) <= 200 and parts.scheme in ("http", "https") and bool(parts.hostname)


@dataclass(frozen=True)
class Definition:
    key: str
    description: str
    valid: Callable[[str], bool]
    hint: str


DEFINITIONS: dict[str, Definition] = {
    d.key: d
    for d in (
        Definition(
            "intake.workflow_key",
            "The published workflow an accepted editorial package starts",
            _identifier,
            "lowercase letters, digits, - and _",
        ),
        Definition(
            "notify.telegram_chat_id",
            "Telegram chat that receives HOLD notifications",
            _chat_id,
            "a number, or @name",
        ),
        Definition(
            "notify.dashboard_base_url",
            "Dashboard address linked from notifications",
            _web_url,
            "an http or https address",
        ),
    )
}


def stored(conn: Connection) -> dict[str, str]:
    rows = conn.execute(select(app_setting.c.key, app_setting.c.value)).all()
    return {r.key: r.value for r in rows if r.key in DEFINITIONS and isinstance(r.value, str)}


def effective(conn: Connection, key: str, environment_value: str | None) -> str | None:
    """The stored value if there is one, otherwise the environment value."""
    return stored(conn).get(key, environment_value)


def put(conn: Connection, key: str, value: str | None, *, actor: audit.Actor) -> None:
    """Store a value, or clear it with ``None`` so the environment value applies again."""
    definition = DEFINITIONS.get(key)
    if definition is None:
        raise UnprocessableError("This setting cannot be managed here", code="setting.unknown")
    previous = conn.execute(select(app_setting.c.value).where(app_setting.c.key == key)).first()
    if value is None:
        conn.execute(delete(app_setting).where(app_setting.c.key == key))
    else:
        if not definition.valid(value):
            raise UnprocessableError(
                f"Not a valid value: {definition.hint}",
                code="setting.invalid",
                details={"key": key},
            )
        conn.execute(
            insert(app_setting)
            .values(key=key, value=value, updated_by=actor.id)
            .on_conflict_do_update(
                index_elements=["key"],
                set_={"value": value, "updated_by": actor.id, "updated_at": func.now()},
            )
        )
    before = previous.value if previous else None
    if before == value:
        return
    audit.record(
        conn,
        actor=actor,
        action="setting.changed",
        entity_type="setting",
        entity_id=key,
        before={"value": before},
        after={"value": value},
    )
