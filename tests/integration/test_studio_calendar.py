# ruff: noqa: F811  (the imported fixtures are used by name)
"""Content calendar: upcoming occurrences from the cron, fired ones from the queue.

The calendar adds no table. It reads the schedule, the ``discover`` tasks the
scheduler queued and the request and Video each one reached, and it says so
plainly when a topic is not planned yet or a title already exists.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from test_managed_configuration import SECRET
from test_publication_gate import OWNER, ready_destination, running_check
from test_publishing import VAULT, FakeAdapter, FakeStore
from test_studio_handoff import ORIGIN, VIDEO, Flow, _doc, api, develop_files  # noqa: F401
from test_studio_owner import PREFIX, flow, owner_post  # noqa: F401
from test_studio_schedule import brief, schedule
from test_video_finality import of_video

from ve_api.studio import calendar_view
from ve_orchestrator import credentials, publishing
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.publishing import Remote

pytestmark = pytest.mark.integration

CALENDAR = f"{PREFIX}/calendar"


def calendar(flow: Flow, **params: object) -> dict[str, object]:
    query = {"upcoming_days": 7, "history_days": 30, **params}
    made = flow.api.get(CALENDAR, params=query)
    assert made.status_code == 200, made.text
    return dict(made.json())


def test_upcoming_occurrences_come_from_the_cron_and_leave_the_topic_unknown(
    flow: Flow,
) -> None:
    """Once a day over a week: the cron answers, no brief has chosen a topic."""
    schedule(flow)
    body = calendar(flow, upcoming_days=7)
    upcoming = body["upcoming"]
    assert isinstance(upcoming, list) and upcoming
    assert {item["schedule_key"] for item in upcoming} == {"daily"}
    assert all(item["planned_topic"] is None for item in upcoming)
    assert all(item["conflict"] is None for item in upcoming)
    # One occurrence a day for seven days.
    assert 7 <= len(upcoming) <= 8
    slots = [item["slot"] for item in upcoming]
    assert slots == sorted(slots)
    assert all(item["timezone"] == "Asia/Jakarta" for item in upcoming)
    assert body["schedules"][0]["next_fire_at"] is not None


def test_a_schedule_that_fixes_its_topic_shows_it_on_every_occurrence(flow: Flow) -> None:
    """``specific_topic`` is the one planned topic the scheduler itself knows."""
    schedule(flow, configuration={"specific_topic": "Gunung Ijen"})
    upcoming = calendar(flow, upcoming_days=2)["upcoming"]
    assert upcoming
    assert all(item["planned_topic"] == "Gunung Ijen" for item in upcoming)
    assert all(item["conflict"] is None for item in upcoming)


def test_publication_uses_its_audit_timestamp_and_joins_once(flow: Flow, tmp_path: Path) -> None:
    production = of_video(flow.engine, running_check(flow.engine))
    ready_destination(flow.engine, "youtube")
    with flow.engine.begin() as conn:
        credentials.store(conn, VAULT, "destination:youtube", SECRET, actor=OWNER)
        credentials.store(conn, VAULT, publishing.YOUTUBE_CLIENT_ID, "client-1", actor=OWNER)
        credentials.store(conn, VAULT, publishing.YOUTUBE_CLIENT_SECRET, "secret-1", actor=OWNER)
    production.decide()
    handoff = production.hand_off()
    publication_id = handoff.publication_id
    adapter = FakeAdapter(Remote("calendar-published", "https://youtu.be/calendar-published"))
    store = FakeStore(tmp_path / "video.mp4")
    store.path.write_bytes(b"video")
    publishing.run_pass(
        flow.engine,
        VAULT,
        {"youtube": adapter},
        store,
        now=utcnow() + timedelta(days=1),
    )
    with flow.engine.begin() as conn:
        published_at = conn.execute(
            text(
                "SELECT occurred_at FROM audit_event WHERE action = 'publication.published' "
                "AND entity_id = :publication"
            ),
            {"publication": str(publication_id)},
        ).scalar_one()
        conn.execute(
            text(
                "UPDATE publication_attempt SET updated_at = :at WHERE publication_id = :publication"
            ),
            {"at": utcnow() + timedelta(days=1), "publication": publication_id},
        )
    body = calendar(
        flow,
        from_time=(published_at - timedelta(minutes=1)).isoformat(),
        to_time=(published_at + timedelta(minutes=1)).isoformat(),
    )
    found = [item for item in body["publications"] if item["publication_id"] == str(publication_id)]
    assert len(found) == 1
    assert found[0]["publication_id"] == str(publication_id)
    assert datetime.fromisoformat(found[0]["published_at"].replace("Z", "+00:00")) == published_at
    assert found[0]["published_at"] != (utcnow() + timedelta(days=1)).isoformat()
    assert found[0]["remote_url"] == "https://youtu.be/calendar-published"


def test_a_fixed_topic_that_already_exists_is_reported_as_a_conflict(flow: Flow) -> None:
    """The scheduler refuses a repeat when it fires; the calendar says so earlier."""
    schedule(flow)
    assert flow.complete(flow.claim("discover"), brief("Gunung Ijen")).status_code == 200
    with flow.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE studio_schedule SET configuration = "
                'configuration || \'{"specific_topic": "gunung ijen!"}\'::jsonb'
            )
        )
    upcoming = calendar(flow, upcoming_days=2)["upcoming"]
    assert upcoming
    conflicts = [item["conflict"] for item in upcoming if item["conflict"]]
    assert conflicts and all(item["kind"] == "duplicate_topic" for item in conflicts)
    assert conflicts[0]["detail"] == "gunung ijen!"


def test_a_cut_list_says_so(flow: Flow, monkeypatch: pytest.MonkeyPatch) -> None:
    schedule(flow)
    full = calendar(flow, upcoming_days=7)
    assert full["truncated"] == [] and len(full["upcoming"]) > 1
    monkeypatch.setattr(calendar_view, "OCCURRENCE_LIMIT", 1)
    cut = calendar(flow, upcoming_days=7)
    assert cut["truncated"] == ["upcoming"] and cut["occurrence_limit"] == 1
    assert len(cut["upcoming"]) == 1


def test_a_fired_occurrence_shows_its_request_and_video(flow: Flow) -> None:
    """One occurrence: the brief became a request, then a Video with its status."""
    schedule(flow)
    assert flow.complete(flow.claim("discover"), brief("Kenapa api lilin bulat")).status_code == 200
    body = calendar(flow)
    fired = body["fired"]
    assert len(fired) == 1
    row = fired[0]
    assert row["kind"] == "fired"
    assert row["task_status"] == "succeeded"
    assert row["title"] == "Kenapa api lilin bulat"
    assert row["request_id"] is not None
    assert row["video_id"] is None  # develop has not run yet
    assert row["conflict"] is None

    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    with flow.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE studio_video SET video_revision = 2, editorial_status = 'revision_required' "
                "WHERE video_id = :video"
            ),
            {"video": VIDEO},
        )
    current = calendar(flow)["fired"]
    assert len(current) == 1
    assert current[0]["video_revision"] == 2
    assert current[0]["editorial_status"] == "revision_required"


def test_a_manual_run_is_named_apart_from_a_scheduled_one(flow: Flow) -> None:
    """Run Now is not an occurrence of the cron; the calendar says which is which."""
    schedule(flow)
    made = owner_post(
        flow,
        "/schedules/daily/run",
        {"operation_id": "8c8c8c8c-1111-2222-3333-444455556666"},
    )
    assert made.status_code == 200, made.text
    body = calendar(flow)
    fired = body["fired"]
    assert len(fired) == 1
    manual = fired[0]
    assert manual["kind"] == "manual"
    assert manual["slot"].startswith("manual-")
    assert manual["task_status"] == "queued"
    assert manual["fires_at"] is not None
    # The cron's own occurrences stay in the upcoming list, never as fired rows.
    assert all(not item["slot"].startswith("manual-") for item in body["upcoming"])
    assert body["manual_actuals"] == []  # Run Now has no request yet; it remains a schedule task.


def test_independent_manual_requests_are_actuals_at_creation_time(flow: Flow) -> None:
    flow.request()
    created_at = utcnow() - timedelta(days=2)
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_request SET created_at = :created"),
            {"created": created_at},
        )
    body = calendar(
        flow, from_time=(utcnow() - timedelta(days=3)).isoformat(), to_time=utcnow().isoformat()
    )
    actuals = body["manual_actuals"]
    assert len(actuals) == 1
    assert actuals[0]["request_id"] is not None
    assert actuals[0]["created_at"] == created_at.isoformat().replace("+00:00", "Z")
    assert actuals[0]["schedule_key"] is None
    assert actuals[0]["status"] == "accepted"
    assert (actuals[0]["task_status"], actuals[0]["hold_reason"]) == ("queued", None)
    assert body["upcoming"] == []
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_task SET status = 'hold', hold_reason = 'runner.error'"))
    (held,) = calendar(
        flow, from_time=(utcnow() - timedelta(days=3)).isoformat(), to_time=utcnow().isoformat()
    )["manual_actuals"]
    assert (held["task_status"], held["hold_reason"]) == ("hold", "runner.error")


def test_calendar_filters_independent_actuals_by_language_and_status(flow: Flow) -> None:
    flow.request()
    assert len(calendar(flow)["manual_actuals"]) == 1
    assert calendar(flow, language="en")["manual_actuals"] == []
    assert calendar(flow, status="draft")["manual_actuals"] == []
    assert calendar(flow, status="rejected")["manual_actuals"] == []


def test_calendar_range_and_filters_bound_production_history(flow: Flow) -> None:
    flow.request()
    body = calendar(
        flow,
        from_time="2026-12-01T00:00:00Z",
        to_time="2026-12-08T00:00:00Z",
    )
    assert body["horizon"]["from_time"].startswith("2026-12-01")
    assert body["horizon"]["to_time"].startswith("2026-12-08")
    assert body["manual_actuals"] == []
    assert calendar(flow, language="id")["manual_actuals"]
    assert calendar(flow, language="id", status="draft")["manual_actuals"] == []
    made = flow.api.get(
        CALENDAR,
        params={"from_time": "2026-12-10T00:00:00Z", "to_time": "2026-12-01T00:00:00Z"},
    )
    assert made.status_code == 422


def test_a_repeat_topic_that_held_keeps_its_conflict(flow: Flow) -> None:
    """Both attempts repeated a title: the task holds and the calendar names the title."""
    flow.request()
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    schedule(flow)
    first = flow.complete(flow.claim("discover"), brief("API lilin!"))
    assert first.status_code == 200 and first.json()["status"] == "queued"
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_task SET not_before = NULL"))
    again = flow.claim("discover")
    assert "API lilin!" in again["input"]["existing_titles"]
    retried = flow.complete(
        again, [_doc("research/briefs/2026-12-11-api-lilin-2.md", "# Api lilin\n")]
    )
    assert retried.json()["status"] == "hold"
    held = next(item for item in calendar(flow)["fired"] if item["task_status"] == "hold")
    assert held["conflict"] is not None
    assert held["conflict"]["kind"] == "duplicate_topic"
    assert held["reason_code"] == "studio.duplicate_topic"


def test_the_calendar_names_a_window_it_covers(flow: Flow) -> None:
    """The horizon is stated, so the owner never reads a partial list as complete."""
    schedule(flow)
    horizon = calendar(flow, upcoming_days=3, history_days=10)["horizon"]
    assert horizon["upcoming_days"] == 3
    assert horizon["history_days"] == 10
    assert horizon["to_time"] > horizon["from_time"]


def test_a_paused_or_archived_schedule_plans_nothing(flow: Flow) -> None:
    """Pausing stops the cron; the calendar stops promising occurrences for it."""
    schedule(flow)
    owner_post(flow, "/schedules/daily/state", {"active": False})
    body = calendar(flow)
    assert body["upcoming"] == []
    assert body["schedules"][0]["active"] is False
    assert body["schedules"][0]["next_fire_at"] is None


def test_out_of_window_occurrences_are_dropped_not_invented(flow: Flow) -> None:
    """An occurrence outside the history window is not listed; nothing is guessed."""
    schedule(flow)
    assert flow.complete(flow.claim("discover"), brief("Kenapa api lilin bulat")).status_code == 200
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task SET created_at = :old WHERE kind = 'discover'"),
            {"old": utcnow() - timedelta(days=40)},
        )
    assert calendar(flow, history_days=30)["fired"] == []
    assert len(calendar(flow, history_days=60)["fired"]) == 1


@pytest.mark.parametrize("days", [0, 91, 400])
def test_a_window_outside_what_the_answer_supports_is_refused(flow: Flow, days: int) -> None:
    """Bounds are the contract's, not the browser's: the API says no."""
    schedule(flow)
    made = flow.api.get(CALENDAR, params={"upcoming_days": days})
    assert made.status_code == 422
