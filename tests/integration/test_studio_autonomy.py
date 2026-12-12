# ruff: noqa: F811  (the imported fixtures are used by name)
"""Autonomy of Studio Videos: where a Video stops (``gate_policy.stop_at``), that only a
``publish`` Video goes out by itself and only privately, that a Video waiting for the owner holds
back no other, the "ready to publish" message, and the owner's schedule switch."""

from __future__ import annotations

import json
import threading
from typing import Any

import pytest
from execsupport import at, promoted_artifact, start_instance, task_ids
from sqlalchemy import Engine, text
from test_auto_private_handoff import count, production, skipped
from test_dispatch_recovery import MemoryPublisher
from test_publication_gate import CFG, Production, report
from test_publishing import instance_of
from test_studio_handoff import (
    NARRATION,
    ORIGIN,
    VIDEO,
    Flow,
    _sha,
    api,  # noqa: F401
    develop_files,
    package_reports,
)
from test_studio_owner import PREFIX, flow, owner_post, revised_files  # noqa: F401
from test_studio_schedule import brief, schedule

from ve_api.studio import queue
from ve_api.studio.schedule import set_shadow
from ve_orchestrator import app_settings, notifications, publication
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.execution.reconcile import tick
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

pytestmark = pytest.mark.integration

OWNER = audit.Actor("user", "owner")
CONFIG = notifications.NotificationSettings()


# --- where a Video stops ----------------------------------------------------------------------


def _start(flow: Flow, how: str) -> None:
    """Make one Video the way ``how`` says and finish its develop task."""
    if how == "token":
        flow.request()
    elif how.startswith("owner-"):
        body = {
            "input_type": "brief",
            "input_text": "Kenapa langit biru?",
            "preset_key": "science-short",
            "mode": how.removeprefix("owner-"),
        }
        made = owner_post(flow, "/requests", body, key=f"o-{how}")
        assert made.status_code == 201, made.text
    else:
        shadow, mode = how == "schedule-shadow", "assisted" if how == "schedule-assisted" else None
        schedule(flow, shadow=shadow, **({"mode": mode} if mode else {}))
        done = flow.complete(flow.claim("discover"), brief("Kenapa api lilin bulat"))
        assert done.status_code == 200, done.text
    done = flow.complete(flow.claim("develop"), develop_files())
    assert done.status_code == 200, done.text


@pytest.mark.parametrize(
    ("how", "stop_at", "gate", "packages"),
    [
        ("token", "publish", "auto", 1),  # an agent's request runs to the private upload
        ("schedule", "publish", "auto", 1),  # a real schedule too
        ("owner-automatic", "ready", "auto", 1),  # the owner's form: no gate, stops at ready
        ("owner-assisted", "ready", "pending", 0),  # assisted and manual keep their gates
        ("owner-manual", "ready", "pending", 0),
        ("schedule-assisted", "ready", "pending", 0),
        ("schedule-shadow", "ready", "pending", 0),  # shadow: never sent, never automatic
    ],
)
def test_who_asked_decides_where_the_video_stops(
    flow: Flow, how: str, stop_at: str, gate: str, packages: int
) -> None:
    _start(flow, how)
    assert flow.one("SELECT gate_policy->>'stop_at' FROM studio_video") == stop_at
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == gate
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package'") == packages
    shown = flow.api.get(f"{PREFIX}/videos/{VIDEO}").json()
    assert (shown["stop_at"], shown["auto_private"]) == (stop_at, False)


# --- the package carries what the automatic upload needs --------------------------------------


def _package(flow: Flow, reports: dict[str, Any]) -> Any:
    claim = flow.claim("package")
    bundle = b"zip-bytes"
    script = json.dumps({"scenes": [{"id": "S1", "narration": NARRATION}]}).encode()
    flow.upload(claim, f"videos/{VIDEO}/package/render-bundle.zip", bundle)
    flow.upload(claim, f"videos/{VIDEO}/package/narration-script.json", script)
    files = [
        {
            "path": f"videos/{VIDEO}/package/render-bundle.zip",
            "sha256": _sha(bundle),
            "media_type": "application/zip",
        },
        {
            "path": f"videos/{VIDEO}/package/narration-script.json",
            "sha256": _sha(script),
            "media_type": "application/json",
        },
    ]
    return flow.complete(claim, files, reports=reports)


def _reports(**package: Any) -> dict[str, Any]:
    reports = package_reports()
    reports["package"].update(target_platforms=["youtube"], **package)
    return reports


def test_the_package_names_the_presets_brand_so_the_upload_finds_its_channel(flow: Flow) -> None:
    _start(flow, "token")
    done = _package(flow, _reports())
    assert done.json()["video_status"] == "approved_for_handoff", done.text
    with flow.engine.connect() as conn:
        sent = conn.execute(text("SELECT package FROM intake_record")).scalar_one()
    assert (sent["brand_id"], sent["target_platforms"]) == ("sains", ["youtube"])


def test_a_report_that_names_another_brand_is_held_not_sent(flow: Flow) -> None:
    _start(flow, "token")
    done = _package(flow, _reports(brand_id="storytelling"))
    assert done.json()["video_status"] == "on_hold"
    assert flow.one("SELECT count(*) FROM intake_record") == 0
    assert flow.one("SELECT reason FROM studio_gate WHERE gate = 'pre_handoff'") == (
        "studio.brand_mismatch"
    )


# --- "Minta perubahan" after the script passed by itself (D3) ---------------------------------


def test_changes_after_an_automatic_script_make_a_new_package_revision(flow: Flow) -> None:
    _start(flow, "owner-automatic")
    assert _package(flow, _reports()).json()["video_status"] == "approved_for_handoff"
    gate = f"/videos/{VIDEO}/gates/script_review"
    asked = owner_post(flow, gate, {"decision": "request_changes", "notes": "Persingkat."})
    assert asked.status_code == 200, asked.text
    assert asked.json()["editorial_status"] == "revision_required"
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'revise'") == 1
    twice = owner_post(flow, gate, {"decision": "request_changes", "notes": "Lagi."})
    assert twice.status_code == 409  # one revision at a time

    done = flow.complete(flow.claim("revise"), revised_files("Api lilin bulat di ruang hampa."))
    assert done.status_code == 200, done.text
    # The revised script passes the same way: no owner step, a new package.
    assert flow.one("SELECT editorial_status FROM studio_video") == "approved"
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "auto"
    sent = _package(flow, _reports())
    assert sent.json()["video_status"] == "approved_for_handoff", sent.text
    with flow.engine.connect() as conn:
        revisions = conn.execute(
            text("SELECT package_revision FROM intake_record ORDER BY package_revision")
        ).scalars()
        assert list(revisions) == ["1.1", "1.2"]


def test_changes_drop_a_package_that_has_not_started(flow: Flow) -> None:
    _start(flow, "token")
    asked = owner_post(
        flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "request_changes", "notes": "x"}
    )
    assert asked.json()["editorial_status"] == "revision_required"
    assert flow.one("SELECT status FROM studio_task WHERE kind = 'package'") == "cancelled"


def test_a_published_video_takes_no_new_package(flow: Flow) -> None:
    _start(flow, "token")
    assert _package(flow, _reports()).json()["video_status"] == "approved_for_handoff"
    with flow.engine.begin() as conn:
        # Only the Studio check is under test: a real final upload needs a publication row, so
        # this copy of the database lets finalized_at stand alone.
        conn.execute(text("ALTER TABLE video DROP CONSTRAINT ck_video_finality_complete"))
        conn.execute(
            text("UPDATE video SET finalized_at = now() WHERE video_id = :v"), {"v": VIDEO}
        )
    asked = owner_post(
        flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "request_changes", "notes": "x"}
    )
    assert asked.status_code == 409 and asked.json()["error"]["code"] == "studio.video_final"


def test_a_promoted_shadow_video_still_waits_for_the_owner_after_changes(flow: Flow) -> None:
    _start(flow, "schedule-shadow")
    assert owner_post(flow, f"/videos/{VIDEO}/promote").status_code == 200
    gate = f"/videos/{VIDEO}/gates/script_review"
    owner_post(flow, gate, {"decision": "request_changes", "notes": "x"})
    flow.complete(flow.claim("revise"), revised_files("Api lilin bulat."))
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "pending"
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package'") == 0


def test_the_cost_limit_still_holds_the_ai_tasks_of_an_automatic_video(flow: Flow) -> None:
    _start(flow, "token")
    owner_post(
        flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "request_changes", "notes": "x"}
    )
    with flow.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_cost (attempt_id, task_id, video_id, preset_key, kind, "
                "source, usd) SELECT a.attempt_id, a.task_id, :v, 'science-short', 'develop', "
                "'session', 5 "
                "FROM studio_task_attempt a LIMIT 1"
            ),
            {"v": VIDEO},
        )
        app_settings.put(conn, "studio.cost.daily_usd", "1", actor=OWNER)
    with flow.engine.begin() as conn:
        assert queue.claim(conn, "r1", ["revise"], utcnow()) is None
    assert flow.one("SELECT status FROM studio_task WHERE kind = 'revise'") == "queued"


# --- no Video waits on another ----------------------------------------------------------------


def test_a_video_waiting_for_the_owner_holds_back_no_other_video(flow: Flow) -> None:
    _start(flow, "owner-assisted")  # waits at its script gate
    with flow.engine.begin() as conn:  # and has a task on hold
        conn.execute(
            text("INSERT INTO studio_task (video_id, kind, status) VALUES (:v, 'package', 'hold')"),
            {"v": VIDEO},
        )
    flow.request("k-other")
    r = flow.api.post(
        "/v1/studio/runner/claim",
        headers=flow.runner,
        params={"kinds": ["develop", "package", "revise"]},
    )
    assert r.status_code == 200, r.text
    claimed = r.json()
    assert claimed["kind"] == "develop"
    assert (
        flow.one(
            "SELECT r.actor_type FROM studio_task t JOIN studio_request r USING (request_id) "
            f"WHERE t.task_id = '{claimed['task_id']}'"
        )
        == "system"
    )


# --- the automatic private upload of a Studio Video -------------------------------------------


def studio_video(
    engine: Engine, video_id: str, gate_policy: dict[str, Any] | None, owner: str = "studio"
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_preset (preset_key, title, brand_id, format, defaults, "
                "source_sha) VALUES ('p', 'P', 'science', 'short', '{}'::jsonb, 'x') "
                "ON CONFLICT DO NOTHING"
            )
        )
        conn.execute(
            text("INSERT INTO studio_family (family_id, family_slug, title) VALUES (:f, :f, 'T')"),
            {"f": f"fam_{video_id.lower()}"},
        )
        conn.execute(
            text(
                "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
                "preset_key, mode, owner, gate_policy) VALUES (:v, :f, 'id-ID', 'short', 'std', "
                "'p', 'automatic', :o, CAST(:g AS jsonb))"
            ),
            {
                "v": video_id,
                "f": f"fam_{video_id.lower()}",
                "o": owner,
                "g": json.dumps(gate_policy or {}),
            },
        )


def ready_messages(engine: Engine) -> list[dict[str, Any]]:
    with engine.begin() as conn:
        notifications.enqueue_ready_to_publish(conn, now=utcnow())
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT payload FROM notification WHERE kind = 'studio.ready_to_publish'")
        ).scalars()
        return list(rows)


def test_a_publish_video_goes_out_privately_by_itself(engine: Engine) -> None:
    made = production(engine)
    studio_video(engine, "PH-X-001", {"mode": "automatic", "stop_at": "publish"})
    assert publication.auto_pass(engine) == 1
    with engine.connect() as conn:
        row = conn.execute(text("SELECT decision, policy FROM approval")).one()
    assert (row.decision, row.policy["visibility"], row.policy["publish_at"]) == (
        "AUTO_APPROVED",
        "private",
        None,
    )
    assert ready_messages(engine) == []
    assert made.video is not None


@pytest.mark.parametrize(
    "gate_policy",
    [
        {"mode": "automatic", "stop_at": "ready"},
        {"mode": "automatic"},  # a Video from before stop_at waits too
        None,
    ],
)
def test_a_ready_video_waits_for_the_owner_and_is_told_once(
    engine: Engine, gate_policy: dict[str, Any] | None
) -> None:
    made = production(engine)
    studio_video(engine, "PH-X-001", gate_policy)
    assert publication.auto_pass(engine) == 0
    assert count(engine, "approval") == 0 and count(engine, "publication") == 0
    with pytest.raises(ConflictError) as caught, engine.begin() as conn:
        publication.auto_hand_off(conn, artifact_id=made.video, destination="youtube-science")
    assert caught.value.code == "auto.studio_waits_for_owner"
    assert ready_messages(engine) == [
        {"video_id": "PH-X-001", "title": "t", "reason": "stop_at_ready"}
    ]
    assert len(ready_messages(engine)) == 1  # once, not on every pass
    message = notifications.format_message(
        "studio.ready_to_publish",
        {"video_id": "PH-X-001", "title": "Api lilin", "reason": "stop_at_ready"},
        "https://ve.lan",
    )
    assert message.splitlines()[0] == "Video siap terbit, menunggu persetujuan"
    assert message.splitlines()[-1] == "https://ve.lan/#/studio/PH-X-001"
    with engine.begin() as conn:  # the owner can still approve it
        publication.decide(
            conn,
            artifact_id=made.video,
            destination="youtube-science",
            decision="APPROVED",
            actor=OWNER,
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"auto": False},  # the owner has not turned the automatic upload on
        {"package": {"brand_id": "science", "target_platforms": []}},  # no platform to go to
    ],
)
def test_a_publish_video_without_automatic_upload_waits_and_says_why(
    engine: Engine, changes: dict[str, Any]
) -> None:
    production(engine, **changes)
    studio_video(engine, "PH-X-001", {"mode": "automatic", "stop_at": "publish"})
    assert publication.auto_pass(engine) == 0
    assert count(engine, "approval") == 0 and count(engine, "publication") == 0
    assert ready_messages(engine) == [
        {"video_id": "PH-X-001", "title": "t", "reason": "auto_private_off"}
    ]


def test_a_video_edited_in_git_keeps_the_destinations_opt_in_alone(engine: Engine) -> None:
    production(engine)
    studio_video(engine, "PH-X-001", None, owner="git")
    assert publication.auto_pass(engine) == 1
    assert ready_messages(engine) == []


def test_a_stored_privacy_other_than_private_stops_every_studio_upload(engine: Engine) -> None:
    production(engine)
    studio_video(engine, "PH-X-001", {"mode": "automatic", "stop_at": "publish"})
    with engine.begin() as conn:  # bypasses put(), which refuses it (next test)
        conn.execute(
            text(
                "INSERT INTO app_setting (key, value, updated_by) "
                "VALUES ('studio.publish.privacy', '\"public\"'::jsonb, 'x')"
            )
        )
    assert publication.auto_pass(engine) == 0
    assert count(engine, "approval") == 0
    assert skipped(engine) == ["auto.privacy_not_private"]


def test_the_privacy_setting_accepts_private_only(engine: Engine) -> None:
    for value in ("public", "unlisted", "Private"):
        with pytest.raises(UnprocessableError) as caught, engine.begin() as conn:
            app_settings.put(conn, "studio.publish.privacy", value, actor=OWNER)
        assert caught.value.code == "studio.publish_privacy_not_allowed"
    with engine.begin() as conn:
        app_settings.put(conn, "studio.publish.privacy", "private", actor=OWNER)


def _second_check(engine: Engine, worker: Any) -> Production:
    """``running_check`` once more on the definition it already published."""
    instance = start_instance(engine, "reviewed")
    ids = task_ids(engine, instance)
    with engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(11))
    video = promoted_artifact(engine, "media.video")
    attempt, _ = worker.run(ids["render"], at(12), outputs={"video": video})
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET produced_by_attempt_id = :a WHERE id = :v"),
            {"a": attempt, "v": video},
        )
        dispatch_ready(conn, CFG, now=at(13))
    check = worker.current_attempt(ids["check"])
    claimed = worker.claim(check.id, at(14))
    worker.start(check.id, claimed.generation, at(15))
    return Production(engine, instance, video, ids["check"], check.id, claimed.generation, worker)


def test_videos_that_wait_never_fill_the_batch_of_the_automatic_upload(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(publication, "AUTO_BATCH", 1)
    older = production(engine)  # made to stop at ready
    studio_video(engine, "PH-X-001", {"mode": "automatic", "stop_at": "ready"})
    newer = _second_check(engine, older.worker)
    newer.complete(report(newer.video))
    with engine.begin() as conn:
        credential = conn.execute(
            text("SELECT id FROM submitter_credential WHERE name = 'video-editorial'")
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO intake_record (package_id, package_revision, content_sha256, package, "
                "decision_record, decision_id, assets, warnings, submitter_credential_id, "
                "workflow_instance_id) VALUES ('PH-Y-002', '1.0', :h, CAST(:p AS jsonb), "
                "'{}'::jsonb, 'DEC-Y', '[]'::jsonb, '[]'::jsonb, :c, :i)"
            ),
            {
                "h": "b" * 64,
                "p": json.dumps(
                    {
                        "id": "PH-Y-002",
                        "package_revision": "1.0",
                        "brand_id": "science",
                        "target_platforms": ["youtube"],
                    }
                ),
                "c": credential,
                "i": instance_of(engine, newer),
            },
        )
    studio_video(engine, "PH-Y-002", {"mode": "automatic", "stop_at": "publish"})
    assert publication.auto_pass(engine) == 1
    with engine.connect() as conn:
        assert conn.execute(text("SELECT artifact_id FROM approval")).scalar_one() == newer.video


# --- the owner's schedule switch (D2) ---------------------------------------------------------


def test_the_owner_turns_a_schedule_real_and_back_to_shadow(flow: Flow) -> None:
    schedule(flow, shadow=True)
    listed = flow.api.get(f"{PREFIX}/schedules").json()["items"]
    assert [(s["schedule_key"], s["shadow"], s["stop_at"]) for s in listed] == [
        ("daily", True, None)
    ]
    forged = flow.api.post(f"{PREFIX}/schedules/daily/activate", headers={"Origin": ORIGIN})
    assert forged.status_code == 401  # no CSRF token
    assert flow.one("SELECT shadow FROM studio_schedule") is True

    on = owner_post(flow, "/schedules/daily/activate")
    assert on.status_code == 200, on.text
    assert (on.json()["shadow"], on.json()["stop_at"]) == (False, "publish")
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
    # The next occurrence makes a real Video.
    assert flow.complete(flow.claim("discover"), brief("Kenapa api lilin bulat")).status_code == 200
    assert flow.one("SELECT shadow FROM studio_request") is False

    off = owner_post(flow, "/schedules/daily/shadow")
    assert off.status_code == 200 and off.json()["shadow"] is True
    assert (
        flow.one("SELECT count(*) FROM audit_event WHERE action = 'studio.schedule.shadowed'") == 1
    )
    assert owner_post(flow, "/schedules/nope/activate").status_code == 404


def test_turning_a_schedule_real_needs_the_owner(flow: Flow) -> None:
    schedule(flow, shadow=True)
    flow.api.cookies.clear()
    assert flow.api.get(f"{PREFIX}/schedules").status_code == 401
    assert (
        flow.api.post(f"{PREFIX}/schedules/daily/activate", headers=flow.agent).status_code == 401
    )
    assert flow.one("SELECT shadow FROM studio_schedule") is True


def test_two_owners_turning_the_schedule_real_at_once_record_it_once(flow: Flow) -> None:
    schedule(flow, shadow=True)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def turn_on() -> None:
        try:
            with flow.engine.begin() as conn:
                barrier.wait(timeout=10)
                set_shadow(conn, "daily", shadow=False, actor=OWNER)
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


def test_the_scheduler_pass_tells_the_owner_what_is_ready(engine: Engine) -> None:
    production(engine)
    studio_video(engine, "PH-X-001", {"mode": "automatic", "stop_at": "ready"})
    assert tick(engine, MemoryPublisher(), [], CONFIG, CFG)["ready_checked"] == 1
    assert tick(engine, MemoryPublisher(), [], CONFIG, CFG)["ready_checked"] == 0
