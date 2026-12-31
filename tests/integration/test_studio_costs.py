"""The cost ledger: what a finished attempt reports, and the limits that stop AI tasks."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, text

from ve_api.studio import costs, queue
from ve_orchestrator import app_settings, notifications
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

pytestmark = pytest.mark.integration

ACTOR = audit.Actor("user", "owner")


def _add(engine: Engine, kind: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO studio_task (kind, max_attempts) VALUES (:k, 2)"), {"k": kind}
        )


def _claim(engine: Engine, kinds: list[str]) -> queue.Claim | None:
    with engine.begin() as conn:
        return queue.claim(conn, "r1", kinds, utcnow())


def _finish(engine: Engine, claim: queue.Claim, usage: dict[str, object]) -> None:
    with engine.begin() as conn:
        attempt = queue.current_attempt(conn, claim.attempt_id, claim.generation)
        queue.complete(conn, attempt, usage=usage, now=utcnow())


def _set(engine: Engine, key: str, value: float | None) -> None:
    with engine.begin() as conn:
        app_settings.put(conn, key, None if value is None else str(value), actor=ACTOR)


def _spent(engine: Engine) -> dict[str, float]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT source, sum(usd) FROM studio_cost GROUP BY source")).all()
    return {r[0]: float(r[1]) for r in rows}


def test_an_attempt_records_what_it_reported_and_ignores_bad_amounts(engine: Engine) -> None:
    _add(engine, "translate")
    claim = _claim(engine, ["translate"])
    assert claim is not None
    _finish(engine, claim, {"total_cost_usd": 0.42, "image_cost_usd": 0.1})
    assert _spent(engine) == {"session": 0.42, "image": 0.1}
    _add(engine, "translate")
    claim = _claim(engine, ["translate"])
    assert claim is not None
    _finish(engine, claim, {"total_cost_usd": -3, "image_cost_usd": "free"})
    assert _spent(engine) == {"session": 0.42, "image": 0.1}  # nothing new


def test_a_daily_limit_holds_ai_tasks_and_claims_resume_when_it_is_raised(engine: Engine) -> None:
    _add(engine, "translate")
    claim = _claim(engine, ["translate"])
    assert claim is not None
    _finish(engine, claim, {"total_cost_usd": 2.0})
    _set(engine, "studio.cost.daily_usd", 1.5)
    _add(engine, "translate")
    _add(engine, "package")
    assert _claim(engine, ["translate"]) is None  # over the limit: the AI task waits
    packaged = _claim(engine, ["translate", "package"])
    assert packaged is not None and packaged.kind == "package"  # no AI, never held back
    with engine.connect() as conn:
        status = conn.execute(
            text("SELECT status FROM studio_task WHERE kind = 'translate' AND status = 'queued'")
        ).scalar_one()
        notes = conn.execute(
            text("SELECT count(*) FROM notification WHERE kind = 'studio.cost_limit'")
        ).scalar_one()
    assert status == "queued" and notes == 1
    assert _claim(engine, ["translate"]) is None
    with engine.connect() as conn:  # asking again the same day sends no second notice
        assert (
            conn.execute(
                text("SELECT count(*) FROM notification WHERE kind = 'studio.cost_limit'")
            ).scalar_one()
            == 1
        )
    _set(engine, "studio.cost.daily_usd", 10)
    resumed = _claim(engine, ["translate"])
    assert resumed is not None and resumed.kind == "translate"


def test_the_ledger_names_the_engine_and_how_sure_the_amount_is(engine: Engine) -> None:
    _add(engine, "translate")
    claim = _claim(engine, ["translate"])
    assert claim is not None
    _finish(engine, claim, {"total_cost_usd": 0.5, "engine": "claude"})
    _add(engine, "translate")
    claim = _claim(engine, ["translate"])
    assert claim is not None
    _finish(engine, claim, {"engine": "codex"})  # this CLI reports no amount at all
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT engine, basis, usd FROM studio_cost ORDER BY usd DESC")
        ).all()
    assert [(r.engine, r.basis) for r in rows] == [("claude", "actual"), ("codex", "unknown")]
    assert float(rows[1].usd) == 0  # visible as unknown, not silently missing


def test_the_budget_block_carries_only_measured_engine_costs(engine: Engine) -> None:
    for _ in range(3):
        _add(engine, "translate")
        claim = _claim(engine, ["translate"])
        assert claim is not None
        _finish(engine, claim, {"total_cost_usd": 1.0, "engine": "claude"})
    _add(engine, "translate")
    claim = _claim(engine, ["translate"])
    assert claim is not None
    _finish(engine, claim, {"total_cost_usd": 4.0, "engine": "codex"})
    _set(engine, "studio.cost.daily_usd", 10)
    with engine.begin() as conn:
        found = costs.budget(conn, utcnow())
    assert found["engine_avg_usd"] == {"claude": 1.0}  # one sample is not enough to act on
    assert found["engine_samples"] == {"claude": 3, "codex": 1}
    assert (found["daily_limit_usd"], found["spent_today_usd"]) == (10.0, 7.0)
    assert found["remaining_usd"] == 3.0


def _two_videos_to_revise(engine: Engine) -> None:
    with engine.begin() as conn:
        for name in ("a", "b"):
            conn.execute(
                text("INSERT INTO studio_topic (topic_id, title, brand_id) VALUES (:t, 't', 'x')"),
                {"t": f"TOP-{name}"},
            )
            conn.execute(
                text(
                    "INSERT INTO studio_family (family_id, family_slug, topic_id, title) "
                    "VALUES (:f, :f, :t, :f)"
                ),
                {"f": f"fam-{name}", "t": f"TOP-{name}"},
            )
            conn.execute(
                text(
                    "INSERT INTO studio_preset (preset_key, title, brand_id, format, defaults, source_sha) "
                    "VALUES (:p, :p, 'x', 'short', '{}', 'sha') ON CONFLICT DO NOTHING"
                ),
                {"p": "pre"},
            )
            conn.execute(
                text(
                    "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
                    "preset_key, mode) VALUES (:v, :f, 'id', 'short', 'std', 'pre', 'automatic')"
                ),
                {"v": f"{name}_id_short_std", "f": f"fam-{name}"},
            )
            conn.execute(
                text(
                    "INSERT INTO studio_task (kind, video_id, max_attempts) VALUES "
                    "('revise', :v, 2)"
                ),
                {"v": f"{name}_id_short_std"},
            )


@pytest.mark.parametrize(
    ("key", "limit", "usage", "unit"),
    [
        ("studio.cost.video_usd", 1, {"total_cost_usd": 5}, "usd"),
        # A router that reports no price still reports tokens, in one of two shapes.
        (
            "studio.token.video_million",
            2,
            {"usage": {"input_tokens": 1_500_000, "output_tokens": 600_000}},
            "tokens",
        ),
        (
            "studio.token.video_million",
            2,
            {
                "usage": {
                    "input_tokens": 1,  # the last session again, already in the history
                    "agents": [
                        {"tokens": {"input_tokens": 900_000, "output_tokens": 50_000}},
                        {"tokens": {"input_tokens": 50_000, "cache_read_input_tokens": 1_100_000}},
                    ],
                }
            },
            "tokens",
        ),
    ],
)
def test_a_video_limit_holds_only_that_video(
    engine: Engine, key: str, limit: float, usage: dict[str, object], unit: str
) -> None:
    _two_videos_to_revise(engine)
    _set(engine, key, limit)
    with engine.begin() as conn:
        first = queue.claim(conn, "r1", ["revise"], utcnow())
    assert first is not None
    _finish(engine, first, usage)
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO studio_task (kind, video_id, max_attempts) VALUES ('revise', :v, 2)"),
            {"v": first.video_id},
        )
    other = _claim(engine, ["revise"])
    assert other is not None and other.video_id != first.video_id  # the other Video still runs
    assert _claim(engine, ["revise"]) is None  # the first Video's second task waits
    with engine.connect() as conn:
        reached = costs.summary(conn, utcnow())["reached"]
    assert [(r["scope"], r["unit"], r["limit"]) for r in reached] == [
        (f"video:{first.video_id}", unit, limit if unit == "usd" else limit * 1_000_000)
    ]
    _set(engine, key, 100)
    resumed = _claim(engine, ["revise"])
    assert resumed is not None and resumed.video_id == first.video_id


def test_a_daily_token_limit_holds_ai_tasks_and_zero_means_no_limit(engine: Engine) -> None:
    _add(engine, "translate")
    claim = _claim(engine, ["translate"])
    assert claim is not None
    _finish(engine, claim, {"usage": {"input_tokens": 3_000_000, "output_tokens": 0}})
    _add(engine, "translate")
    _set(engine, "studio.token.daily_million", 2.5)
    assert _claim(engine, ["translate"]) is None
    # A provider without prices is an estimate for the day, never a day that cost nothing.
    _set(engine, "studio.token.price_idr", 230)
    with engine.connect() as conn:
        today = costs.summary(conn, utcnow())["days"][0]
        assert (today["usd"], today["estimated_idr"]) == (0, 690)
        message = notifications.format_message(
            "studio.cost_limit",
            conn.execute(
                text("SELECT payload FROM notification WHERE kind = 'studio.cost_limit'")
            ).scalar_one(),
            None,
        )
    assert "3.0 of 2.5 million tokens" in message
    _set(engine, "studio.token.daily_million", 0)
    assert _claim(engine, ["translate"]) is not None


def test_a_video_has_a_token_limit_without_any_setting(engine: Engine) -> None:
    with engine.connect() as conn:
        assert costs.limits(conn)[costs.VIDEO_TOKENS] == 12
        assert costs.limits(conn)[costs.DAILY_TOKENS] is None


def test_the_usual_use_of_a_task_is_its_median_and_needs_enough_samples(engine: Engine) -> None:
    def usual() -> list[dict[str, object]]:
        with engine.connect() as conn:
            return costs.summary(conn, utcnow())["usual"]

    reports: list[dict[str, object]] = [
        # OpenCode and Claude name their cache apart; an older row counted it in the input.
        {
            "num_turns": 10,
            "duration_ms": 60_000,
            "usage": {"input_tokens": 1_000_000, "cache_read_input_tokens": 900_000},
        },
        {"num_turns": 30, "duration_ms": 180_000, "usage": {"input_tokens": 2_000_000}},
        {"usage": {"input_tokens": 9_000_000, "output_tokens": 0}},
        {},  # reported nothing: not a free session
    ]
    for done, report in enumerate(reports):
        if done < costs.MEASURED_SAMPLES:
            assert usual() == []
        _add(engine, "translate")
        claim = _claim(engine, ["translate"])
        assert claim is not None
        _finish(engine, claim, report)
    [row] = usual()
    assert (row["kind"], row["format"], row["samples"], row["retried"]) == ("translate", None, 3, 0)
    assert (row["tokens"], row["steps"], row["seconds"]) == (2_000_000, 20, 120)
    assert 2_000_000 < float(str(row["tokens_high"])) <= 9_000_000
    assert row["estimated_idr"] == pytest.approx(460)  # 230 per million, the default price
    _set(engine, "studio.token.price_idr", 0)
    assert usual()[0]["estimated_idr"] is None
