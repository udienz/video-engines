"""The inventory timeline: engine events read from operational tables, producer events merged in."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from execsupport import promoted_artifact
from sqlalchemy import Engine, text
from test_intake_stages import link
from test_inventory_query import EDITORIAL, GIT, add
from test_publication_gate import Production, report, running_check

from ve_api import inventory_query
from ve_persistence import audit

pytestmark = pytest.mark.integration

KEY = ("PH-DEMO-001", "1.0")
BASE = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def timeline(engine: Engine) -> list[inventory_query.TimelineEvent]:
    with engine.connect() as conn:
        return inventory_query.timeline(conn, *KEY)


def kinds(events: list[inventory_query.TimelineEvent]) -> list[str]:
    return [e.kind for e in events]


def production(engine: Engine) -> Production:
    prod = running_check(engine)
    link(engine, prod)
    return prod


def second_qc_result(engine: Engine, prod: Production, verdict: str) -> None:
    """A later QC result for the same video (the first came from ``prod.complete``)."""
    written = promoted_artifact(engine, "qc.report")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO qc_result (task_id, attempt_id, report_artifact_id, "
                "subject_artifact_id, checker, checker_version, verdict, findings) "
                "VALUES (:t, :a, :r, :s, 'media.qc', '1', :v, '[]')"
            ),
            {"t": prod.check, "a": prod.attempt, "r": written, "s": prod.video, "v": verdict},
        )


def test_timeline_lists_every_render_attempt(engine: Engine) -> None:
    prod = production(engine)
    with engine.begin() as conn:
        render_task = conn.execute(
            text(
                "SELECT id FROM task_instance WHERE workflow_instance_id = :i AND task_class = 'render'"
            ),
            {"i": prod.instance},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO task_attempt (task_id, attempt_number, generation, state, "
                "started_at, finished_at, failure_class, failure_reason_code) "
                "VALUES (:t, 2, 2, 'FAILED', :s, :f, 'transient', 'render.timeout')"
            ),
            {"t": render_task, "s": BASE, "f": BASE + timedelta(minutes=3)},
        )
    events = timeline(engine)
    started = [e for e in events if e.kind == "render.attempt_started"]
    finished = [e for e in events if e.kind == "render.attempt_finished"]
    assert len(started) == 2 and len(finished) == 2
    failed = next(e for e in finished if e.detail["state"] == "FAILED")
    assert failed.detail["attempt_number"] == 2
    assert failed.detail["failure_reason_code"] == "render.timeout"
    assert failed.job_id == prod.instance and failed.source == "engine"
    ok = next(e for e in finished if e.detail["state"] == "SUCCEEDED")
    assert ok.artifact_id == prod.video


def test_timeline_lists_every_qc_result_and_approval(engine: Engine) -> None:
    prod = production(engine)
    prod.complete(report(prod.video))
    prod.decide("REJECTED")
    second_qc_result(engine, prod, "PASS")
    prod.decide("APPROVED")
    events = timeline(engine)
    qc = [e for e in events if e.kind == "qc.completed"]
    approvals = [e for e in events if e.kind == "approval.decided"]
    assert [e.detail["verdict"] for e in qc] == ["PASS", "PASS"] and len(qc) == 2
    assert [e.detail["decision"] for e in approvals] == ["REJECTED", "APPROVED"]
    assert all(e.artifact_id == prod.video for e in qc + approvals)


def test_timeline_lists_publication_retries(engine: Engine) -> None:
    prod = production(engine)
    prod.complete(report(prod.video))
    prod.decide()
    handoff = prod.hand_off()
    with engine.begin() as conn:
        for action, after in (
            ("publication.retry_wait", {"error_code": "youtube.unavailable"}),
            ("publication.published", {"remote_id": "abc"}),
        ):
            audit.record(
                conn,
                actor=audit.Actor("system", "publishing"),
                action=action,
                entity_type="publication",
                entity_id=handoff.publication_id,
                after=after,
            )
        conn.execute(
            text(
                "INSERT INTO publication_attempt (publication_id, state, remote_id, remote_url) "
                "VALUES (:p, 'PUBLISHED', 'abc', 'https://youtu.be/abc')"
            ),
            {"p": handoff.publication_id},
        )
    events = timeline(engine)
    tail = [e for e in events if e.kind.startswith("publication.")]
    assert [e.kind for e in tail] == [
        "publication.handoff",
        "publication.retry_wait",
        "publication.published",
    ]
    assert tail[1].detail["error_code"] == "youtube.unavailable"
    assert tail[2].url == "https://youtu.be/abc" and tail[2].approximate is False
    assert tail[0].artifact_id == prod.video


def test_published_without_audit_event_is_approximate(engine: Engine) -> None:
    prod = production(engine)
    prod.complete(report(prod.video))
    prod.decide()
    handoff = prod.hand_off()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publication_attempt (publication_id, state, remote_id, remote_url) "
                "VALUES (:p, 'PUBLISHED', 'abc', 'https://youtu.be/abc')"
            ),
            {"p": handoff.publication_id},
        )
    published = [e for e in timeline(engine) if e.kind == "publication.published"]
    assert len(published) == 1
    assert published[0].approximate is True and published[0].url == "https://youtu.be/abc"


def test_engine_event_ids_are_stable_across_calls(engine: Engine) -> None:
    prod = production(engine)
    prod.complete(report(prod.video))
    prod.decide()
    first = timeline(engine)
    again = timeline(engine)
    assert [e.id for e in first] == [e.id for e in again]
    assert len({e.id for e in first}) == len(first)
    assert any(e.id.startswith("intake.accepted:") for e in first)
    assert all(e.recorded_at == e.occurred_at and not e.late for e in first)


def test_external_and_engine_events_interleave_by_time(engine: Engine) -> None:
    prod = production(engine)
    prod.complete(report(prod.video))
    with engine.begin() as conn:
        add(
            conn,
            EDITORIAL,
            package_id=KEY[0],
            package_revision=KEY[1],
            events=[
                {
                    "event_id": "e1",
                    "kind": "editorial.status_changed",
                    "occurred_at": datetime(2020, 1, 1, tzinfo=UTC),
                    "to_status": "approved",
                    "detail": {"note": "ok"},
                }
            ],
        )
        add(
            conn,
            GIT,
            package_id=KEY[0],
            package_revision=KEY[1],
            events=[
                {
                    "event_id": "s1",
                    "kind": "repository.scanned",
                    "occurred_at": datetime.now(UTC) + timedelta(minutes=4),
                }
            ],
        )
    events = timeline(engine)
    assert events[0].id == "ext:video_editorial:e1" and events[0].source == "video_editorial"
    assert events[0].detail["to_status"] == "approved" and events[0].detail["note"] == "ok"
    assert events[-1].id == "ext:git_repository:s1" and events[-1].source == "git_repository"
    assert [e.occurred_at for e in events] == sorted(e.occurred_at for e in events)


def test_late_external_event_is_marked(engine: Engine) -> None:
    with engine.begin() as conn:
        for event_id, status, hours in (("e2", "approved", 2), ("e1", "draft", 1)):
            add(
                conn,
                EDITORIAL,
                package_id=KEY[0],
                package_revision=KEY[1],
                events=[
                    {
                        "event_id": event_id,
                        "kind": "editorial.status_changed",
                        "occurred_at": BASE + timedelta(hours=hours),
                        "to_status": status,
                    }
                ],
            )
    events = timeline(engine)
    assert [(e.id, e.late) for e in events] == [
        ("ext:video_editorial:e1", True),
        ("ext:video_editorial:e2", False),
    ]
    assert all(e.recorded_at != e.occurred_at for e in events)
    assert (
        events[0].detail["from_status"] == "approved" and events[0].detail["to_status"] == "draft"
    )


def test_timeline_does_not_write(engine: Engine) -> None:
    prod = production(engine)
    prod.complete(report(prod.video))
    with engine.begin() as conn:
        add(conn, GIT, package_id=KEY[0], package_revision=KEY[1], title=None)

    def counts() -> tuple[Any, ...]:
        with engine.connect() as conn:
            return tuple(
                conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
                for table in ("inventory_event", "inventory_item", "audit_event")
            )

    before = counts()
    timeline(engine)
    assert counts() == before


def test_unknown_key_has_an_empty_timeline(engine: Engine) -> None:
    with engine.connect() as conn:
        assert inventory_query.timeline(conn, "PH-NONE", "1") == []
