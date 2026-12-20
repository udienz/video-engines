"""Telegram one-tap control: linking, scoped buttons, replay and refusal (APO-02)."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from execsupport import OWNER, task
from pydantic import SecretStr
from sqlalchemy import Engine, text
from test_dispatch_recovery import MemoryPublisher
from test_notifications import CFG as EXECUTION
from test_notifications import hold_one

from ve_api import telegram_control
from ve_orchestrator import app_settings, notifications
from ve_orchestrator.execution.reconcile import tick
from ve_orchestrator.execution.transitions import utcnow

pytestmark = pytest.mark.integration

CHAT = "987654321"
BOT = "555"
TOKEN = "123456:SECRET-BOT-TOKEN"
SUBJECT = "owner-sub"
CFG = notifications.NotificationSettings(telegram_chat_id=CHAT)


def owner(engine: Engine, subject: str = SUBJECT) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app_user (subject, kind, issuer, display_name, role, status) "
                "VALUES (:s, 'oidc', 'https://issuer.test', 'Owner', 'owner', 'active')"
            ),
            {"s": subject},
        )


def update_message(text: str, sender: int = int(BOT)) -> dict[str, Any]:
    return {
        "update_id": 1,
        "message": {"chat": {"id": int(CHAT)}, "from": {"id": sender}, "text": text},
    }


def callback(data: str, sender: int = int(BOT)) -> dict[str, Any]:
    return {
        "update_id": 2,
        "callback_query": {
            "id": "cb-1",
            "from": {"id": sender},
            "data": data,
            "message": {"chat": {"id": int(CHAT)}},
        },
    }


def link(engine: Engine, code: str, sender: int = int(BOT), now: Any = None) -> Any:
    return telegram_control.handle_link(
        engine, code=code, telegram_user_id=sender, now=now or utcnow()
    )


def link_code(engine: Engine) -> str:
    owner(engine)
    with engine.begin() as conn:
        code, _ = telegram_control.create_link_code(conn, SUBJECT, now=utcnow())
    return code


def tap(engine: Engine, data: str, *, sender: int = int(BOT), environment: str = "dev") -> Any:
    calls = telegram_control.handle_update(
        engine,
        callback(data),
        environment=environment,
        chat_id=CHAT,
        now=utcnow(),
    )
    return calls[0]["payload"]["text"]


def button(engine: Engine) -> str:
    """Deliver the pending HOLD notification through the real Telegram sender."""
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    sender = notifications.TelegramSender(
        TOKEN, CHAT, httpx.Client(transport=httpx.MockTransport(handler))
    )
    with engine.begin() as conn:
        assert (
            notifications.deliver_pending(conn, [sender], CFG, now=utcnow() + timedelta(hours=1))
            == 1
        )
    return bodies[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]


def test_a_link_code_is_single_use(engine: Engine) -> None:
    code = link_code(engine)
    sent = telegram_control.handle_update(
        engine, update_message(f"/link {code}"), environment="dev", chat_id=CHAT
    )
    assert sent[0]["payload"]["text"] == telegram_control.LINKED_REPLY
    with engine.connect() as conn:
        assert telegram_control.links(conn, SUBJECT) == [int(BOT)]
    again = link(engine, code)
    assert not again.ok and again.code == "telegram.link_invalid"


def test_a_link_code_expires(engine: Engine) -> None:
    code = link_code(engine)
    expired = link(engine, code, now=utcnow() + telegram_control.LINK_TTL + timedelta(seconds=1))
    assert not expired.ok and expired.code == "telegram.link_invalid"


def test_a_button_retries_the_held_task_once(engine: Engine) -> None:
    code = link_code(engine)
    assert link(engine, code).ok
    _, task_id = hold_one(engine)
    data = button(engine)
    assert data.startswith(telegram_control.telegram_actions.CALLBACK_PREFIX)
    assert tap(engine, data) == "Tugas dikirim ke antrean lagi."
    assert task(engine, task_id).state == "READY"
    replay = tap(engine, data)
    assert replay == "Tombol ini sudah dipakai."
    with engine.connect() as conn:
        actions = list(
            conn.execute(
                text(
                    "SELECT action FROM audit_event WHERE action LIKE 'telegram.action.%' ORDER BY id"
                )
            ).scalars()
        )
    assert actions == ["telegram.action.used", "telegram.action.refused"]


def test_an_unlinked_user_cannot_tap(engine: Engine) -> None:
    _, _ = hold_one(engine)
    data = button(engine)
    assert "belum ditautkan" in tap(engine, data, sender=999)
    assert (
        telegram_control.handle_action(
            engine,
            token=data.removeprefix(telegram_control.telegram_actions.CALLBACK_PREFIX),
            telegram_user_id=999,
            environment="dev",
        ).code
        == "telegram.identity_unlinked"
    )


def test_a_button_from_another_environment_is_refused(engine: Engine) -> None:
    code = link_code(engine)
    assert link(engine, code).ok
    _, _ = hold_one(engine)
    data = button(engine)
    assert tap(engine, data, environment="preprod") == "Tombol ini milik lingkungan lain."


def test_an_expired_button_is_refused(engine: Engine) -> None:
    code = link_code(engine)
    assert link(engine, code).ok
    _, _ = hold_one(engine)
    data = button(engine)
    outcome = telegram_control.handle_action(
        engine,
        token=data.removeprefix(telegram_control.telegram_actions.CALLBACK_PREFIX),
        telegram_user_id=int(BOT),
        environment="dev",
        now=utcnow()
        + timedelta(hours=1)
        + telegram_control.telegram_actions.ACTION_TTL
        + timedelta(seconds=1),
    )
    assert not outcome.ok and outcome.code == "telegram.action_expired"


def test_only_the_owner_chat_is_answered(engine: Engine) -> None:
    update = update_message("/start")
    update["message"]["chat"]["id"] = 1
    assert telegram_control.handle_update(engine, update, environment="dev", chat_id=CHAT) == []


@pytest.mark.asyncio
async def test_preprod_scheduler_and_poller_with_isolated_bot(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise both sides of the Bot API without a network transport or live credentials."""
    token = "950005:APO05-PREPROD-FIXTURE"
    cfg = notifications.NotificationSettings(
        environment="preprod", telegram_chat_id=CHAT, telegram_bot_token=SecretStr(token)
    )
    app = SimpleNamespace(
        state=SimpleNamespace(engine=engine, notify_environment=cfg, vault=None, settings=cfg)
    )
    code = link_code(engine)
    _, task_id = hold_one(engine)
    now = utcnow() + timedelta(minutes=1)
    with engine.begin() as conn:
        app_settings.put(conn, "notify.daily", "true", actor=OWNER)
        app_settings.put(conn, "notify.daily_at", "00:00", actor=OWNER)
    messages = []
    updates = [update_message(f"/link {code}")]
    stop = asyncio.Event()

    def bot(request: httpx.Request) -> httpx.Response:
        assert request.url.path.startswith(f"/bot{token}/")
        method = request.url.path.split("/")[-1]
        if method == "getUpdates":
            stop.set()
            return httpx.Response(200, json={"ok": True, "result": updates})
        body = json.loads(request.content)
        if method == "sendMessage":
            assert body["chat_id"] == CHAT
        messages.append(body)
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(bot)
    with httpx.Client(transport=transport) as client:
        senders = notifications.senders_from_settings(cfg, client)
        assert tick(engine, MemoryPublisher(), senders, cfg, EXECUTION, now=now)["notified"] == 2
        assert tick(engine, MemoryPublisher(), senders, cfg, EXECUTION, now=now)["notified"] == 0
    assert "Produksi harian" in messages[1]["text"]
    data = messages[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    updates.append(callback(data))
    stub = httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(httpx, "AsyncClient", lambda: stub)
    await asyncio.wait_for(telegram_control.run_telegram_loop(app, stop), timeout=5)
    assert messages[-1]["text"] == "Tugas dikirim ke antrean lagi."
    assert task(engine, task_id).state == "READY"
