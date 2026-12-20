"""One-tap Telegram actions for notifications (APO-02).

A button is a one-time capability, never a command. It names one server action, one target and
the target's fencing value at the time the message was delivered; the callback carries only a
random token whose SHA-256 is stored. The API verifies the linked identity, the environment,
the expiry, the target state and the generation before it runs the existing domain action.

Design: docs/decisions/apo-02-telegram-control.md.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ve_orchestrator.current_tasks import SUPERSEDED_SQL
from ve_orchestrator.supersession import stale_sql
from ve_persistence.schema import telegram_action

ACTION_STUDIO_RETRY = "studio.task.retry"
ACTION_TASK_RETRY = "task.retry"
ACTION_TTL = timedelta(hours=24)
CALLBACK_PREFIX = "tg1:"
RETRY_LABEL = "Coba lagi"

InlineKeyboard = list[list[dict[str, str]]]


@dataclass(frozen=True)
class ScopedAction:
    """The server action and the exact target a button may run."""

    action: str
    entity_type: str
    entity_id: str


def _catalog(kind: str, payload: dict[str, Any]) -> ScopedAction | None:
    """The action a notification may offer, or None when it has no safe one-tap equivalent."""
    task_id = payload.get("task_id")
    if not task_id:
        return None
    if kind == "studio.video_failed" and payload.get("source") == "task":
        return ScopedAction(ACTION_STUDIO_RETRY, "studio_task", str(task_id))
    if kind in ("task.hold", "task.hold_reminder"):
        return ScopedAction(ACTION_TASK_RETRY, "task", str(task_id))
    return None


def current_generation(conn: Connection, spec: ScopedAction) -> int | None:
    """The target's fencing value now, or None when the target can no longer be acted on."""
    if spec.entity_type == "studio_task":
        return conn.execute(
            text(
                "SELECT attempts FROM studio_task t WHERE task_id = :id AND "  # noqa: S608
                f"status = 'hold' AND NOT {SUPERSEDED_SQL}"
            ),
            {"id": spec.entity_id},
        ).scalar_one_or_none()
    return conn.execute(
        text(
            "SELECT t.generation FROM task_instance t "  # noqa: S608
            "JOIN workflow_instance w ON w.id=t.workflow_instance_id "
            "LEFT JOIN intake_record r ON r.workflow_instance_id=w.id WHERE t.id = :id "
            f"AND t.state = 'HOLD' AND NOT {stale_sql('w', 'r')}"
        ),
        {"id": spec.entity_id},
    ).scalar_one_or_none()


def is_current(conn: Connection, kind: str, payload: dict[str, Any]) -> bool:
    spec = _catalog(kind, payload)
    return (
        spec is not None
        and "generation" in payload
        and current_generation(conn, spec) == payload["generation"]
    )


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def buttons(
    conn: Connection,
    *,
    notification_id: int,
    kind: str,
    payload: dict[str, Any],
    environment: str,
    now: datetime,
) -> InlineKeyboard:
    """Create or refresh the button tokens for one notification.

    A new token is written on every delivery attempt, so a retry replaces a button that may
    already be in an old message. A used action never returns a button again.
    """
    spec = _catalog(kind, payload)
    if spec is None:
        return []
    generation = current_generation(conn, spec)
    if generation is None or generation != payload.get("generation"):
        return []
    token = secrets.token_urlsafe(16)
    inserted = conn.execute(
        pg_insert(telegram_action)
        .values(
            notification_id=notification_id,
            action=spec.action,
            entity_type=spec.entity_type,
            entity_id=spec.entity_id,
            generation=generation,
            environment=environment,
            token_sha256=_digest(token),
            expires_at=now + ACTION_TTL,
        )
        .on_conflict_do_update(
            index_elements=["notification_id", "action"],
            set_={
                "token_sha256": _digest(token),
                "expires_at": now + ACTION_TTL,
            },
            where=telegram_action.c.used_at.is_(None),
        )
        .returning(telegram_action.c.id)
    ).scalar_one_or_none()
    if inserted is None:
        return []
    return [[{"text": RETRY_LABEL, "callback_data": CALLBACK_PREFIX + token}]]


def panel(keyboard: InlineKeyboard | Sequence[Sequence[dict[str, str]]]) -> dict[str, Any]:
    """The Telegram reply markup for a keyboard."""
    return {"inline_keyboard": [list(row) for row in keyboard]}
