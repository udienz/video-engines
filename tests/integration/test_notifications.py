"""HOLD notifications: written with the transition, delivered later, never lost (issue #69)."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from execsupport import (
    OWNER,
    FakeWorker,
    at,
    chain_definition,
    publish,
    settings,
    start_instance,
    task,
    task_ids,
)
from pydantic import SecretStr
from sqlalchemy import Engine, select

from ve_orchestrator import notifications
from ve_orchestrator.execution.control import retry_held_task
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.execution.reconcile import reconcile
from ve_persistence.schema import notification

pytestmark = pytest.mark.integration

CFG = settings(timeouts_seconds={"echo": 3600})
HALF = lambda: 0.5  # noqa: E731
TOKEN = "123456:SECRET-BOT-TOKEN"


def hold_one(engine: Engine, start: float = 1.0, key: str = "one") -> tuple[FakeWorker, UUID]:
    """A task that fails fatally and lands on HOLD."""
    publish(engine, key, chain_definition(1, with_artifacts=False))
    worker = FakeWorker.register(engine, CFG)
    t0 = task_ids(engine, start_instance(engine, key))["t0"]
    with engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(start))
    attempt = worker.current_attempt(t0)
    claimed = worker.claim(attempt.id, at(start + 1))
    worker.start(attempt.id, claimed.generation, at(start + 1))
    worker.fail(attempt.id, claimed.generation, at(start + 2), "fatal", "input.invalid")
    return worker, t0


def rows(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(notification).order_by(notification.c.id)))


def deliver(
    engine: Engine, senders: list[Any], cfg: notifications.NotificationSettings, now: Any
) -> int:
    with engine.begin() as conn:
        return notifications.deliver_pending(conn, senders, cfg, now=now)


def client(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_hold_writes_one_notification_in_the_same_transaction(engine: Engine) -> None:
    _, t0 = hold_one(engine)
    (row,) = rows(engine)
    assert row.kind == "task.hold" and row.sent_at is None and row.attempts == 0
    assert row.payload == {
        "workflow_key": "one",
        "workflow_instance_id": str(task(engine, t0).workflow_instance_id),
        "task_id": str(t0),
        "node_id": "t0",
        "reason_code": "input.invalid",
    }


def test_a_rolled_back_hold_leaves_no_notification(engine: Engine) -> None:
    from ve_orchestrator.execution.attempts import fail

    publish(engine, "one", chain_definition(1, with_artifacts=False))
    worker = FakeWorker.register(engine, CFG)
    t0 = task_ids(engine, start_instance(engine, "one"))["t0"]
    with engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(1))
    attempt = worker.current_attempt(t0)
    worker.claim(attempt.id, at(2))
    worker.start(attempt.id, 1, at(2))
    with pytest.raises(RuntimeError), engine.begin() as conn:
        fail(conn, attempt.id, worker.id, 1, CFG, failure_class="fatal", reason_code="x", now=at(3))
        raise RuntimeError("crash before commit")
    assert task(engine, t0).state == "RUNNING"
    assert rows(engine) == []


def test_each_hold_episode_notifies_once_and_a_reminder_follows_once(engine: Engine) -> None:
    worker, t0 = hold_one(engine)
    reconcile(engine, CFG, now=at(100), rng=HALF)
    assert len(rows(engine)) == 1  # not due yet
    assert reconcile(engine, CFG, now=at(2 + 86400 + 1), rng=HALF)["hold_reminder"] == 1
    assert reconcile(engine, CFG, now=at(2 + 86400 + 60), rng=HALF).get("hold_reminder", 0) == 0
    first, reminder = rows(engine)
    assert (first.kind, reminder.kind) == ("task.hold", "task.hold_reminder")

    # A new HOLD episode is a new notification.
    base = 86400 + 100
    with engine.begin() as conn:
        retry_held_task(conn, t0, actor=OWNER, reason="fixed", now=at(base))
    worker.beat(at(base + 1))
    with engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(base + 1))
    attempt = worker.current_attempt(t0)
    claimed = worker.claim(attempt.id, at(base + 2))
    worker.start(attempt.id, claimed.generation, at(base + 2))
    worker.fail(attempt.id, claimed.generation, at(base + 3), "fatal", "input.invalid")
    assert [r.kind for r in rows(engine)] == ["task.hold", "task.hold_reminder", "task.hold"]


def test_webhook_and_telegram_senders_carry_ids_and_a_link_but_no_secrets(engine: Engine) -> None:
    _, t0 = hold_one(engine)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    cfg = notifications.NotificationSettings(
        webhook_url=SecretStr("https://hooks.example/v1/abc"),
        telegram_bot_token=SecretStr(TOKEN),
        telegram_chat_id="42",
        dashboard_base_url="https://ve.lan/",
    )
    senders = notifications.senders_from_settings(cfg, client(handler))
    assert [s.name for s in senders] == ["webhook", "telegram"]
    assert deliver(engine, senders, cfg, at(3)) == 1
    webhook, telegram = seen
    assert str(webhook.url) == "https://hooks.example/v1/abc"
    text = json.loads(webhook.content)["text"]
    assert text.splitlines() == [
        "Task on HOLD",
        "Workflow: one",
        f"Task: {t0} (t0)",
        "Reason: input.invalid",
        f"https://ve.lan/tasks/{t0}",
    ]
    assert str(telegram.url) == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    body = json.loads(telegram.content)
    assert body["chat_id"] == "42" and body["text"] == text
    button = body["reply_markup"]["inline_keyboard"][0][0]
    assert button["text"] == "Coba lagi"
    assert button["callback_data"].startswith("tg1:")
    assert TOKEN not in text and TOKEN not in json.dumps(body)
    assert rows(engine)[0].sent_at == at(3)
    assert deliver(engine, senders, cfg, at(4)) == 0  # delivered once


def test_a_rate_limited_sender_decides_when_the_next_attempt_happens(engine: Engine) -> None:
    """Telegram answers 429 with ``retry_after``; retrying sooner only burns attempts."""
    hold_one(engine)
    cfg = notifications.NotificationSettings(
        webhook_url=SecretStr("https://hooks.example/x"), max_attempts=3
    )
    limited = httpx.Response(429, json={"parameters": {"retry_after": 120}})
    senders = notifications.senders_from_settings(cfg, client(lambda r: limited))
    assert deliver(engine, senders, cfg, at(10)) == 0
    (row,) = rows(engine)
    assert row.last_error_code == "webhook.rate_limited"
    assert row.next_attempt_at == at(10) + timedelta(seconds=120)  # the sender's own wait


@pytest.mark.parametrize(
    ("kind", "fields", "action"),
    [
        ("studio.video_failed", {"source": "task", "task_kind": "develop"}, "Coba lagi"),
        ("studio.destination_pending", {"package_revision": "1.1"}, "Pengaturan > Publikasi"),
        ("studio.ready_to_publish", {"title": "Review"}, "tab Terbit"),
    ],
)
def test_studio_telegram_retry_keeps_one_reference_and_action(
    engine: Engine, kind: str, fields: dict[str, str], action: str
) -> None:
    payload = {
        "video_id": None if "source" in fields else "fixture",
        "reason_code": "test",
        **fields,
    }
    with engine.begin() as conn:
        assert notifications._insert(conn, kind, "same-event", payload, at(1))
        assert not notifications._insert(conn, kind, "same-event", payload, at(1))
    cfg = notifications.NotificationSettings(
        telegram_bot_token=SecretStr(TOKEN), telegram_chat_id="42", retry_cap_seconds=60
    )
    sent: list[str] = []

    def telegram(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["chat_id"] == "42"
        sent.append(body["text"])
        if len(sent) == 1:
            return httpx.Response(429, json={"parameters": {"retry_after": 120}})
        return httpx.Response(200, json={"ok": True})

    senders = notifications.senders_from_settings(cfg, client(telegram))
    assert deliver(engine, senders, cfg, at(10)) == 0
    (pending,) = rows(engine)
    assert pending.last_error_code == "telegram.rate_limited"
    assert pending.next_attempt_at == at(10) + timedelta(seconds=120)
    assert deliver(engine, senders, cfg, at(129)) == 0
    assert deliver(engine, senders, cfg, at(130)) == 1
    assert deliver(engine, senders, cfg, at(131)) == 0
    assert len(sent) == 2 and sent[0] == sent[1]
    assert action in sent[0] and f"ID notifikasi: {pending.id}" in sent[0]
    assert TOKEN not in sent[0]
    (done,) = rows(engine)
    assert done.sent_at == at(130) and done.last_error_code is None


def test_a_failed_delivery_is_retried_with_backoff_and_stops_after_the_limit(
    engine: Engine,
) -> None:
    hold_one(engine)
    calls: list[int] = []

    def failing(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(500)

    cfg = notifications.NotificationSettings(
        webhook_url=SecretStr("https://hooks.example/x"), max_attempts=3
    )
    senders = notifications.senders_from_settings(cfg, client(failing))
    assert deliver(engine, senders, cfg, at(10)) == 0
    (row,) = rows(engine)
    assert (row.attempts, row.last_error_code, row.sent_at) == (1, "webhook.http_500", None)
    assert row.next_attempt_at == at(10) + timedelta(seconds=30)
    assert deliver(engine, senders, cfg, at(20)) == 0 and len(calls) == 1  # not due yet
    deliver(engine, senders, cfg, at(41))
    assert rows(engine)[0].next_attempt_at == at(41) + timedelta(seconds=60)  # backoff doubles
    deliver(engine, senders, cfg, at(200))
    assert len(calls) == 3
    deliver(engine, senders, cfg, at(10_000))
    assert len(calls) == 3  # three attempts is the limit
    still = rows(engine)[0]
    assert (
        still.sent_at is None and still.last_error_code == "webhook.http_500"
    )  # visible, not lost

    ok = notifications.senders_from_settings(cfg, client(lambda r: httpx.Response(200)))
    with engine.begin() as conn:  # an operator who fixed the webhook can reset the counter
        conn.execute(notification.update().values(attempts=0))
    assert deliver(engine, ok, cfg, at(10_001)) == 1


def test_with_no_channel_configured_rows_stay_pending_and_nothing_breaks(engine: Engine) -> None:
    hold_one(engine)
    cfg = notifications.NotificationSettings()
    assert notifications.senders_from_settings(cfg, client(lambda r: httpx.Response(200))) == []
    assert deliver(engine, [], cfg, at(5)) == 0
    (row,) = rows(engine)
    assert (row.sent_at, row.attempts) == (None, 0)


def test_telegram_needs_both_a_token_and_a_chat() -> None:
    http = client(lambda r: httpx.Response(200))
    only_token = notifications.NotificationSettings(telegram_bot_token=SecretStr(TOKEN))
    assert notifications.senders_from_settings(only_token, http) == []
    only_chat = notifications.NotificationSettings(telegram_chat_id="42")
    assert notifications.senders_from_settings(only_chat, http) == []


def test_the_message_has_no_media_names_or_content_and_omits_the_link_without_a_base_url() -> None:
    payload = {"workflow_key": "wf", "task_id": "t", "node_id": "n", "reason_code": None}
    message = notifications.format_message(notifications.KIND_HOLD, payload, None)
    assert message.splitlines() == [
        "Task on HOLD",
        "Workflow: wf",
        "Task: t (n)",
        "Reason: unknown",
    ]
    reminder = notifications.format_message(notifications.KIND_REMINDER, payload, "https://x/")
    assert reminder.startswith("Task still on HOLD") and reminder.endswith("https://x/tasks/t")
