"""Scheduled Telegram summaries. All intervals are half-open in the owner's zone."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text
from sqlalchemy.dialects.postgresql import insert

from ve_orchestrator import protection_rules
from ve_orchestrator.app_settings import WEEKDAYS
from ve_orchestrator.current_tasks import SUPERSEDED_SQL
from ve_orchestrator.supersession import stale_sql
from ve_persistence.schema import notification

KIND = "notify.digest"


def destination(environment: str, chat: str) -> str:
    return hashlib.sha256(f"{environment}:{chat}".encode()).hexdigest()


def quiet_until(now: datetime, p: dict[str, Any]) -> datetime | None:
    if not p["notify.quiet"]:
        return None
    local = now.astimezone(ZoneInfo(p["notify.timezone"]))
    start = datetime.combine(
        local.date(), time.fromisoformat(p["notify.quiet_start"]), local.tzinfo
    )
    if start > local:
        start -= timedelta(days=1)
    end = start + timedelta(hours=p["notify.quiet_hours"])
    return end.astimezone(UTC) if local < end else None


# One row per identity, including Studio projects before their first intake.
TOTALS = text(f"""
WITH identities AS (
 SELECT video_id,min(created_at) created_at FROM (
 SELECT video_id,created_at FROM video
 UNION ALL SELECT video_id,created_at FROM studio_video WHERE editorial_status <> 'superseded'
 ) ids GROUP BY video_id
), active AS (
 SELECT DISTINCT ON (p.video_id) p.video_id,w.id,w.state,w.completed_at,w.created_at started
 FROM video_package p JOIN intake_record r USING(package_id,package_revision)
 JOIN workflow_instance w ON w.id=r.workflow_instance_id
 LEFT JOIN studio_video s ON s.video_id=p.video_id
 WHERE NOT {stale_sql("w", "r")} AND (s.video_id IS NULL OR
 (s.video_revision=p.video_revision AND s.editorial_status <> 'superseded'))
 ORDER BY p.video_id,p.video_revision DESC,w.created_at DESC,w.id DESC
), held AS (
 SELECT DISTINCT t.video_id FROM studio_task t WHERE t.status IN ('hold','failed')
 AND NOT {SUPERSEDED_SQL}
), status AS (
 SELECT i.created_at,a.completed_at,a.state,a.started,
 (h.video_id IS NOT NULL OR s.editorial_status='on_hold' OR a.state IN ('FAILED','HOLD')
 OR EXISTS (SELECT 1 FROM task_instance t WHERE t.workflow_instance_id=a.id
 AND t.state='HOLD')) blocked,
 (s.editorial_status IN ('in_review','revision_required') OR EXISTS
 (SELECT 1 FROM studio_gate g WHERE g.video_id=s.video_id AND g.video_revision=s.video_revision
 AND g.status='pending')
 OR (a.state='SUCCEEDED' AND v.finalized_at IS NULL AND EXISTS
 (SELECT 1 FROM task_instance t JOIN task_attempt ta ON ta.task_id=t.id
 JOIN artifact x ON x.produced_by_attempt_id=ta.id
 WHERE t.workflow_instance_id=a.id AND x.state='PROMOTED' AND x.artifact_type='media.video'
 AND NOT EXISTS (SELECT 1 FROM approval ap WHERE ap.artifact_id
 IN {protection_rules.copies("x.id")})))) waiting
 FROM identities i LEFT JOIN active a USING(video_id) LEFT JOIN held h USING(video_id)
 LEFT JOIN studio_video s USING(video_id) LEFT JOIN video v USING(video_id)
)
SELECT count(*) FILTER(WHERE created_at>=:start AND created_at<:end) created,
 count(*) FILTER(WHERE completed_at>=:start AND completed_at<:end AND state='SUCCEEDED') completed,
 count(*) FILTER(WHERE completed_at>=:start AND completed_at<:end AND state='FAILED') failed,
 round(avg(extract(epoch FROM completed_at-started)) FILTER(
 WHERE completed_at>=:start AND completed_at<:end AND state='SUCCEEDED'
 AND completed_at>=started)) seconds,
 count(*) FILTER(WHERE blocked) blocked,count(*) FILTER(WHERE waiting) waiting
FROM status
""")  # noqa: S608

OUTCOMES = text("""
SELECT count(*) FILTER(WHERE occurred_at>=:start) requeues,
 count(*) FILTER(WHERE occurred_at<:start) previous,
 count(*) FILTER(WHERE occurred_at>=:start AND t.status='succeeded') recovered,
 count(*) FILTER(WHERE occurred_at>=:start AND t.status IN ('failed','hold')) blocked
FROM audit_event e LEFT JOIN studio_task t ON t.task_id::text=e.entity_id
WHERE e.action='studio.recovery.requeued' AND occurred_at>=:previous AND occurred_at<:end
""")


def summary(
    conn: Connection, start: datetime, end: datetime, p: dict[str, Any], weekly: bool
) -> str:
    args = {"start": start, "end": end, "previous": start - (end - start)}
    totals = conn.execute(TOTALS, args).one()
    lines = [
        f"Produksi {'mingguan' if weekly else 'harian'} · "
        f"{start.date()} - {(end - timedelta(days=1)).date()}",
        f"Video baru: {totals.created} · Gagal: {totals.failed}",
        f"Saat ini gagal/HOLD: {totals.blocked} · Menunggu QC/keputusan: {totals.waiting}",
    ]
    if p["notify.completion"]:
        lines.append(f"Video selesai: {totals.completed}")
        if weekly and totals.seconds is not None:
            lines.append(f"Rata-rata durasi alur produksi selesai: {totals.seconds} detik")
    if weekly:
        actual = conn.scalar(
            text("""SELECT sum(usd) FROM studio_cost
          WHERE basis='actual' AND created_at>=:start AND created_at<:end"""),
            args,
        )
        if actual is not None:
            lines.append(f"Biaya aktual Studio yang tercatat: USD {actual}")
    if p["notify.recovery"]:
        r = conn.execute(OUTCOMES, args).one()
        lines.append(
            f"Antre ulang otomatis: {r.requeues} "
            f"(kini berhasil: {r.recovered}, gagal/HOLD: {r.blocked})"
        )
        if weekly:
            lines.append(f"Antre ulang minggu sebelumnya: {r.previous}")
    if p["notify.publication"]:
        pub = conn.execute(
            text("""SELECT count(*) FILTER(WHERE state='PUBLISHED') published,
        count(*) FILTER(WHERE state='FAILED') failed,
        count(*) FILTER(WHERE state='UNCERTAIN') uncertain
        FROM publication_attempt WHERE updated_at>=:start AND updated_at<:end"""),
            args,
        ).one()
        lines.append(
            f"Publikasi diperbarui: {pub.published} berhasil, "
            f"{pub.failed} gagal, {pub.uncertain} belum pasti"
        )
    return "\n".join(lines)


def schedule(conn: Connection, now: datetime, p: dict[str, Any], target: str) -> int:
    local = now.astimezone(ZoneInfo(p["notify.timezone"]))
    today = local.replace(hour=0, minute=0, second=0, microsecond=0)
    count = 0
    for cadence in ("daily", "weekly"):
        if not p[f"notify.{cadence}"] or local.time() < time.fromisoformat(
            p[f"notify.{cadence}_at"]
        ):
            continue
        weekly = cadence == "weekly"
        if weekly and WEEKDAYS[local.weekday()] != p["notify.weekday"]:
            continue
        end = today - timedelta(days=today.weekday()) if weekly else today
        start = end - timedelta(days=7 if weekly else 1)
        key = f"digest:{target}:{cadence}:{start.date()}"
        # Reserve before aggregating, so only the winning scheduler reads production data.
        if conn.scalar(text("SELECT 1 FROM notification WHERE dedupe_key=:key"), {"key": key}):
            continue
        row = conn.scalar(
            insert(notification)
            .values(kind=KIND, dedupe_key=key, payload={}, next_attempt_at=now)
            .on_conflict_do_nothing()
            .returning(notification.c.id)
        )
        if row is not None:
            # Bound aggregate work, rolling back the reservation on timeout.
            conn.execute(text("SET LOCAL statement_timeout = '5s'"))
            payload = {
                "target": target,
                "cadence": cadence,
                "message": summary(conn, start, end, p, weekly),
            }
            conn.execute(
                notification.update().where(notification.c.id == row).values(payload=payload)
            )
            count += 1
    return count
