"""What Studio tasks cost, and the limits that stop a runaway automatic mode.

An attempt reports ``total_cost_usd`` (the session) and ``image_cost_usd`` (the image generator,
summed by the runner client). ``record`` stores them once per attempt. ``blocked`` says which
queued tasks may not be claimed now: an AI task is held back when today's total, today's total
of its preset, or the total of its Video has reached the limit set in the managed settings. The
task stays ``queued`` and claims resume when the limit is raised or the next day starts. Only
``package`` takes no AI, so it is never held back.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from ve_orchestrator import app_settings
from ve_orchestrator.notifications import enqueue_studio_cost_limit

AI_KINDS = ("discover", "develop", "revise", "translate", "scene_visual")
DAILY = "studio.cost.daily_usd"
PRESET_DAILY = "studio.cost.preset_daily_usd"
VIDEO = "studio.cost.video_usd"
MAX_REPORTED_USD = 1000.0
SOURCES = {"total_cost_usd": "session", "image_cost_usd": "image"}
BASES = ("actual", "estimated", "unknown")
# How far back a measured per-engine average is trusted, and how many samples it needs.
MEASURED_DAYS = 30
MEASURED_SAMPLES = 3
ENGINES = ("claude", "codex", "opencode")


def _amount(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) and 0 <= number <= MAX_REPORTED_USD else None


def _engine(usage: dict[str, Any]) -> str | None:
    """The engine an attempt reported, if it is one this deployment knows."""
    engine = usage.get("engine")
    return engine if isinstance(engine, str) and engine in ENGINES else None


def _basis(usage: dict[str, Any]) -> str:
    basis = usage.get("cost_basis")
    return basis if basis in BASES else "actual"


def record(
    conn: Connection, attempt_id: Any, task_id: Any, usage: dict[str, Any], now: datetime
) -> None:
    """Store what an attempt cost, and which engine spent it.

    A session row is always written: when the engine reports no amount at all the row is zero
    with ``basis = 'unknown'``, so the spend is visible instead of silently missing. The unique
    key on (attempt, source) keeps a retried report from charging twice.
    """
    task = conn.execute(
        text(
            "SELECT t.kind, t.video_id, v.preset_key FROM studio_task t "
            "LEFT JOIN studio_video v USING (video_id) WHERE t.task_id = :t"
        ),
        {"t": task_id},
    ).one()
    engine = _engine(usage)
    for key, source in SOURCES.items():
        usd = _amount(usage.get(key))
        if usd is None and source != "session":
            continue
        conn.execute(
            text(
                "INSERT INTO studio_cost (attempt_id, task_id, video_id, preset_key, kind, "
                "source, engine, basis, usd, created_at) "
                "VALUES (:a, :t, :v, :p, :k, :s, :e, :b, :u, :n) "
                "ON CONFLICT (attempt_id, source) DO NOTHING"
            ),
            {
                "a": attempt_id,
                "t": task_id,
                "v": task.video_id,
                "p": task.preset_key,
                "k": task.kind,
                "s": source,
                "e": engine if source == "session" else None,
                # An amount that was reported is not "unknown": an image keeps its price when
                # the session beside it reported none.
                "b": "unknown"
                if usd is None
                else ("estimated" if _basis(usage) == "estimated" else "actual"),
                "u": usd if usd is not None else 0,
                "n": now,
            },
        )


def limits(conn: Connection) -> dict[str, float | None]:
    values = app_settings.stored(conn)
    return {
        key: float(values[key]) if isinstance(values.get(key), int | float) else None
        for key in (DAILY, PRESET_DAILY, VIDEO)
    }


def _day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def blocked(conn: Connection, now: datetime) -> dict[str, Any]:
    """What a claim must skip: all AI kinds, some presets, some Videos (and tell the owner once)."""
    found = limits(conn)
    daily, per_preset, per_video = found[DAILY], found[PRESET_DAILY], found[VIDEO]
    day = _day_start(now)
    out: dict[str, Any] = {"all": False, "presets": [], "videos": []}
    if daily is not None:
        spent = conn.execute(
            text("SELECT COALESCE(sum(usd), 0) FROM studio_cost WHERE created_at >= :d"),
            {"d": day},
        ).scalar_one()
        if spent >= daily:
            out["all"] = True
            enqueue_studio_cost_limit(conn, "daily", float(spent), daily, now=now)
    if per_preset is not None:
        for row in conn.execute(
            text(
                "SELECT preset_key, sum(usd) AS usd FROM studio_cost WHERE created_at >= :d "
                "AND preset_key IS NOT NULL GROUP BY preset_key HAVING sum(usd) >= :l"
            ),
            {"d": day, "l": per_preset},
        ):
            out["presets"].append(row.preset_key)
            scope = f"preset:{row.preset_key}"
            enqueue_studio_cost_limit(conn, scope, float(row.usd), per_preset, now=now)
    if per_video is not None:
        for row in conn.execute(
            text(
                "SELECT video_id, sum(usd) AS usd FROM studio_cost WHERE video_id IS NOT NULL "
                "GROUP BY video_id HAVING sum(usd) >= :l"
            ),
            {"l": per_video},
        ):
            out["videos"].append(row.video_id)
            scope = f"video:{row.video_id}"
            enqueue_studio_cost_limit(conn, scope, float(row.usd), per_video, now=now)
    return out


def budget(conn: Connection, now: datetime) -> dict[str, Any]:
    """What a claim may still spend, and what each engine has actually cost.

    The averages are measurements from this ledger, not a price list. An engine with fewer than
    ``MEASURED_SAMPLES`` actual samples is left out, so the runner falls back to its configured
    order instead of acting on a guess.
    """
    found = limits(conn)
    daily = found[DAILY]
    spent = float(
        conn.execute(
            text("SELECT COALESCE(sum(usd), 0) FROM studio_cost WHERE created_at >= :d"),
            {"d": _day_start(now)},
        ).scalar_one()
    )
    measured = conn.execute(
        text(
            "SELECT engine, avg(usd) AS avg_usd, count(*) AS samples FROM studio_cost "
            "WHERE source = 'session' AND engine IS NOT NULL AND basis = 'actual' AND usd > 0 "
            "AND created_at >= :since GROUP BY engine"
        ),
        {"since": now - timedelta(days=MEASURED_DAYS)},
    ).all()
    return {
        "daily_limit_usd": daily,
        "spent_today_usd": spent,
        "remaining_usd": None if daily is None else max(daily - spent, 0.0),
        "engine_avg_usd": {
            r.engine: round(float(r.avg_usd), 6) for r in measured if r.samples >= MEASURED_SAMPLES
        },
        "engine_samples": {r.engine: int(r.samples) for r in measured},
        "min_samples": MEASURED_SAMPLES,
        "measured_days": MEASURED_DAYS,
    }


def summary(conn: Connection, now: datetime, days: int = 7) -> dict[str, Any]:
    """Cost per day, per preset today, and the limits; for the owner's screen."""
    day = _day_start(now)
    per_day = conn.execute(
        text(
            "SELECT date_trunc('day', created_at)::date AS day, sum(usd) AS usd FROM studio_cost "
            "WHERE created_at >= :s GROUP BY 1 ORDER BY 1 DESC"
        ),
        {"s": day - timedelta(days=days - 1)},
    ).all()
    per_preset = conn.execute(
        text(
            "SELECT COALESCE(preset_key, '') AS preset_key, sum(usd) AS usd FROM studio_cost "
            "WHERE created_at >= :d GROUP BY 1 ORDER BY 2 DESC"
        ),
        {"d": day},
    ).all()
    found = limits(conn)
    return {
        "today_usd": float(sum(r.usd for r in per_day if r.day == day.date())),
        "days": [{"day": r.day.isoformat(), "usd": float(r.usd)} for r in per_day],
        "presets": [{"preset_key": r.preset_key, "usd": float(r.usd)} for r in per_preset],
        "limits": {
            "daily_usd": found[DAILY],
            "preset_daily_usd": found[PRESET_DAILY],
            "video_usd": found[VIDEO],
        },
    }
