"""Schedules that make Videos on their own.

A claim fires every due schedule first, so no timer lives in the engine: a ``discover`` task is
queued, a runner picks a topic, and the brief it writes becomes a Studio request (see
``workflow.after_discover``). A schedule fires at most once per occurrence (a missed occurrence is
not made up).

Resume-First holds an occurrence back only while this schedule has work a runner will pick up
(``queued`` or ``claimed``). A Video that waits for the owner — a picture to choose, a review, a
note, a retry — is logged as ``studio.schedule.owner_pending`` and never freezes later occurrences;
``studio.schedule.backlog_limit`` (default 3) stops a schedule that nobody watches from filling the
backlog (``studio.schedule.backlog_full``). The queue resumes the existing tasks first.

    python -m ve_api.studio.schedule set --key daily --cron "35 3,9,15,21 * * *" \
        --preset science-short --mode automatic [--shadow] [--inactive]
    python -m ve_api.studio.schedule list
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime

from sqlalchemy import Connection, text

from ve_api import SERVICE_NAME
from ve_api.studio import cron
from ve_orchestrator import app_settings, notifications
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_persistence.schema import STUDIO_MODES
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging

log = logging.getLogger(SERVICE_NAME)
SYSTEM = audit.Actor("system", "studio-schedule")
TITLE_LIMIT = 1000
BACKLOG_LIMIT = "studio.schedule.backlog_limit"
DEFAULT_BACKLOG = 3


def existing_titles(conn: Connection) -> list[str]:
    rows = conn.execute(
        text(
            "SELECT title FROM studio_topic UNION SELECT title FROM studio_family "
            "ORDER BY title LIMIT :n"
        ),
        {"n": TITLE_LIMIT},
    ).all()
    return [row.title for row in rows]


def fire_due(conn: Connection, now: datetime) -> int:
    """Queue a ``discover`` task for every schedule whose occurrence has come. Returns how many."""
    rows = conn.execute(
        text(
            "SELECT schedule_key, cron, preset_key, mode, shadow, production_skill, "
            "next_fire_at FROM studio_schedule "
            "WHERE active AND (next_fire_at IS NULL OR next_fire_at <= :now) "
            "FOR UPDATE SKIP LOCKED"
        ),
        {"now": now},
    ).all()
    fired = 0
    limit = backlog_limit(conn)
    for row in rows:
        following = cron.next_after(cron.parse(row.cron), now)
        running = _running(conn, row.schedule_key)
        open_videos = _open_videos(conn, row.schedule_key)
        full = len(open_videos) >= limit
        should_fire = row.next_fire_at is not None and not running and not full
        if running:
            log.info(
                "Resume existing editorial work before discovering another topic",
                extra={
                    "fields": {
                        "code": "studio.schedule.resume_pending",
                        "schedule_key": row.schedule_key,
                    }
                },
            )
        elif full:
            log.info(
                "The backlog of open Videos reached its limit",
                extra={
                    "fields": {
                        "code": "studio.schedule.backlog_full",
                        "schedule_key": row.schedule_key,
                        "open_videos": open_videos,
                        "limit": limit,
                    }
                },
            )
        elif should_fire and open_videos:
            # These Videos wait for the owner, not for a runner: name them and carry on.
            log.info(
                "Open Videos wait for their owner; the schedule still fires",
                extra={
                    "fields": {
                        "code": "studio.schedule.owner_pending",
                        "schedule_key": row.schedule_key,
                        "open_videos": open_videos,
                    }
                },
            )
        if should_fire:
            slot = row.next_fire_at.astimezone(cron.ZONE).strftime("%Y-%m-%dT%H:%M")
            task = {
                "schedule_key": row.schedule_key,
                "slot": slot,
                "preset_key": row.preset_key,
                "mode": row.mode,
                "shadow": row.shadow,
                "production_skill": row.production_skill,
                "existing_titles": existing_titles(conn),
            }
            task_id = conn.execute(
                text(
                    "INSERT INTO studio_task (kind, input) VALUES ('discover', CAST(:i AS jsonb)) "
                    "RETURNING task_id"
                ),
                {"i": json.dumps(task)},
            ).scalar_one()
            audit.record(
                conn,
                actor=SYSTEM,
                action="studio.schedule.fired",
                entity_type="studio_schedule",
                entity_id=row.schedule_key,
                after={"task_id": str(task_id), "slot": slot, "shadow": row.shadow},
            )
            notifications.enqueue_schedule_ran(
                conn,
                {
                    "schedule_key": row.schedule_key,
                    "preset_key": row.preset_key,
                    "mode": row.mode,
                    "shadow": row.shadow,
                },
                slot,
                now=now,
            )
            fired += 1
        conn.execute(
            text(
                "UPDATE studio_schedule SET next_fire_at = :next, "
                "last_fired_at = CASE WHEN :fired THEN :now ELSE last_fired_at END "
                "WHERE schedule_key = :k"
            ),
            {
                "next": following,
                "now": now,
                "fired": should_fire,
                "k": row.schedule_key,
            },
        )
    return fired


def _running(conn: Connection, schedule_key: str) -> bool:
    """Work this schedule already has in a runner's hands: a discover, or any task of its Videos.

    Only work that progresses by itself holds the next occurrence back (Resume-First). A Video that
    waits for its owner — a picture to choose, a review, a note, a retry — is reported, never a
    reason to freeze every later occurrence.
    """
    return (
        conn.execute(
            text(
                "SELECT 1 FROM studio_task t "
                "LEFT JOIN studio_request r ON r.request_id = t.request_id "
                "WHERE t.status IN ('queued', 'claimed') "
                "AND (t.input->>'schedule_key' = :k OR r.schedule_key = :k) LIMIT 1"
            ),
            {"k": schedule_key},
        ).first()
        is not None
    )


def _open_videos(conn: Connection, schedule_key: str) -> list[str]:
    """Work of this schedule that has not reached intake and was not closed: Videos and requests.

    A request whose ``develop`` has not run yet has no Video, so it is named by its request id.
    """
    return [
        str(row.item)
        for row in conn.execute(
            text(
                "SELECT COALESCE(v.video_id, 'request:' || r.request_id::text) AS item, "
                "COALESCE(v.created_at, r.created_at) AS since "
                "FROM studio_request r LEFT JOIN studio_video v USING (video_id) "
                "WHERE r.schedule_key = :k AND (v.video_id IS NULL OR v.editorial_status "
                "NOT IN ('approved_for_handoff', 'rejected', 'superseded')) "
                "ORDER BY since"
            ),
            {"k": schedule_key},
        )
    ]


def backlog_limit(conn: Connection) -> int:
    """Most open Videos one schedule may have before it stops starting topics.

    The owner sets ``studio.schedule.backlog_limit``. While that setting is empty this default
    keeps a schedule that nobody watches from filling the backlog: our choice, not an owner
    decision, and it is reported with the setting that changes it.
    """
    value = app_settings.stored(conn).get(BACKLOG_LIMIT)
    if isinstance(value, bool):
        return DEFAULT_BACKLOG
    if isinstance(value, int | float) and value > 0:
        return int(value)
    if isinstance(value, str) and value.strip().isdigit() and int(value) > 0:
        return int(value)  # a JSONB setting keeps "4" as text
    return DEFAULT_BACKLOG


def _editorial_open(conn: Connection, schedule_key: str) -> bool:
    """Kept for callers of the older name: does this schedule have work a runner will pick up?"""
    return _running(conn, schedule_key)


def set_schedule(
    conn: Connection,
    *,
    key: str,
    expression: str,
    preset_key: str,
    mode: str,
    shadow: bool,
    active: bool,
    now: datetime,
    production_skill: str | None = None,
    actor: audit.Actor | None = None,
) -> None:
    """Create or replace one schedule. A bad cron raises ``ValueError`` here, before any write."""
    following = cron.next_after(cron.parse(expression), now)
    conn.execute(
        text(
            "INSERT INTO studio_schedule (schedule_key, cron, preset_key, mode, shadow, active, "
            "next_fire_at, production_skill) VALUES (:k, :c, :p, :m, :s, :a, :n, :sk) "
            "ON CONFLICT (schedule_key) DO UPDATE SET cron = :c, preset_key = :p, mode = :m, "
            "shadow = :s, active = :a, next_fire_at = :n, production_skill = :sk"
        ),
        {
            "k": key,
            "c": expression,
            "p": preset_key,
            "m": mode,
            "s": shadow,
            "a": active,
            "n": following,
            "sk": production_skill,
        },
    )
    audit.record(
        conn,
        actor=actor or SYSTEM,
        action="studio.schedule.set",
        entity_type="studio_schedule",
        entity_id=key,
        after={
            "cron": expression,
            "preset_key": preset_key,
            "mode": mode,
            "shadow": shadow,
            "active": active,
            "production_skill": production_skill,
        },
    )


def list_schedules(conn: Connection) -> list[dict[str, object]]:
    rows = conn.execute(
        text(
            "SELECT schedule_key, cron, preset_key, mode, shadow, active, next_fire_at, "
            "last_fired_at, production_skill FROM studio_schedule ORDER BY schedule_key"
        )
    ).all()
    return [dict(row._mapping) for row in rows]


def set_shadow(
    conn: Connection, key: str, *, shadow: bool, actor: audit.Actor
) -> dict[str, object]:
    """The owner's switch: ``shadow = False`` makes the next Videos of the schedule real, so an
    automatic one runs to the automatic private upload. Back to shadow also cancels a real
    ``discover`` task still queued; one already running, and the Videos made, are not stopped."""
    row = conn.execute(
        text("SELECT shadow FROM studio_schedule WHERE schedule_key = :k FOR UPDATE"), {"k": key}
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such schedule", code="studio.schedule_not_found")
    if row.shadow == shadow:
        raise ConflictError(
            "The schedule is already shadow" if shadow else "The schedule is already real",
            code="studio.schedule_unchanged",
        )
    conn.execute(
        text("UPDATE studio_schedule SET shadow = :s WHERE schedule_key = :k"),
        {"s": shadow, "k": key},
    )
    dropped = 0
    if shadow:
        # A real occurrence not picked up yet is dropped. A topic search already running, and a
        # Video already made from it, keep the flag they were made with (stop_at publish).
        dropped = len(
            conn.execute(
                text(
                    "UPDATE studio_task SET status = 'cancelled', updated_at = now() "
                    "WHERE kind = 'discover' AND status = 'queued' "
                    "AND input->>'schedule_key' = :k "
                    "AND NOT coalesce((input->>'shadow')::boolean, false) RETURNING 1"
                ),
                {"k": key},
            ).all()
        )
    audit.record(
        conn,
        actor=actor,
        action="studio.schedule.shadowed" if shadow else "studio.schedule.activated",
        entity_type="studio_schedule",
        entity_id=key,
        before={"shadow": row.shadow},
        after={"shadow": shadow, **({"cancelled_discover": dropped} if shadow else {})},
    )
    found = next(s for s in list_schedules(conn) if s["schedule_key"] == key)
    return found


def set_production_skill(
    conn: Connection, key: str, *, production_skill: str | None, actor: audit.Actor
) -> dict[str, object]:
    """The owner's selector: the production skill the schedule's next Videos request.

    ``None`` clears it back to Automatic. The name is checked against the installed, verified
    production skills by the API, which owns the catalogue.
    """
    row = conn.execute(
        text("SELECT production_skill FROM studio_schedule WHERE schedule_key = :k FOR UPDATE"),
        {"k": key},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such schedule", code="studio.schedule_not_found")
    conn.execute(
        text("UPDATE studio_schedule SET production_skill = :s WHERE schedule_key = :k"),
        {"s": production_skill, "k": key},
    )
    audit.record(
        conn,
        actor=actor,
        action="studio.schedule.production_skill",
        entity_type="studio_schedule",
        entity_id=key,
        before={"production_skill": row.production_skill},
        after={"production_skill": production_skill},
    )
    found = next(s for s in list_schedules(conn) if s["schedule_key"] == key)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_api.studio.schedule")
    sub = parser.add_subparsers(dest="command", required=True)
    put = sub.add_parser("set", help="create or change a schedule")
    put.add_argument("--key", required=True)
    put.add_argument("--cron", required=True, help="five fields, Asia/Jakarta")
    put.add_argument("--preset", required=True)
    put.add_argument("--mode", required=True, choices=STUDIO_MODES)
    put.add_argument("--shadow", action="store_true")
    put.add_argument("--inactive", action="store_true")
    put.add_argument(
        "--production-skill",
        default=None,
        help="installed verified production skill (omit for Automatic)",
    )
    sub.add_parser("list", help="show the schedules")
    args = parser.parse_args(argv)
    configure_logging(SERVICE_NAME)
    try:
        engine = make_engine(load_settings(DatabaseSettings).database_url.get_secret_value())
    except ConfigurationError as exc:
        log.error(exc.message, extra={"fields": {"code": exc.code, **exc.details}})
        return 2
    with engine.begin() as conn:
        if args.command == "set":
            set_schedule(
                conn,
                key=args.key,
                expression=args.cron,
                preset_key=args.preset,
                mode=args.mode,
                shadow=args.shadow,
                active=not args.inactive,
                now=utcnow(),
                production_skill=args.production_skill,
            )
        for row in conn.execute(
            text(
                "SELECT schedule_key, cron, preset_key, mode, shadow, active, next_fire_at, "
                "last_fired_at, production_skill FROM studio_schedule ORDER BY schedule_key"
            )
        ):
            print(json.dumps(dict(row._mapping), default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
