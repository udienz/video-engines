"""HOLD and Studio notifications (decision: docs/decisions/mvp-hold-notifications.md).

A notification row is written in the same transaction as the event, so it cannot be lost and is
auditable. Senders deliver pending rows later. With no sender configured the rows simply stay
pending.

A message carries ids, a reason code, and a dashboard link. It never carries media names or
content. Messages about Studio Videos (accepted, failed, published, schedules) are in Indonesian;
the older ones are in English.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import SettingsConfigDict
from sqlalchemy import Connection, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ve_orchestrator import app_settings, credentials, digests, protection_rules, telegram_actions
from ve_orchestrator.current_tasks import SUPERSEDED_SQL
from ve_orchestrator.metrics import NOTIFICATION_FAILURES
from ve_orchestrator.vault import Vault, VaultOpenError
from ve_persistence.schema import notification
from ve_shared.config import CommonSettings, Environment

log = logging.getLogger(__name__)

KIND_HOLD = "task.hold"
KIND_REMINDER = "task.hold_reminder"
KIND_PUBLICATION_FAILED = "publication.failed"
KIND_THUMBNAIL_FAILED = "publication.thumbnail_failed"
KIND_FOOTAGE_CREDENTIAL = "footage.credential_missing"
KIND_STUDIO_COST_LIMIT = "studio.cost_limit"
KIND_STUDIO_ACCEPTED = "studio.video_accepted"
KIND_STUDIO_FAILED = "studio.video_failed"
KIND_STUDIO_DESTINATION = "studio.destination_pending"
KIND_STUDIO_PUBLISHED = "studio.video_published"
KIND_STUDIO_READY = "studio.ready_to_publish"
KIND_SCHEDULE_RAN = "studio.schedule_ran"
KIND_SCHEDULE_MISSED = "studio.schedule_missed"
KIND_RESTORED = "task.capability_restored"
KIND_ACCOUNT_RECONNECT = "publishing.account_reconnect"
KIND_ACCOUNT_RECOVERED = "publishing.account_recovered"
KIND_TIKTOK_DRAFT = "publication.tiktok_draft_sent"
# How long before a shared account's token ends the owner is asked to connect it again.
RECONNECT_LEAD = timedelta(days=7)  # a default, not confirmed
# A task held because the worker that claimed it cannot draw its bundle. The reason names what a
# worker needs to draw it, so the hold ends as soon as one offers that capability again: the same
# package then runs on the worker that can, instead of waiting for a person to notice.
CAPABILITY_HOLDS = {
    # A 3D bundle met a renderer without 3D, and an animation or chase bundle met one without
    # animation: each waits for the capability its shots name.
    "render.three_d_worker_required": "media.render.3d",
    "render.animation_story_required": "media.render.3d",
    "render.three_d_required": "media.render.animation",
}
CATEGORIES = {
    KIND_FOOTAGE_CREDENTIAL: "critical",
    KIND_STUDIO_COST_LIMIT: "critical",
    KIND_SCHEDULE_MISSED: "critical",
    KIND_RESTORED: "critical",
    KIND_REMINDER: "action",
    KIND_ACCOUNT_RECONNECT: "action",
    KIND_ACCOUNT_RECOVERED: "action",
    KIND_STUDIO_READY: "action",
    KIND_STUDIO_DESTINATION: "action",
    KIND_HOLD: "failure",
    KIND_STUDIO_FAILED: "failure",
    KIND_PUBLICATION_FAILED: "publication",
    KIND_THUMBNAIL_FAILED: "publication",
    KIND_TIKTOK_DRAFT: "publication",
    KIND_STUDIO_PUBLISHED: "publication",
}
KIND_TEST = "notify.test"
SEND_TIMEOUT_SECONDS = 10.0
SCHEDULE_ZONE = ZoneInfo("Asia/Jakarta")  # the zone of the schedules' cron (ve_api.studio.cron)
REASON_LIMIT = 80


class NotificationSettings(CommonSettings):
    model_config = SettingsConfigDict(env_prefix="VE_NOTIFY_", extra="ignore", frozen=True)

    # The environment a delivered button names is the deployment's, so it cannot come from the
    # VE_NOTIFY_ prefix: that defaulted to "dev" and made every tap on a prod or preprod button
    # look like a button from another environment.
    environment: Environment = Field(
        default="dev", validation_alias=AliasChoices("VE_ENVIRONMENT", "environment")
    )

    webhook_url: SecretStr | None = None
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    dashboard_base_url: str | None = None
    max_attempts: int = 10  # default, not confirmed yet
    schedule_missed_minutes: int = 30  # default, not confirmed yet
    retry_base_seconds: float = 30
    retry_cap_seconds: float = 600


def studio_video_of_instance(conn: Connection, instance_id: Any) -> str | None:
    """The Studio Video a render workflow instance belongs to, or None for any other workflow."""
    found: str | None = conn.execute(
        text(
            "SELECT r.package_id FROM intake_record r "
            "JOIN studio_video v ON v.video_id = r.package_id "
            "WHERE r.workflow_instance_id = :i LIMIT 1"
        ),
        {"i": instance_id},
    ).scalar_one_or_none()
    return found


def _context(conn: Connection, task: Any) -> dict[str, Any]:
    key = conn.execute(
        text(
            "SELECT d.key FROM workflow_instance i "
            "JOIN workflow_definition d ON d.id = i.workflow_id "
            "WHERE i.id = :i"
        ),
        {"i": task.workflow_instance_id},
    ).scalar_one()
    context = {
        "workflow_key": key,
        "workflow_instance_id": str(task.workflow_instance_id),
        "task_id": str(task.id),
        "generation": task.generation,
        "node_id": task.node_id,
        "reason_code": task.state_reason_code,
    }
    video_id = studio_video_of_instance(conn, task.workflow_instance_id)
    return {**context, "video_id": video_id} if video_id else context


def _insert_row(
    conn: Connection, kind: str, dedupe_key: str, payload: dict[str, Any], now: datetime
) -> int | None:
    inserted: int | None = conn.execute(
        pg_insert(notification)
        .values(kind=kind, dedupe_key=dedupe_key, payload=payload, next_attempt_at=now)
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(notification.c.id)
    ).scalar_one_or_none()
    return inserted


def _insert(
    conn: Connection, kind: str, dedupe_key: str, payload: dict[str, Any], now: datetime
) -> bool:
    return _insert_row(conn, kind, dedupe_key, payload, now) is not None


def enqueue_hold(conn: Connection, task: Any, *, now: datetime) -> bool:
    """One notification per HOLD episode; the task generation and entry time identify it.

    A HOLD in the render workflow of a Studio Video is the Video failing: it is sent as
    ``studio.video_failed`` (with the Video and its page) instead of a second, plain message.
    """
    key = f"hold:{task.id}:{task.state_changed_at.isoformat()}"
    context = _context(conn, task)
    if "video_id" in context:
        return _insert(conn, KIND_STUDIO_FAILED, key, {"source": "render", **context}, now)
    return _insert(conn, KIND_HOLD, key, context, now)


def enqueue_restored(conn: Connection, task: Any, capability: str, now: datetime) -> bool:
    key = f"restored:{task.id}:{task.generation}"
    return _insert(
        conn, KIND_RESTORED, key, {"task_id": str(task.id), "capability": capability}, now
    )


def pending_reminder(conn: Connection, task_id: str, generation: int) -> bool:
    return bool(
        conn.scalar(
            text("""
        SELECT 1 FROM notification WHERE sent_at IS NULL
        AND kind='task.hold_reminder' AND payload->>'task_id'=:id
        AND payload->>'generation'=:generation LIMIT 1
    """),
            {"id": task_id, "generation": str(generation)},
        )
    )


def enqueue_reminder(
    conn: Connection, task: Any, *, now: datetime, interval: float | None = None
) -> bool:
    key = f"hold-reminder:{task.id}:{task.state_changed_at.isoformat()}"
    if interval:
        # A deferred reminder already covers this task until delivery resumes.
        if pending_reminder(conn, str(task.id), task.generation):
            return False
        period = int((now - task.state_changed_at).total_seconds() // interval)
        if period > 1:
            key += f":{period}"
    return _insert(conn, KIND_REMINDER, key, _context(conn, task), now)


def remind_studio(conn: Connection, now: datetime, interval: float) -> int:
    """Repeat only an existing unresolved Studio HOLD, never every scheduler tick."""
    due = conn.execute(
        text(f"""
        SELECT n.payload, n.dedupe_key || '-reminder-' ||
          floor(extract(epoch FROM (:now - t.updated_at)) / :seconds)::bigint AS key
        FROM studio_task t JOIN notification n
          ON n.dedupe_key='studio-failed:task:' || t.task_id || ':' || t.attempts
        WHERE t.status='hold' AND NOT {SUPERSEDED_SQL}
          AND t.updated_at + make_interval(secs=>:seconds)<=:now
          AND NOT EXISTS (SELECT 1 FROM notification pending WHERE pending.sent_at IS NULL
            AND pending.kind=n.kind AND pending.payload->>'task_id'=t.task_id::text
            AND pending.payload->>'generation'=t.attempts::text)
          AND NOT EXISTS (SELECT 1 FROM notification sent
            WHERE sent.dedupe_key=n.dedupe_key || '-reminder-' ||
              floor(extract(epoch FROM (:now - t.updated_at)) / :seconds)::bigint)
        ORDER BY t.updated_at,t.task_id LIMIT 50
    """),  # noqa: S608 - static predicate
        {"now": now, "seconds": interval},
    ).all()
    return sum(
        _insert(conn, KIND_STUDIO_FAILED, r.key, {**r.payload, "reminder": True}, now) for r in due
    )


# A token is a vault credential: only its name and times are read here, never its value.
_ACCOUNTS = text(
    """
    SELECT a.id, a.label, a.token_expires_at,
           CASE WHEN c.rejected_at >= c.updated_at THEN c.rejected_at END AS rejected_at
    FROM publishing_account a JOIN credential c ON c.name = 'account:' || a.id
    ORDER BY a.id
    """
)


def enqueue_account_reconnect(conn: Connection, *, now: datetime) -> int:
    """Ask the owner to connect a shared account again: before its token ends, when it has ended,
    and when the platform refused it. One message per event."""
    queued = 0
    for row in conn.execute(_ACCOUNTS).all():
        ends = row.token_expires_at
        if row.rejected_at is not None:
            reason, at = "rejected", row.rejected_at
        elif ends is not None and ends <= now:
            reason, at = "expired", ends
        elif ends is not None and ends <= now + RECONNECT_LEAD:
            reason, at = "expiring", ends
        else:
            continue
        payload = {
            "account": row.id,
            "label": row.label,
            "reason": reason,
            "expires_at": ends.isoformat() if ends else None,
        }
        key = f"reconnect:{row.id}:{reason}:{at.isoformat()}"
        queued += _insert(conn, KIND_ACCOUNT_RECONNECT, key, payload, now)
    return queued


def enqueue_account_broken(conn: Connection, *, account_id: str, label: str, now: datetime) -> bool:
    """One message when a shared account stops working, at most once a day per account."""
    key = f"account-broken:{account_id}:{now.date().isoformat()}"
    return _insert(
        conn,
        KIND_ACCOUNT_RECONNECT,
        key,
        {"account": account_id, "label": label, "reason": "rejected"},
        now,
    )


def enqueue_account_recovered(
    conn: Connection, *, account_id: str, label: str, now: datetime
) -> bool:
    """One message when a shared account that was refused or expired works again."""
    key = f"recovered:{account_id}:{now.date().isoformat()}"
    return _insert(
        conn,
        KIND_ACCOUNT_RECOVERED,
        key,
        {"account": account_id, "label": label, "at": now.isoformat()},
        now,
    )


def enqueue_tiktok_draft_sent(
    conn: Connection, publication_id: Any, payload: dict[str, Any], *, now: datetime
) -> bool:
    """One message when a TikTok draft reached the account's inbox; no public post exists."""
    key = f"tiktok-draft:{publication_id}:{now.isoformat()}"
    return _insert(conn, KIND_TIKTOK_DRAFT, key, payload, now)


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
    conn: Connection, scope: str, spent: float, limit: float, unit: str = "usd", *, now: datetime
) -> bool:
    """Once a day per scope: tasks wait in the queue until the limit is raised or the day ends."""
    key = f"studio-cost-limit:{scope}:{now.date().isoformat()}"
    payload = {"scope": scope, "spent": spent, "limit": limit, "unit": unit}
    return _insert(conn, KIND_STUDIO_COST_LIMIT, key, payload, now)


def enqueue_studio_accepted(
    conn: Connection, video_id: str, package_revision: str, *, now: datetime
) -> bool:
    """Studio's package was accepted by intake; one per package revision."""
    key = f"studio-accepted:{video_id}:{package_revision}"
    payload = {"video_id": video_id, "package_revision": package_revision}
    return _insert(conn, KIND_STUDIO_ACCEPTED, key, payload, now)


def enqueue_studio_task_failed(
    conn: Connection,
    *,
    task_id: Any,
    task_kind: str,
    video_id: str | None,
    reason_code: str,
    attempts: int,
    now: datetime,
) -> bool:
    """A Studio task went to HOLD for good; one per HOLD (the attempt count names the episode)."""
    key = f"studio-failed:task:{task_id}:{attempts}"
    payload = {
        "source": "task",
        "generation": attempts,
        "video_id": video_id,
        "task_id": str(task_id),
        "task_kind": task_kind,
        "reason_code": reason_code[:REASON_LIMIT],
    }
    return _insert(conn, KIND_STUDIO_FAILED, key, payload, now)


def enqueue_studio_gate_held(
    conn: Connection,
    video_id: str,
    revision: int,
    reason_code: str,
    *,
    now: datetime,
    recovery: str | None = None,
) -> bool:
    """The pre-handoff gate or the send to intake put a Video on hold."""
    key = f"studio-failed:gate:{video_id}:{revision}:{now.isoformat()}"
    payload: dict[str, Any] = {
        "source": "gate",
        "video_id": video_id,
        "reason_code": reason_code[:REASON_LIMIT],
    }
    if recovery:
        payload["recovery"] = recovery[:500]
    return _insert(conn, KIND_STUDIO_FAILED, key, payload, now)


def enqueue_studio_destination_pending(
    conn: Connection,
    video_id: str,
    package_revision: str,
    *,
    code: str,
    platform: str | None,
    brand_id: str | None,
    now: datetime,
) -> bool:
    """A package goes on to rendering although no requested destination can be reached yet.

    One per package revision and reason: the owner fixes the destination in the settings and the
    next package says the same thing again only if it is still unresolved.
    """
    key = f"studio-destination:{video_id}:{package_revision}:{code}"
    payload = {
        "video_id": video_id,
        "package_revision": package_revision,
        "reason_code": code[:REASON_LIMIT],
        "platform": platform,
        "brand_id": brand_id,
    }
    return _insert(conn, KIND_STUDIO_DESTINATION, key, payload, now)


def enqueue_studio_published(conn: Connection, publication_id: Any, *, now: datetime) -> bool:
    """A Studio Video's upload became PUBLISHED; one per publication, nothing for other Videos."""
    found = conn.execute(
        text(
            "SELECT r.package_id AS video_id, p.destination, "
            "coalesce(r.package ->> 'title', r.package_id) AS title, t.remote_url "
            "FROM publication p JOIN publication_attempt t ON t.publication_id = p.id "
            "JOIN approval a ON a.id = p.approval_id "
            "JOIN intake_record r ON r.workflow_instance_id = a.workflow_instance_id "
            "JOIN studio_video v ON v.video_id = r.package_id WHERE p.id = :p LIMIT 1"
        ),
        {"p": publication_id},
    ).one_or_none()
    if found is None:
        return False
    payload = {
        "video_id": found.video_id,
        "title": found.title,
        "destination": found.destination,
        "remote_url": found.remote_url,
    }
    return _insert(conn, KIND_STUDIO_PUBLISHED, f"studio-published:{publication_id}", payload, now)


READY_BATCH = 50
# Only Videos sent or changed this recently: the first run after a deploy must not announce
# every old Video that still waits.
READY_DAYS = 7
# Studio Videos whose production passed and that wait for the owner's publish approval: every
# Studio Video waits there (KEPUTUSAN D13), so only the latest package of a Video still sent and
# not final on YouTube counts. Rows already told are left out, so the batch moves on.
_READY = text(
    f"""
    SELECT s.video_id, x.id AS artifact_id, coalesce(r.package ->> 'title', r.package_id) AS title
    FROM artifact x
    JOIN task_attempt a ON a.id = x.produced_by_attempt_id
    JOIN task_instance t ON t.id = a.task_id
    JOIN workflow_instance i ON i.id = t.workflow_instance_id
    JOIN intake_record r ON r.workflow_instance_id = i.id
    JOIN studio_video s ON s.video_id = r.package_id AND s.owner = 'studio'
    WHERE i.state = 'SUCCEEDED' AND x.state = 'PROMOTED' AND x.artifact_type = 'media.video'
      AND s.editorial_status = 'approved_for_handoff' AND s.updated_at >= :since
      AND r.package_revision = s.video_revision || '.' || (s.next_package_seq - 1)
      AND NOT EXISTS (SELECT 1 FROM video v
                      WHERE v.video_id = s.video_id AND v.finalized_at IS NOT NULL)
      AND EXISTS (SELECT 1 FROM qc_result q WHERE q.subject_artifact_id = x.id)
      AND NOT EXISTS (SELECT 1 FROM qc_result q
                      WHERE q.subject_artifact_id = x.id AND q.verdict <> 'PASS')
      AND NOT EXISTS (SELECT 1 FROM approval p
                      WHERE p.artifact_id IN {protection_rules.copies("x.id")})
      -- Ready to publish only once the protected copy exists.
      AND (NOT :protect OR EXISTS (SELECT 1 FROM media_protection m
                                   WHERE m.source_artifact_id = x.id
                                     AND m.protected_artifact_id IS NOT NULL))
      AND NOT EXISTS (SELECT 1 FROM notification n
                      WHERE n.dedupe_key = 'studio-ready:' || s.video_id || ':' || x.id)
    ORDER BY x.created_at, x.id
    LIMIT :limit
    """  # noqa: S608 - a fixed fragment only
)


def enqueue_ready_to_publish(conn: Connection, *, now: datetime) -> int:
    """One message per Studio Video output that waits for the owner's publish approval."""
    queued = 0
    since = now - timedelta(days=READY_DAYS)
    values = {"limit": READY_BATCH, "since": since, "protect": protection_rules.enabled()}
    for row in conn.execute(_READY, values).all():
        payload = {
            "video_id": row.video_id,
            "title": row.title,
            # Why a person is needed: the Video stops here by design.
            "reason": "stop_at_ready",
        }
        key = f"studio-ready:{row.video_id}:{row.artifact_id}"
        queued += _insert(conn, KIND_STUDIO_READY, key, payload, now)
    return queued


def enqueue_schedule_ran(
    conn: Connection, schedule: dict[str, Any], slot: str, *, now: datetime
) -> bool:
    """A schedule fired for ``slot`` (Jakarta time, minute precision); one per slot."""
    key = f"schedule-ran:{schedule['schedule_key']}:{slot}"
    return _insert(conn, KIND_SCHEDULE_RAN, key, {**schedule, "slot": slot}, now)


def enqueue_missed_schedules(
    conn: Connection, settings: NotificationSettings, *, now: datetime
) -> int:
    """One notification per active schedule whose occurrence passed with no runner claiming.

    A schedule fires only inside a runner's claim, which moves ``next_fire_at`` on. While it stays
    in the past, the same slot is the same dedupe key, so the owner hears about it once.
    """
    late = now - timedelta(minutes=settings.schedule_missed_minutes)
    rows = conn.execute(
        text(
            "SELECT schedule_key, next_fire_at FROM studio_schedule "
            "WHERE active AND next_fire_at IS NOT NULL AND next_fire_at < :late ORDER BY 1"
        ),
        {"late": late},
    ).all()
    queued = 0
    for row in rows:
        slot = row.next_fire_at.astimezone(SCHEDULE_ZONE).strftime("%Y-%m-%dT%H:%M")
        payload = {
            "schedule_key": row.schedule_key,
            "slot": slot,
            "late_minutes": int((now - row.next_fire_at).total_seconds() // 60),
        }
        queued += _insert(
            conn, KIND_SCHEDULE_MISSED, f"schedule-missed:{row.schedule_key}:{slot}", payload, now
        )
    return queued


def enqueue_test(conn: Connection, *, now: datetime) -> int:
    """A test message the owner asked for; every request is its own message."""
    row_id = _insert_row(conn, KIND_TEST, f"test:{uuid4()}", {"requested_at": now.isoformat()}, now)
    assert row_id is not None  # noqa: S101  (a fresh UUID cannot collide)
    return row_id


def _studio_link(base: str | None, video_id: str | None) -> list[str]:
    if not base:
        return []
    page = f"/#/studio/{video_id}" if video_id else "/#/studio"
    return [f"{base.rstrip('/')}{page}"]


def _studio_message(kind: str, payload: dict[str, Any], base: str | None) -> str:
    if kind == KIND_TEST:
        return "\n".join(
            [
                "Pesan uji dari Video Engines",
                "Kalau pesan ini sampai, saluran notifikasi bekerja.",
                *([base.rstrip("/")] if base else []),
            ]
        )
    if kind == KIND_STUDIO_ACCEPTED:
        lines = [
            "Video diterima intake",
            f"Video: {payload['video_id']}",
            f"Revisi paket: {payload['package_revision']}",
        ]
        return "\n".join([*lines, *_studio_link(base, payload["video_id"])])
    if kind == KIND_STUDIO_FAILED:
        stage = {
            "render": f"render ({payload.get('node_id')})",
            "gate": "gerbang sebelum diserahkan ke intake",
            "task": f"tugas {payload.get('task_kind')}",
        }[payload["source"]]
        recovery = (
            payload.get("recovery")
            or {
                "task": (
                    "Buka Studio > Task hold tanpa Video, periksa alasan lalu pilih Coba lagi."
                    if not payload.get("video_id")
                    else "Buka tab Task di Studio, perbaiki penyebabnya lalu coba lagi."
                ),
                "gate": "Buka tab Produksi, perbaiki berkas yang ditandai lalu susun paket ulang.",
                "render": "Buka tab Produksi, periksa kegagalan render lalu coba lagi.",
            }[payload["source"]]
        )
        lines = ["Video gagal" if payload.get("video_id") else "Tugas Studio tertahan"]
        if payload.get("video_id"):
            lines.append(f"Video: {payload['video_id']}")
        lines += [
            f"Tahap: {stage}",
            f"Alasan: {payload.get('reason_code') or 'tidak diketahui'}",
            f"Pemulihan: {recovery}",
        ]
        return "\n".join([*lines, *_studio_link(base, payload.get("video_id"))])
    if kind == KIND_STUDIO_DESTINATION:
        lines = [
            "Tujuan publikasi belum siap, render tetap berjalan",
            f"Video: {payload['video_id']}",
            f"Revisi paket: {payload['package_revision']}",
            f"Alasan: {payload.get('reason_code') or 'tidak diketahui'}",
        ]
        if payload.get("platform"):
            lines.append(f"Platform: {payload['platform']} ({payload.get('brand_id') or '-'})")
        lines.append(
            "Lengkapi tujuan di Pengaturan > Penerbitan. Video tetap dirender dan menunggu "
            "persetujuan Anda sebelum terbit."
        )
        return "\n".join([*lines, *_studio_link(base, payload.get("video_id"))])
    if kind == KIND_STUDIO_PUBLISHED:
        lines = [
            "Video terbit",
            f"Video: {payload['video_id']}",
            f"Judul: {payload['title']}",
            f"Tujuan: {payload['destination']}",
        ]
        if payload.get("remote_url"):
            lines.append(payload["remote_url"])
        return "\n".join([*lines, *_studio_link(base, payload["video_id"])])
    if kind == KIND_STUDIO_READY:
        why = "Video ini berhenti di sini: Anda yang memutuskan terbitnya."
        lines = [
            "Video siap terbit, menunggu persetujuan",
            f"Video: {payload['video_id']}",
            f"Judul: {payload['title']}",
            why,
            "Setujui atau tolak di tab Terbit.",
        ]
        return "\n".join([*lines, *_studio_link(base, payload["video_id"])])
    if kind == KIND_SCHEDULE_RAN:
        shadow = " (shadow, hanya untuk perbandingan)" if payload.get("shadow") else ""
        lines = [
            "Jadwal berjalan",
            f"Jadwal: {payload['schedule_key']}{shadow}",
            f"Slot: {payload['slot']} WIB",
            f"Preset: {payload['preset_key']}, mode {payload['mode']}",
            "Tugas pencarian topik masuk antrean.",
        ]
        return "\n".join([*lines, *_studio_link(base, None)])
    lines = [
        "Jadwal terlewat",
        f"Jadwal: {payload['schedule_key']}",
        f"Seharusnya berjalan: {payload['slot']} WIB ({payload['late_minutes']} menit lalu)",
        "Belum ada runner Studio yang mengambil tugas, jadi jadwal belum menembak.",
    ]
    return "\n".join([*lines, *_studio_link(base, None)])


STUDIO_KINDS = frozenset(
    {
        KIND_TEST,
        KIND_STUDIO_ACCEPTED,
        KIND_STUDIO_FAILED,
        KIND_STUDIO_DESTINATION,
        KIND_STUDIO_PUBLISHED,
        KIND_STUDIO_READY,
        KIND_SCHEDULE_RAN,
        KIND_SCHEDULE_MISSED,
    }
)


def format_message(kind: str, payload: dict[str, Any], dashboard_base_url: str | None) -> str:
    if kind == digests.KIND:
        return str(payload["message"])
    if kind == KIND_RESTORED:
        return (
            f"Worker {payload['capability']} kembali tersedia. "
            f"Tugas {payload['task_id']} masuk antrean lagi."
        )
    if kind in STUDIO_KINDS:
        return _studio_message(kind, payload, dashboard_base_url)
    if kind == KIND_STUDIO_COST_LIMIT:
        used = f"${payload['spent']:.2f} of ${payload['limit']:.2f}"
        if payload.get("unit") == "tokens":
            million = 1_000_000
            used = (
                f"{payload['spent'] / million:.1f} of {payload['limit'] / million:.1f} "
                "million tokens"
            )
        return "\n".join(
            [
                "Studio cost limit reached",
                f"Scope: {payload['scope']}",
                f"Spent: {used}",
                "AI tasks wait in the queue. Raise the limit in the dashboard settings to resume.",
            ]
        )
    if kind == KIND_ACCOUNT_RECONNECT:
        lines = [
            {
                "expiring": "Publishing account login ends soon",
                "expired": "Publishing account login has ended",
                "rejected": "Publishing account login was refused",
            }[payload["reason"]],
            f"Account: {payload['label']} ({payload['account']})",
        ]
        if payload.get("expires_at"):
            lines.append(f"Ends: {payload['expires_at'][:16].replace('T', ' ')} UTC")
        lines.append("Connect it again in Settings, on the Publishing tab.")
        if dashboard_base_url:
            lines.append(f"{dashboard_base_url.rstrip('/')}/#/pengaturan")
        return "\n".join(lines)
    if kind == KIND_ACCOUNT_RECOVERED:
        return "\n".join(
            [
                "Publishing account works again",
                f"Account: {payload['label']} ({payload['account']})",
                "Status checks and approved sends can run again.",
            ]
        )
    if kind == KIND_TIKTOK_DRAFT:
        return "\n".join(
            [
                "TikTok draft is in the inbox",
                f"Video: {payload.get('title') or '-'}",
                f"Destination: {payload.get('destination') or '-'}",
                "Open TikTok on the phone to post it. Nothing is public yet.",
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
    if payload.get("video_id"):
        lines.insert(1, f"Video: {payload['video_id']}")
    if dashboard_base_url:
        lines.append(f"{dashboard_base_url.rstrip('/')}/tasks/{payload['task_id']}")
    return "\n".join(lines)


class SenderError(Exception):
    """A sender refused the message. ``retry_after`` is the sender's own guidance, if any."""

    def __init__(self, code: str, *, retry_after: float | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


def _raise_for_send(reply: httpx.Response, name: str) -> None:
    """Turn a refused send into a code that names the sender and keeps the status.

    Telegram answers 429 with ``parameters.retry_after`` when a chat receives too much at once;
    ignoring it means every following row fails the same way until the burst passes.
    """
    if reply.is_success:
        return
    if reply.status_code == 429:
        try:
            seconds = float(reply.json()["parameters"]["retry_after"])
            wait = seconds if math.isfinite(seconds) and seconds > 0 else None
        except (ValueError, KeyError, TypeError, OverflowError):
            wait = None
        raise SenderError(f"{name}.rate_limited", retry_after=wait)
    raise SenderError(f"{name}.http_{reply.status_code}")


class Sender(Protocol):
    name: str

    def send(self, text: str, payload: dict[str, Any]) -> None: ...


@dataclass
class WebhookSender:
    url: str
    client: httpx.Client
    name: str = "webhook"

    def send(self, text: str, payload: dict[str, Any]) -> None:
        _raise_for_send(
            self.client.post(
                self.url, json={"text": text, **payload}, timeout=SEND_TIMEOUT_SECONDS
            ),
            self.name,
        )


@dataclass
class TelegramSender:
    bot_token: str
    chat_id: str
    client: httpx.Client
    name: str = "telegram"

    def send(
        self,
        text: str,
        payload: dict[str, Any],
        *,
        buttons: telegram_actions.InlineKeyboard | None = None,
    ) -> None:
        body: dict[str, Any] = {"chat_id": self.chat_id, "text": text}
        if buttons:
            body["reply_markup"] = telegram_actions.panel(buttons)
        _raise_for_send(
            self.client.post(
                f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
                json=body,
                timeout=SEND_TIMEOUT_SECONDS,
            ),
            self.name,
        )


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
    targets = [
        digests.destination(settings.environment, s.chat_id)
        for s in senders
        if isinstance(s, TelegramSender)
    ]
    rows = conn.execute(
        select(notification)
        .where(
            (notification.c.kind != digests.KIND)
            | notification.c.payload["target"].astext.in_(targets),
            notification.c.sent_at.is_(None),
            notification.c.next_attempt_at <= now,
            notification.c.attempts < settings.max_attempts,
        )
        .order_by(notification.c.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    prefs = {**app_settings.NOTIFY_DEFAULTS, **app_settings.stored(conn)}
    delivered = 0
    for row in rows:
        selected = list(senders)
        category = CATEGORIES.get(row.kind)
        if row.payload.get("reason_code") in CAPABILITY_HOLDS and row.kind != KIND_REMINDER:
            category = "critical"
        if row.kind == digests.KIND:
            selected = [
                sender
                for sender in selected
                if isinstance(sender, TelegramSender)
                and digests.destination(settings.environment, sender.chat_id)
                == row.payload["target"]
            ]
            category = row.payload["cadence"]
            if not selected:
                continue
        if category and not prefs["notify." + category]:
            selected = [sender for sender in selected if not isinstance(sender, TelegramSender)]
        if row.kind == KIND_REMINDER and not prefs["notify.failure"]:
            selected = [s for s in selected if not isinstance(s, TelegramSender)]
        if row.kind == KIND_REMINDER or row.payload.get("reminder"):
            if not telegram_actions.is_current(conn, row.kind, row.payload):
                selected = []
            elif not prefs["notify.action"] or (
                row.payload.get("reminder") and not prefs["notify.repeat"]
            ):
                selected = [s for s in selected if not isinstance(s, TelegramSender)]
        if (
            category != "critical"
            and row.kind != KIND_TEST
            and any(isinstance(s, TelegramSender) for s in selected)
        ):
            until = digests.quiet_until(now, prefs)
            if until:
                others = [s for s in selected if not isinstance(s, TelegramSender)]
                if (
                    others
                    and not row.payload.get("_webhook_sent")
                    and _deliver_row(conn, row, others, settings, now) is not None
                ):
                    continue
                conn.execute(
                    update(notification)
                    .where(notification.c.id == row.id)
                    .values(
                        next_attempt_at=until,
                        sent_at=None,
                        payload={**row.payload, "_webhook_sent": bool(others)},
                    )
                )
                continue
        if row.payload.get("_webhook_sent"):
            selected = [s for s in selected if isinstance(s, TelegramSender)]
        if not selected:
            conn.execute(
                update(notification)
                .where(notification.c.id == row.id)
                .values(sent_at=now, last_error_code="notify.suppressed")
            )
            continue
        delivered += _deliver_row(conn, row, selected, settings, now) is None
    return delivered


def _deliver_row(
    conn: Connection,
    row: Any,
    senders: Sequence[Sender],
    settings: NotificationSettings,
    now: datetime,
) -> str | None:
    """Send one row to every sender. Returns None when all accepted it, else the error code."""
    message = format_message(row.kind, row.payload, settings.dashboard_base_url)
    if row.payload.get("reminder"):
        message = "Pengingat · " + message
    if row.kind in (KIND_STUDIO_FAILED, KIND_STUDIO_DESTINATION, KIND_STUDIO_READY):
        # Stable over every retry and directly searchable in the outbox.
        message += f"\nID notifikasi: {row.id}"
    keyboard = (
        telegram_actions.buttons(
            conn,
            notification_id=row.id,
            kind=row.kind,
            payload=row.payload,
            environment=settings.environment,
            now=now,
        )
        if any(isinstance(sender, TelegramSender) for sender in senders)
        else []
    )
    error: str | None = None
    hint: float | None = None
    for sender in senders:
        try:
            if isinstance(sender, TelegramSender):
                sender.send(message[:4000], row.payload, buttons=keyboard)
            else:
                sender.send(message, row.payload)
        except (
            Exception
        ) as exc:  # any failure means retry later; the code names the sender and error
            refusal = exc if isinstance(exc, SenderError) else None
            error = refusal.code if refusal else f"{sender.name}.{type(exc).__name__}"
            hint = refusal.retry_after if refusal else None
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
        return None
    NOTIFICATION_FAILURES.inc()
    wait = min(settings.retry_cap_seconds, settings.retry_base_seconds * 2**row.attempts)
    if hint is not None:  # the sender said when it will accept again; take it at its word
        wait = max(wait, hint)
    try:
        retry_at = now + timedelta(seconds=wait)
    except OverflowError:
        retry_at = now + timedelta(seconds=settings.retry_cap_seconds)
    conn.execute(
        update(notification)
        .where(notification.c.id == row.id)
        .values(
            attempts=notification.c.attempts + 1,
            last_error_code=error,
            next_attempt_at=retry_at,
        )
    )
    return error


def send_now(
    conn: Connection,
    notification_id: int,
    senders: Sequence[Sender],
    settings: NotificationSettings,
    *,
    now: datetime,
) -> str | None:
    """Deliver one row at once (the owner's test message). Returns None, or the error code.

    A test message that failed is not retried later: the owner has the answer already, and a
    "test" arriving minutes afterwards would only confuse. The row stays visible with its error.
    """
    row = conn.execute(
        select(notification).where(notification.c.id == notification_id).with_for_update()
    ).one()
    error = _deliver_row(conn, row, senders, settings, now)
    if error is not None:
        conn.execute(
            update(notification)
            .where(notification.c.id == notification_id)
            .values(attempts=settings.max_attempts)
        )
    return error
