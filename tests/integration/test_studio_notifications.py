# ruff: noqa: F811  (the imported fixtures are used by name)
"""Telegram messages about Studio Videos: accepted, failed, published, schedules, and the test."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from execsupport import FakeWorker, at, settings, task_ids
from pydantic import SecretStr
from sqlalchemy import Engine, text
from test_dispatch_recovery import MemoryPublisher
from test_publishing import FakeAdapter, FakeStore, approved, run, store  # noqa: F401
from test_studio_handoff import (
    NARRATION,
    VIDEO,
    Flow,
    _sha,
    api,  # noqa: F401
    finish_develop,
    package_reports,
)
from test_studio_owner import PREFIX, flow, owner_post  # noqa: F401
from test_studio_schedule import WORKERS, connect_ai, install_workers, schedule

from ve_api.studio import queue
from ve_api.studio.schedule import fire_due, set_schedule
from ve_orchestrator import app_settings, digests, notifications, publishing
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.execution.reconcile import tick
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.publishing import Remote, UploadError
from ve_persistence import audit

pytestmark = pytest.mark.integration

FAR = datetime(2100, 1, 1, tzinfo=UTC)  # later than any row, whatever the clock says
BASE = "https://ve.lan"
LINK = f"{BASE}/#/studio/{VIDEO}"
TOKEN = "123456:SECRET-BOT-TOKEN"
CHAT = "987654321"
CFG = settings(timeouts_seconds={"echo": 3600})
CONFIG = notifications.NotificationSettings(dashboard_base_url=BASE)


class Capture:
    name = "telegram"

    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, text: str, payload: dict[str, Any]) -> None:
        self.sent.append(text)


def kinds(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return [r.kind for r in conn.execute(text("SELECT kind FROM notification ORDER BY id"))]


def payloads(engine: Engine, kind: str) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT payload FROM notification WHERE kind = :k ORDER BY id"), {"k": kind}
        )
        return [r.payload for r in rows]


def deliver(engine: Engine, config: notifications.NotificationSettings = CONFIG) -> list[str]:
    """One delivery cycle with a capturing sender; returns the messages of that cycle."""
    sender = Capture()
    with engine.begin() as conn:
        notifications.deliver_pending(conn, [sender], config, now=FAR)
    return sender.sent


def send_package(flow: Flow) -> None:
    """Develop, package, and send a Video to intake as the real routes do."""
    finish_develop(flow)
    claim = flow.claim("package")
    bundle = b"zip-bytes"
    script = json.dumps({"scenes": [{"id": "S1", "narration": NARRATION}]}).encode()
    flow.upload(claim, f"videos/{VIDEO}/package/render-bundle.zip", bundle)
    flow.upload(claim, f"videos/{VIDEO}/package/narration-script.json", script)
    files = [
        {
            "path": f"videos/{VIDEO}/package/render-bundle.zip",
            "sha256": _sha(bundle),
            "media_type": "application/zip",
        },
        {
            "path": f"videos/{VIDEO}/package/narration-script.json",
            "sha256": _sha(script),
            "media_type": "application/json",
        },
    ]
    done = flow.complete(claim, files, reports=package_reports())
    assert done.json()["video_status"] == "approved_for_handoff", done.text


# --- accepted ---------------------------------------------------------------------------------


def test_a_package_accepted_by_intake_is_told_once(flow: Flow) -> None:
    send_package(flow)
    assert kinds(flow.engine) == ["studio.video_accepted"]
    assert payloads(flow.engine, "studio.video_accepted") == [
        {"video_id": VIDEO, "package_revision": "1.1"}
    ]
    assert deliver(flow.engine) == [
        "\n".join(["Video diterima intake", f"Video: {VIDEO}", "Revisi paket: 1.1", LINK])
    ]
    assert deliver(flow.engine) == []  # the next cycle sends nothing
    with flow.engine.begin() as conn:  # the same revision again is a replay, not a message
        assert not notifications.enqueue_studio_accepted(conn, VIDEO, "1.1", now=utcnow())


# --- failed -----------------------------------------------------------------------------------


def add_task(engine: Engine, kind: str, attempts: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO studio_task (kind, max_attempts) VALUES (:k, :m)"),
            {"k": kind, "m": attempts},
        )


def claim(engine: Engine, now: datetime) -> queue.Claim:
    with engine.begin() as conn:
        found = queue.claim(conn, "r1", ["develop"], now)
    assert found is not None
    return found


def fail(engine: Engine, claimed: queue.Claim, failure_class: str, now: datetime) -> str:
    with engine.begin() as conn:
        attempt = queue.current_attempt(conn, claimed.attempt_id, claimed.generation)
        return queue.fail(
            conn,
            attempt,
            failure_class=failure_class,
            reason_code="runner.crash",
            detail="the session printed: SECRET-CONTENT",
            now=now,
        )


def test_a_task_that_fails_for_good_is_told_once_and_without_the_runners_text(
    engine: Engine,
) -> None:
    add_task(engine, "develop", 1)
    assert fail(engine, claim(engine, utcnow()), "fatal", utcnow()) == "hold"
    assert kinds(engine) == ["studio.video_failed"]
    (payload,) = payloads(engine, "studio.video_failed")
    assert payload["source"] == "task" and payload["reason_code"] == "runner.crash"
    assert "SECRET-CONTENT" not in json.dumps(payload)
    (message,) = deliver(engine)
    with engine.begin() as conn:
        later = utcnow() + timedelta(hours=2)
        assert notifications.remind_studio(conn, later, 3600) == 1
        assert notifications.remind_studio(conn, later, 3600) == 0
        conn.execute(text("UPDATE studio_task SET status='queued' WHERE status='hold'"))
        assert notifications.remind_studio(conn, later + timedelta(hours=1), 3600) == 0
    assert message.splitlines()[-1].startswith("ID notifikasi: ")
    assert message.splitlines()[:-1] == [
        "Tugas Studio tertahan",
        "Tahap: tugas develop",
        "Alasan: runner.crash",
        "Pemulihan: Buka Studio > Task hold tanpa Video, periksa alasan lalu pilih Coba lagi.",
        f"{BASE}/#/studio",
    ]
    assert deliver(engine) == []
    with engine.begin() as conn:  # the same HOLD reported twice is still one message
        task_id = conn.execute(text("SELECT task_id FROM studio_task")).scalar_one()
        assert not notifications.enqueue_studio_task_failed(
            conn,
            task_id=task_id,
            task_kind="develop",
            video_id=None,
            reason_code="runner.crash",
            attempts=1,
            now=utcnow(),
        )


def test_a_retryable_failure_is_silent_until_the_attempts_run_out(engine: Engine) -> None:
    add_task(engine, "develop", 2)
    now = utcnow()
    assert fail(engine, claim(engine, now), "retryable", now) == "queued"
    assert kinds(engine) == []  # it will be tried again; nothing to do yet
    later = now + timedelta(hours=1)
    assert fail(engine, claim(engine, later), "retryable", later) == "hold"
    (payload,) = payloads(engine, "studio.video_failed")
    assert payload["reason_code"] == "attempts_exhausted:runner.crash"


def test_a_lease_that_expires_on_the_last_attempt_is_told(engine: Engine) -> None:
    add_task(engine, "develop", 1)
    now = utcnow()
    claim(engine, now)
    with engine.begin() as conn:
        assert queue.expire_leases(conn, now + timedelta(hours=1)) == 1
        assert queue.expire_leases(conn, now + timedelta(hours=2)) == 0
    (payload,) = payloads(engine, "studio.video_failed")
    assert payload["reason_code"] == "attempts_exhausted:lease.expired"
    assert len(kinds(engine)) == 1


def test_a_video_held_by_the_pre_handoff_gate_is_told(flow: Flow) -> None:
    finish_develop(flow)
    flow.complete(flow.claim("package"), [], reports=package_reports("HOLD"))
    assert kinds(flow.engine) == ["studio.video_failed"]
    (message,) = deliver(flow.engine)
    assert message.splitlines()[:-1] == [
        "Video gagal",
        f"Video: {VIDEO}",
        "Tahap: gerbang sebelum diserahkan ke intake",
        "Alasan: gate.pre_handoff_failed",
        "Pemulihan: Buka tab Produksi, perbaiki berkas yang ditandai lalu susun paket ulang.",
        LINK,
    ]
    assert deliver(flow.engine) == []


def test_a_render_task_on_hold_is_one_video_failed_message_not_two(flow: Flow) -> None:
    send_package(flow)
    with flow.engine.connect() as conn:
        instance = conn.execute(text("SELECT workflow_instance_id FROM intake_record")).scalar_one()
    t0 = task_ids(flow.engine, instance)["t0"]
    worker = FakeWorker.register(flow.engine, CFG)
    with flow.engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(1))
    attempt = worker.current_attempt(t0)
    claimed = worker.claim(attempt.id, at(2))
    worker.start(attempt.id, claimed.generation, at(2))
    worker.fail(attempt.id, claimed.generation, at(3), "fatal", "input.invalid")
    assert kinds(flow.engine) == ["studio.video_accepted", "studio.video_failed"]
    (payload,) = payloads(flow.engine, "studio.video_failed")
    assert payload["source"] == "render" and payload["video_id"] == VIDEO
    sent = deliver(flow.engine)
    assert sent[1].splitlines()[:-1] == [
        "Video gagal",
        f"Video: {VIDEO}",
        "Tahap: render (t0)",
        "Alasan: input.invalid",
        "Pemulihan: Buka tab Produksi, periksa kegagalan render lalu coba lagi.",
        LINK,
    ]
    assert deliver(flow.engine) == []


# --- published --------------------------------------------------------------------------------


def add_preset(engine: Engine, key: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_preset (preset_key, title, brand_id, format, defaults, "
                "source_sha) VALUES (:k, 'P', 'science', 'short', '{}'::jsonb, 'x')"
            ),
            {"k": key},
        )


def make_studio_video(engine: Engine, video_id: str) -> None:
    """The intake helper of test_publishing names its package ``PH-X-001``; make it a Studio Video."""
    add_preset(engine, "p")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_family (family_id, family_slug, title) VALUES ('fam_1', 's', 'T')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
                "preset_key, mode) VALUES (:v, 'fam_1', 'id-ID', 'short', 'std', 'p', 'automatic')"
            ),
            {"v": video_id},
        )


def test_a_studio_video_that_is_published_is_told_once(engine: Engine, store: FakeStore) -> None:
    approved(engine, package={"title": "Api lilin", "brand_id": "science"})
    make_studio_video(engine, "PH-X-001")
    adapter = FakeAdapter(Remote("vid1", "https://www.youtube.com/watch?v=vid1"))
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    assert run(engine, adapter, store, now) == 1
    assert kinds(engine) == ["studio.video_published"]
    with engine.connect() as conn:
        updated = conn.scalar(text("SELECT updated_at FROM publication_attempt"))
        report = digests.summary(
            conn,
            updated - timedelta(days=1),
            updated + timedelta(seconds=1),
            app_settings.NOTIFY_DEFAULTS,
            False,
        )
        assert "Publikasi diperbarui: 1 berhasil" in report
    (message,) = deliver(engine)
    assert message.splitlines() == [
        "Video terbit",
        "Video: PH-X-001",
        "Judul: Api lilin",
        "Tujuan: youtube-science",
        "https://www.youtube.com/watch?v=vid1",
        f"{BASE}/#/studio/PH-X-001",
    ]
    assert run(engine, adapter, store, now + timedelta(hours=1)) == 0
    with engine.begin() as conn:  # asking again for the same publication adds no message
        publication_id = conn.execute(
            text("SELECT publication_id FROM publication_attempt")
        ).scalar_one()
        assert not notifications.enqueue_studio_published(conn, publication_id, now=utcnow())
    assert deliver(engine) == []


def test_an_upload_the_owner_confirms_by_hand_is_told_once_too(
    engine: Engine, store: FakeStore
) -> None:
    approved(engine, package={"title": "Api lilin", "brand_id": "science"})
    make_studio_video(engine, "PH-X-001")
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    run(engine, FakeAdapter(UploadError("publish.upload_interrupted")), store, now)
    assert "studio.video_published" not in kinds(engine)  # uncertain is not published
    with engine.begin() as conn:
        publication_id = conn.execute(
            text("SELECT publication_id FROM publication_attempt")
        ).scalar_one()
        publishing.resolve(
            conn,
            publication_id,
            uploaded=True,
            remote_id="yt-9",
            actor=audit.Actor("user", "owner"),
            reason="found it",
        )
        with pytest.raises(ConflictError):  # a second answer is refused, so no second message
            publishing.resolve(
                conn,
                publication_id,
                uploaded=True,
                remote_id="yt-9",
                actor=audit.Actor("user", "owner"),
                reason="again",
            )
    assert kinds(engine).count("studio.video_published") == 1


def test_a_video_that_is_not_a_studio_video_is_not_announced(
    engine: Engine, store: FakeStore
) -> None:
    approved(engine, package={"title": "Git video", "brand_id": "science"})
    run(engine, FakeAdapter(Remote("vid2", "https://www.youtube.com/watch?v=vid2")), store)
    assert "studio.video_published" not in kinds(engine)


# --- schedules --------------------------------------------------------------------------------


def test_a_schedule_that_fires_is_told_once_per_slot(flow: Flow) -> None:
    schedule(flow)
    flow.claim("discover")
    assert kinds(flow.engine) == ["studio.schedule_ran"]
    (payload,) = payloads(flow.engine, "studio.schedule_ran")
    assert payload["schedule_key"] == "daily" and payload["shadow"] is False
    (message,) = deliver(flow.engine)
    lines = message.splitlines()
    assert lines[:2] == ["Jadwal berjalan", "Jadwal: daily"]
    assert lines[2].startswith("Slot: ") and lines[2].endswith(" WIB")
    assert lines[3:] == [
        "Preset: science-short, mode automatic",
        "Tugas pencarian topik masuk antrean.",
        f"{BASE}/#/studio",
    ]
    with flow.engine.begin() as conn:
        fire_due(conn, utcnow())  # not due again: nothing new
        assert not notifications.enqueue_schedule_ran(
            conn, {k: payload[k] for k in payload if k != "slot"}, payload["slot"], now=utcnow()
        )
    assert deliver(flow.engine) == []


def late_schedule(engine: Engine, minutes_late: int, *, active: bool = True) -> None:
    with engine.connect() as conn:
        known = conn.execute(text("SELECT count(*) FROM studio_preset")).scalar_one()
    if not known:
        add_preset(engine, "science-short")
    with engine.begin() as conn:
        set_schedule(
            conn,
            key="daily",
            expression="0 3 * * *",
            preset_key="science-short",
            mode="automatic",
            shadow=False,
            active=active,
            now=utcnow(),
        )
        conn.execute(
            text("UPDATE studio_schedule SET next_fire_at = :n"),
            {"n": utcnow() - timedelta(minutes=minutes_late)},
        )


def missed(engine: Engine, config: notifications.NotificationSettings = CONFIG) -> int:
    with engine.begin() as conn:
        return notifications.enqueue_missed_schedules(conn, config, now=utcnow())


def test_a_schedule_nobody_claimed_is_told_missed_once_and_only_after_the_threshold(
    engine: Engine,
) -> None:
    late_schedule(engine, 10)
    assert missed(engine) == 0  # within the 30 minutes
    late_schedule(engine, 45)
    assert missed(engine) == 1
    assert missed(engine) == 0  # the same slot is the same message
    (message,) = deliver(engine)
    lines = message.splitlines()
    assert lines[0:2] == ["Jadwal terlewat", "Jadwal: daily"]
    assert lines[2].startswith("Seharusnya berjalan: ") and "(45 menit lalu)" in lines[2]
    assert lines[3:] == [
        "Belum ada runner Studio yang mengambil tugas, jadi jadwal belum menembak.",
        f"{BASE}/#/studio",
    ]
    assert deliver(engine) == []


def test_the_threshold_is_configurable_and_an_inactive_schedule_is_ignored(engine: Engine) -> None:
    late_schedule(engine, 10)
    assert missed(engine, notifications.NotificationSettings(schedule_missed_minutes=5)) == 1
    late_schedule(engine, 600, active=False)
    assert missed(engine) == 0


def test_a_claim_that_fires_the_schedule_ends_the_missed_state(flow: Flow) -> None:
    # A daily cron created yesterday can be only minutes late just after 03:00 WIB.
    install_workers(flow, *WORKERS)
    connect_ai(flow)
    late_schedule(flow.engine, 45)
    assert missed(flow.engine) == 1
    flow.claim("discover")
    assert missed(flow.engine) == 0  # fired and moved on to the next occurrence
    assert kinds(flow.engine) == ["studio.schedule_missed", "studio.schedule_ran"]


def test_the_scheduler_pass_checks_for_missed_schedules(engine: Engine) -> None:
    late_schedule(engine, 90)
    first = tick(engine, MemoryPublisher(), [], CONFIG, CFG)
    assert first["schedules_checked"] == 1
    assert first["ready_checked"] == 0  # the ready-to-publish check runs in the same pass
    assert tick(engine, MemoryPublisher(), [], CONFIG, CFG)["schedules_checked"] == 0
    assert kinds(engine) == ["studio.schedule_missed"]


# --- the test message -------------------------------------------------------------------------


def use_telegram(flow: Flow, handler: Any) -> None:
    app = flow.api.app  # type: ignore[attr-defined]
    app.state.notify_environment = notifications.NotificationSettings(
        telegram_bot_token=SecretStr(TOKEN),
        telegram_chat_id=CHAT,
        dashboard_base_url=BASE,
    )
    app.state.http_factory = lambda: httpx.Client(transport=httpx.MockTransport(handler))


def test_the_test_message_goes_through_the_senders_and_is_audited(flow: Flow) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    use_telegram(flow, handler)
    done = flow.api.post(
        "/v1/owner/notifications/test",
        headers={"Origin": "https://lan.internal:8443", "X-CSRF-Token": "owner-csrf"},
    )
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["outcome"], body["channels"], body["error_code"]) == ("sent", ["telegram"], None)
    assert kinds(flow.engine) == ["notify.test"]
    assert flow.one("SELECT sent_at IS NOT NULL FROM notification") is True
    (request,) = seen
    sent = json.loads(request.content)
    assert sent["chat_id"] == CHAT
    assert sent["text"].splitlines() == [
        "Pesan uji dari Video Engines",
        "Kalau pesan ini sampai, saluran notifikasi bekerja.",
        BASE,
    ]
    audit_row = flow.one("SELECT after FROM audit_event WHERE action = 'notification.test'")
    assert audit_row == {"outcome": "sent", "channels": ["telegram"], "error_code": None}
    # Neither the bot token nor the chat id is in what we stored or said.
    with flow.engine.connect() as conn:
        stored = json.dumps(
            [
                [dict(r._mapping) for r in conn.execute(text(sql))]
                for sql in ("SELECT * FROM audit_event", "SELECT * FROM notification")
            ],
            default=str,
        )
    assert TOKEN not in stored and CHAT not in stored
    assert TOKEN not in done.text and CHAT not in done.text and CHAT not in sent["text"]


def test_a_refused_test_message_says_why_and_is_not_sent_again_later(flow: Flow) -> None:
    use_telegram(flow, lambda request: httpx.Response(401))
    done = flow.api.post(
        "/v1/owner/notifications/test",
        headers={"Origin": "https://lan.internal:8443", "X-CSRF-Token": "owner-csrf"},
    )
    assert done.status_code == 200
    assert done.json()["outcome"] == "failed"
    assert done.json()["error_code"] == "telegram.http_401"
    assert deliver(flow.engine) == []  # the orchestrator does not deliver a stale "test" later


def test_without_a_channel_there_is_nothing_to_test_and_nothing_is_left_pending(
    flow: Flow,
) -> None:
    flow.api.app.state.notify_environment = notifications.NotificationSettings()  # type: ignore[attr-defined]
    done = flow.api.post(
        "/v1/owner/notifications/test",
        headers={"Origin": "https://lan.internal:8443", "X-CSRF-Token": "owner-csrf"},
    )
    assert done.json() == {
        "outcome": "no_channel",
        "channels": [],
        "notification_id": None,
        "error_code": None,
    }
    assert kinds(flow.engine) == []


def test_the_test_message_needs_the_owner_session_and_the_csrf_token(flow: Flow) -> None:
    use_telegram(flow, lambda request: httpx.Response(200))
    no_csrf = flow.api.post(
        "/v1/owner/notifications/test", headers={"Origin": "https://lan.internal:8443"}
    )
    assert no_csrf.status_code in (401, 403)
    flow.api.cookies.clear()
    anonymous = flow.api.post(
        "/v1/owner/notifications/test",
        headers={"Origin": "https://lan.internal:8443", "X-CSRF-Token": "owner-csrf"},
    )
    assert anonymous.status_code in (401, 403)
    assert kinds(flow.engine) == []


def test_no_studio_message_carries_a_secret(flow: Flow) -> None:
    """The messages of every kind, built from real rows, hold no token and no chat id."""
    send_package(flow)
    schedule(flow)
    flow.claim("discover")
    late_schedule(flow.engine, 90)
    missed(flow.engine)
    sent = deliver(flow.engine)
    assert len(sent) == 3
    assert not any(TOKEN in m or CHAT in m for m in sent)
