"""HOLD notifications (decision: docs/decisions/mvp-hold-notifications.md).

A notification row is written in the same transaction as the HOLD transition, so
it cannot be lost and is auditable. Senders deliver pending rows later. With no
sender configured the rows simply stay pending.

The message carries the workflow key, task ID, reason code, and a dashboard
link. It never carries media names or content.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx
from pydantic import SecretStr
from pydantic_settings import SettingsConfigDict
from sqlalchemy import Connection, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ve_orchestrator import app_settings, credentials
from ve_orchestrator.metrics import NOTIFICATION_FAILURES
from ve_orchestrator.vault import Vault, VaultOpenError
from ve_persistence.schema import notification
from ve_shared.config import CommonSettings

log = logging.getLogger(__name__)

KIND_HOLD = "task.hold"
KIND_REMINDER = "task.hold_reminder"
KIND_PUBLICATION_FAILED = "publication.failed"
KIND_THUMBNAIL_FAILED = "publication.thumbnail_failed"
KIND_FOOTAGE_CREDENTIAL = "footage.credential_missing"
KIND_STUDIO_COST_LIMIT = "studio.cost_limit"
SEND_TIMEOUT_SECONDS = 10.0


class NotificationSettings(CommonSettings):
    model_config = SettingsConfigDict(env_prefix="VE_NOTIFY_", extra="ignore", frozen=True)

    webhook_url: SecretStr | None = None
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    dashboard_base_url: str | None = None
    max_attempts: int = 10  # default, not confirmed yet
    retry_base_seconds: float = 30
    retry_cap_seconds: float = 600


def _context(conn: Connection, task: Any) -> dict[str, Any]:
    key = conn.execute(
        text(
            "SELECT d.key FROM workflow_instance i "
            "JOIN workflow_definition d ON d.id = i.workflow_id "
            "WHERE i.id = :i"
        ),
        {"i": task.workflow_instance_id},
    ).scalar_one()
    return {
        "workflow_key": key,
        "workflow_instance_id": str(task.workflow_instance_id),
        "task_id": str(task.id),
        "node_id": task.node_id,
        "reason_code": task.state_reason_code,
    }


def _insert(
    conn: Connection, kind: str, dedupe_key: str, payload: dict[str, Any], now: datetime
) -> bool:
    inserted = conn.execute(
        pg_insert(notification)
        .values(kind=kind, dedupe_key=dedupe_key, payload=payload, next_attempt_at=now)
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(notification.c.id)
    ).scalar_one_or_none()
    return inserted is not None


def enqueue_hold(conn: Connection, task: Any, *, now: datetime) -> bool:
    """One notification per HOLD episode; the task generation and entry time identify it."""
    key = f"hold:{task.id}:{task.state_changed_at.isoformat()}"
    return _insert(conn, KIND_HOLD, key, _context(conn, task), now)


def enqueue_reminder(conn: Connection, task: Any, *, now: datetime) -> bool:
    key = f"hold-reminder:{task.id}:{task.state_changed_at.isoformat()}"
    return _insert(conn, KIND_REMINDER, key, _context(conn, task), now)


def enqueue_publication_failed(
    conn: Connection, publication_id: Any, payload: dict[str, Any], *, now: datetime
) -> bool:
    """One notification per failure of an upload; a retry that fails again is a new episode."""
    # The time names the episode: the owner's retry starts the attempt count again.
    key = f"publication-failed:{publication_id}:{now.isoformat()}"
    return _insert(conn, KIND_PUBLICATION_FAILED, key, payload, now)


def enqueue_thumbnail_failed(
    conn: Connection, publication_id: Any, payload: dict[str, Any], *, now: datetime
) -> bool:
    """One notification per final failure of a thumbnail; the video itself stays published."""
    key = f"thumbnail-failed:{publication_id}:{now.isoformat()}"
    return _insert(conn, KIND_THUMBNAIL_FAILED, key, payload, now)


def enqueue_footage_credential_missing(
    conn: Connection, provider: str, credential_name: str, *, now: datetime
) -> bool:
    """Once a day per provider: only the owner can set the key, so one reminder is enough."""
    key = f"footage-credential:{provider}:{now.date().isoformat()}"
    return _insert(
        conn,
        KIND_FOOTAGE_CREDENTIAL,
        key,
        {"provider": provider, "credential": credential_name},
        now,
    )


def enqueue_studio_cost_limit(
    conn: Connection, scope: str, spent: float, limit: float, *, now: datetime
) -> bool:
    """Once a day per scope: tasks wait in the queue until the limit is raised or the day ends."""
    key = f"studio-cost-limit:{scope}:{now.date().isoformat()}"
    return _insert(
        conn, KIND_STUDIO_COST_LIMIT, key, {"scope": scope, "spent": spent, "limit": limit}, now
    )


def format_message(kind: str, payload: dict[str, Any], dashboard_base_url: str | None) -> str:
    if kind == KIND_STUDIO_COST_LIMIT:
        return "\n".join(
            [
                "Studio cost limit reached",
                f"Scope: {payload['scope']}",
                f"Spent: ${payload['spent']:.2f} of ${payload['limit']:.2f}",
                "AI tasks wait in the queue. Raise the limit in the dashboard settings to resume.",
            ]
        )
    if kind == KIND_FOOTAGE_CREDENTIAL:
        return "\n".join(
            [
                "Footage needs an API key",
                f"Provider: {payload['provider']}",
                f"Credential: {payload['credential']} (set it in the dashboard settings)",
            ]
        )
    if kind in (KIND_PUBLICATION_FAILED, KIND_THUMBNAIL_FAILED):
        lines = [
            "Upload failed"
            if kind == KIND_PUBLICATION_FAILED
            else "Video uploaded, thumbnail failed",
            f"Video: {payload['title']}",
            f"Destination: {payload['destination']}",
            f"Reason: {payload['error_code']}",
        ]
        if dashboard_base_url:
            lines.append(f"{dashboard_base_url.rstrip('/')}/qc")
        return "\n".join(lines)
    head = "Task still on HOLD" if kind == KIND_REMINDER else "Task on HOLD"
    lines = [
        head,
        f"Workflow: {payload['workflow_key']}",
        f"Task: {payload['task_id']} ({payload['node_id']})",
        f"Reason: {payload.get('reason_code') or 'unknown'}",
    ]
    if dashboard_base_url:
        lines.append(f"{dashboard_base_url.rstrip('/')}/tasks/{payload['task_id']}")
    return "\n".join(lines)


class Sender(Protocol):
    name: str

    def send(self, text: str, payload: dict[str, Any]) -> None: ...


@dataclass
class WebhookSender:
    url: str
    client: httpx.Client
    name: str = "webhook"

    def send(self, text: str, payload: dict[str, Any]) -> None:
        self.client.post(
            self.url, json={"text": text, **payload}, timeout=SEND_TIMEOUT_SECONDS
        ).raise_for_status()


@dataclass
class TelegramSender:
    bot_token: str
    chat_id: str
    client: httpx.Client
    name: str = "telegram"

    def send(self, text: str, payload: dict[str, Any]) -> None:
        self.client.post(
            f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
            json={"chat_id": self.chat_id, "text": text},
            timeout=SEND_TIMEOUT_SECONDS,
        ).raise_for_status()


def resolved_settings(
    conn: Connection, environment: NotificationSettings, vault: Vault | None
) -> NotificationSettings:
    """The environment values with the ones managed in the dashboard laid over them.

    The database wins (docs/decisions/mvp-managed-configuration.md). A stored credential that
    cannot be opened is skipped and logged, so one bad value cannot stop the other senders.
    """
    stored = app_settings.stored(conn)
    update: dict[str, Any] = {}
    if "notify.telegram_chat_id" in stored:
        update["telegram_chat_id"] = stored["notify.telegram_chat_id"]
    if "notify.dashboard_base_url" in stored:
        update["dashboard_base_url"] = stored["notify.dashboard_base_url"]
    if vault is not None:
        for name, field in (
            ("notify.telegram_bot_token", "telegram_bot_token"),
            ("notify.webhook_url", "webhook_url"),
        ):
            try:
                value = credentials.read(conn, vault, name)
            except VaultOpenError:
                log.warning("stored credential does not open", extra={"fields": {"name": name}})
                continue
            if value is not None:
                update[field] = SecretStr(value)
    return environment.model_copy(update=update)


def senders_from_settings(settings: NotificationSettings, client: httpx.Client) -> list[Sender]:
    senders: list[Sender] = []
    if settings.webhook_url:
        senders.append(WebhookSender(settings.webhook_url.get_secret_value(), client))
    if settings.telegram_bot_token and settings.telegram_chat_id:
        senders.append(
            TelegramSender(
                settings.telegram_bot_token.get_secret_value(), settings.telegram_chat_id, client
            )
        )
    return senders


def deliver_pending(
    conn: Connection,
    senders: Sequence[Sender],
    settings: NotificationSettings,
    *,
    now: datetime | None = None,
    limit: int = 20,
) -> int:
    """Send due notifications; returns how many were delivered.

    A row is marked sent when every configured sender accepted it. After
    ``max_attempts`` failures the row stops being retried and stays visible as
    pending with its last error code.
    """
    if not senders:
        return 0
    now = now or datetime.now(UTC)
    rows = conn.execute(
        select(notification)
        .where(
            notification.c.sent_at.is_(None),
            notification.c.next_attempt_at <= now,
            notification.c.attempts < settings.max_attempts,
        )
        .order_by(notification.c.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    delivered = 0
    for row in rows:
        message = format_message(row.kind, row.payload, settings.dashboard_base_url)
        error: str | None = None
        for sender in senders:
            try:
                sender.send(message, row.payload)
            except (
                Exception
            ) as exc:  # any failure means retry later; the code names the sender and error
                error = f"{sender.name}.{type(exc).__name__}"
                log.warning(
                    "notification failed",
                    extra={"fields": {"notification_id": row.id, "error": error}},
                )
                break
        if error is None:
            conn.execute(
                update(notification)
                .where(notification.c.id == row.id)
                .values(sent_at=now, last_error_code=None)
            )
            delivered += 1
            continue
        NOTIFICATION_FAILURES.inc()
        wait = min(settings.retry_cap_seconds, settings.retry_base_seconds * 2**row.attempts)
        conn.execute(
            update(notification)
            .where(notification.c.id == row.id)
            .values(
                attempts=notification.c.attempts + 1,
                last_error_code=error,
                next_attempt_at=now + timedelta(seconds=wait),
            )
        )
    return delivered
