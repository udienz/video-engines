"""Telegram interactive control (APO-02): polling, linking and one-tap decisions.

The bot is private to the configured owner chat. A Telegram user is linked to an application
user with a one-time code created in the dashboard, and a button is a one-time capability bound
to one notification, environment, action and target generation. The callback carries only a
random token; its SHA-256 is looked up here. Nothing in a Telegram message is executed as a
command: only allowlisted server actions run, through the same domain functions the web uses.

Design: docs/decisions/apo-02-telegram-control.md.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import Connection, Engine, delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ve_api.studio.owner import retry_studio_task
from ve_orchestrator import notifications, telegram_actions
from ve_orchestrator.execution import control
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.schema import (
    app_user,
    telegram_action,
    telegram_identity,
    telegram_link_code,
)
from ve_shared.errors import VideoEnginesError

log = logging.getLogger("ve_api.telegram")

LINK_TTL = timedelta(minutes=10)
UNCONFIGURED_SLEEP_SECONDS = 30.0
LINKED_REPLY = "Akun Telegram Anda sudah ditautkan ke Video Engines."
DEFER_LABEL = "Coba lagi dari Telegram"


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class Outcome:
    ok: bool
    code: str
    text: str


class RefusedError(Exception):
    """A Telegram interaction that was not allowed; recorded in the audit trail."""

    def __init__(
        self,
        code: str,
        text: str,
        *,
        actor: audit.Actor | None = None,
        action_id: int | None = None,
        entity_type: str = "telegram_action",
        entity_id: str = "",
    ) -> None:
        super().__init__(code)
        self.code = code
        self.text = text
        self.actor = actor
        self.action_id = action_id
        self.entity_type = entity_type
        self.entity_id = entity_id


def create_link_code(conn: Connection, subject: str, *, now: datetime) -> tuple[str, datetime]:
    """A short-lived one-time code the owner sends to the bot as ``/link CODE``."""
    code = secrets.token_urlsafe(12)
    expires = now + LINK_TTL
    conn.execute(
        pg_insert(telegram_link_code).values(
            code_sha256=_digest(code), subject=subject, created_at=now, expires_at=expires
        )
    )
    return code, expires


def links(conn: Connection, subject: str) -> list[int]:
    return list(
        conn.execute(
            select(telegram_identity.c.telegram_user_id)
            .where(telegram_identity.c.subject == subject)
            .order_by(telegram_identity.c.telegram_user_id)
        ).scalars()
    )


def unlink(conn: Connection, subject: str, telegram_user_id: int, *, actor: audit.Actor) -> bool:
    removed = conn.execute(
        delete(telegram_identity).where(
            telegram_identity.c.subject == subject,
            telegram_identity.c.telegram_user_id == telegram_user_id,
        )
    ).rowcount
    if removed:
        audit.record(
            conn,
            actor=actor,
            action="telegram.identity.unlinked",
            entity_type="app_user",
            entity_id=subject,
            after={"telegram_user_id": telegram_user_id},
        )
    return bool(removed)


def _active_owner(conn: Connection, subject: str) -> bool:
    row = conn.execute(
        select(app_user.c.role, app_user.c.status).where(app_user.c.subject == subject)
    ).first()
    return row is not None and row.role == "owner" and row.status == "active"


def redeem_link(conn: Connection, code: str, telegram_user_id: int, *, now: datetime) -> str:
    row = conn.execute(
        select(telegram_link_code)
        .where(telegram_link_code.c.code_sha256 == _digest(code.strip()))
        .with_for_update()
    ).first()
    if row is None or row.used_at is not None or row.expires_at <= now:
        raise RefusedError(
            "telegram.link_invalid",
            "Kode tautan tidak valid, sudah dipakai, atau sudah kedaluwarsa.",
            entity_type="telegram_link_code",
            entity_id=_digest(code.strip()),
        )
    if not _active_owner(conn, row.subject):
        raise RefusedError(
            "telegram.identity_not_owner",
            "Akun ini bukan pemilik aktif.",
            entity_type="app_user",
            entity_id=row.subject,
        )
    # One Telegram account acts for exactly one application user.
    conn.execute(
        delete(telegram_identity).where(
            telegram_identity.c.subject == row.subject,
            telegram_identity.c.telegram_user_id != telegram_user_id,
        )
    )
    conn.execute(
        pg_insert(telegram_identity)
        .values(telegram_user_id=telegram_user_id, subject=row.subject, linked_at=now)
        .on_conflict_do_update(
            index_elements=["telegram_user_id"],
            set_={"subject": row.subject, "linked_at": now},
        )
    )
    conn.execute(
        update(telegram_link_code)
        .where(telegram_link_code.c.code_sha256 == row.code_sha256)
        .values(used_at=now)
    )
    audit.record(
        conn,
        actor=audit.Actor("user", row.subject),
        action="telegram.identity.linked",
        entity_type="app_user",
        entity_id=row.subject,
        after={"telegram_user_id": telegram_user_id},
    )
    return str(row.subject)


def _subject_of(conn: Connection, telegram_user_id: int) -> str | None:
    return conn.execute(
        select(telegram_identity.c.subject).where(
            telegram_identity.c.telegram_user_id == telegram_user_id
        )
    ).scalar_one_or_none()


def apply_action(
    conn: Connection,
    *,
    token: str,
    telegram_user_id: int,
    environment: str,
    now: datetime,
) -> Outcome:
    """Validate and run one action in the caller's transaction; mark it used on success."""
    row = conn.execute(
        select(telegram_action)
        .where(telegram_action.c.token_sha256 == _digest(token))
        .with_for_update()
    ).first()
    if row is None:
        raise RefusedError("telegram.action_unknown", "Tombol ini tidak dikenal.")
    subject = _subject_of(conn, telegram_user_id)
    actor = (
        audit.Actor("user", subject)
        if subject
        else audit.Actor("system", f"telegram:{telegram_user_id}")
    )
    if row.used_at is not None:
        raise RefusedError(
            "telegram.action_used",
            "Tombol ini sudah dipakai.",
            actor=actor,
            action_id=row.id,
            entity_id=row.entity_id,
        )
    if row.expires_at <= now:
        raise RefusedError(
            "telegram.action_expired",
            "Tombol ini sudah kedaluwarsa.",
            actor=actor,
            action_id=row.id,
            entity_id=row.entity_id,
        )
    if row.environment != environment:
        raise RefusedError(
            "telegram.action_environment",
            "Tombol ini milik lingkungan lain.",
            actor=actor,
            action_id=row.id,
            entity_id=row.entity_id,
        )
    if subject is None:
        raise RefusedError(
            "telegram.identity_unlinked",
            "Akun Telegram ini belum ditautkan. Buat kode tautan di dashboard lalu kirim "
            "/link KODE.",
            actor=actor,
            action_id=row.id,
            entity_id=row.entity_id,
        )
    if not _active_owner(conn, subject):
        raise RefusedError(
            "telegram.identity_not_owner",
            "Akun ini tidak berwenang.",
            actor=actor,
            action_id=row.id,
            entity_id=row.entity_id,
        )
    if row.entity_type == "studio_task":
        current = conn.execute(
            text("SELECT attempts, status FROM studio_task WHERE task_id = :id"),
            {"id": row.entity_id},
        ).first()
        stale = current is None or current.status != "hold" or current.attempts != row.generation
        if stale:
            raise RefusedError(
                "telegram.action_stale",
                "Keadaan tugas sudah berubah; buka dashboard untuk melihat status terbaru.",
                actor=actor,
                action_id=row.id,
                entity_id=row.entity_id,
            )
        result = "studio.task.retried"
        retry_studio_task(conn, UUID(row.entity_id), reason=DEFER_LABEL, actor=actor)
    else:
        current = conn.execute(
            text("SELECT generation, state FROM task_instance WHERE id = :id"),
            {"id": row.entity_id},
        ).first()
        stale = current is None or current.state != "HOLD" or current.generation != row.generation
        if stale:
            raise RefusedError(
                "telegram.action_stale",
                "Keadaan tugas sudah berubah; buka dashboard untuk melihat status terbaru.",
                actor=actor,
                action_id=row.id,
                entity_id=row.entity_id,
            )
        result = "task.retried"
        control.retry_held_task(conn, UUID(row.entity_id), actor=actor, reason=DEFER_LABEL)
    conn.execute(
        update(telegram_action)
        .where(telegram_action.c.id == row.id)
        .values(used_at=now, used_by=subject, result_code=result)
    )
    audit.record(
        conn,
        actor=actor,
        action="telegram.action.used",
        entity_type="telegram_action",
        entity_id=row.id,
        before={
            "notification_id": row.notification_id,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "generation": row.generation,
        },
        after={"result": result},
        reason=DEFER_LABEL,
    )
    return Outcome(True, result, "Tugas dikirim ke antrean lagi.")


def _record_refusal(engine: Engine, exc: RefusedError, telegram_user_id: int) -> None:
    try:
        with engine.begin() as conn:
            subject = _subject_of(conn, telegram_user_id)
            actor = exc.actor or (
                audit.Actor("user", subject)
                if subject
                else audit.Actor("system", f"telegram:{telegram_user_id}")
            )
            audit.record(
                conn,
                actor=actor,
                action="telegram.action.refused",
                entity_type=exc.entity_type,
                entity_id=exc.entity_id or str(exc.action_id or "unknown"),
                reason_code=exc.code,
                after={"telegram_user_id": telegram_user_id},
            )
    except Exception:
        log.exception("telegram refusal audit failed")


def handle_action(
    engine: Engine,
    *,
    token: str,
    telegram_user_id: int,
    environment: str,
    now: datetime | None = None,
) -> Outcome:
    """Run one button tap atomically; a refusal is audited and never executes anything."""
    now = now or utcnow()
    try:
        with engine.begin() as conn:
            return apply_action(
                conn,
                token=token,
                telegram_user_id=telegram_user_id,
                environment=environment,
                now=now,
            )
    except RefusedError as exc:
        _record_refusal(engine, exc, telegram_user_id)
        return Outcome(False, exc.code, exc.text)
    except VideoEnginesError as exc:
        code = exc.code
        refusal = RefusedError(code, "Tindakan ditolak; keadaan sudah berubah.", entity_id=str(exc))
        _record_refusal(engine, refusal, telegram_user_id)
        return Outcome(False, code, refusal.text)


def handle_link(
    engine: Engine,
    *,
    code: str,
    telegram_user_id: int,
    now: datetime | None = None,
) -> Outcome:
    now = now or utcnow()
    try:
        with engine.begin() as conn:
            redeem_link(conn, code, telegram_user_id, now=now)
    except RefusedError as exc:
        _record_refusal(engine, exc, telegram_user_id)
        return Outcome(False, exc.code, exc.text)
    return Outcome(True, "telegram.identity.linked", LINKED_REPLY)


def _link_command(value: str) -> str | None:
    parts = value.strip().split(maxsplit=1)
    if not parts:
        return None
    command = parts[0].split("@", 1)[0]
    if command != "/link" or len(parts) != 2:
        return None
    return parts[1].strip() or None


def handle_update(
    engine: Engine,
    update: dict[str, Any],
    *,
    environment: str,
    chat_id: str,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Turn one Telegram update into Bot API calls; no network I/O here, so tests drive it."""
    now = now or utcnow()
    calls: list[dict[str, Any]] = []
    callback = update.get("callback_query")
    if isinstance(callback, dict):
        user_id = int(callback.get("from", {}).get("id", 0))
        message = callback.get("message") or {}
        answer: dict[str, Any] = {"callback_query_id": callback.get("id")}
        data = callback.get("data") or ""
        if str(message.get("chat", {}).get("id")) != str(chat_id):
            answer["text"] = "Chat ini tidak diizinkan."
        elif not data.startswith(telegram_actions.CALLBACK_PREFIX):
            answer["text"] = "Tombol ini tidak dikenal."
        else:
            outcome = handle_action(
                engine,
                token=data.removeprefix(telegram_actions.CALLBACK_PREFIX),
                telegram_user_id=user_id,
                environment=environment,
                now=now,
            )
            answer["text"] = outcome.text
        calls.append({"method": "answerCallbackQuery", "payload": answer})
        return calls
    message = update.get("message")
    if isinstance(message, dict) and str(message.get("chat", {}).get("id")) == str(chat_id):
        sender = int(message.get("from", {}).get("id", 0))
        text_value = message.get("text") or ""
        code = _link_command(text_value)
        if code is not None:
            outcome = handle_link(engine, code=code, telegram_user_id=sender, now=now)
            reply = outcome.text
        elif text_value.split("@", 1)[0].strip() == "/start":
            reply = (
                "Bot ini hanya menerima tombol dari notifikasi dan /link KODE dari dashboard. "
                "Tidak ada perintah lain yang dijalankan."
            )
        else:
            return calls
        calls.append(
            {
                "method": "sendMessage",
                "payload": {"chat_id": chat_id, "text": reply},
            }
        )
    return calls


def _telegram_config(state: Any) -> tuple[str | None, str | None, str]:
    """The bot token, owner chat and environment, with dashboard values laid over env."""
    with state.engine.connect() as conn:
        settings = notifications.resolved_settings(conn, state.notify_environment, state.vault)
    token = settings.telegram_bot_token.get_secret_value() if settings.telegram_bot_token else None
    return token, settings.telegram_chat_id, state.settings.environment


async def _call(
    client: httpx.AsyncClient, token: str, method: str, payload: dict[str, Any]
) -> None:
    try:
        response = await client.post(
            f"https://api.telegram.org/bot{token}/{method}",
            json=payload,
            timeout=httpx.Timeout(10.0, connect=10.0),
        )
        if response.status_code >= 400:
            log.warning(
                "Telegram %s failed", method, extra={"fields": {"status": response.status_code}}
            )
    except httpx.HTTPError:
        log.warning("Telegram %s failed", method)


async def run_telegram_loop(
    app: Any, stop: asyncio.Event, *, interval: float = 2.0, poll_timeout: int = 25
) -> None:
    """Poll Telegram getUpdates and handle callbacks and link codes; survives every error."""
    state = app.state
    offset: int | None = None
    async with httpx.AsyncClient() as client:
        while not stop.is_set():
            try:
                token, chat_id, environment = await asyncio.to_thread(_telegram_config, state)
            except Exception:
                log.exception("Telegram configuration read failed")
                token, chat_id, environment = None, None, ""
            if not token or not chat_id:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=UNCONFIGURED_SLEEP_SECONDS)
                except TimeoutError:
                    continue
                continue
            params: dict[str, Any] = {
                "timeout": poll_timeout,
                "allowed_updates": ["message", "callback_query"],
            }
            if offset is not None:
                params["offset"] = offset
            try:
                response = await client.post(
                    f"https://api.telegram.org/bot{token}/getUpdates",
                    json=params,
                    timeout=httpx.Timeout(poll_timeout + 10, connect=10.0),
                )
                if response.status_code == 409:
                    log.warning("Telegram getUpdates conflict; webhook may be set")
                    await asyncio.sleep(interval * 5)
                    continue
                if response.status_code >= 400:
                    log.warning(
                        "Telegram getUpdates failed",
                        extra={"fields": {"status": response.status_code}},
                    )
                    await asyncio.sleep(interval * 5)
                    continue
                updates = response.json().get("result", [])
            except Exception:
                log.warning("Telegram getUpdates failed", exc_info=True)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval * 5)
                except TimeoutError:
                    continue
                continue
            for update in updates:
                offset = int(update.get("update_id", 0)) + 1
                try:
                    calls = await asyncio.to_thread(
                        handle_update,
                        state.engine,
                        update,
                        environment=environment,
                        chat_id=chat_id,
                    )
                except Exception:
                    log.exception("Telegram update handling failed")
                    continue
                for call in calls:
                    await _call(client, token, call["method"], call["payload"])
            if not updates:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                except TimeoutError:
                    continue
