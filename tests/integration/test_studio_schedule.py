# ruff: noqa: F811  (the imported fixtures are used by name)
"""Schedules: a claim fires what is due, a brief becomes a request, a title is never made twice,
and a shadow Video stops at the script gate."""

from __future__ import annotations

import base64
import json
import threading
from datetime import timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from test_studio_handoff import ORIGIN, VIDEO, Flow, _doc, api, develop_files  # noqa: F401
from test_studio_owner import PREFIX, flow, owner_post, revised_files  # noqa: F401

from ve_api import chat_routes
from ve_api.studio import preflight
from ve_api.studio.schedule import fire_due, set_schedule, set_shadow
from ve_orchestrator import app_settings
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.vault import Vault
from ve_persistence import audit

pytestmark = pytest.mark.integration


def install_workers(flow: Flow, *capabilities: str) -> None:
    """Workers that reported once and are off now: known to the installation, not available."""
    with flow.engine.begin() as conn:
        node = conn.execute(
            text(
                "INSERT INTO node (name) VALUES ('kit') "
                "ON CONFLICT (name) DO UPDATE SET name = excluded.name RETURNING id"
            )
        ).scalar_one()
        for capability in capabilities:
            conn.execute(
                text(
                    "WITH w AS (INSERT INTO worker (node_id, name, state, max_concurrency) "
                    "VALUES (:n, :c, 'OFFLINE', 1) ON CONFLICT DO NOTHING RETURNING id) "
                    "INSERT INTO worker_capability (worker_id, capability, status, "
                    "validated_at) "
                    "SELECT id, :c, 'validated', now() FROM w"
                ),
                {"n": node, "c": capability},
            )


WORKERS = ("media.tts", "media.render", "media.qc")


def connect_ai(flow: Flow) -> None:
    """Save an AI connection as the owner does in Settings; no test here opens it."""
    vault = Vault(SecretStr(base64.urlsafe_b64encode(bytes([9]) * 32).decode()))
    flow.api.app.state.vault = vault  # type: ignore[attr-defined]
    route = {"base_url": "http://127.0.0.1:1/v1", "model": "m", "api_key": "k"}
    with flow.engine.begin() as conn:
        rows = [chat_routes.RouteInput.model_validate(route)]
        chat_routes.save(conn, vault, None, rows, audit.Actor("user", "x"))


def schedule(
    flow: Flow, *, workers: tuple[str, ...] = WORKERS, ai: bool = True, **kwargs: object
) -> None:
    install_workers(flow, *workers)
    if ai:
        connect_ai(flow)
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
    memory = claimed["input"]["editorial_memory"]
    assert memory == {
        "version": 1,
        "advisory": True,
        "videos": [],
        "pending_requests": [],
        "decisions": [],
    }
    from ve_api.studio.materialize import build_manifest

    with flow.engine.begin() as conn:
        manifest = build_manifest(conn, claimed["task_id"])
        task_file = next(item for item in manifest if item.path == ".studio/task.json")
        assert json.loads(task_file.body)["input"]["editorial_memory"] == memory
        assert fire_due(conn, utcnow()) == 0  # not due again, and one discover is still open
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'discover'") == 1
    assert flow.one("SELECT next_fire_at > now() FROM studio_schedule") is True
    assert flow.one("SELECT last_fired_at IS NOT NULL FROM studio_schedule") is True


def brief_2d(title: str) -> list[dict[str, str]]:
    return [
        _doc(
            "research/briefs/2026-12-18-gaya-gesek.md",
            f"---\ntitle: {title}\n---\n\n# {title}\n\nGaya kartun 2D datar, satu adegan.\n",
        )
    ]


def test_a_scheduled_brief_asking_for_2d_needs_an_online_2d_worker(flow: Flow) -> None:
    """A schedule has no owner form behind it: the worker answer travels with the request."""
    schedule(flow)
    refused = flow.complete(flow.claim("discover"), brief_2d("Gaya gesek di lantai basah"))
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.visual_conflict"
    assert flow.one("SELECT count(*) FROM studio_request") == 0


def test_a_scheduled_brief_asking_for_2d_is_created_when_a_2d_worker_is_online(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preflight, "worker_available", lambda *a, **k: True)
    with flow.engine.begin() as conn:
        app_settings.put(
            conn, app_settings.ANIMATION_2D_KEY, "true", actor=audit.Actor("user", "owner")
        )
    schedule(flow)
    done = flow.complete(flow.claim("discover"), brief_2d("Gaya gesek di lantai basah"))
    assert done.status_code == 200, done.text
    assert flow.one("SELECT schedule_key FROM studio_request") == "daily"
    assert (
        flow.one("SELECT count(*) FROM studio_task WHERE kind = 'develop' AND status = 'queued'")
        == 1
    )


def test_an_inactive_or_unseen_schedule_does_not_fire(flow: Flow) -> None:
    schedule(flow, active=False)
    with flow.engine.begin() as conn:
        assert fire_due(conn, utcnow()) == 0
    schedule(flow)
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_schedule SET next_fire_at = NULL"))
        assert fire_due(conn, utcnow()) == 0  # it only learns its next occurrence
    assert flow.one("SELECT next_fire_at IS NOT NULL FROM studio_schedule") is True


@pytest.mark.parametrize(
    "status,again", [("queued", 0), ("claimed", 0), ("hold", 1), ("cancelled", 1)]
)
def test_the_brief_becomes_a_request_once_and_develop_follows(
    flow: Flow, status: str, again: int
) -> None:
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
    last_fired = flow.one("SELECT last_fired_at FROM studio_schedule")
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task SET status = :s WHERE kind = 'develop'"), {"s": status}
        )
        conn.execute(text("UPDATE studio_schedule SET next_fire_at = now() - interval '1 minute'"))
        # Work a runner will pick up holds the next topic back; a held task waits for the owner.
        assert fire_due(conn, utcnow()) == again
    if again == 0:
        assert flow.one("SELECT last_fired_at FROM studio_schedule") == last_fired


@pytest.mark.parametrize(
    "status",
    [
        "in_review",
        "approved",
        "on_hold",
        "revision_required",
        "approved_for_handoff",
        "rejected",
        "superseded",
    ],
)
def test_resume_first_no_longer_freezes_the_schedule_on_an_open_video(
    flow: Flow,
    status: str,
) -> None:
    """A Video that waits for its owner is reported, never a reason to starve later occurrences."""
    schedule(flow, mode="assisted")
    assert flow.complete(flow.claim("discover"), brief("Api lilin")).status_code == 200
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_video SET editorial_status = :s"), {"s": status})
        conn.execute(text("UPDATE studio_schedule SET next_fire_at = now() - interval '1 minute'"))
        assert fire_due(conn, utcnow()) == 1  # nobody is working: the schedule discovers again


def test_a_schedule_buys_no_topic_while_a_needed_part_was_never_installed(flow: Flow) -> None:
    """A worker that is only off lets it fire; one that never reported cannot finish the Video."""
    schedule(flow, workers=("media.tts", "media.render"), ai=False)
    with flow.engine.begin() as conn:
        assert fire_due(conn, utcnow()) == 0
    assert flow.one("SELECT count(*) FROM studio_task") == 0
    assert flow.one("SELECT next_fire_at > now() FROM studio_schedule") is True
    again = text("UPDATE studio_schedule SET next_fire_at = now() - interval '1 minute'")
    install_workers(flow, "media.qc")
    with flow.engine.begin() as conn:  # no AI connection yet: the script would be held
        conn.execute(again)
        assert fire_due(conn, utcnow()) == 0
    connect_ai(flow)
    with flow.engine.begin() as conn:
        conn.execute(again)
        assert fire_due(conn, utcnow()) == 1


def test_a_running_task_still_holds_the_next_occurrence_back(flow: Flow) -> None:
    schedule(flow, mode="assisted")
    assert flow.complete(flow.claim("discover"), brief("Api lilin")).status_code == 200
    with flow.engine.begin() as conn:  # the develop task of that Video is still queued
        conn.execute(text("UPDATE studio_schedule SET next_fire_at = now() - interval '1 minute'"))
        assert fire_due(conn, utcnow()) == 0
        conn.execute(text("UPDATE studio_task SET status = 'claimed' WHERE kind = 'develop'"))
        conn.execute(text("UPDATE studio_schedule SET next_fire_at = now() - interval '1 minute'"))
        assert fire_due(conn, utcnow()) == 0
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'discover'") == 1


@pytest.mark.parametrize("open_requests,limit,fires", [(0, 2, 1), (2, 2, 0), (2, 3, 1)])
def test_the_backlog_limit_stops_a_schedule_nobody_watches(
    flow: Flow, open_requests: int, limit: int, fires: int
) -> None:
    schedule(flow, mode="assisted")
    with flow.engine.begin() as conn:
        for index in range(open_requests):
            conn.execute(
                text(
                    "INSERT INTO studio_request (actor_type, actor, idempotency_key, input_type, "
                    "input_text, preset_key, mode, language, request_sha256, schedule_key) "
                    "VALUES ('system', 'schedule:daily', :k, 'brief', 'Api lilin', "
                    "'science-short', 'assisted', 'id-ID', repeat(:d, 64), 'daily')"
                ),
                {"k": f"daily-{index}", "d": str(index + 1)},
            )
        conn.execute(
            text(
                "INSERT INTO app_setting (key, value, updated_by) "
                "VALUES ('studio.schedule.backlog_limit', to_jsonb(:n), 'owner') "
                "ON CONFLICT (key) DO UPDATE SET value = to_jsonb(:n)"
            ),
            {"n": limit},
        )
        conn.execute(text("UPDATE studio_schedule SET next_fire_at = now() - interval '1 minute'"))
        assert fire_due(conn, utcnow()) == fires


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


def test_memory_preserves_owner_decisions_without_blacklisting_a_topic(flow: Flow) -> None:
    schedule(flow, mode="assisted")
    done = flow.complete(flow.claim("discover"), brief("Api lilin"))
    assert done.status_code == 200, done.text
    done = flow.complete(flow.claim("develop"), develop_files())
    assert done.status_code == 200, done.text
    rejected = owner_post(
        flow,
        f"/videos/{VIDEO}/gates/script_review",
        {
            "decision": "reject",
            "notes": "Use a different angle; this explanation repeats the script.",
        },
    )
    assert rejected.status_code == 200, rejected.text
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_schedule SET next_fire_at=now()-interval '1 minute'"))
    claimed = flow.claim("discover")
    memory = claimed["input"]["editorial_memory"]
    assert memory["videos"][0]["topic_id"] == "TOP-API-001"
    assert memory["decisions"][0]["action"] == "studio.script_review.reject"
    assert "different angle" in memory["decisions"][0]["reason"]
    # A different title/angle is not a duplicate merely because the topic is related.
    done = flow.complete(
        claimed,
        [
            _doc(
                "research/briefs/2026-12-21-candle-colour.md",
                "# Mengapa warna api lilin berbeda?\n\nAngle: colour instead of flame shape.\n",
            )
        ],
    )
    assert done.status_code == 200, done.text
    assert flow.one("SELECT count(*) FROM studio_request WHERE schedule_key='daily'") == 2
    # Snapshot is immutable; later decisions do not rewrite the originating context.
    with flow.engine.begin() as conn:
        audit.record(
            conn,
            actor=audit.Actor("user", "owner"),
            action="studio.script_review.approve",
            entity_type="studio_video",
            entity_id=VIDEO,
        )
    assert (
        flow.one(
            "SELECT input->'editorial_memory' FROM studio_task WHERE task_id='"
            + claimed["task_id"]
            + "'"
        )
        == memory
    )


def test_accepted_titles_still_block_other_schedules(flow: Flow) -> None:
    schedule(flow, key="morning", mode="assisted")
    done = flow.complete(flow.claim("discover"), brief("Api lilin"))
    assert done.status_code == 200, done.text
    schedule(flow, key="evening", mode="assisted")
    claimed = flow.claim("discover")
    assert "Api lilin" in claimed["input"]["existing_titles"]
    assert claimed["input"]["editorial_memory"]["pending_requests"][0]["schedule_key"] == "morning"
    done = flow.complete(
        claimed, [_doc("research/briefs/2026-12-21-duplicate.md", "# API LILIN!\n")]
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "queued"
    assert flow.one("SELECT count(*) FROM studio_request") == 1


def test_concurrent_discoveries_with_empty_memory_accept_one_title(flow: Flow) -> None:
    from concurrent.futures import ThreadPoolExecutor

    for key in ("morning", "evening"):
        schedule(flow, key=key, mode="assisted")
    claims = [flow.claim("discover") for _ in range(2)]
    assert all(not c["input"]["existing_titles"] for c in claims)
    barrier = threading.Barrier(2, timeout=10)

    def finish(index: int) -> str:
        barrier.wait()
        title = ("Api lilin", "API LILIN!")[index]
        result = flow.complete(
            claims[index], [_doc(f"research/briefs/2026-12-21-candle-{index}.md", f"# {title}\n")]
        )
        assert result.status_code == 200, result.text
        return str(result.json()["status"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(finish, range(2))) == ["queued", "succeeded"]
    assert flow.one("SELECT count(*) FROM studio_request") == 1
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind='develop'") == 1


def test_memory_is_bounded_relevant_and_does_not_infer_rejection(flow: Flow) -> None:
    from ve_api.studio.editorial_memory import DECISION_LIMIT, TEXT_LIMIT, VIDEO_LIMIT, snapshot

    flow.request()
    done = flow.complete(flow.claim("develop"), develop_files())
    assert done.status_code == 200, done.text
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_family SET series_id='SER-CANDLE', episode_number=1"))
        conn.execute(
            text("UPDATE studio_topic SET taxonomy=CAST(:t AS jsonb)"),
            {"t": json.dumps({"category": "science", "context": "x" * 2000})},
        )
        # Terminal technical states do not imply any owner editorial decision.
        conn.execute(text("UPDATE studio_task SET status='cancelled' WHERE kind='package'"))
        conn.execute(text("UPDATE studio_video SET editorial_status='superseded'"))
        for action in ("studio.task.failed", "studio.task.cancelled", "studio.video.abandoned"):
            audit.record(
                conn,
                actor=audit.Actor("user", "owner"),
                action=action,
                entity_type="studio_video",
                entity_id=VIDEO,
                reason="Provider failure",
            )
        audit.record(
            conn,
            actor=audit.Actor("system", "policy"),
            action="studio.pre_handoff.reject",
            entity_type="studio_video",
            entity_id=VIDEO,
            reason="Invalid package",
        )
        memory = snapshot(conn, "evening", "science-short", "id-ID", "short", None)
        assert memory["decisions"] == []
        assert memory["videos"][0]["series_id"] == "SER-CANDLE"
        assert memory["videos"][0]["episode_number"] == 1
        assert len(memory["videos"][0]["taxonomy_excerpt"]) == TEXT_LIMIT
        assert snapshot(conn, "evening", "science-short", "en-US", "short", None)["videos"] == []
        assert snapshot(conn, "evening", "science-short", "id-ID", "long", None)["videos"] == []
        for _ in range(DECISION_LIMIT + 3):
            audit.record(
                conn,
                actor=audit.Actor("user", "owner"),
                action="studio.script_review.reject",
                entity_type="studio_video",
                entity_id=VIDEO,
                reason="x" * 2000,
            )
        conn.execute(
            text(
                "INSERT INTO studio_video (video_id,family_id,language,format,edition,preset_key,mode) "
                "SELECT 'memory-'||n, family_id,'id-ID','short','std','science-short','assisted' "
                "FROM studio_family CROSS JOIN generate_series(1,:n) n"
            ),
            {"n": VIDEO_LIMIT + 5},
        )
        memory = snapshot(conn, "evening", "science-short", "id-ID", "short", None)
        assert len(memory["videos"]) == VIDEO_LIMIT
        assert len(memory["decisions"]) == DECISION_LIMIT
        assert all(len(item["reason"]) == TEXT_LIMIT for item in memory["decisions"])
        assert memory == snapshot(conn, "evening", "science-short", "id-ID", "short", None)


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
    assert flow.one("SELECT gate_policy->>'stop_at' FROM studio_video") == "ready"
    # Promoted and revised, its script still waits for the owner: nothing passes by itself.
    assert owner_post(flow, f"/videos/{VIDEO}/promote").status_code == 200
    gate = f"/videos/{VIDEO}/gates/script_review"
    owner_post(flow, gate, {"decision": "request_changes", "notes": "x"})
    assert flow.complete(flow.claim("revise"), revised_files("Api lilin bulat.")).status_code == 200
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "pending"
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package'") == 0


# --- the owner's switch between a shadow schedule and a real one ------------------------------


def test_the_owner_turns_a_schedule_real_and_back_to_shadow(flow: Flow) -> None:
    """New: the dashboard switch (D2). A real automatic schedule still stops at the owner."""
    schedule(flow, shadow=True)
    listed = flow.api.get(f"{PREFIX}/schedules").json()["items"]
    assert [(s["schedule_key"], s["shadow"], s["stop_at"]) for s in listed] == [
        ("daily", True, None)
    ]
    forged = flow.api.post(f"{PREFIX}/schedules/daily/activate", headers={"Origin": ORIGIN})
    assert forged.status_code == 401  # no CSRF token
    assert (
        flow.api.post(f"{PREFIX}/schedules/daily/activate", headers=flow.agent).status_code == 401
    )
    assert flow.one("SELECT shadow FROM studio_schedule") is True

    on = owner_post(flow, "/schedules/daily/activate")
    assert on.status_code == 200, on.text
    assert (on.json()["shadow"], on.json()["stop_at"]) == (False, "ready")
    again = owner_post(flow, "/schedules/daily/activate")
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "studio.schedule_unchanged"
    with flow.engine.connect() as conn:
        event = conn.execute(
            text(
                "SELECT actor_type, before, after FROM audit_event "
                "WHERE action = 'studio.schedule.activated'"
            )
        ).one()
    assert (event.actor_type, event.before, event.after) == (
        "user",
        {"shadow": True},
        {"shadow": False},
    )
    assert flow.complete(flow.claim("discover"), brief("Kenapa api lilin bulat")).status_code == 200
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    assert flow.one("SELECT gate_policy->>'stop_at' FROM studio_video") == "ready"
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "auto"

    with flow.engine.begin() as conn:  # a real occurrence and a shadow one, not picked up yet
        for shadow in (False, True):
            conn.execute(
                text(
                    "INSERT INTO studio_task (kind, input) VALUES ('discover', CAST(:i AS jsonb))"
                ),
                {"i": json.dumps({"schedule_key": "daily", "shadow": shadow})},
            )
    off = owner_post(flow, "/schedules/daily/shadow")
    assert off.status_code == 200 and off.json()["shadow"] is True
    # Back to shadow drops the real occurrence still queued; the Video already made stays.
    assert (
        flow.one(
            "SELECT string_agg(status || ':' || (input->>'shadow'), ',' ORDER BY input->>'shadow') "
            "FROM studio_task WHERE kind = 'discover' AND status <> 'succeeded'"
        )
        == "cancelled:false,queued:true"
    )
    assert flow.one("SELECT editorial_status FROM studio_video") == "approved"
    assert (
        flow.one("SELECT count(*) FROM audit_event WHERE action = 'studio.schedule.shadowed'") == 1
    )
    assert owner_post(flow, "/schedules/nope/activate").status_code == 404


def test_the_owner_creates_and_edits_a_schedule_without_the_cli(flow: Flow) -> None:
    """New: the dashboard form (SCHED-01). A bad cron is refused before anything is written."""
    body = {
        "cron": "15 6 * * *",
        "preset_key": "science-short",
        "mode": "automatic",
        "shadow": True,
        "active": True,
    }
    headers = {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}
    made = flow.api.put(f"{PREFIX}/schedules/morning", json=body, headers=headers)
    assert made.status_code == 200, made.text
    assert (made.json()["cron"], made.json()["shadow"]) == ("15 6 * * *", True)
    assert (
        flow.one(
            "SELECT count(*) FROM audit_event WHERE action = 'studio.schedule.set' "
            "AND actor_type = 'user'"
        )
        == 1
    )
    edited = flow.api.put(
        f"{PREFIX}/schedules/morning", json={**body, "shadow": False}, headers=headers
    )
    assert edited.status_code == 200 and edited.json()["shadow"] is False
    assert flow.one("SELECT count(*) FROM studio_schedule") == 1
    for wrong in ({"cron": "every morning"}, {"preset_key": "nope"}, {"mode": "fast"}):
        refused = flow.api.put(
            f"{PREFIX}/schedules/morning", json={**body, **wrong}, headers=headers
        )
        assert refused.status_code == 422, refused.text
    assert (
        flow.api.put(f"{PREFIX}/schedules/Morning", json=body, headers=headers).status_code == 422
    )
    assert flow.api.put(f"{PREFIX}/schedules/morning", json=body).status_code == 401


def test_two_owners_turning_a_schedule_real_at_once_record_it_once(flow: Flow) -> None:
    """New: a once-only change needs a concurrent test (the row lock in ``set_shadow``)."""
    schedule(flow, shadow=True)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def turn_on() -> None:
        try:
            with flow.engine.begin() as conn:
                barrier.wait(timeout=10)
                set_shadow(conn, "daily", shadow=False, actor=audit.Actor("user", "owner"))
            outcomes.append("on")
        except ConflictError as exc:
            outcomes.append(exc.code)

    threads = [threading.Thread(target=turn_on) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["on", "studio.schedule_unchanged"]
    assert (
        flow.one("SELECT count(*) FROM audit_event WHERE action = 'studio.schedule.activated'") == 1
    )


def test_a_schedule_carries_its_production_skill_into_the_discover_task(flow: Flow) -> None:
    schedule(flow, production_skill="video-write")
    claimed = flow.claim("discover")
    assert claimed["input"]["production_skill"] == "video-write"


def test_the_owner_sets_a_production_skill_on_a_schedule(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ve_api.visual_assets.skills import SkillMeta

    schedule(flow, configuration={"visual_style": "cartoon-2d"})
    listed = flow.api.get(f"{PREFIX}/schedules").json()["items"]
    assert listed[0]["production_skill"] is None
    assert flow.api.get(f"{PREFIX}/production-skills").json() == []

    refused = owner_post(
        flow, "/schedules/daily/production-skill", {"production_skill": "video-write"}
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.production_skill_unknown"

    meta = SkillMeta("globe", "Earth", (), "a" * 64, "1", True, True, ("full-3d",))
    monkeypatch.setattr("ve_api.studio.skills.catalogue", lambda *_: [meta])
    mismatch = owner_post(flow, "/schedules/daily/production-skill", {"production_skill": "globe"})
    assert mismatch.status_code == 422 and "full-3d" in mismatch.text
    assert mismatch.json()["error"]["code"] == "studio.visual_conflict"
    assert flow.api.get(f"{PREFIX}/schedules").json()["items"][0]["production_skill"] is None
    cleared = owner_post(flow, "/schedules/daily/production-skill", {"production_skill": None})
    assert cleared.status_code == 200 and cleared.json()["production_skill"] is None
    assert (
        owner_post(flow, "/schedules/nope/production-skill", {"production_skill": None}).status_code
        == 404
    )


def test_schedule_occurrence_snapshot_archive_and_replay(flow: Flow) -> None:
    headers = {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}
    base = f"{PREFIX}/schedules/geology"
    configuration = {
        "category": "Geology",
        "editorial_instructions": "Research rock formations",
        "specific_topic": "Mount Ijen",
        "language": "id",
        "target_duration_seconds": 60,
    }
    body = {
        "cron": "0 4 * * *",
        "preset_key": "science-short",
        "shadow": True,
        "configuration": configuration,
    }
    made = flow.api.put(base, json={**body, "create_only": True}, headers=headers)
    assert made.status_code == 200, made.text
    assert (
        flow.api.put(base, json={**body, "create_only": True}, headers=headers).status_code == 409
    )
    operation = {"operation_id": "4af6a01c-6650-488e-8f0d-c145e60e41bf"}
    started = flow.api.post(base + "/run", json=operation, headers=headers)
    assert started.status_code == 200, started.text
    assert flow.api.post(base + "/run", json=operation, headers=headers).json() == started.json()
    for active in [False, True, False]:
        state = flow.api.post(base + "/state", json={"active": active}, headers=headers)
        assert state.status_code == 200 and state.json()["active"] == active
    changed = flow.api.put(
        base,
        json={**body, "active": False, "configuration": {**configuration, "language": "en"}},
        headers=headers,
    )
    assert changed.status_code == 200
    claimed = flow.claim("discover")
    assert claimed["input"]["configuration"]["language"] == "id"
    assert flow.api.post(base + "/archive", headers=headers).status_code == 200
    completed = flow.complete(claimed, brief("Ijen rocks"))
    assert completed.status_code == 200, completed.text
    history = flow.api.get(base + "/history").json()
    assert len(history) == 1 and history[0]["task_id"] == started.json()
    assert history[0]["request_id"] and history[0]["status"] == "succeeded"
    assert flow.one("SELECT language FROM studio_request") == "id"
    assert (
        flow.one("SELECT overrides->>'editorial_direction' FROM studio_request")
        == configuration["editorial_instructions"]
    )
    assert flow.api.put(base, json=body, headers=headers).status_code == 409
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind='discover'") == 1
