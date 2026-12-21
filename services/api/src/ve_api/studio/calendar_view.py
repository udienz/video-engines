"""Content calendar: what each schedule will do next and what it already did.

Read-only projection over the scheduler's own rows: ``studio_schedule`` for the
recurrence, ``studio_task`` for the occurrences it fired, ``studio_request`` and
``studio_video`` for the production each one reached. Nothing here writes and no
second schedule store exists.

A future discovery topic stays unknown until a runner writes the brief, so an
upcoming occurrence carries ``planned_topic = None`` unless the schedule itself
fixes one (``specific_topic``). A fixed topic that already exists as a title is
reported as a conflict, because ``workflow.after_discover`` refuses it when the
occurrence fires.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.studio import cron, schedule
from ve_api.studio.workflow import _normal

log = logging.getLogger(__name__)

SLOT_FORMAT = "%Y-%m-%dT%H:%M"
MANUAL_PREFIX = "manual-"
# Bounds keep one answer cheap: a four-times-a-day schedule over a week is 28 rows.
UPCOMING_PER_SCHEDULE = 60
OCCURRENCE_LIMIT = 200
MAX_UPCOMING_DAYS = 90
MAX_HISTORY_DAYS = 365


class CalendarHorizon(BaseModel):
    """The window this answer covers. Bounds are UTC; slots are schedule-local."""

    from_time: datetime
    to_time: datetime
    upcoming_days: int
    history_days: int


class CalendarSchedule(BaseModel):
    schedule_key: str
    display_name: str | None
    cron: str
    timezone: str
    mode: str
    shadow: bool
    active: bool
    archived_at: datetime | None
    profile_key: str | None
    production_skill: str | None
    category: str | None
    planned_topic: str | None
    next_fire_at: datetime | None


class CalendarConflict(BaseModel):
    """A disagreement the stored rows already carry, named rather than guessed.

    ``duplicate_topic``: the topic repeats a title that exists, so the
    occurrence fails ``studio.duplicate_topic`` when it fires.
    ``missing_request``: the occurrence succeeded but made no request.
    """

    kind: Literal["duplicate_topic", "missing_request"]
    detail: str


class CalendarOccurrence(BaseModel):
    """One occurrence the cron has not reached yet."""

    schedule_key: str
    slot: str
    fires_at: datetime
    timezone: str
    planned_topic: str | None
    conflict: CalendarConflict | None


class CalendarFired(BaseModel):
    """One occurrence that fired, and how far its production got."""

    schedule_key: str
    slot: str
    fires_at: datetime
    timezone: str
    kind: Literal["fired", "manual"]
    task_status: str
    hold_reason: str | None
    reason_code: str | None
    request_id: UUID | None
    video_id: str | None
    title: str | None
    editorial_status: str | None
    conflict: CalendarConflict | None


class StudioCalendarView(BaseModel):
    generated_at: datetime
    horizon: CalendarHorizon
    schedules: list[CalendarSchedule]
    upcoming: list[CalendarOccurrence]
    fired: list[CalendarFired]


def _zone(value: Any) -> ZoneInfo:
    """The schedule's zone, or Asia/Jakarta when the stored name no longer loads."""
    if not value:
        return cron.ZONE
    try:
        return ZoneInfo(str(value))
    except (ZoneInfoNotFoundError, ValueError):
        log.warning(
            "Schedule timezone does not load; reading it as Asia/Jakarta", extra={"timezone": value}
        )
        return cron.ZONE


def _rows(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        text(
            "SELECT schedule_key, cron, configuration, preset_key, profile_key, mode, "
            "shadow, active, archived_at, next_fire_at, production_skill "
            "FROM studio_schedule ORDER BY schedule_key"
        )
    ).all()
    return [dict(row._mapping) for row in rows]


def _presets(conn: Connection) -> dict[str, dict[str, Any]]:
    rows = conn.execute(text("SELECT preset_key, defaults, format FROM studio_preset")).all()
    return {str(row.preset_key): dict(row._mapping) for row in rows}


class _Titles:
    """The titles a schedule's language and format already carry, read once."""

    def __init__(self, conn: Connection) -> None:
        self._conn = conn
        self._cache: dict[tuple[str, str], frozenset[str]] = {}

    def known(self, language: str, video_format: str, title: str) -> bool:
        key = (language.split("-")[0], video_format)
        if key not in self._cache:
            titles = schedule.existing_titles(self._conn, language, video_format)
            self._cache[key] = frozenset(_normal(item) for item in titles)
        return _normal(title) in self._cache[key]


def _slot_instant(slot: str, zone: ZoneInfo) -> datetime | None:
    """When the occurrence's local slot happens, or None when it is not a slot."""
    try:
        return datetime.strptime(slot, SLOT_FORMAT).replace(tzinfo=zone).astimezone(UTC)
    except ValueError:
        return None


def _upcoming(
    row: dict[str, Any],
    *,
    zone: ZoneInfo,
    now: datetime,
    until: datetime,
    topic: str | None,
    conflict: CalendarConflict | None,
) -> list[CalendarOccurrence]:
    """The occurrences the cron will reach inside the window.

    Only what the window covers is listed; ``next_fire_at`` on the schedule is
    what tells the owner about a first occurrence later than the window.
    """
    try:
        parsed = cron.parse(str(row["cron"]))
    except ValueError:
        log.warning(
            "Schedule has an unreadable cron; it will not fire",
            extra={"schedule": row["schedule_key"]},
        )
        return []
    found: list[CalendarOccurrence] = []
    cursor = now
    while len(found) < UPCOMING_PER_SCHEDULE:
        try:
            fires_at = cron.next_after(parsed, cursor, zone)
        except ValueError:
            log.warning("Schedule cron never fires", extra={"schedule": row["schedule_key"]})
            return found
        if fires_at > until:
            break
        found.append(
            CalendarOccurrence(
                schedule_key=str(row["schedule_key"]),
                slot=fires_at.astimezone(zone).strftime(SLOT_FORMAT),
                fires_at=fires_at,
                timezone=str(zone.key),
                planned_topic=topic,
                conflict=conflict,
            )
        )
        cursor = fires_at
    return found


def _fired(rows: list[dict[str, Any]], zones: dict[str, ZoneInfo]) -> list[CalendarFired]:
    fired: list[CalendarFired] = []
    for row in rows:
        key = str(row["schedule_key"])
        slot = str(row["slot"])
        zone = zones.get(key, cron.ZONE)
        manual = slot.startswith(MANUAL_PREFIX)
        instant = _slot_instant(slot, zone)
        conflict: CalendarConflict | None = None
        if row["reason_code"] == "studio.duplicate_topic":
            conflict = CalendarConflict(
                kind="duplicate_topic",
                detail=str(row["hold_reason"] or row["accepted_title"] or ""),
            )
        elif row["task_status"] == "succeeded" and row["request_id"] is None:
            conflict = CalendarConflict(kind="missing_request", detail=slot)
        fired.append(
            CalendarFired(
                schedule_key=key,
                slot=slot,
                fires_at=instant or row["created_at"],
                timezone=str(zone.key),
                kind="manual" if manual else "fired",
                task_status=str(row["task_status"]),
                hold_reason=row["hold_reason"],
                reason_code=row["reason_code"],
                request_id=row["request_id"],
                video_id=row["video_id"],
                title=row["accepted_title"] or row["specific_topic"],
                editorial_status=row["editorial_status"],
                conflict=conflict,
            )
        )
    return fired


def _fired_rows(conn: Connection, since: datetime, limit: int) -> list[dict[str, Any]]:
    """Every discover task a schedule queued inside the window.

    The join is the scheduler's own identity for an occurrence,
    ``schedule:<key>:<slot>``. The attempt subquery reads the latest generation's
    reason code so a refused topic keeps its cause.
    """
    rows = conn.execute(
        text(
            "SELECT t.status AS task_status, t.created_at, t.hold_reason, "
            "t.input->>'slot' AS slot, t.input->>'schedule_key' AS schedule_key, "
            "t.input->'configuration'->>'specific_topic' AS specific_topic, "
            "t.input->>'accepted_title' AS accepted_title, "
            "r.request_id, r.video_id, v.editorial_status, "
            "(SELECT a.reason_code FROM studio_task_attempt a "
            "WHERE a.task_id = t.task_id ORDER BY a.generation DESC LIMIT 1) AS reason_code "
            "FROM studio_task t "
            "LEFT JOIN LATERAL ("
            "SELECT r.request_id, r.video_id FROM studio_request r "
            "WHERE r.schedule_key = t.input->>'schedule_key' "
            "AND r.idempotency_key = concat('schedule:', t.input->>'schedule_key', ':', "
            "t.input->>'slot') LIMIT 1"
            ") r ON true "
            "LEFT JOIN studio_video v ON v.video_id = r.video_id "
            "WHERE t.kind = 'discover' AND t.input->>'schedule_key' IS NOT NULL "
            "AND t.created_at >= :since "
            "ORDER BY t.created_at DESC LIMIT :n"
        ),
        {"since": since, "n": limit},
    ).all()
    return [dict(row._mapping) for row in rows]


def build_calendar(
    conn: Connection, *, now: datetime, upcoming_days: int, history_days: int
) -> StudioCalendarView:
    """Assemble the whole calendar in one read transaction."""
    days_ahead = max(1, min(upcoming_days, MAX_UPCOMING_DAYS))
    days_back = max(1, min(history_days, MAX_HISTORY_DAYS))
    horizon = CalendarHorizon(
        from_time=now - timedelta(days=days_back),
        to_time=now + timedelta(days=days_ahead),
        upcoming_days=days_ahead,
        history_days=days_back,
    )
    presets = _presets(conn)
    titles = _Titles(conn)
    listed: list[CalendarSchedule] = []
    upcoming: list[CalendarOccurrence] = []
    zones: dict[str, ZoneInfo] = {}

    for row in _rows(conn):
        configuration: dict[str, Any] = dict(row["configuration"] or {})
        zone = _zone(configuration.get("timezone", cron.ZONE.key))
        key = str(row["schedule_key"])
        zones[key] = zone
        preset = presets.get(str(row["preset_key"]), {})
        defaults = dict(preset.get("defaults") or {})
        language = str(configuration.get("language") or defaults.get("language") or "")
        video_format = str(preset.get("format") or defaults.get("format") or "")
        topic = configuration.get("specific_topic")
        planned = str(topic) if topic else None
        conflict: CalendarConflict | None = None
        if planned and language and video_format and titles.known(language, video_format, planned):
            conflict = CalendarConflict(kind="duplicate_topic", detail=planned)
        listed.append(
            CalendarSchedule(
                schedule_key=key,
                display_name=configuration.get("display_name"),
                cron=str(row["cron"]),
                timezone=str(zone.key),
                mode=str(row["mode"]),
                shadow=bool(row["shadow"]),
                active=bool(row["active"]),
                archived_at=row["archived_at"],
                profile_key=row["profile_key"],
                production_skill=row["production_skill"],
                category=configuration.get("category"),
                planned_topic=planned,
                next_fire_at=row["next_fire_at"],
            )
        )
        if row["archived_at"] is not None or not row["active"]:
            continue
        upcoming.extend(
            _upcoming(
                row,
                zone=zone,
                now=now,
                until=horizon.to_time,
                topic=planned,
                conflict=conflict,
            )
        )

    fired = _fired(_fired_rows(conn, horizon.from_time, OCCURRENCE_LIMIT), zones)
    return StudioCalendarView(
        generated_at=now,
        horizon=horizon,
        schedules=listed,
        upcoming=upcoming,
        fired=fired,
    )
