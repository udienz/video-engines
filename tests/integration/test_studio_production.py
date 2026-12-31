"""The owner's per-Video production evidence: nothing counted twice, nothing unknown as zero."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from test_studio_handoff import VIDEO, Flow, _doc, api, develop_files  # noqa: F401
from test_studio_owner import PREFIX, WRITE, create, flow, owner_post, send_package  # noqa: F401
from test_studio_requests import BODY
from test_studio_schedule import connect_ai

from ve_orchestrator import app_settings
from ve_persistence import audit

pytestmark = pytest.mark.integration

MODEL = "ninerouter/combo"
USAGE: dict[str, Any] = {
    "total_cost_usd": 0.5,
    "image_cost_usd": 0.2,
    "engine": "opencode",
    "cost_basis": "actual",
    "duration_ms": 4000,
    "modelUsage": {MODEL: {"inputTokens": 999}},
    # The runner repeats the last session's tokens beside the history: count the history only.
    "usage": {
        "input_tokens": 100,
        "output_tokens": 10,
        "agents": [
            {
                "engine": "opencode",
                "model": MODEL,
                "outcome": "completed",
                # Claude reports what it read from its cache apart; it was sent all the same.
                "tokens": {
                    "input_tokens": 40,
                    "cache_read_input_tokens": 50,
                    "cache_creation_input_tokens": 10,
                    "output_tokens": 10,
                },
            }
        ],
    },
}


def _get(flow: Flow, path: str) -> dict[str, Any]:  # noqa: F811
    r = flow.api.get(f"{PREFIX}{path}")
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_production_reports_only_what_was_recorded(flow: Flow) -> None:  # noqa: F811
    empty = _get(flow, "/production")
    assert (empty["items"], empty["total"], empty["models"]) == ([], 0, [])

    made = owner_post(flow, "/requests", {**BODY, "mode": "automatic"}, key="p-1")
    assert made.status_code == 201, made.text
    first = flow.claim("develop")
    failed = flow.api.post(
        f"/v1/studio/runner/attempts/{first['attempt_id']}/fail",
        headers=flow.runner,
        json={
            "generation": first["generation"],
            "failure_class": "retryable",
            "reason_code": "agent.timeout",
            "detail": "token=hunter2",
        },
    )
    assert failed.status_code == 200, failed.text
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_task SET not_before = NULL"))
    done = flow.complete(flow.claim("develop"), develop_files(), usage=USAGE)
    assert done.status_code == 200, done.text

    found = _get(flow, "/production")
    (row,) = found["items"]
    assert row["video_id"] == VIDEO
    # The failed attempt reported nothing: it is unknown, and the sums do not invent it.
    assert row["spend"] == {
        "actual_usd": 0.7,
        "estimated_usd": None,
        "estimated_idr": None,
        "unknown_attempts": 1,
    }
    assert row["tokens"] == {"input_tokens": 100, "output_tokens": 10, "unknown_attempts": 1}
    assert (row["attempts"], row["retries"], row["recoveries"]) == (2, 1, 1)
    assert (row["production_seconds"], row["workflow_state"]) == (None, None)
    assert row["models"] == [
        {"source": "session", "engine": "opencode", "model": MODEL, "router": "ninerouter"}
    ]
    assert found["models"] == [MODEL]

    assert _get(flow, f"/production?model={MODEL}")["total"] == 1
    assert _get(flow, "/production?model=other")["total"] == 0
    assert _get(flow, "/production?video=lilin")["total"] == 1
    assert _get(flow, "/production?schedule_key=nightly")["total"] == 0
    today = row["started_at"][:10]
    assert _get(flow, f"/production?from_date={today}&to_date={today}")["total"] == 1
    assert _get(flow, "/production?to_date=2000-01-01")["total"] == 0
    bad = flow.api.get(f"{PREFIX}/production?from_date=2027-01-02&to_date=2027-01-01")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "studio.production_period"

    detail = _get(flow, f"/production/{VIDEO}")
    (stage,) = [s for s in detail["stages"] if s["stage"] == "develop"]
    assert (stage["attempts"], stage["retries"], stage["untimed_attempts"]) == (2, 1, 0)
    assert stage["seconds"] >= 4
    assert [a["outcome"] for a in detail["attempts"]] == ["failed", "succeeded"]
    assert [e["action"] for e in detail["recovery"]] == ["studio.task.failed"]
    assert "hunter2" not in json.dumps(detail)

    # Tokens without a reported price are estimated in rupiah at the owner's current price; the
    # attempt that did report one is left out.
    with flow.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE studio_task_attempt SET usage = CAST(:usage AS jsonb) WHERE attempt_id = :id"
            ),
            {
                "usage": json.dumps(
                    {"usage": {"input_tokens": 3_000_000, "output_tokens": 1_000_000}}
                ),
                "id": first["attempt_id"],
            },
        )
    for price, expected in (
        (None, (920, 0)),
        ("500", (2000, 0)),
        ("0", (None, 1)),
        (None, (920, 0)),
    ):
        saved = flow.api.put(
            "/v1/owner/managed-settings/studio.token.price_idr",
            json={"value": price},
            headers=WRITE,
        )
        assert saved.status_code == 204, saved.text
        spend = _get(flow, f"/production/{VIDEO}")["video"]["spend"]
        assert (spend["estimated_idr"], spend["unknown_attempts"]) == expected
        assert spend["actual_usd"] == 0.7

    # A newer revision replaces this work: it stays in the history, not in the current stages.
    with flow.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE studio_task SET input = input || '{\"video_revision\": 1}' "
                "WHERE kind = 'develop'"
            )
        )
        conn.execute(text("UPDATE studio_video SET video_revision = 2"))
    replaced = _get(flow, f"/production/{VIDEO}")
    assert replaced["stages"] == [] and [a["superseded"] for a in replaced["attempts"]] == [
        True,
        True,
    ]
    assert replaced["video"]["spend"]["actual_usd"] == 0.7  # spent money does not disappear

    assert flow.api.get(f"{PREFIX}/production/nope").status_code == 404
    flow.api.cookies.clear()
    assert flow.api.get(f"{PREFIX}/production").status_code == 401


def test_readiness_counts_only_videos_that_needed_no_help(flow: Flow) -> None:  # noqa: F811
    assert _get(flow, "/readiness") == {
        "days": 30,
        "target_percent": 90,
        "videos": 0,
        "ready": 0,
        "ready_without_help": 0,
        "published": 0,
    }

    def counts() -> tuple[int, int, int]:
        found = _get(flow, "/readiness")
        return found["videos"], found["ready"], found["ready_without_help"]

    create(flow, "automatic")
    assert send_package(flow).status_code == 200
    assert counts() == (1, 0, 0)  # still in production

    finish = "UPDATE workflow_instance SET state = 'SUCCEEDED', completed_at = :at"
    event = text(
        "INSERT INTO audit_event (occurred_at, actor_type, actor_id, action, entity_type, "
        "entity_id) SELECT CAST(:at AS timestamptz), :who, 'x', 'task.transition', "
        "'task_instance', id::text FROM task_instance LIMIT 1"
    )
    with flow.engine.begin() as conn:
        now = conn.execute(text("SELECT now()")).scalar_one()
        conn.execute(text(finish), {"at": now})
        # The system's own steps, and what the owner does with a finished Video, are not help.
        conn.execute(event, {"at": now - timedelta(seconds=1), "who": "system"})
        conn.execute(event, {"at": now + timedelta(seconds=1), "who": "user"})
    assert counts() == (1, 1, 1)

    with flow.engine.begin() as conn:
        conn.execute(event, {"at": now - timedelta(seconds=1), "who": "user"})
    assert counts() == (1, 1, 0)

    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_video SET created_at = now() - interval '31 days'"))
    assert counts() == (0, 0, 0)


def test_setup_tells_a_part_never_installed_from_one_that_is_offline(flow: Flow) -> None:  # noqa: F811
    def states() -> tuple[bool, dict[str, str]]:
        found = _get(flow, "/setup")
        return found["can_create"], {item["key"]: item["state"] for item in found["items"]}

    nothing = {
        "runner": "missing",
        "voice": "missing",
        "render": "missing",
        "qc": "missing",
        "chat": "missing",
        "images": "unknown",
    }
    assert states() == (False, nothing)

    with flow.engine.begin() as conn:
        conn.execute(text("INSERT INTO service_heartbeat VALUES ('studio-runner', now())"))
        worker = conn.execute(
            text(
                "WITH n AS (INSERT INTO node (name, state) VALUES ('one', 'ONLINE') RETURNING id) "
                "INSERT INTO worker (node_id, name, state, max_concurrency, last_heartbeat_at) "
                "SELECT id, 'all', 'ONLINE', 1, now() FROM n RETURNING id"
            )
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO worker_capability (worker_id, capability, status, validated_at) "
                "SELECT :w, c, 'validated', now() "
                "FROM unnest(ARRAY['media.tts', 'media.render', 'media.qc']) c"
            ),
            {"w": worker},
        )
        app_settings.put(
            conn, "studio.image.base_url", "http://127.0.0.1:1/v1", actor=audit.Actor("user", "x")
        )
        app_settings.put(conn, "studio.image.model", "m", actor=audit.Actor("user", "x"))
    # Without an AI connection every script is held, so nothing can be made yet.
    ready = dict.fromkeys(nothing, "ready")
    assert states() == (False, {**ready, "chat": "missing"})
    connect_ai(flow)
    assert states() == (True, ready)

    # A worker or runner that stopped comes back: the request waits in the queue meanwhile.
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE worker SET last_heartbeat_at = now() - interval '1 day'"))
        conn.execute(text("UPDATE service_heartbeat SET beat_at = now() - interval '1 day'"))
    offline = dict.fromkeys(("runner", "voice", "render", "qc"), "offline")
    assert states() == (True, {**ready, **offline})


def test_support_report_names_the_fault_and_never_what_the_owner_wrote(flow: Flow) -> None:  # noqa: F811
    def report() -> str:
        r = flow.api.get("/v1/owner/support-report")
        assert r.status_code == 200, r.text
        return str(r.json()["text"])

    assert "No failures recorded." in report()

    made = owner_post(flow, "/requests", {**BODY, "mode": "automatic"}, key="p-1")
    assert made.status_code == 201, made.text
    claimed = flow.claim("develop")
    failed = flow.api.post(
        f"/v1/studio/runner/attempts/{claimed['attempt_id']}/fail",
        headers=flow.runner,
        json={
            "generation": claimed["generation"],
            "failure_class": "retryable",
            "reason_code": "agent.timeout",
            "detail": "key=hunter2",
        },
    )
    assert failed.status_code == 200, failed.text
    with flow.engine.begin() as conn:
        # Every free text field a report could copy by accident carries the marker.
        conn.execute(text("UPDATE studio_task SET hold_reason = 'hunter2 said no'"))
        conn.execute(text("UPDATE studio_task_attempt SET runner = 'hunter2-host'"))
        worker = conn.execute(
            text(
                "WITH n AS (INSERT INTO node (name, state) VALUES ('hunter2', 'ONLINE') "
                "RETURNING id) INSERT INTO worker (node_id, name, state, max_concurrency, "
                "last_heartbeat_at) SELECT id, 'hunter2', 'ONLINE', 1, now() FROM n RETURNING id"
            )
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO worker_capability (worker_id, capability, status, validated_at, "
                "details) VALUES (:w, 'media.tts', 'validated', now(), "
                """'{"path": "hunter2"}')"""
            ),
            {"w": worker},
        )
        who = audit.Actor("user", "x")
        app_settings.put(conn, "studio.image.base_url", "http://hunter2.internal/v1", actor=who)
        app_settings.put(conn, "exec.max_executions", 4, actor=who)

    found = report()
    assert "agent.timeout" in found
    assert "media.tts" in found
    assert "studio.image.base_url: changed" in found  # that it was set helps; the address may not
    assert "exec.max_executions: 4" in found
    assert BODY["input_text"] not in found
    assert "hunter2" not in found

    # A code that is not a code is somebody's text.
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_task_attempt SET reason_code = 'key=hunter2 refused'"))
    assert "hunter2" not in report()
