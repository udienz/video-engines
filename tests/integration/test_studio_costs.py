"""The cost ledger: what a finished attempt reports, and the limits that stop AI tasks."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, text

from ve_api.studio import costs, queue
from ve_orchestrator import app_settings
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


def test_a_video_limit_holds_only_that_video(engine: Engine) -> None:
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
    _set(engine, "studio.cost.video_usd", 1)
    with engine.begin() as conn:
        first = queue.claim(conn, "r1", ["revise"], utcnow())
    assert first is not None
    _finish(engine, first, {"total_cost_usd": 5})
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO studio_task (kind, video_id, max_attempts) VALUES ('revise', :v, 2)"),
            {"v": first.video_id},
        )
    other = _claim(engine, ["revise"])
    assert other is not None and other.video_id != first.video_id  # the other Video still runs
    assert _claim(engine, ["revise"]) is None  # the first Video's second task waits
