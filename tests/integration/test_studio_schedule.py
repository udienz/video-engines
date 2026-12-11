# ruff: noqa: F811  (the imported fixtures are used by name)
"""Schedules: a claim fires what is due, a brief becomes a request, a title is never made twice,
and a shadow Video stops at the script gate."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import text
from test_studio_handoff import VIDEO, Flow, _doc, api, develop_files  # noqa: F401
from test_studio_owner import PREFIX, flow, owner_post  # noqa: F401

from ve_api.studio.schedule import fire_due, set_schedule
from ve_orchestrator.execution.transitions import utcnow

pytestmark = pytest.mark.integration


def schedule(flow: Flow, **kwargs: object) -> None:
    settings = {
        "key": "daily",
        "expression": "0 3 * * *",
        "preset_key": "science-short",
        "mode": "automatic",
        "shadow": False,
        "active": True,
    }
    with flow.engine.begin() as conn:
        # created a day ago, so the occurrence it names has come
        set_schedule(conn, **{**settings, **kwargs}, now=utcnow() - timedelta(days=1))  # type: ignore[arg-type]


def brief(title: str) -> list[dict[str, str]]:
    return [
        _doc(
            "research/briefs/2026-12-11-api-lilin.md",
            f"---\ntitle: {title}\n---\n\n# {title}\n\nSudut: ...\n",
        )
    ]


def test_a_due_schedule_queues_one_discover_task_and_waits_for_the_next_occurrence(
    flow: Flow,
) -> None:
    schedule(flow)
    claimed = flow.claim("discover")
    assert claimed["kind"] == "discover" and claimed.get("video_id") is None
    assert (
        claimed["input"]["preset_key"] == "science-short"
        and claimed["input"]["existing_titles"] == []
    )
    with flow.engine.begin() as conn:
        assert fire_due(conn, utcnow()) == 0  # not due again, and one discover is still open
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'discover'") == 1
    assert flow.one("SELECT next_fire_at > now() FROM studio_schedule") is True
    assert flow.one("SELECT last_fired_at IS NOT NULL FROM studio_schedule") is True


def test_an_inactive_or_unseen_schedule_does_not_fire(flow: Flow) -> None:
    schedule(flow, active=False)
    with flow.engine.begin() as conn:
        assert fire_due(conn, utcnow()) == 0
    schedule(flow)
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_schedule SET next_fire_at = NULL"))
        assert fire_due(conn, utcnow()) == 0  # it only learns its next occurrence
    assert flow.one("SELECT next_fire_at IS NOT NULL FROM studio_schedule") is True


def test_the_brief_becomes_a_request_once_and_develop_follows(flow: Flow) -> None:
    schedule(flow, mode="assisted")
    claimed = flow.claim("discover")
    done = flow.complete(claimed, brief("Kenapa api lilin bulat"))
    assert done.status_code == 200, done.text
    assert flow.one("SELECT status FROM studio_task WHERE kind = 'discover'") == "succeeded"
    assert flow.one("SELECT schedule_key FROM studio_request") == "daily"
    assert flow.one("SELECT mode FROM studio_request") == "assisted"
    assert (
        flow.one("SELECT count(*) FROM studio_task WHERE kind = 'develop' AND status = 'queued'")
        == 1
    )
    assert flow.one("SELECT actor FROM studio_request").startswith("system:schedule:daily")


def test_a_title_that_exists_is_run_once_more_without_it_then_held(flow: Flow) -> None:
    flow.request()
    assert (
        flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    )  # topic "Api lilin"
    schedule(flow)
    first = flow.complete(flow.claim("discover"), brief("API lilin!"))  # the same title, normalised
    assert first.status_code == 200 and first.json()["status"] == "queued"
    assert flow.one("SELECT count(*) FROM studio_request WHERE schedule_key IS NOT NULL") == 0
    with flow.engine.begin() as conn:  # skip the retry back-off
        conn.execute(text("UPDATE studio_task SET not_before = NULL"))
    again = flow.claim("discover")
    assert "API lilin!" in again["input"]["existing_titles"]
    retried = flow.complete(
        again, [_doc("research/briefs/2026-12-11-api-lilin-2.md", "# Api lilin\n")]
    )
    assert retried.json()["status"] == "hold"  # two attempts, both repeats
    assert flow.one("SELECT hold_reason FROM studio_task WHERE kind = 'discover'") == "Api lilin"


def test_a_brief_is_required(flow: Flow) -> None:
    schedule(flow)
    claimed = flow.claim("discover")
    assert flow.complete(claimed, []).status_code == 422


def test_a_shadow_video_waits_at_the_script_gate_even_in_automatic_mode(flow: Flow) -> None:
    schedule(flow, shadow=True)
    assert flow.complete(flow.claim("discover"), brief("Kenapa api lilin bulat")).status_code == 200
    assert flow.one("SELECT shadow FROM studio_request") is True
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "pending"
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package'") == 0
    refused = owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "studio.shadow_video"
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package'") == 0
