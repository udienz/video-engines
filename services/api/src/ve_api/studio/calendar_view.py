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

from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from ve_api.studio import cron, schedule
from ve_api.studio.queue import SUPERSEDED_SQL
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
    language: str | None
    format: str | None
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
    """One schedule occurrence that fired, and how far its production got."""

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
    language: str | None = None
    format: str | None = None
    profile_key: str | None = None
    category: str | None = None
    video_revision: int | None = None
    conflict: CalendarConflict | None


class CalendarManualActual(BaseModel):
    """An independently created request, shown at its actual creation time."""

    request_id: UUID
    created_at: datetime
    schedule_key: str | None
    profile_key: str | None
    request_language: str
    language: str | None
    format: str | None
    video_format: str | None
    category: str | None
    status: str
    # The newest editorial task of the request or its Video, and why it is held.
    task_status: str | None
    hold_reason: str | None
    video_id: str | None
    title: str | None
    editorial_status: str | None
    video_revision: int | None


class CalendarPublication(BaseModel):
    """An actual publication event recorded by the publication audit trail."""

    publication_id: UUID
    video_id: str
    published_at: datetime
    destination: str
    remote_url: str | None


class StudioCalendarView(BaseModel):
    generated_at: datetime
    horizon: CalendarHorizon
    schedules: list[CalendarSchedule]
    upcoming: list[CalendarOccurrence]
    fired: list[CalendarFired]
    manual_actuals: list[CalendarManualActual]
    publications: list[CalendarPublication]
    occurrence_limit: int
    truncated: list[Literal["upcoming", "fired", "manual_actuals", "publications"]] = Field(
        description="Lists cut at occurrence_limit; a shorter period shows the rest"
    )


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
            "shadow, active, archived_at, next_fire_at, production_skill, "
            "(SELECT format FROM studio_preset p "
            "WHERE p.preset_key = studio_schedule.preset_key) AS format, "
            "COALESCE(configuration->>'language', "
            "(SELECT defaults->>'language' FROM studio_preset p "
            "WHERE p.preset_key = studio_schedule.preset_key)) AS language "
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
                language=row.get("language"),
                format=row.get("format"),
                profile_key=row.get("profile_key"),
                category=row.get("category"),
                video_revision=row.get("video_revision"),
                conflict=conflict,
            )
        )
    return fired


def _manual_actuals(
    conn: Connection, since: datetime, until: datetime, limit: int
) -> list[CalendarManualActual]:
    """Independent requests use their creation timestamp, not a planned date."""
    rows = conn.execute(
        text(
            "SELECT r.request_id, r.created_at, r.schedule_key, r.profile_key, "  # noqa: S608
            "r.language AS request_language, "
            "p.format, r.status, r.video_id, v.editorial_status, v.language, "
            "k.status AS task_status, k.hold_reason, "
            "v.format AS video_format, "
            "COALESCE(i.video_revision, v.video_revision) AS video_revision, "
            "s.configuration->>'category' AS category, "
            "COALESCE(i.title, f.title, r.input_text) AS title "
            "FROM studio_request r "
            "JOIN studio_preset p ON p.preset_key = r.preset_key "
            "LEFT JOIN studio_video v ON v.video_id = r.video_id "
            "LEFT JOIN studio_schedule s ON s.schedule_key = r.schedule_key "
            "LEFT JOIN LATERAL (SELECT i.title, vp.video_revision FROM video_package vp "
            "LEFT JOIN inventory_item i ON i.package_id = vp.package_id "
            "AND i.package_revision = vp.package_revision WHERE vp.video_id = r.video_id "
            "ORDER BY vp.video_revision DESC, i.created_at DESC LIMIT 1) i ON true "
            "LEFT JOIN studio_family f ON f.family_id = v.family_id "
            "LEFT JOIN LATERAL (SELECT t.status, t.hold_reason FROM studio_task t "
            "WHERE t.request_id = r.request_id OR t.video_id = r.video_id "
            f"ORDER BY t.status = 'hold' AND NOT {SUPERSEDED_SQL} DESC, t.created_at DESC "
            "LIMIT 1) k ON true "
            "WHERE r.schedule_key IS NULL AND r.created_at >= :since AND r.created_at <= :until "
            "ORDER BY r.created_at DESC LIMIT :n"
        ),
        {"since": since, "until": until, "n": limit},
    ).all()
    return [CalendarManualActual(**dict(row._mapping)) for row in rows]


def _publication_actuals(
    conn: Connection, since: datetime, until: datetime, limit: int
) -> list[CalendarPublication]:
    """Actual publication events only; never infer publication from an attempt update timestamp."""
    rows = conn.execute(
        text(
            "SELECT p.id AS publication_id, v.video_id, e.occurred_at AS published_at, "
            "p.destination, pa.remote_url FROM publication p "
            "JOIN approval a ON a.id = p.approval_id "
            "JOIN intake_record ir ON ir.workflow_instance_id = a.workflow_instance_id "
            "JOIN video_package vp ON vp.package_id = ir.package_id "
            "AND vp.package_revision = ir.package_revision "
            "JOIN video v ON v.video_id = vp.video_id "
            "JOIN audit_event e ON e.entity_type = 'publication' "
            "AND e.entity_id = CAST(p.id AS text) "
            "AND e.action = 'publication.published' "
            "LEFT JOIN publication_attempt pa ON pa.publication_id = p.id "
            "WHERE e.occurred_at >= :since AND e.occurred_at <= :until "
            "ORDER BY e.occurred_at DESC LIMIT :n"
        ),
        {"since": since, "until": until, "n": limit},
    ).all()
    return [CalendarPublication(**dict(row._mapping)) for row in rows]


def _fired_rows(
    conn: Connection, since: datetime, until: datetime, limit: int
) -> list[dict[str, Any]]:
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
            "r.request_id, r.video_id, v.editorial_status, v.language, p.format, r.profile_key, "
            "v.video_revision, s.configuration->>'category' AS category, "
            "(SELECT a.reason_code FROM studio_task_attempt a "
            "WHERE a.task_id = t.task_id ORDER BY a.generation DESC LIMIT 1) AS reason_code "
            "FROM studio_task t "
            "LEFT JOIN LATERAL ("
            "SELECT r.request_id, r.video_id, r.profile_key FROM studio_request r "
            "WHERE r.schedule_key = t.input->>'schedule_key' "
            "AND r.idempotency_key = concat('schedule:', t.input->>'schedule_key', ':', "
            "t.input->>'slot') LIMIT 1"
            ") r ON true "
            "LEFT JOIN studio_video v ON v.video_id = r.video_id "
            "LEFT JOIN studio_schedule s ON s.schedule_key = t.input->>'schedule_key' "
            "LEFT JOIN studio_preset p ON p.preset_key = s.preset_key "
            "WHERE t.kind = 'discover' AND t.input->>'schedule_key' IS NOT NULL "
            "AND t.created_at >= :since AND t.created_at <= :until "
            "ORDER BY t.created_at DESC LIMIT :n"
        ),
        {"since": since, "until": until, "n": limit},
    ).all()
    return [dict(row._mapping) for row in rows]


def build_calendar(
    conn: Connection,
    *,
    now: datetime,
    upcoming_days: int,
    history_days: int,
    schedule_key: str | None = None,
    category: str | None = None,
    language: str | None = None,
    video_format: str | None = None,
    status: str | None = None,
    profile_key: str | None = None,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
) -> StudioCalendarView:
    """Assemble the whole calendar in one read transaction."""
    days_ahead = max(1, min(upcoming_days, MAX_UPCOMING_DAYS))
    days_back = max(1, min(history_days, MAX_HISTORY_DAYS))
    lower = from_time or now - timedelta(days=days_back)
    upper = to_time or now + timedelta(days=days_ahead)
    if lower.tzinfo is None or upper.tzinfo is None or lower >= upper:
        raise ValueError("Calendar range must contain ordered timezone-aware timestamps")
    if upper - lower > timedelta(days=365):
        raise ValueError("Calendar range cannot exceed 365 days")
    horizon = CalendarHorizon(
        from_time=lower,
        to_time=upper,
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
        schedule_language = str(configuration.get("language") or defaults.get("language") or "")
        schedule_format = str(preset.get("format") or defaults.get("format") or "")
        topic = configuration.get("specific_topic")
        planned = str(topic) if topic else None
        conflict: CalendarConflict | None = None
        if (
            planned
            and schedule_language
            and schedule_format
            and titles.known(schedule_language, schedule_format, planned)
        ):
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
                language=schedule_language or None,
                format=schedule_format or None,
                planned_topic=planned,
                next_fire_at=row["next_fire_at"],
            )
        )
        if (
            row["archived_at"] is not None
            or not row["active"]
            or (schedule_key and key != schedule_key)
            or (category and configuration.get("category") != category)
            or (language and schedule_language != language)
            or (video_format and schedule_format != video_format)
            or (profile_key and row["profile_key"] != profile_key)
        ):
            continue
        upcoming.extend(
            _upcoming(
                row,
                zone=zone,
                now=max(now, horizon.from_time),
                until=horizon.to_time,
                topic=planned,
                conflict=conflict,
            )
        )

    # One row more than is shown tells a full list from one that was cut.
    probe = OCCURRENCE_LIMIT + 1
    fired_rows = _fired_rows(conn, horizon.from_time, horizon.to_time, probe)
    manual_actuals = _manual_actuals(conn, horizon.from_time, horizon.to_time, probe)
    publications = _publication_actuals(conn, horizon.from_time, horizon.to_time, probe)
    truncated: list[Literal["upcoming", "fired", "manual_actuals", "publications"]] = []
    if len(upcoming) > OCCURRENCE_LIMIT:
        truncated.append("upcoming")
    if len(fired_rows) > OCCURRENCE_LIMIT:
        truncated.append("fired")
    if len(manual_actuals) > OCCURRENCE_LIMIT:
        truncated.append("manual_actuals")
    if len(publications) > OCCURRENCE_LIMIT:
        truncated.append("publications")
    fired_rows = fired_rows[:OCCURRENCE_LIMIT]
    manual_actuals = manual_actuals[:OCCURRENCE_LIMIT]
    publications = publications[:OCCURRENCE_LIMIT]
    fired = [item for item in _fired(fired_rows, zones) if item.schedule_key in zones]
    if schedule_key:
        fired = [item for item in fired if item.schedule_key == schedule_key]
        manual_actuals = [item for item in manual_actuals if item.schedule_key == schedule_key]
    if category:
        keys = {item.schedule_key for item in listed if item.category == category}
        fired = [item for item in fired if item.schedule_key in keys]
        manual_actuals = [item for item in manual_actuals if item.category == category]
    if language:
        fired = [item for item in fired if item.language == language]
        manual_actuals = [
            item
            for item in manual_actuals
            if item.request_language == language or item.language == language
        ]
    if video_format:
        fired = [item for item in fired if item.format == video_format]
        manual_actuals = [item for item in manual_actuals if item.video_format == video_format]
    if profile_key:
        fired = [item for item in fired if item.profile_key == profile_key]
        manual_actuals = [item for item in manual_actuals if item.profile_key == profile_key]
    if status:
        fired = [item for item in fired if item.editorial_status == status]
        manual_actuals = [item for item in manual_actuals if item.editorial_status == status]
    if language or video_format or status:
        video_filters = conn.execute(
            text(
                "SELECT v.video_id, v.language, v.format, v.editorial_status "
                "FROM studio_video v WHERE v.language = COALESCE(CAST(:lang AS text), v.language) "
                "AND v.format = COALESCE(CAST(:format AS text), v.format) "
                "AND v.editorial_status = COALESCE(CAST(:status AS text), v.editorial_status)"
            ),
            {"lang": language, "format": video_format, "status": status},
        ).all()
        allowed_videos = {row.video_id for row in video_filters}
        fired = [item for item in fired if item.video_id is None or item.video_id in allowed_videos]
        manual_actuals = [
            item
            for item in manual_actuals
            if item.video_id is None or item.video_id in allowed_videos
        ]
        publications = [item for item in publications if item.video_id in allowed_videos]
    return StudioCalendarView(
        generated_at=now,
        horizon=horizon,
        schedules=listed,
        upcoming=upcoming[:OCCURRENCE_LIMIT],
        fired=fired[:OCCURRENCE_LIMIT],
        manual_actuals=manual_actuals[:OCCURRENCE_LIMIT],
        publications=publications[:OCCURRENCE_LIMIT],
        occurrence_limit=OCCURRENCE_LIMIT,
        truncated=truncated,
    )
