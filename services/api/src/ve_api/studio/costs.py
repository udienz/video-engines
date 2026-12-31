"""What Studio tasks cost, and the limits that stop a runaway automatic mode.

An attempt reports ``total_cost_usd`` (the session) and ``image_cost_usd`` (the image generator,
summed by the runner client). ``record`` stores them once per attempt. ``blocked`` says which
queued tasks may not be claimed now: an AI task is held back when today's total, today's total
of its preset, or the total of its Video has reached the limit set in the managed settings. The
day and the Video are limited in tokens too, because many routers report no price. The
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
DAILY_TOKENS = app_settings.DAILY_TOKENS_KEY
VIDEO_TOKENS = app_settings.VIDEO_TOKENS_KEY
MILLION = 1_000_000
# The tokens of attempt ``a``, as production_view._session counts them: the sessions in ``agents``
# when there are any, otherwise the report itself. The cache is counted apart from the input, except
# in OpenCode reports from before 2026-12-31, whose input includes it.
TOKENS_SQL = """(
SELECT COALESCE(sum(greatest((n.value #>> '{}')::numeric, 0)), 0)
FROM jsonb_array_elements(CASE
    WHEN jsonb_typeof(a.usage #> '{usage,agents}') = 'array'
        AND a.usage #> '{usage,agents}' <> '[]'
    THEN a.usage #> '{usage,agents}'
    ELSE jsonb_build_array(jsonb_build_object('tokens', a.usage -> 'usage')) END) AS s(agent)
CROSS JOIN LATERAL jsonb_each(CASE
    WHEN jsonb_typeof(s.agent -> 'tokens') = 'object' THEN s.agent -> 'tokens'
    ELSE '{}' END) AS n
WHERE jsonb_typeof(n.value) = 'number' AND n.key IN ('input_tokens', 'output_tokens',
    'cache_read_input_tokens', 'cache_creation_input_tokens'))"""
MAX_REPORTED_USD = 1000.0
SOURCES = {"total_cost_usd": "session", "image_cost_usd": "image"}
BASES = ("actual", "estimated", "unknown")
# How far back a measured per-engine average is trusted, and how many samples it needs.
MEASURED_DAYS = 30
MEASURED_SAMPLES = 3


def _number_sql(key: str) -> str:
    """The number attempt ``a`` reported under ``key``, or NULL."""
    return (
        f"CASE WHEN jsonb_typeof(a.usage -> '{key}') = 'number' "
        f"THEN (a.usage ->> '{key}')::numeric END"
    )


# What one finished AI task of each kind and format usually takes. Only a succeeded attempt reports
# its use, so a task has one row here; one that reported no tokens is unknown, not free.
_USUAL = text(
    f"""
    WITH used AS (
        SELECT t.kind, v.format, t.attempts, {TOKENS_SQL} AS tokens,
            {_number_sql("num_turns")} AS steps, {_number_sql("duration_ms")} AS ms,
            COALESCE({_number_sql("total_cost_usd")}, 0) > 0 AS priced
        FROM studio_task_attempt a
        JOIN studio_task t USING (task_id)
        LEFT JOIN studio_video v USING (video_id)
        WHERE a.outcome = 'succeeded' AND t.kind = ANY(:ai) AND t.updated_at >= :since
    )
    SELECT kind, format, count(*) AS samples,
        count(*) FILTER (WHERE attempts > 1) AS retried,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY tokens) AS tokens,
        percentile_cont(0.9) WITHIN GROUP (ORDER BY tokens) AS tokens_high,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY steps) AS steps,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY ms) / 1000 AS seconds,
        bool_or(priced) AS priced
    FROM used WHERE tokens > 0
    GROUP BY kind, format HAVING count(*) >= :samples
    ORDER BY kind, format
    """  # noqa: S608 - static
)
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
    """The limits in force; the token limits count millions, and 0 there means no limit."""
    values: dict[str, Any] = {VIDEO_TOKENS: app_settings.VIDEO_TOKENS_DEFAULT}
    values |= app_settings.stored(conn)
    return {
        key: float(values[key])
        if isinstance(values.get(key), int | float) and values[key]
        else None
        for key in (DAILY, PRESET_DAILY, VIDEO, DAILY_TOKENS, VIDEO_TOKENS)
    }


def _day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def tokens_today(conn: Connection, now: datetime) -> float:
    return float(
        conn.execute(
            text(
                f"SELECT COALESCE(sum({TOKENS_SQL}), 0) FROM studio_cost c "  # noqa: S608 - static
                "JOIN studio_task_attempt a USING (attempt_id) "
                "WHERE c.source = 'session' AND c.created_at >= :d"
            ),
            {"d": _day_start(now)},
        ).scalar_one()
    )


def reached(conn: Connection, now: datetime) -> list[dict[str, Any]]:
    """Every limit that is used up now: what it covers, how much was used, and in which unit."""
    found = limits(conn)
    daily, per_preset, per_video = found[DAILY], found[PRESET_DAILY], found[VIDEO]
    daily_tokens, video_tokens = found[DAILY_TOKENS], found[VIDEO_TOKENS]
    day = _day_start(now)
    out: list[dict[str, Any]] = []

    def add(scope: str, spent: Any, limit: float, unit: str) -> None:
        out.append({"scope": scope, "spent": float(spent), "limit": limit, "unit": unit})

    if daily is not None:
        spent = conn.execute(
            text("SELECT COALESCE(sum(usd), 0) FROM studio_cost WHERE created_at >= :d"),
            {"d": day},
        ).scalar_one()
        if spent >= daily:
            add("daily", spent, daily, "usd")
    if daily_tokens is not None:
        used = tokens_today(conn, now)
        if used >= daily_tokens * MILLION:
            add("daily", used, daily_tokens * MILLION, "tokens")
    if per_preset is not None:
        for row in conn.execute(
            text(
                "SELECT preset_key, sum(usd) AS usd FROM studio_cost WHERE created_at >= :d "
                "AND preset_key IS NOT NULL GROUP BY preset_key HAVING sum(usd) >= :l"
            ),
            {"d": day, "l": per_preset},
        ):
            add(f"preset:{row.preset_key}", row.usd, per_preset, "usd")
    if per_video is not None:
        for row in conn.execute(
            text(
                "SELECT video_id, sum(usd) AS usd FROM studio_cost WHERE video_id IS NOT NULL "
                "GROUP BY video_id HAVING sum(usd) >= :l"
            ),
            {"l": per_video},
        ):
            add(f"video:{row.video_id}", row.usd, per_video, "usd")
    if video_tokens is not None:
        # Only Videos with an AI task waiting: a finished one has nothing to hold back.
        for row in conn.execute(
            text(
                f"SELECT c.video_id, sum({TOKENS_SQL}) AS tokens FROM studio_cost c "  # noqa: S608
                "JOIN studio_task_attempt a USING (attempt_id) WHERE c.source = 'session' "
                "AND c.video_id IN (SELECT video_id FROM studio_task "
                "WHERE status = 'queued' AND kind = ANY(:ai)) "
                f"GROUP BY c.video_id HAVING sum({TOKENS_SQL}) >= :l"
            ),
            {"ai": list(AI_KINDS), "l": video_tokens * MILLION},
        ):
            add(f"video:{row.video_id}", row.tokens, video_tokens * MILLION, "tokens")
    return out


def blocked(conn: Connection, now: datetime) -> dict[str, Any]:
    """What a claim must skip: all AI kinds, some presets, some Videos (and tell the owner once)."""
    out: dict[str, Any] = {"all": False, "presets": [], "videos": []}
    for item in reached(conn, now):
        what, _, name = item["scope"].partition(":")
        if what == "daily":
            out["all"] = True
        else:
            out[f"{what}s"].append(name)
        enqueue_studio_cost_limit(
            conn, item["scope"], item["spent"], item["limit"], item["unit"], now=now
        )
    return out


def holds(conn: Connection, video_id: str, preset_key: str | None, now: datetime) -> bool:
    """Whether a limit keeps this Video's queued AI tasks waiting."""
    scopes = {"daily", f"video:{video_id}", f"preset:{preset_key}"}
    return any(item["scope"] in scopes for item in reached(conn, now))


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


def usual(conn: Connection, now: datetime) -> list[dict[str, Any]]:
    """Median (and 90th percentile) use per task kind and Video format, from this ledger.

    ``estimated_idr`` follows the rule of the Production tab: only for sessions whose provider
    reports no price, and only while the owner's price per token is set.
    """
    price = app_settings.token_price_idr(conn)
    rows = conn.execute(
        _USUAL,
        {
            "ai": list(AI_KINDS),
            "since": now - timedelta(days=MEASURED_DAYS),
            "samples": MEASURED_SAMPLES,
        },
    ).all()
    return [
        {
            "kind": r.kind,
            "format": r.format,
            "samples": r.samples,
            "retried": r.retried,
            "tokens": float(r.tokens),
            "tokens_high": float(r.tokens_high),
            "steps": None if r.steps is None else float(r.steps),
            "seconds": None if r.seconds is None else float(r.seconds),
            "estimated_idr": float(r.tokens) * price / MILLION if price and not r.priced else None,
        }
        for r in rows
    ]


def summary(conn: Connection, now: datetime, days: int = 7) -> dict[str, Any]:
    """Cost per day, per preset today, and the limits; for the owner's screen.

    ``estimated_idr`` is what the sessions without a price from their provider cost at the owner's
    price per token; it stands beside the reported dollars.
    """
    day = _day_start(now)
    price = app_settings.token_price_idr(conn)
    unpriced = (
        f"COALESCE(sum({TOKENS_SQL}) FILTER (WHERE c.source = 'session' AND c.usd = 0), 0) "
        "AS unpriced FROM studio_cost c LEFT JOIN studio_task_attempt a USING (attempt_id) "
    )
    per_day = conn.execute(
        text(
            f"SELECT date_trunc('day', c.created_at)::date AS day, sum(c.usd) AS usd, {unpriced}"
            "WHERE c.created_at >= :s GROUP BY 1 ORDER BY 1 DESC"
        ),
        {"s": day - timedelta(days=days - 1)},
    ).all()
    per_preset = conn.execute(
        text(
            f"SELECT COALESCE(c.preset_key, '') AS preset_key, sum(c.usd) AS usd, {unpriced}"
            "WHERE c.created_at >= :d GROUP BY 1 ORDER BY 2 DESC"
        ),
        {"d": day},
    ).all()

    def spent(row: Any) -> dict[str, float | None]:
        estimate = float(row.unpriced) * price / MILLION if price and row.unpriced else None
        return {"usd": float(row.usd), "estimated_idr": estimate}

    found = limits(conn)
    return {
        "today_usd": float(sum(r.usd for r in per_day if r.day == day.date())),
        "days": [{"day": r.day.isoformat(), **spent(r)} for r in per_day],
        "presets": [{"preset_key": r.preset_key, **spent(r)} for r in per_preset],
        "limits": {
            "daily_usd": found[DAILY],
            "preset_daily_usd": found[PRESET_DAILY],
            "video_usd": found[VIDEO],
            "daily_tokens_million": found[DAILY_TOKENS],
            "video_tokens_million": found[VIDEO_TOKENS],
        },
        "today_tokens": tokens_today(conn, now),
        "reached": reached(conn, now),
        "usual": usual(conn, now),
    }
