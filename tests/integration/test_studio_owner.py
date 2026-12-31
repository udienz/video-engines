"""What the owner does in the dashboard: review the script, ask for changes, send, and manage tasks."""

from __future__ import annotations

import base64
import io
import json
import logging
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from execsupport import ready_destination
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text
from test_owner_api import _register_owner_session
from test_studio_handoff import (
    BODY,
    NARRATION,
    ORIGIN,
    SCENES,
    VIDEO,
    Flow,
    _doc,
    _sha,
    api,  # noqa: F401  (the fixture)
    develop_files,
    package_reports,
)
from test_studio_legacy import video as git_video
from test_studio_legacy import write
from test_studio_requests import PRESET, _write_presets
from test_worker_gateway import client as gateway_client  # noqa: F401

from ve_api import workflows
from ve_api.studio import legacy, production, progress, voice_preview
from ve_api.studio.presets import sync_presets
from ve_orchestrator import app_settings, destinations
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.vault import Vault
from ve_persistence import audit

pytestmark = pytest.mark.integration

PREFIX = "/v1/owner/studio"


@pytest.fixture
def flow(api: TestClient, engine: Engine) -> Flow:  # noqa: F811
    made = Flow(api, engine)
    _register_owner_session(engine, "owner-token", "owner-csrf")
    api.cookies.set("ve_owner_session", "owner-token", domain="lan.internal", path="/")
    api.cookies.set("ve_owner_csrf", "owner-csrf", domain="lan.internal", path="/")
    return made


def owner_post(
    flow: Flow, path: str, body: dict[str, Any] | None = None, key: str | None = None
) -> Any:
    headers = {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}
    if key:
        headers["Idempotency-Key"] = key
    return flow.api.post(f"{PREFIX}{path}", json=body or {}, headers=headers)


def create(flow: Flow, mode: str) -> None:
    made = owner_post(flow, "/requests", {**BODY, "mode": mode}, key=f"o-{mode}")
    assert made.status_code == 201, made.text
    done = flow.complete(flow.claim("develop"), develop_files())
    assert done.status_code == 200, done.text


def revised_files(narration: str) -> list[dict[str, str]]:
    scenes = {**SCENES, "scenes": [{"id": "S1", "narration": narration}]}
    return [
        _doc(f"videos/{VIDEO}/deliverable.md", f"{DELIVERABLE}\n# Script\n\n“{narration}”\n"),
        _doc(f"videos/{VIDEO}/scenes.json", json.dumps(scenes)),
    ]


@pytest.mark.parametrize("terminal", ["failed", "cancelled"])
def test_assisted_review_asks_for_changes_then_approves(flow: Flow, terminal: str) -> None:
    create(flow, "assisted")
    assert flow.one("SELECT editorial_status FROM studio_video") == "in_review"
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "pending"
    assert flow.one("SELECT gate_policy->>'stop_at' FROM studio_video") == "ready"
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package'") == 0
    for key in ("title", "mode", "status", "updated"):
        sorted_page = flow.api.get(
            f"{PREFIX}/videos", params={"sort": key, "order": "asc", "page_size": 100}
        )
        assert sorted_page.status_code == 200, (key, sorted_page.text)
    listed = flow.api.get(f"{PREFIX}/videos", params={"status": "in_review"}).json()
    assert [(i["video_id"], i["gate_pending"]) for i in listed["items"]] == [
        (VIDEO, "script_review")
    ]

    gate = f"/videos/{VIDEO}/gates/script_review"
    assert owner_post(flow, gate, {"decision": "request_changes"}).status_code == 422
    asked = owner_post(flow, gate, {"decision": "request_changes", "notes": "Persingkat."})
    assert asked.json()["editorial_status"] == "revision_required"
    assert (
        flow.one("SELECT count(*) FROM studio_task WHERE kind = 'revise' AND status = 'queued'")
        == 1
    )
    assert owner_post(flow, gate, {"decision": "approve"}).status_code == 409  # not in review now

    if terminal == "cancelled":
        task = flow.one("SELECT task_id FROM studio_task WHERE kind = 'revise'")
        assert owner_post(flow, f"/tasks/{task}/cancel", {"reason": "Replaced"}).status_code == 200
    else:
        with flow.engine.begin() as conn:
            conn.execute(text("UPDATE studio_task SET status = 'failed' WHERE kind = 'revise'"))
    correction = {"decision": "request_changes", "notes": "Correct the opening"}
    assert owner_post(flow, gate, correction).status_code == 200
    assert owner_post(flow, gate, correction).status_code == 409
    assert (
        flow.one("SELECT status FROM studio_task WHERE status <> 'queued' AND kind='revise'")
        == terminal
    )
    revised = "Api lilin bulat di ruang hampa."
    claim = flow.claim("revise")
    no_output = flow.complete(claim, [])
    assert (
        no_output.status_code == 422
        and no_output.json()["error"]["code"] == "studio.output_missing"
    )
    assert flow.one("SELECT editorial_status FROM studio_video") == "revision_required"
    obsolete = f"videos/{VIDEO}/handoffs/reviews/{VIDEO}-r0.9.md"
    previous_review_only = flow.complete(claim, [_doc(obsolete, review_doc())])
    assert previous_review_only.status_code == 422
    assert previous_review_only.json()["error"]["code"] == "studio.output_missing"
    assert flow.one("SELECT count(*) FROM studio_document WHERE path LIKE '%-r0.9.md'") == 0
    assert flow.one("SELECT editorial_status FROM studio_video") == "revision_required"
    wrong_handoff = _doc(
        f"videos/{VIDEO}/handoff.md", handoff_doc().replace("DEL-API-001", "DEL-OTHER")
    )
    mismatch = flow.complete(claim, [wrong_handoff])
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "studio.documents_incomplete"
    assert [item["kind"] for item in mismatch.json()["error"]["details"]["documents"]] == [
        "handoff"
    ]
    done = flow.complete(claim, revised_files(revised))
    assert done.status_code == 200, done.text
    assert flow.one("SELECT editorial_status FROM studio_video") == "in_review"
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "pending"

    shown = flow.api.get(
        f"{PREFIX}/videos/{VIDEO}/document", params={"path": "deliverable.md"}
    ).json()
    assert revised in shown["body"] and [v["version"] for v in shown["versions"]] == [2, 1]
    old = flow.api.get(
        f"{PREFIX}/videos/{VIDEO}/document", params={"path": "deliverable.md", "version": 1}
    ).json()
    assert NARRATION in old["body"]

    approved = owner_post(flow, gate, {"decision": "approve"})
    assert approved.json()["editorial_status"] == "approved"
    assert (
        flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package' AND status = 'queued'")
        == 1
    )
    assert owner_post(flow, gate, {"decision": "approve"}).status_code == 409
    assert send_package(flow, revised).json()["video_status"] == "approved_for_handoff"
    assert flow.one("SELECT count(*) FROM intake_record") == 1
    assert flow.one("SELECT count(*) FROM workflow_instance") == 1


def send_package(
    flow: Flow,
    narration: str = NARRATION,
    *,
    brand: str | None = None,
    platforms: list[str] | None = None,
    bundle: bytes = b"zip-bytes",
    animation_profile: str | None = None,
) -> Any:
    claim = flow.claim("package")
    if animation_profile:
        from ve_api.studio.animation import profile_for_style, templates_for_style

        assert claim["input"]["visual_style"] == animation_profile
        profile = claim["input"]["render_bundle"]
        assert profile == profile_for_style(animation_profile)
        assert profile["template"] == templates_for_style(animation_profile)[0]
        assert profile["templates"] == list(templates_for_style(animation_profile))
        assert claim["production"]["renderer"] == "remotion"
    script = json.dumps({"scenes": [{"id": "S1", "narration": narration}]}).encode()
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
    reports = package_reports()
    if platforms is not None:
        reports["package"]["target_platforms"] = platforms
    if brand:
        reports["package"]["brand_id"] = brand
    return flow.complete(claim, files, reports=reports)


def test_changes_after_an_automatic_script_make_a_new_package_revision(flow: Flow) -> None:
    """New: "Minta perubahan" after the script passed by itself (D3)."""
    create(flow, "automatic")
    assert flow.one("SELECT gate_policy->>'stop_at' FROM studio_video") == "ready"
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "auto"
    gate = f"/videos/{VIDEO}/gates/script_review"
    running = flow.claim("package")  # a package already running when the owner asks
    asked = owner_post(flow, gate, {"decision": "request_changes", "notes": "Persingkat."})
    assert asked.json()["editorial_status"] == "revision_required", asked.text
    assert flow.one("SELECT status FROM studio_task WHERE kind = 'package'") == "cancelled"
    assert owner_post(flow, gate, {"decision": "request_changes", "notes": "x"}).status_code == 409
    research = "research/TOP-lilin-api.md"  # shared by every Video of the Topic
    done = flow.complete(
        flow.claim("revise"),
        [*revised_files("Api lilin bulat di ruang hampa."), _doc(research, "Sumber pertama.")],
    )
    assert done.status_code == 200, done.text
    # The revised script passes the same way: no owner step, a new package.
    assert flow.one("SELECT editorial_status FROM studio_video") == "approved"
    late = flow.complete(running, [], reports=package_reports())  # the old bundle, too late
    assert late.status_code == 409 and late.json()["error"]["code"] == "attempt.stale"
    assert flow.one("SELECT count(*) FROM intake_record") == 0
    assert send_package(flow).json()["video_status"] == "approved_for_handoff"
    # After the send: one more revision becomes the next package revision.
    owner_post(flow, gate, {"decision": "request_changes", "notes": "Lagi."})
    edited = [*revised_files("Api lilin bulat."), _doc(research, "Sumber diubah.")]
    accepted = flow.complete(flow.claim("revise"), edited)
    assert accepted.status_code == 200, accepted.text
    # The revision is kept; the Topic's document stays as other Videos were made from it.
    assert flow.one(f"SELECT max(version) FROM studio_document WHERE path = '{research}'") == 1
    assert send_package(flow).json()["video_status"] == "approved_for_handoff"
    with flow.engine.connect() as conn:
        revisions = conn.execute(
            text("SELECT package_revision FROM intake_record ORDER BY package_revision")
        ).scalars()
        assert list(revisions) == ["1.1", "1.2"]
    # A Video already final on YouTube takes no new package. Only the Studio check is under
    # test: a real final upload needs a publication row, so this copy lets the date stand alone.
    with flow.engine.begin() as conn:
        conn.execute(text("ALTER TABLE video DROP CONSTRAINT ck_video_finality_complete"))
        conn.execute(
            text("UPDATE video SET finalized_at = now() WHERE video_id = :v"), {"v": VIDEO}
        )
    final = owner_post(flow, gate, {"decision": "request_changes", "notes": "x"})
    assert final.status_code == 409 and final.json()["error"]["code"] == "studio.video_final"
    for action, body in (
        ("regenerate", {}),
        ("choose", {"asset_id": "00000000-0000-0000-0000-000000000001"}),
    ):
        denied = owner_post(flow, f"/videos/{VIDEO}/scenes/S1/{action}", body)
        assert denied.status_code == 409, denied.text
        assert denied.json()["error"]["code"] == "studio.video_final"
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind='scene_visual'") == 0
    # A Video under revision (as after the changes above) that is abandoned: its engine
    # productions still running are cancelled, so nothing of it is uploaded later.
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_video SET editorial_status = 'revision_required'"))
    assert owner_post(flow, f"/videos/{VIDEO}/abandon").json()["editorial_status"] == "rejected"
    assert (
        flow.one(
            "SELECT count(*) FROM workflow_instance "
            "WHERE state NOT IN ('CANCEL_REQUESTED', 'CANCELLED')"
        )
        == 0
    )


def test_a_video_waiting_for_the_owner_holds_back_no_other_video(flow: Flow) -> None:
    """New: asked for by the rollout (two Videos, one waiting); the claim skips the waiting one."""
    create(flow, "assisted")  # waits at its script gate
    with flow.engine.begin() as conn:  # and has a task on hold
        conn.execute(
            text("INSERT INTO studio_task (video_id, kind, status) VALUES (:v, 'package', 'hold')"),
            {"v": VIDEO},
        )
    flow.request("k-other")
    claimed = flow.api.post(
        "/v1/studio/runner/claim",
        headers=flow.runner,
        params={"kinds": ["develop", "package", "revise"]},
    ).json()
    assert claimed["kind"] == "develop" and claimed.get("video_id") is None


def test_reject_closes_the_video_and_abandon_stops_an_open_one(flow: Flow) -> None:
    create(flow, "assisted")
    gate = f"/videos/{VIDEO}/gates/script_review"
    for notes in (None, "  "):
        assert owner_post(flow, gate, {"decision": "reject", "notes": notes}).status_code == 422
    rejected = owner_post(flow, gate, {"decision": "reject", "notes": "Salah arah."})
    assert rejected.json()["editorial_status"] == "rejected"
    assert (
        flow.one("SELECT reason FROM audit_event WHERE action = 'studio.script_review.reject'")
        == "Salah arah."
    )
    assert owner_post(flow, f"/videos/{VIDEO}/abandon").status_code == 409
    change = {"decision": "request_changes", "notes": "Correct opening"}
    assert owner_post(flow, gate, change).json()["editorial_status"] == "revision_required"
    assert owner_post(flow, gate, {"decision": "approve"}).status_code == 409
    # A used-up limit keeps the revision in the queue, and the page is told why it waits.
    for limit, over in (("0.000001", True), ("0", False)):
        with flow.engine.begin() as conn:
            conn.execute(
                text("UPDATE studio_task_attempt SET usage = CAST(:u AS jsonb)"),
                {"u": '{"usage": {"input_tokens": 100, "output_tokens": 10}}'},
            )
        saved = flow.api.put(
            "/v1/owner/managed-settings/studio.token.video_million",
            json={"value": limit},
            headers=WRITE,
        )
        assert saved.status_code == 204, saved.text
        tasks = flow.api.get(f"{PREFIX}/videos/{VIDEO}").json()["tasks"]
        assert [t["over_limit"] for t in tasks if t["kind"] == "revise"] == [over]
    research = "research/TOP-lilin-api.md"  # shared by every Video of the Topic
    done = flow.complete(
        flow.claim("revise"),
        [*revised_files("Api lilin bulat di ruang hampa."), _doc(research, "Sumber pertama.")],
    )
    assert done.status_code == 200, done.text
    assert flow.one("SELECT reason FROM studio_gate WHERE status = 'rejected'") == "Salah arah."
    assert flow.one("SELECT video_revision FROM studio_gate WHERE status = 'pending'") == 2
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package'") == 0
    assert owner_post(flow, gate, {"decision": "approve"}).json()["editorial_status"] == "approved"


def test_abandon_cancels_what_is_queued(flow: Flow) -> None:
    create(flow, "automatic")  # the package task is queued
    assert flow.one("SELECT count(*) FROM studio_task WHERE status = 'queued'") == 1
    # The page renders only what the server allows, and a queued task can only be cancelled.
    detail = flow.api.get(f"{PREFIX}/videos/{VIDEO}").json()
    queued = [task for task in detail["tasks"] if task["status"] == "queued"]
    assert [task["allowed_actions"] for task in queued] == [["cancel"]]
    assert [task["superseded"] for task in detail["tasks"]] == [False] * len(detail["tasks"])
    assert owner_post(flow, f"/videos/{VIDEO}/abandon").json()["editorial_status"] == "rejected"
    assert flow.one("SELECT count(*) FROM studio_task WHERE status IN ('queued', 'hold')") == 0


def test_a_hold_a_later_task_replaced_is_marked_superseded(flow: Flow) -> None:
    create(flow, "automatic")
    with flow.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE studio_task SET status = 'hold', hold_reason = 'studio_package failed' WHERE kind='package'"
            )
        )
        conn.execute(
            text(
                "INSERT INTO studio_task (task_id, video_id, kind, status, attempts, max_attempts, input, "
                "created_at, updated_at) SELECT gen_random_uuid(), video_id, kind, 'succeeded', 1, "
                "3, input, created_at + interval '1 minute', created_at + interval '1 minute' "
                "FROM studio_task WHERE kind='package' LIMIT 1"
            )
        )
    detail = flow.api.get(f"{PREFIX}/videos/{VIDEO}").json()
    by_status = {task["status"]: task for task in detail["tasks"]}
    # The hold is history: a later task of the same kind succeeded, so it offers no action.
    assert by_status["hold"]["superseded"] is True
    assert by_status["hold"]["allowed_actions"] == []
    task = by_status["hold"]["task_id"]
    for action in ("retry", "cancel"):
        assert (
            owner_post(flow, f"/tasks/{task}/{action}", {"reason": "obsolete"}).status_code == 409
        )
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task SET input = '{}' WHERE kind='package' AND status='succeeded'")
        )
    detail = flow.api.get(f"{PREFIX}/videos/{VIDEO}").json()
    assert next(t for t in detail["tasks"] if t["status"] == "hold")["allowed_actions"] == [
        "retry",
        "cancel",
    ]
    assert by_status["succeeded"]["allowed_actions"] == []


@pytest.mark.parametrize("reject", [False, True])
def test_manual_mode_waits_for_the_owner_before_sending(flow: Flow, reject: bool) -> None:
    create(flow, "manual")
    assert (
        owner_post(
            flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"}
        ).status_code
        == 200
    )
    claim = flow.claim("package")
    bundle, script = b"zip-bytes", json.dumps({"scenes": []}).encode()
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
    done = flow.complete(claim, files, reports=package_reports())
    assert "video_status" not in done.json()
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'pre_handoff'") == "pending"
    assert flow.one("SELECT count(*) FROM intake_record") == 0
    if reject:
        path = f"/videos/{VIDEO}/gates/pre_handoff"
        for reason in (None, "  "):
            assert (
                owner_post(flow, path, {"decision": "reject", "reason": reason}).status_code == 422
            )
        assert (
            owner_post(flow, path, {"decision": "reject", "reason": " Fix audio "}).status_code
            == 200
        )
        assert flow.one("SELECT reason FROM studio_gate WHERE gate = 'pre_handoff'") == "Fix audio"
        assert (
            flow.one("SELECT reason FROM audit_event WHERE action = 'studio.pre_handoff.reject'")
            == "Fix audio"
        )
        with flow.engine.begin() as conn:
            conn.execute(text("UPDATE studio_gate SET reason = NULL WHERE status = 'rejected'"))
        change = {"decision": "request_changes", "notes": "Fix audio"}
        assert owner_post(flow, f"/videos/{VIDEO}/gates/script_review", change).status_code == 200
        assert owner_post(flow, path, {"decision": "approve"}).status_code == 409
        assert flow.one("SELECT count(*) FROM intake_record") == 0
        return
    sent = owner_post(flow, f"/videos/{VIDEO}/gates/pre_handoff", {"decision": "approve"})
    assert sent.json()["editorial_status"] == "approved_for_handoff", sent.text
    assert flow.one("SELECT count(*) FROM intake_record") == 1


def test_a_package_the_contract_refuses_is_reported_as_that_and_not_as_a_style(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A malformed package is named by the contract issue, whatever style the Video has."""
    from ve_api import intake
    from ve_api.studio import handoff

    monkeypatch.setattr(
        handoff.intake,
        "parse",
        lambda _body: [
            intake.IntakeIssue(
                code="intake.contract_invalid",
                path="package.family_id",
                message="String should match pattern",
            )
        ],
    )
    create(flow, "manual")
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    assert "video_status" not in send_package(flow).json()
    sent = owner_post(flow, f"/videos/{VIDEO}/gates/pre_handoff", {"decision": "approve"})
    assert sent.json()["editorial_status"] == "on_hold", sent.text
    assert flow.one("SELECT reason FROM studio_gate WHERE gate = 'pre_handoff'") == (
        "studio.package_contract_invalid"
    )
    report = flow.one(
        "SELECT report::text FROM studio_gate WHERE gate = 'pre_handoff' AND status = 'rejected'"
    )
    assert "package.family_id" in report and "intake.contract_invalid" in report
    assert flow.one("SELECT count(*) FROM intake_record") == 0


def test_a_bundle_the_renderer_would_refuse_is_held_with_the_scene_named(flow: Flow) -> None:
    """A version 1 scene with no pictures is held before dispatch, not failed after the claim."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr(
            "bundle.json",
            json.dumps(
                {
                    "schema_version": 1,
                    "renderer": "hyperframes",
                    "width": 1080,
                    "height": 1920,
                    "fps": 30,
                    "scenes": [
                        {"id": "S1", "narration": NARRATION, "screen_text": "x", "images": []}
                    ],
                }
            ),
        )
    create(flow, "manual")
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    assert "video_status" not in send_package(flow, bundle=data.getvalue()).json()
    sent = owner_post(flow, f"/videos/{VIDEO}/gates/pre_handoff", {"decision": "approve"})
    assert sent.json()["editorial_status"] == "on_hold", sent.text
    assert flow.one("SELECT reason FROM studio_gate WHERE gate = 'pre_handoff'") == (
        "studio.render_bundle_invalid"
    )
    report = flow.one(
        "SELECT report::text FROM studio_gate WHERE gate = 'pre_handoff' AND status = 'rejected'"
    )
    assert "scene S1 has 0 pictures" in report
    assert flow.one("SELECT count(*) FROM intake_record") == 0


def test_owner_lists_held_tasks_without_a_video(flow: Flow) -> None:
    flow.request()
    claim = flow.claim("develop")
    response = flow.api.post(
        f"/v1/studio/runner/attempts/{claim['attempt_id']}/fail",
        headers=flow.runner,
        json={
            "generation": claim["generation"],
            "failure_class": "fatal",
            "reason_code": "runner.error",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "hold"
    held_task = response.json()["task_id"]
    flow.request(key="still-queued")
    assert flow.one("SELECT count(*) FROM studio_task WHERE status = 'queued'") == 1

    path = f"{PREFIX}/held-tasks"
    response = flow.api.get(path)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["total"] == result["page"] == 1
    (task,) = result["items"]
    assert task["task_id"] == held_task
    assert task["video_id"] is None
    assert task["kind"] == "develop"
    assert task["request_id"] is not None
    assert task["attempts"] == 1
    assert task["max_attempts"] >= 1
    assert task["hold_reason"]
    assert task["hold_help"]["meaning"] and task["hold_help"]["action"]
    assert task["created_at"]
    assert flow.api.get(path, params={"without_video": True}).json() == result
    assert flow.api.get(path, params={"page": 2}).json() == {"items": [], "total": 1, "page": 2}
    # The dashboard asks for them all at once: it searches and sorts what it holds.
    flow.request(key="also-held")
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_task SET status = 'hold'"))
    everything = flow.api.get(path, params={"page_size": 200}).json()
    assert len(everything["items"]) == everything["total"] == 3
    one = flow.api.get(path, params={"page_size": 1, "page": 3}).json()
    assert one["items"] == everything["items"][2:]
    assert flow.api.get(path, params={"page_size": 201}).status_code == 422


def test_retry_and_cancel_only_apply_to_the_right_tasks(flow: Flow) -> None:
    flow.request()
    task = flow.one("SELECT task_id FROM studio_task")
    assert (
        owner_post(flow, f"/tasks/{task}/retry", {"reason": " Fixed "}).status_code == 409
    )  # queued, not on hold
    assert owner_post(flow, f"/tasks/{task}/suggest", {}).status_code == 409
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task SET status = 'hold', hold_reason = 'x', attempts = 3")
        )
    # A retry needs no reason: the audit names the action when the owner gives none.
    assert owner_post(flow, f"/tasks/{task}/retry", {}).json()["status"] == "queued"
    assert (
        flow.one(
            "SELECT reason FROM audit_event WHERE action = 'studio.task.retried' "
            "ORDER BY id DESC LIMIT 1"
        )
        == "Owner retried the task"
    )
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task SET status = 'hold', hold_reason = 'x', attempts = 3")
        )
    # A hold always gets a suggestion; with no router configured it is the default for the kind.
    suggestion = owner_post(flow, f"/tasks/{task}/suggest", {}).json()
    assert suggestion["source"] == "default"
    assert suggestion["note"] and suggestion["fallback_code"]
    assert flow.one("SELECT count(*) FROM audit_event WHERE action = 'studio.task.suggested'") == 1
    assert (
        owner_post(flow, f"/tasks/{task}/retry", {"reason": " Fixed "}).json()["status"] == "queued"
    )
    assert (
        flow.one(
            "SELECT reason FROM audit_event WHERE action = 'studio.task.retried' "
            "ORDER BY id DESC LIMIT 1"
        )
        == "Fixed"
    )
    assert (
        flow.one(
            "SELECT before->>'hold_reason' FROM audit_event WHERE action = 'studio.task.retried' "
            "ORDER BY id DESC LIMIT 1"
        )
        == "x"
    )
    assert flow.one("SELECT max_attempts FROM studio_task") == 4
    # A cancel may say why, and the audit keeps the reason with the change.
    assert owner_post(flow, f"/tasks/{task}/cancel", {"reason": " Duplikat "}).json()["status"] == (
        "cancelled"
    )
    assert (
        flow.one("SELECT reason FROM audit_event WHERE action = 'studio.task.cancelled'")
        == "Duplikat"
    )
    assert owner_post(flow, f"/tasks/{task}/cancel", {"reason": "Duplicate"}).status_code == 409


def test_repackage_keeps_the_failed_gate_in_audit(flow: Flow) -> None:
    create(flow, "automatic")
    reports = package_reports("HOLD")
    reports["gates"]["gates"] = [
        {"gate": "handoff_fields", "result": "HOLD", "reason": "taxonomy.themes"}
    ]
    held = flow.complete(flow.claim("package"), [], reports=reports)
    assert held.status_code == 200
    shown = flow.api.get(f"{PREFIX}/videos/{VIDEO}").json()
    gate = next(g for g in shown["gates"] if g["gate"] == "pre_handoff")
    assert "editorial gates: HOLD" in gate["problems"]
    assert "handoff_fields: taxonomy.themes" in gate["problems"]
    assert owner_post(flow, f"/videos/{VIDEO}/tasks", {"kind": "package"}).status_code == 200
    previous = flow.one("SELECT before FROM audit_event WHERE action = 'studio.task.triggered'")
    assert previous["reason"] == "gate.pre_handoff_failed"
    assert previous["report"]["server"]["problems"] == gate["problems"]
    assert flow.one("SELECT count(*) FROM intake_record") == 0
    assert send_package(flow).json()["video_status"] == "approved_for_handoff"


def test_a_video_left_in_review_with_an_approved_script_can_be_packaged(flow: Flow) -> None:
    """A Video whose script was approved before approvals queued a package had no way forward."""
    create(flow, "manual")
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_task SET status = 'cancelled' WHERE kind = 'package'"))
        conn.execute(text("UPDATE studio_video SET editorial_status = 'in_review'"))
    assert owner_post(flow, f"/videos/{VIDEO}/tasks", {"kind": "package"}).status_code == 200
    assert (
        flow.one("SELECT status FROM studio_task WHERE kind = 'package' AND status <> 'cancelled'")
        == "queued"
    )
    assert flow.one("SELECT editorial_status FROM studio_video") == "approved"


@pytest.mark.parametrize(
    ("targets", "brand"),
    [
        ([], PRESET["brand_id"]),
        ([""], PRESET["brand_id"]),
        (None, PRESET["brand_id"]),
        (None, destinations.EVERY_BRAND),
    ],
)
def test_only_absent_targets_can_inherit_an_opted_in_destination(
    flow: Flow, targets: list[str] | None, brand: str
) -> None:
    create(flow, "automatic")
    ready_destination(flow.engine, "youtube", brand=brand)
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE publishing_destination SET auto_private=true WHERE id='youtube'"))
    done = send_package(flow, platforms=targets)
    assert done.json()["video_status"] == "approved_for_handoff", done.text
    assert flow.one("SELECT package->'target_platforms' FROM intake_record") == (
        ["youtube"] if targets is None else []
    )
    assert flow.one("SELECT count(*) FROM workflow_instance") == 1


def test_legacy_blank_target_without_a_destination_still_reaches_intake(flow: Flow) -> None:
    create(flow, "automatic")
    done = send_package(flow, platforms=[""])
    assert done.json()["video_status"] == "approved_for_handoff", done.text
    assert flow.one("SELECT package->'target_platforms' FROM intake_record") == []
    assert flow.one("SELECT count(*) FROM workflow_instance") == 1


def test_invalid_explicit_target_is_not_silently_replaced(flow: Flow) -> None:
    create(flow, "automatic")
    ready_destination(flow.engine, "youtube", brand=PRESET["brand_id"])
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE publishing_destination SET auto_private=true WHERE id='youtube'"))
    held = send_package(flow, platforms=["not-a-platform"])
    assert held.json()["video_status"] == "on_hold", held.text
    assert flow.one("SELECT count(*) FROM workflow_instance") == 0
    shown = flow.api.get(f"{PREFIX}/videos/{VIDEO}").json()
    gate = next(g for g in shown["gates"] if g["gate"] == "pre_handoff")
    assert gate["reason"] == "intake.rejected"
    assert any("package.target_platforms.0" in problem for problem in gate["problems"])
    assert any("Pengaturan > Penerbitan" in problem for problem in gate["problems"])
    payload = flow.one("SELECT payload FROM notification WHERE kind='studio.video_failed'")
    assert "youtube" in payload["recovery"] and "Pengaturan > Penerbitan" in payload["recovery"]
    assert owner_post(flow, f"/videos/{VIDEO}/tasks", {"kind": "package"}).status_code == 200
    assert (
        send_package(flow, platforms=["youtube"]).json()["video_status"] == "approved_for_handoff"
    )


def test_targets_without_a_ready_destination_do_not_hold_the_package(flow: Flow) -> None:
    """The video is still drawn; where it goes is settled at approval, not before the render."""
    create(flow, "automatic")
    ready_destination(flow.engine, "youtube", brand=PRESET["brand_id"])
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE publishing_destination SET auto_private=true WHERE id='youtube'"))
    sent = send_package(flow, platforms=["instagram", "tiktok"])  # youtube is ready, these are not
    assert sent.json()["video_status"] == "approved_for_handoff", sent.text
    assert flow.one("SELECT package->'target_platforms' FROM intake_record") == [
        "instagram",
        "tiktok",
    ]
    payload = flow.one("SELECT payload FROM notification WHERE kind='studio.destination_pending'")
    assert payload["platform"] == "instagram" and payload["brand_id"] == PRESET["brand_id"]
    assert (
        flow.one("SELECT count(*) FROM audit_event WHERE action='studio.destination.pending'") == 1
    )
    # Nothing can go out: the approval still needs a ready destination.
    with flow.engine.begin() as conn, pytest.raises(ConflictError) as refused:
        destinations.require_ready(conn, "instagram")
    assert refused.value.code == "destination.unknown"


def test_correcting_the_preset_reuses_the_held_package(flow: Flow, tmp_path: Path) -> None:
    create(flow, "automatic")
    alternate = {**PRESET, "preset_key": "storytelling-short", "brand_id": "storytelling"}
    _write_presets(tmp_path / "presets", PRESET, alternate)
    with flow.engine.begin() as conn:
        sync_presets(conn, tmp_path / "presets", "b" * 40)
    assert send_package(flow, brand="storytelling").json()["video_status"] == "on_hold"
    assert (
        flow.one("SELECT reason FROM studio_gate WHERE gate='pre_handoff'")
        == "studio.brand_mismatch"
    )
    assets = "SELECT array_agg(artifact_id ORDER BY path) FROM studio_asset"
    before = flow.one(assets)
    assert len(before) == 2
    presets = flow.api.get(f"{PREFIX}/presets").json()
    key = next(p["preset_key"] for p in presets if p["brand_id"] == "storytelling")
    changed = flow.api.put(
        f"{PREFIX}/videos/{VIDEO}/preset",
        json={"preset_key": key},
        headers={"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"},
    )
    assert changed.status_code == 200, changed.text
    path = f"/videos/{VIDEO}/tasks"
    assert owner_post(flow, path, {"kind": "package"}).status_code == 200
    assert owner_post(flow, path, {"kind": "package"}).status_code == 409
    reports = package_reports()
    reports["package"]["brand_id"] = "storytelling"
    done = flow.complete(flow.claim("package"), [], reports=reports)
    assert done.json()["video_status"] == "approved_for_handoff", done.text
    assert flow.one(assets) == before
    assert flow.one("SELECT package->>'brand_id' FROM intake_record") == "storytelling"
    assert flow.one("SELECT count(*) FROM workflow_instance") == 1


def test_a_closed_video_cannot_be_finished_or_sent_by_a_running_task(flow: Flow) -> None:
    create(flow, "manual")
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    claim = flow.claim("package")  # running
    assert owner_post(flow, f"/videos/{VIDEO}/abandon").json()["editorial_status"] == "rejected"
    assert flow.one("SELECT status FROM studio_task WHERE kind = 'package'") == "cancelled"
    done = flow.complete(claim, [], reports=package_reports())
    assert done.status_code == 409 and done.json()["error"]["code"] == "attempt.stale"
    assert flow.one("SELECT editorial_status FROM studio_video") == "rejected"
    assert flow.one("SELECT count(*) FROM intake_record") == 0


def test_closing_a_video_closes_its_waiting_gate_and_blocks_a_late_approval(flow: Flow) -> None:
    create(flow, "assisted")
    owner_post(flow, f"/videos/{VIDEO}/abandon")
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "rejected"
    change = {"decision": "request_changes", "notes": "Reopen"}
    assert owner_post(flow, f"/videos/{VIDEO}/gates/script_review", change).status_code == 409
    late = owner_post(flow, f"/videos/{VIDEO}/gates/pre_handoff", {"decision": "approve"})
    assert late.status_code == 409


def test_a_revision_finishing_after_the_video_closed_stores_nothing(flow: Flow) -> None:
    create(flow, "assisted")
    gate = f"/videos/{VIDEO}/gates/script_review"
    owner_post(flow, gate, {"decision": "request_changes", "notes": "Persingkat."})
    claim = flow.claim("revise")
    owner_post(flow, f"/videos/{VIDEO}/abandon")
    done = flow.complete(claim, revised_files("Api lilin bulat di ruang hampa."))
    assert done.status_code == 409
    assert (
        flow.one("SELECT max(version) FROM studio_document WHERE path LIKE '%deliverable.md'") == 1
    )


def test_a_cancelled_running_task_is_not_queued_again_by_an_expired_lease(flow: Flow) -> None:
    create(flow, "manual")
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    flow.claim("package")
    owner_post(flow, f"/videos/{VIDEO}/abandon")
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task_attempt SET lease_expires_at = now() - interval '1 hour'")
        )
        from ve_api.studio import queue
        from ve_orchestrator.execution.transitions import utcnow

        queue.expire_leases(conn, utcnow())
    assert flow.one("SELECT status FROM studio_task WHERE kind = 'package'") == "cancelled"


def test_a_claimed_request_can_be_cancelled_and_its_result_is_refused(flow: Flow) -> None:
    flow.request()
    claim = flow.claim("develop")
    task = claim["task_id"]
    assert owner_post(flow, f"/tasks/{task}/cancel", {}).status_code == 200
    assert flow.complete(claim, develop_files()).status_code == 409
    assert flow.one("SELECT status FROM studio_task") == "cancelled"
    assert flow.one("SELECT count(*) FROM studio_video") == 0


def make_shadow(flow: Flow) -> None:
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_video SET gate_policy = gate_policy || '{\"shadow\": true}'")
        )


def test_a_shadow_video_is_refused_until_promoted_then_its_script_can_be_approved(
    flow: Flow,
) -> None:
    create(flow, "assisted")
    make_shadow(flow)
    shown = flow.api.get(f"{PREFIX}/videos/{VIDEO}").json()
    assert (shown["shadow"], shown["owner"]) == (True, "studio")
    gate = f"/videos/{VIDEO}/gates/script_review"
    # The guard: a shadow Video is never approved, so it is never sent.
    refused = owner_post(flow, gate, {"decision": "approve"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "studio.shadow_video"
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package'") == 0

    promoted = owner_post(flow, f"/videos/{VIDEO}/promote")
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["editorial_status"] == "in_review"
    assert flow.one("SELECT gate_policy ? 'shadow' FROM studio_video") is False
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "pending"
    assert (
        flow.one(
            "SELECT after->>'shadow' FROM audit_event WHERE action = 'studio.video.promoted' "
            f"AND entity_id = '{VIDEO}'"
        )
        == "false"
    )
    assert flow.api.get(f"{PREFIX}/videos/{VIDEO}").json()["shadow"] is False
    again = owner_post(flow, f"/videos/{VIDEO}/promote")
    assert again.status_code == 409 and again.json()["error"]["code"] == "studio.not_shadow"

    assert owner_post(flow, gate, {"decision": "approve"}).json()["editorial_status"] == "approved"
    assert (
        flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package' AND status = 'queued'")
        == 1
    )


def test_promote_needs_a_shadow_video_in_review_and_the_owners_csrf_token(flow: Flow) -> None:
    create(flow, "assisted")
    make_shadow(flow)
    url = f"/videos/{VIDEO}/promote"
    forged = flow.api.post(f"{PREFIX}{url}", headers={"Origin": ORIGIN})
    assert forged.status_code == 401  # no CSRF token
    asked = owner_post(
        flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "request_changes", "notes": "x"}
    )
    assert asked.json()["editorial_status"] == "revision_required"
    late = owner_post(flow, url)
    assert late.status_code == 409 and late.json()["error"]["code"] == "studio.not_promotable"
    assert flow.one("SELECT gate_policy ? 'shadow' FROM studio_video") is True
    assert owner_post(flow, "/videos/nope_id_short_std/promote").status_code == 404


def bundle_zip(document: dict[str, Any]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
    return out.getvalue()


@pytest.mark.parametrize("removed", ["f5", "piper"])
def test_a_voice_override_may_not_name_a_removed_engine(flow: Flow, removed: str) -> None:
    """Decision D31: Libra is the only engine a Video may be given."""
    create(flow, "assisted")
    headers = {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}
    refused = flow.api.put(
        f"{PREFIX}/videos/{VIDEO}/tts-override",
        json={"engine": removed, "model": "m", "nfe": 16},
        headers=headers,
    )
    assert refused.status_code == 422, refused.text
    assert flow.one("SELECT tts_override::text FROM studio_video") is None
    taken = flow.api.put(
        f"{PREFIX}/videos/{VIDEO}/tts-override",
        json={"engine": "libra", "model": "Libra-TTS", "voice": "nina"},
        headers=headers,
    )
    assert taken.status_code == 200, taken.text
    assert flow.one("SELECT tts_override ->> 'engine' FROM studio_video") == "libra"


def test_production_info_names_the_voice_and_renderer_before_and_after_the_send(
    flow: Flow,
) -> None:
    create(flow, "assisted")
    info = f"{PREFIX}/videos/{VIDEO}/production-info"
    # Nothing sent yet: the workflow intake would start, and no bundle.
    voice = voice_preview.ensure_published(
        flow.engine, {"engine": "f5", "model": "F5-TTS-INDO", "nfe": 16}, "owner-sub"
    )
    with flow.engine.begin() as conn:
        app_settings.put(
            conn, "intake.render_workflow_key", voice, actor=audit.Actor("user", "owner-sub")
        )
    before = flow.api.get(info).json()
    assert before["workflow_key"] == voice and before["renderer"] is None
    assert before["tts"] == {
        "engine": "f5",
        "model": "F5-TTS-INDO",
        "voice": None,
        "nfe": 16,
        "source": "workflow",
    }
    with flow.engine.begin() as conn:
        app_settings.put(conn, "intake.render_workflow_key", None, actor=audit.Actor("user", "o"))

    # Sent: the instance intake started, and the renderer the bundle asks for.
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    claim = flow.claim("package")
    bundle = bundle_zip(
        {
            "schema_version": 2,
            "renderer": "hyperframes",
            "cast": [
                {"id": "ibu", "character": "woman", "sha256": "0" * 64, "asset": "w", "version": 2},
                {"id": "robot", "reason": "not_human"},
                "unreadable",
            ],
            "scenes": [{"id": "S1", "shots": [{"id": "S1-A"}]}],
        }
    )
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
    done = flow.complete(claim, files, reports=package_reports())
    assert done.json()["video_status"] == "approved_for_handoff", done.text
    after = flow.api.get(info).json()
    assert after == {
        "workflow_key": "production",
        "tts": None,
        "renderer": {
            "name": "hyperframes",
            "source": "bundle",
            "requested": None,
            "reason": None,
        },
        "image_models": [],
        "voice_setting": "none",
        "tts_override": None,
        "renderer_alternatives": [],
        "cast": [
            {"id": "ibu", "character": "woman", "asset": "w", "version": 2, "reason": None},
            {
                "id": "robot",
                "character": None,
                "asset": None,
                "version": None,
                "reason": "not_human",
            },
        ],
    }
    assert flow.api.get(f"{PREFIX}/videos/nope_id_short_std/production-info").status_code == 404


def test_renderer_options_come_from_the_live_worker_advertisement(flow: Flow) -> None:
    """Settings shows what the deployed workers draw, not a hardcoded menu (plan §27)."""
    details = {
        "renderers": ["remotion", "hyperframes"],
        "renderer_features": {
            "remotion": ["2d", "compose@1", "clips"],
            "hyperframes": ["2d"],
        },
        "renderer_templates": {"remotion": ["compose@1"], "hyperframes": []},
    }
    with flow.engine.begin() as conn:
        node_id = conn.execute(
            text("INSERT INTO node (name, state) VALUES ('renderers', 'ONLINE') RETURNING id")
        ).scalar_one()
        fresh = conn.execute(
            text(
                "INSERT INTO worker (node_id, name, state, max_concurrency, last_heartbeat_at) "
                "VALUES (:node, 'renderer', 'ONLINE', 1, now()) RETURNING id"
            ),
            {"node": node_id},
        ).scalar_one()
        stale = conn.execute(
            text(
                "INSERT INTO worker (node_id, name, state, max_concurrency, last_heartbeat_at) "
                "VALUES (:node, 'old', 'ONLINE', 1, now() - interval '2 hours') RETURNING id"
            ),
            {"node": node_id},
        ).scalar_one()
        for worker_id, status in ((fresh, "validated"), (stale, "validated")):
            conn.execute(
                text(
                    "INSERT INTO worker_capability (worker_id, capability, status, validated_at, "
                    "details) VALUES (:w, 'media.render', :s, now(), CAST(:d AS jsonb))"
                ),
                {"w": worker_id, "s": status, "d": json.dumps(details)},
            )

    body = flow.api.get(f"{PREFIX}/renderers").json()
    assert body["auto"] is True
    by_name = {option["name"]: option for option in body["renderers"]}
    assert list(by_name) == ["hyperframes", "remotion"]
    assert by_name["hyperframes"] == {
        "name": "hyperframes",
        "available": True,
        "features": ["2d"],
        "templates": [],
    }
    assert by_name["remotion"]["features"] == ["2d", "clips", "compose@1"]
    assert by_name["remotion"]["templates"] == ["compose@1"]

    # A worker whose heartbeat is older than the lease is gone, so nothing is available.
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE worker SET last_heartbeat_at = now() - interval '2 hours'"))
    dead = flow.api.get(f"{PREFIX}/renderers").json()
    assert all(option["available"] is False for option in dead["renderers"])


def _story_bundle(template: str = "story-run@1") -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr(
            "bundle.json",
            json.dumps(
                {
                    "schema_version": 5,
                    "renderer": "remotion",
                    "width": 1080,
                    "height": 1920,
                    "fps": 30,
                    "title": "Story test",
                    "scenes": [
                        {
                            "id": "S1",
                            "narration": NARRATION,
                            "shots": [
                                {
                                    "id": "S1-A",
                                    "template": template,
                                    "words": [0, len(NARRATION.split())],
                                    "transition_in": {"type": "cut", "duration_ms": 0},
                                    **(
                                        {
                                            "params": {
                                                "background": "#edf5f7",
                                                "camera": {"move": "static"},
                                                "elements": [
                                                    {
                                                        "id": "sediment",
                                                        "type": "layer",
                                                        "x": 40,
                                                        "y": 300,
                                                        "width": 280,
                                                        "height": 64,
                                                        "fill": "#c77952",
                                                        "text": "Sediment",
                                                    }
                                                ],
                                            }
                                        }
                                        if template == "scene-deck@1"
                                        else {
                                            "params": {
                                                "environment": "forest",
                                                "actors": {"timun-mas": ["walk"]},
                                            }
                                        }
                                        if template == "story-run-2.5d@1"
                                        else {
                                            "environment": "forest",
                                            "actors": {"timun-mas": ["walk"]},
                                        }
                                    ),
                                }
                            ],
                        }
                    ],
                }
            ),
        )
    return data.getvalue()


def _publish_render_workflow(flow: Flow, key: str, *, wrong_capability: bool = False) -> None:
    definition = json.loads(
        (Path(__file__).parents[2] / f"config/workflows/{key}.json").read_text()
    )
    if wrong_capability:
        render = next(t for t in definition["tasks"] if t["id"] == "render")
        render["requires"]["capabilities"] = ["media.render"]
    workflows.publish(flow.engine, key, definition, "owner-sub")


@pytest.mark.parametrize(
    "style, failure",
    [
        ("full-3d", None),
        ("full-3d", "pictures"),
        ("cartoon-2d", "pictures"),
        ("cartoon-2d", "studio.animation_2d_disabled"),
        ("cartoon-2d", "studio.animation_bundle_incompatible"),
        ("cartoon-2d", "studio.animation_workflow_unavailable"),
        ("cartoon-2.5d", None),
        ("cartoon-2.5d", "studio.animation_bundle_incompatible"),
        ("cartoon-2.5d", "studio.animation_workflow_unavailable"),
    ],
)
def test_studio_handoff_uses_the_requested_isolated_render_workflow(
    flow: Flow, monkeypatch: pytest.MonkeyPatch, style: str, failure: str | None
) -> None:
    monkeypatch.setattr("ve_api.studio.preflight.worker_available", lambda *_, **__: True)
    state = flow.api.app.state
    state.settings = state.settings.model_copy(update={"studio_animation_2d_enabled": True})
    made = owner_post(
        flow,
        "/requests",
        {**BODY, "mode": "assisted", "overrides": {"visual_style": style}},
        key=style,
    )
    assert made.status_code == 201, made.text
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    key = "production-render-3d" if style == "full-3d" else "production-render-animation"
    _publish_render_workflow(
        flow, key, wrong_capability=failure == "studio.animation_workflow_unavailable"
    )
    if failure == "studio.animation_workflow_unavailable":
        monkeypatch.setattr(
            "ve_api.studio.handoff.production.render_workflow",
            lambda _engine, base_key, *_args, **_kwargs: base_key,
        )
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    if failure == "studio.animation_2d_disabled":
        state.settings = state.settings.model_copy(update={"studio_animation_2d_enabled": False})
    draft_bundle = (
        _story_bundle(
            ("story-run-2.5d@1" if style == "cartoon-2d" else "story-run@1")
            if failure == "studio.animation_bundle_incompatible"
            else "story-run-2.5d@1"
            if style == "cartoon-2.5d"
            else "story-run@1"
        )
        if style in ("cartoon-2d", "cartoon-2.5d")
        else b"legacy Full 3D fixture"
    )
    pictures = failure == "pictures"
    if pictures:
        # Studio packages pictures for every style: no drawing renderer, the ordinary workflow.
        failure = None
        picture = io.BytesIO()
        with zipfile.ZipFile(picture, "w") as archive:
            scene = {"id": "S1", "narration": NARRATION, "images": ["assets/p.png"]}
            archive.writestr("bundle.json", json.dumps({"schema_version": 1, "scenes": [scene]}))
            archive.writestr("assets/p.png", b"png")
        draft_bundle = picture.getvalue()
    sent = send_package(
        flow,
        bundle=draft_bundle,
        animation_profile=style if style != "full-3d" and not pictures else None,
    )
    if failure:
        assert sent.json()["video_status"] == "on_hold", sent.text
        assert flow.one("SELECT reason FROM studio_gate WHERE gate = 'pre_handoff'") == failure
        assert flow.one("SELECT count(*) FROM intake_record") == 0
    else:
        assert sent.json()["video_status"] == "approved_for_handoff", sent.text
        workflow_key = flow.one(
            "SELECT d.key FROM intake_record r JOIN workflow_instance i "
            "ON i.id = r.workflow_instance_id JOIN workflow_definition d ON d.id = i.workflow_id"
        )
        if pictures:
            assert workflow_key != key
        elif style in ("cartoon-2d", "cartoon-2.5d"):
            from ve_api.studio.animation import template_capability

            template = "story-run-2.5d@1" if style == "cartoon-2.5d" else "story-run@1"
            assert workflow_key != key
            with flow.engine.connect() as conn:
                definition = conn.execute(
                    text(
                        "SELECT v.payload FROM intake_record r JOIN workflow_instance i "
                        "ON i.id=r.workflow_instance_id JOIN workflow_definition_version v "
                        "ON v.id=i.definition_version_id"
                    )
                ).scalar_one()
            render = next(
                task for task in definition["tasks"] if task["task_type"] == "media.render"
            )
            assert render["requires"]["capabilities"] == [template_capability(template)]
        else:
            assert workflow_key == key


def _send_sees_template(monkeypatch: pytest.MonkeyPatch, availability: dict[str, bool]) -> None:
    """Every worker answers online; only the hand-off's template question reads ``availability``."""
    monkeypatch.setattr("ve_api.studio.preflight.worker_available", lambda *_, **__: True)
    monkeypatch.setattr(
        "ve_api.studio.handoff.preflight",
        SimpleNamespace(
            worker_available=lambda *_, **__: availability["value"],
        ),
    )


@pytest.mark.parametrize(
    "template, style",
    [
        ("scene-deck@1", "cartoon-2d"),
        ("story-run-2.5d@1", "cartoon-2.5d"),
        ("scene-deck@1", "cartoon-2.5d"),
    ],
)
@pytest.mark.parametrize(
    "template_available, expected_status",
    [(True, "approved_for_handoff"), (False, "on_hold")],
)
def test_nondefault_animation_template_requires_live_worker_capability(
    flow: Flow,
    monkeypatch: pytest.MonkeyPatch,
    template: str,
    style: str,
    template_available: bool,
    expected_status: str,
) -> None:
    availability = {"value": template_available}
    _send_sees_template(monkeypatch, availability)
    state = flow.api.app.state
    state.settings = state.settings.model_copy(update={"studio_animation_2d_enabled": False})
    # 2.5D remains available with the 2D policy off. For actual 2D, the managed flag wins.
    if style == "cartoon-2d":
        with flow.engine.begin() as conn:
            app_settings.put(
                conn, app_settings.ANIMATION_2D_KEY, "true", actor=audit.Actor("user", "owner")
            )
    made = owner_post(
        flow,
        "/requests",
        {**BODY, "mode": "assisted", "overrides": {"visual_style": style}},
        key="scene-deck",
    )
    assert made.status_code == 201, made.text
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    _publish_render_workflow(flow, "production-render-animation")
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})

    sent = send_package(
        flow,
        bundle=_story_bundle(template),
        animation_profile=style,
    )
    assert sent.json()["video_status"] == expected_status, sent.text
    if template_available:
        assert flow.one("SELECT count(*) FROM intake_record") == 1
    else:
        assert (
            flow.one("SELECT reason FROM studio_gate WHERE gate = 'pre_handoff'")
            == "studio.animation_template_unavailable"
        )
        assert flow.one("SELECT count(*) FROM intake_record") == 0
        availability["value"] = True
        retried = owner_post(flow, f"/videos/{VIDEO}/tasks", {"kind": "package"})
        assert retried.status_code == 200, retried.text
        resent = send_package(
            flow,
            bundle=_story_bundle(template),
            animation_profile=style,
        )
        assert resent.json()["video_status"] == "approved_for_handoff", resent.text
        assert flow.one("SELECT count(*) FROM intake_record") == 1


def test_2d_setting_changed_during_packaging_can_be_recovered(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _send_sees_template(monkeypatch, {"value": True})
    path = f"/v1/owner/managed-settings/{app_settings.ANIMATION_2D_KEY}"

    def set_flag(value: str) -> None:
        response = flow.api.put(
            path, json={"value": value}, headers={"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}
        )
        assert response.status_code == 204, response.text

    set_flag("true")
    made = owner_post(
        flow,
        "/requests",
        {**BODY, "mode": "assisted", "overrides": {"visual_style": "cartoon-2d"}},
        key="toggle-2d",
    )
    assert made.status_code == 201, made.text
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    _publish_render_workflow(flow, "production-render-animation")
    approved = owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    assert approved.status_code == 200, approved.text
    set_flag("false")
    bundle = _story_bundle("scene-deck@1")
    held = send_package(flow, bundle=bundle, animation_profile="cartoon-2d")
    assert held.json()["video_status"] == "on_hold", held.text
    assert flow.one("SELECT reason FROM studio_gate WHERE gate='pre_handoff'") == (
        "studio.animation_2d_disabled"
    )
    assert flow.one("SELECT count(*) FROM intake_record") == 0
    payload = flow.one("SELECT payload FROM notification WHERE kind='studio.video_failed'")
    assert "2.5D" in payload["recovery"]
    set_flag("true")
    assert owner_post(flow, f"/videos/{VIDEO}/tasks", {"kind": "package"}).status_code == 200
    sent = send_package(flow, bundle=bundle, animation_profile="cartoon-2d")
    assert sent.json()["video_status"] == "approved_for_handoff", sent.text
    assert flow.one("SELECT count(*) FROM intake_record") == 1


def _put(flow: Flow, path: str, body: dict[str, Any]) -> Any:
    return flow.api.put(
        f"{PREFIX}{path}", json=body, headers={"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}
    )


def test_correcting_the_style_recovers_a_2d_hold_without_a_new_video(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Video keeps its script, narration and assets; only the style the package carries changes."""
    _send_sees_template(monkeypatch, {"value": True})
    flag = f"/v1/owner/managed-settings/{app_settings.ANIMATION_2D_KEY}"
    # 2D was allowed when the owner asked for it; the setting changed while the package was made.
    on = flow.api.put(
        flag, json={"value": "true"}, headers={"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}
    )
    assert on.status_code == 204, on.text
    made = owner_post(
        flow,
        "/requests",
        {**BODY, "mode": "assisted", "overrides": {"visual_style": "cartoon-2d"}},
        key="correct-style",
    )
    assert made.status_code == 201, made.text
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    off = flow.api.put(
        flag, json={"value": "false"}, headers={"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}
    )
    assert off.status_code == 204, off.text
    _publish_render_workflow(flow, "production-render-animation")
    approved = owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    assert approved.status_code == 200, approved.text
    bundle = _story_bundle("scene-deck@1")
    held = send_package(flow, bundle=bundle, animation_profile="cartoon-2d")
    assert held.json()["video_status"] == "on_hold", held.text
    assert (
        flow.one("SELECT reason FROM studio_gate WHERE gate='pre_handoff'")
        == "studio.animation_2d_disabled"
    )

    shown = flow.api.get(f"{PREFIX}/videos/{VIDEO}/corrections").json()
    assert shown["editable"] and not shown["visual_style_corrected"]
    assert shown["visual_style"] == "cartoon-2d"
    assert [style["value"] for style in shown["visual_styles"]] == [
        "cartoon-2d",
        "cartoon-2.5d",
        "full-3d",
    ]
    assert (
        next(s for s in shown["visual_styles"] if s["value"] == "cartoon-2d")["available"] is False
    )
    assert (
        next(s for s in shown["visual_styles"] if s["value"] == "cartoon-2.5d")["available"] is True
    )

    unknown = _put(flow, f"/videos/{VIDEO}/visual-style", {"visual_style": "anime"})
    assert unknown.status_code == 422
    assert unknown.json()["error"]["details"]["valid"] == [
        "cartoon-2d",
        "cartoon-2.5d",
        "full-3d",
    ]

    corrected = _put(flow, f"/videos/{VIDEO}/visual-style", {"visual_style": "cartoon-2.5d"})
    assert corrected.status_code == 200, corrected.text
    assert flow.one("SELECT visual_style FROM studio_video") == "cartoon-2.5d"
    assert flow.one("SELECT count(*) FROM studio_request") == 1  # the same Video, not a new one
    assert (
        flow.one("SELECT count(*) FROM audit_event WHERE action='studio.visual_style.corrected'")
        == 1
    )

    assert owner_post(flow, f"/videos/{VIDEO}/tasks", {"kind": "package"}).status_code == 200
    sent = send_package(flow, bundle=bundle, animation_profile="cartoon-2.5d")
    assert sent.json()["video_status"] == "approved_for_handoff", sent.text
    assert flow.one("SELECT count(*) FROM intake_record") == 1
    assert flow.one("SELECT count(*) FROM studio_request") == 1
    assert flow.one("SELECT visual_style FROM studio_video") == "cartoon-2.5d"
    # Once the package is out, the style is settled again.
    locked = _put(flow, f"/videos/{VIDEO}/visual-style", {"visual_style": "cartoon-2d"})
    assert locked.status_code == 409
    assert locked.json()["error"]["code"] == "studio.corrections_locked"


def test_a_style_no_worker_draws_now_is_refused_with_the_ones_that_work(flow: Flow) -> None:
    create(flow, "assisted")
    refused = _put(flow, f"/videos/{VIDEO}/visual-style", {"visual_style": "full-3d"})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "studio.style_unavailable"
    assert refused.json()["error"]["details"]["visual_style"] == "full-3d"
    assert refused.json()["error"]["details"]["available"] == []
    assert flow.one("SELECT visual_style FROM studio_video") is None


@pytest.mark.parametrize("brand", [PRESET["brand_id"], destinations.EVERY_BRAND])
def test_correcting_the_targets_recovers_a_package_rejected_for_one(flow: Flow, brand: str) -> None:
    """A target the contract refuses, replaced by one this Video's brand can reach."""
    create(flow, "automatic")
    ready_destination(flow.engine, "youtube", brand=brand)
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE publishing_destination SET auto_private=true WHERE id='youtube'"))
    held = send_package(flow, platforms=["not-a-platform"])
    assert held.json()["video_status"] == "on_hold", held.text
    assert flow.one("SELECT reason FROM studio_gate WHERE gate='pre_handoff'") == "intake.rejected"

    shown = flow.api.get(f"{PREFIX}/videos/{VIDEO}/corrections").json()
    assert [option["platform"] for option in shown["target_platforms_options"]] == ["youtube"]
    assert shown["target_platforms_options"][0]["readiness"] == "ready"
    assert shown["target_platforms"] == []

    refused = _put(flow, f"/videos/{VIDEO}/target-platforms", {"target_platforms": ["tiktok"]})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "studio.target_platform_invalid"
    assert refused.json()["error"]["details"]["valid"] == ["youtube"]

    endpoint = f"/videos/{VIDEO}/target-platforms"
    for invalid in (["youtube", "youtube"], [""], [" "], [1], "youtube"):
        assert _put(flow, endpoint, {"target_platforms": invalid}).status_code in (409, 422)
    assert _put(flow, endpoint, {}).status_code == 422
    assert _put(flow, endpoint, {"target_platforms": []}).status_code == 200
    assert flow.one("SELECT target_platforms FROM studio_video") == []
    assert _put(flow, endpoint, {"target_platforms": None}).status_code == 200
    assert flow.one("SELECT target_platforms IS NULL FROM studio_video")
    corrected = _put(flow, f"/videos/{VIDEO}/target-platforms", {"target_platforms": ["youtube"]})
    assert corrected.status_code == 200, corrected.text
    assert flow.one("SELECT target_platforms::text FROM studio_video") == '["youtube"]'
    assert (
        flow.one(
            "SELECT count(*) FROM audit_event WHERE action='studio.target_platforms.corrected' AND after->'target_platforms' <> '[]'::jsonb"
        )
        == 1
    )

    assert owner_post(flow, f"/videos/{VIDEO}/tasks", {"kind": "package"}).status_code == 200
    # The report still names the platform the contract refused; the correction replaces it.
    sent = send_package(flow, platforms=["not-a-platform"])
    assert sent.json()["video_status"] == "approved_for_handoff", sent.text
    assert flow.one("SELECT package->'target_platforms' FROM intake_record") == ["youtube"]
    assert flow.one("SELECT count(*) FROM studio_request") == 1


@pytest.mark.parametrize(
    "template_available, expected_status",
    [(False, "on_hold"), (True, "approved_for_handoff")],
)
def test_a_bundle_in_the_animation_profile_needs_its_template_worker_for_any_style(
    flow: Flow,
    monkeypatch: pytest.MonkeyPatch,
    template_available: bool,
    expected_status: str,
) -> None:
    """The bundle decides: a full 3D video with a composed bundle needs that template's worker.

    Reading the bundle only for cartoon styles is what let a 3D bundle reach a render worker
    whose image could not draw it, which then failed with ``render.bundle_invalid``.
    """
    from ve_api.studio.animation import template_capability

    availability = {"value": template_available}
    _send_sees_template(monkeypatch, availability)
    state = flow.api.app.state
    state.settings = state.settings.model_copy(update={"studio_animation_2d_enabled": True})
    made = owner_post(
        flow,
        "/requests",
        {**BODY, "mode": "assisted", "overrides": {"visual_style": "full-3d"}},
        key="bundle-template",
    )
    assert made.status_code == 201, made.text
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    _publish_render_workflow(flow, "production-render-3d")
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})

    sent = send_package(flow, bundle=_story_bundle("story-run@1"))
    assert sent.json()["video_status"] == expected_status, sent.text
    if template_available:
        with flow.engine.connect() as conn:
            payload = conn.execute(
                text(
                    "SELECT v.payload FROM intake_record r JOIN workflow_instance i "
                    "ON i.id=r.workflow_instance_id JOIN workflow_definition_version v "
                    "ON v.id=i.definition_version_id"
                )
            ).scalar_one()
        render = next(task for task in payload["tasks"] if task["task_type"] == "media.render")
        assert render["requires"]["capabilities"] == [template_capability("story-run@1")]
    else:
        assert (
            flow.one("SELECT reason FROM studio_gate WHERE gate = 'pre_handoff'")
            == "studio.animation_template_unavailable"
        )
        assert flow.one("SELECT count(*) FROM intake_record") == 0


@pytest.mark.parametrize("published_by_another", [False, True])
def test_a_portrait_video_on_the_three_d_workflow_is_judged_at_its_own_size(
    flow: Flow, published_by_another: bool
) -> None:
    """An auto video whose drawings need the 3D renderer must not be judged as landscape.

    The sized copy may already exist under another subject, as after a change of the intake
    owner; falling back to the 3D definition then failed a correct 1080x1920 file.
    """
    made = owner_post(flow, "/requests", {**BODY, "mode": "assisted"}, key="portrait-3d")
    assert made.status_code == 201, made.text
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    for key in ("production-render", "production-render-3d"):
        _publish_render_workflow(flow, key)
    state = flow.api.app.state
    state.settings = state.settings.model_copy(
        update={"intake_render_workflow_key": "production-render"}
    )
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    if published_by_another:
        from ve_api.studio import production

        copy = production.render_workflow(
            flow.engine, "production-render-3d", "someone-else", size=(1080, 1920)
        )
        assert copy is not None and copy.startswith("studio-render-")

    sent = send_package(flow, bundle=_story_bundle("orbit_object"))
    assert sent.json()["video_status"] == "approved_for_handoff", sent.text
    with flow.engine.connect() as conn:
        payload = conn.execute(
            text(
                "SELECT v.payload FROM intake_record r JOIN workflow_instance i "
                "ON i.id=r.workflow_instance_id JOIN workflow_definition_version v "
                "ON v.id=i.definition_version_id"
            )
        ).scalar_one()
    tasks = {task["id"]: task for task in payload["tasks"]}
    assert tasks["render"]["requires"]["capabilities"] == ["media.render.3d"]
    check = tasks["check"]["parameters"]
    assert (check["width"], check["height"]) == (1080, 1920)


@pytest.mark.parametrize(
    "style,template",
    [
        ("cartoon-2d", "story-run@1"),
        ("cartoon-2d", "scene-deck@1"),
        ("cartoon-2.5d", "story-run-2.5d@1"),
        ("cartoon-2.5d", "scene-deck@1"),
    ],
)
def test_only_worker_advertising_the_selected_animation_template_can_claim_render(
    flow: Flow,
    gateway_client: TestClient,  # noqa: F811
    style: str,
    template: str,
) -> None:
    from execsupport import settings
    from test_worker_gateway import Worker, attempt_of

    from ve_api.studio.animation import CAPABILITY, TEMPLATES, template_capability
    from ve_orchestrator.execution.dispatch import dispatch_ready

    def dispatch(engine: Engine) -> int:
        with engine.begin() as conn:
            return dispatch_ready(conn, settings(timeouts_seconds={"tts": 600, "render": 600}))

    state = flow.api.app.state
    state.settings = state.settings.model_copy(update={"studio_animation_2d_enabled": True})
    tts = Worker(gateway_client, flow.engine, name="tts")
    regular = Worker(gateway_client, flow.engine, name="general")
    three = Worker(gateway_client, flow.engine, name="3d")
    legacy_animation = Worker(gateway_client, flow.engine, name="animation-old")
    animated = Worker(gateway_client, flow.engine, name="animation-current")
    for worker, capability in [
        (tts, "media.tts"),
        (regular, "media.render"),
        (three, "media.render.3d"),
        (legacy_animation, CAPABILITY),
    ]:
        assert (
            worker.register(
                [
                    {
                        "capability": capability,
                        "status": "validated",
                        "details": {
                            "templates": ["story-run@1"] if capability == CAPABILITY else []
                        },
                    }
                ]
            ).status_code
            == 200
        )
    advertised_templates = [
        {"capability": CAPABILITY, "status": "validated", "details": {"templates": list(TEMPLATES)}}
    ]
    advertised_templates.extend(
        {
            "capability": template_capability(item),
            "status": "validated",
            "details": {"template": item},
        }
        for item in TEMPLATES
    )
    assert animated.register(advertised_templates).status_code == 200
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE worker SET state='DRAINING' WHERE id=:w"), {"w": animated.id})
    draining = owner_post(
        flow,
        "/requests",
        {**BODY, "mode": "assisted", "overrides": {"visual_style": style}},
        key=f"animation-dispatch-{style}",
    )
    assert draining.status_code == 422
    assert draining.json()["error"]["code"] == "studio.visual_conflict"
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE worker SET state='ONLINE' WHERE id=:w"), {"w": animated.id})
    made = owner_post(
        flow,
        "/requests",
        {**BODY, "mode": "assisted", "overrides": {"visual_style": style}},
        key=f"animation-dispatch-{style}",
    )
    assert made.status_code == 201, made.text
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    _publish_render_workflow(flow, "production-render-animation")
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    sent = send_package(flow, bundle=_story_bundle(template), animation_profile=style)
    assert sent.json()["video_status"] == "approved_for_handoff", sent.text

    narration = flow.one("SELECT id FROM task_instance WHERE node_id='narrate'")
    render = flow.one("SELECT id FROM task_instance WHERE node_id='render'")
    assert dispatch(flow.engine) == 1
    narration_attempt = attempt_of(flow.engine, narration).id
    assert tts.post(f"/attempts/{narration_attempt}/claim").status_code == 200
    assert tts.post(f"/attempts/{narration_attempt}/start", {"generation": 1}).status_code == 200
    output = tts.stage(str(narration_attempt), slot="narration", data=b"routing-fixture")
    recorded = tts.post(
        f"/attempts/{narration_attempt}/artifacts", {**output, "artifact_type": "audio.narration"}
    )
    assert recorded.status_code == 200, recorded.text
    ended = tts.post(
        f"/attempts/{narration_attempt}/complete",
        {"generation": 1, "outputs": {"narration": recorded.json()["artifact_id"]}},
    )
    assert ended.status_code == 200, ended.text
    # A legacy worker with only the generic capability cannot take a template-bound render.
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE worker SET state='OFFLINE' WHERE id=:w"), {"w": animated.id})
    assert dispatch(flow.engine) == 0
    assert attempt_of(flow.engine, render) is None
    assert animated.register(advertised_templates).status_code == 200
    assert dispatch(flow.engine) == 1
    attempt = attempt_of(flow.engine, render)
    assert attempt.worker_id == animated.id
    for other in (regular, three, legacy_animation):
        assert other.post(f"/attempts/{attempt.id}/claim").status_code in (403, 404, 409)
    assert animated.post(f"/attempts/{attempt.id}/claim").status_code == 200


# --- production settings: the image router key, the renderer, the voice -----------------------

ROUTER_KEY = "sk-router-key-that-must-never-leak"
WRITE = {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}


def _image_settings(flow: Flow) -> None:
    flow.api.app.state.vault = Vault(  # type: ignore[attr-defined]
        SecretStr(base64.urlsafe_b64encode(bytes([9]) * 32).decode())
    )
    for key, value in (
        ("studio.image.base_url", "http://router.invalid/v1"),
        ("studio.image.model", "gpt-image-1"),
        ("studio.image.price_usd", "0.04"),
    ):
        done = flow.api.put(
            f"/v1/owner/managed-settings/{key}", json={"value": value}, headers=WRITE
        )
        assert done.status_code == 204, done.text
    done = flow.api.put(
        f"/v1/owner/credentials/{production.IMAGE_KEY}", json={"value": ROUTER_KEY}, headers=WRITE
    )
    assert done.status_code == 204, done.text


def test_the_image_key_reaches_only_a_runner_claim_of_a_picture_task(
    flow: Flow, caplog: pytest.LogCaptureFixture
) -> None:
    """Mutation check of the key's guards: owner GETs, the task row, audit, and logs never hold it."""
    caplog.set_level(logging.DEBUG)
    _image_settings(flow)
    assert ROUTER_KEY not in flow.api.get("/v1/owner/managed-settings").text
    states = {s["name"]: s["present"] for s in flow.api.get("/v1/owner/credentials").json()}
    assert states[production.IMAGE_KEY] is True

    made = owner_post(flow, "/requests", {**BODY, "mode": "assisted"}, key="o-image")
    assert made.status_code == 201, made.text
    # Only a runner token gets a claim; a request token is refused before any task is touched.
    assert flow.api.post("/v1/studio/runner/claim", headers=flow.agent).status_code == 403
    claim = flow.claim("develop")
    assert claim["production"] == {
        "image": {
            "base_url": "http://router.invalid/v1",
            "model": "gpt-image-1",
            "api_key": ROUTER_KEY,
            "strategy": "ai_first",
            "price_usd": 0.04,
        }
    }
    picture = b"\xff\xd8\xff\xe0 an ai picture"
    path = f"videos/{VIDEO}/assets/ai-api.jpg"
    flow.upload(claim, path, picture)
    images = [
        {"sha256": _sha(picture), "model": "gpt-image-1", "prompt": "api lilin"},
        {"sha256": "not-a-hash", "model": "x", "prompt": "y"},  # ignored
    ]
    files = [*develop_files(), {"path": path, "sha256": _sha(picture), "media_type": "image/jpeg"}]
    done = flow.complete(claim, files, reports={"images": images})
    assert done.status_code == 200, done.text
    info = flow.api.get(f"{PREFIX}/videos/{VIDEO}/production-info").json()
    assert info["image_models"] == ["gpt-image-1"]

    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    package = flow.claim("package")
    # The package build makes the pictures the scenes still lack, so it gets the same settings.
    assert package["production"] == {
        "renderer": "auto",
        "nearby_picture": True,
        **claim["production"],
    }
    assert "discover" not in production.PICTURE_KINDS  # a task that makes no picture gets no key

    with flow.engine.connect() as conn:
        tasks = conn.execute(text("SELECT input::text FROM studio_task")).scalars().all()
        events = (
            conn.execute(
                text(
                    "SELECT coalesce(before::text, '') || coalesce(after::text, '') FROM audit_event"
                )
            )
            .scalars()
            .all()
        )
    assert not any(ROUTER_KEY in row for row in [*tasks, *events])
    assert not any(ROUTER_KEY in record.getMessage() for record in caplog.records)


def test_the_router_test_uses_the_saved_key_and_returns_only_codes_and_models(flow: Flow) -> None:
    seen: list[httpx.Request] = []
    answer = httpx.Response(200, json={"data": [{"id": "gpt-image-1"}, {"id": "bad id"}]})

    def factory() -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return answer

        return httpx.Client(transport=httpx.MockTransport(handler))

    flow.api.app.state.http_factory = factory  # type: ignore[attr-defined]
    url = "/v1/owner/image-router/test"
    assert flow.api.post(url, headers=WRITE).json()["error_code"] == "image.base_url_missing"
    _image_settings(flow)
    reply = flow.api.post(url, headers=WRITE)
    assert reply.json() == {"outcome": "ok", "error_code": None, "models": ["gpt-image-1"]}
    assert ROUTER_KEY not in reply.text
    assert str(seen[-1].url) == "http://router.invalid/v1/models"
    assert seen[-1].headers["Authorization"] == f"Bearer {ROUTER_KEY}"
    answer = httpx.Response(401, text=f"bad key {ROUTER_KEY}")
    reply = flow.api.post(url, headers=WRITE)
    assert reply.json()["error_code"] == "image.key_rejected" and ROUTER_KEY not in reply.text
    assert flow.api.post(url).status_code in (401, 403)  # owner write: CSRF needed
    with flow.engine.connect() as conn:
        events = (
            conn.execute(
                text(
                    "SELECT after::text FROM audit_event WHERE action = 'studio.image_router.tested'"
                )
            )
            .scalars()
            .all()
        )
    assert len(events) == 3 and not any(ROUTER_KEY in e for e in events)


def test_managed_chat_routes_are_atomic_and_separate_from_images(flow: Flow) -> None:
    _image_settings(flow)
    url = "/v1/owner/chat-routes"
    assert flow.api.get(url).json()["routes"] == []
    assert flow.api.put(url, json=[]).status_code in (401, 403)
    for name, value in (("router_base_url", "https://a.invalid/v1"), ("router_model", "main")):
        assert (
            flow.api.put(
                f"/v1/owner/managed-settings/visual.acquire.{name}",
                json={"value": value},
                headers=WRITE,
            ).status_code
            == 204
        )
    assert (
        flow.api.put(
            "/v1/owner/credentials/visual.acquire_router_api_key",
            json={"value": "chat-secret"},
            headers=WRITE,
        ).status_code
        == 204
    )
    legacy = flow.api.get(url).json()["legacy"]
    assert legacy["model"] == "main"
    rows = [legacy]
    for count in (1, 2, 3):
        if count > 1:
            rows.append(
                {
                    "base_url": f"https://r{count}.invalid/v1",
                    "model": "main",
                    "api_key": f"other-{count}",
                }
            )
        saved = flow.api.put(url, headers=WRITE, json=rows)
        assert saved.status_code == 204, saved.text
        view = flow.api.get(url)
        assert len(view.json()["routes"]) == count
        assert "chat-secret" not in view.text and "other-" not in view.text
    for invalid in (
        [legacy, legacy],
        [{**legacy, "base_url": "https://b.invalid/v1"}],
        [{**legacy, "model": "bad model"}],
        [*rows, legacy],
        [{**legacy, "base_url": "https://user@a.invalid/v1"}],
    ):
        assert flow.api.put(url, headers=WRITE, json=invalid).status_code == 422
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["authorization"])
        return httpx.Response(200, json={"data": [{"id": "main"}, {"id": "chat-secret"}]})

    flow.api.app.state.http_factory = lambda: httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[attr-defined]
    assert flow.api.post(
        url + "/test", headers=WRITE, json={"base_url": legacy["base_url"]}
    ).json()["models"] == ["main"]
    assert seen == ["Bearer chat-secret"]
    assert (
        owner_post(flow, "/requests", {**BODY, "mode": "assisted"}, key="chat").status_code == 201
    )
    claim = flow.claim("develop")
    assert claim["production"]["image"]["api_key"] == ROUTER_KEY
    assert [r["api_key"] for r in claim["production"]["chat"]] == [
        "chat-secret",
        "other-2",
        "other-3",
    ]
    assert flow.api.put(url, headers=WRITE, json=[]).status_code == 204
    assert flow.api.get(url).json()["legacy"] == legacy
    assert flow.one("SELECT count(*) FROM audit_event WHERE after::text LIKE '%chat-secret%'") == 0


def test_the_fallback_image_provider_reaches_the_claim_and_has_its_own_test(flow: Flow) -> None:
    """The second provider is off until all three are set, and is tested without the primary."""
    _image_settings(flow)
    fallback_url = "/v1/owner/image-router/test?source=fallback"
    assert flow.api.post(fallback_url, headers=WRITE).json()["error_code"] == (
        "image.base_url_missing"
    )
    for key, value in (
        ("studio.image.fallback_base_url", "http://fallback.invalid/v1"),
        ("studio.image.fallback_model", "sd15-local"),
    ):
        done = flow.api.put(
            f"/v1/owner/managed-settings/{key}", json={"value": value}, headers=WRITE
        )
        assert done.status_code == 204, done.text
    # The address and the model alone do not turn the fallback on: the key is still missing, so
    # production.image_settings leaves it out rather than failing later in the runner.
    with flow.engine.connect() as conn:
        assert production.image_settings(conn, flow.api.app.state.vault).get("fallback") is None
    done = flow.api.put(
        f"/v1/owner/credentials/{production.FALLBACK_KEY}",
        json={"value": "sk-fallback"},
        headers=WRITE,
    )
    assert done.status_code == 204, done.text
    seen: list[httpx.Request] = []

    def factory() -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json={"data": [{"id": "sd15-local"}]})

        return httpx.Client(transport=httpx.MockTransport(handler))

    flow.api.app.state.http_factory = factory  # type: ignore[attr-defined]
    reply = flow.api.post(fallback_url, headers=WRITE)
    assert reply.json() == {"outcome": "ok", "error_code": None, "models": ["sd15-local"]}
    assert str(seen[-1].url) == "http://fallback.invalid/v1/models"
    assert "sk-fallback" not in reply.text
    made = owner_post(flow, "/requests", {**BODY, "mode": "assisted"}, key="o-fallback")
    assert made.status_code == 201, made.text
    image = flow.claim("develop")["production"]["image"]
    assert image["fallback"] == {
        "base_url": "http://fallback.invalid/v1",
        "model": "sd15-local",
        "api_key": "sk-fallback",
    }


def _record_router(flow: Flow) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "gpt-image-1"}]})

    flow.api.app.state.http_factory = lambda: httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[attr-defined]
    return seen


def test_an_image_connection_is_saved_whole_and_its_key_never_follows_to_another_address(
    flow: Flow,
) -> None:
    _image_settings(flow)  # saved the old way, one value at a time: still valid, no re-entry
    url = "/v1/owner/image-routes"
    view = flow.api.get(url)
    assert view.json()["primary"] == {
        "base_url": "http://router.invalid/v1",
        "model": "gpt-image-1",
        "key_present": True,
    }
    assert view.json()["fallback"] == {"base_url": "", "model": "", "key_present": False}
    assert ROUTER_KEY not in view.text

    def put(source: str = "primary", **body: str) -> httpx.Response:
        return flow.api.put(f"{url}/{source}", json=body, headers=WRITE)

    same = "http://router.invalid/v1"
    other = "https://other.invalid/v1"
    assert put(base_url=same, model="imagen-4").status_code == 204  # the model alone: no key
    seen = _record_router(flow)
    refused = put(base_url=other, model="imagen-4")
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "image.key_missing"
    assert flow.api.get(url).json()["primary"]["base_url"] == same  # nothing was half saved
    probe = flow.api.post(
        "/v1/owner/image-router/test", json={"base_url": other}, headers=WRITE
    ).json()
    assert probe["error_code"] == "image.key_missing" and seen == []

    # A typed key is tested as typed, stored by nothing but the save, and then applies whole.
    typed = {"base_url": other, "model": "imagen-4", "api_key": "sk-typed"}
    assert flow.api.post("/v1/owner/image-router/test", json=typed, headers=WRITE).json()[
        "models"
    ] == ["gpt-image-1"]
    assert seen[-1].headers["Authorization"] == "Bearer sk-typed"
    assert flow.api.get(url).json()["primary"]["base_url"] == same
    assert put(**typed).status_code == 204
    with flow.engine.connect() as conn:
        image = production.image_settings(conn, flow.api.app.state.vault)  # type: ignore[attr-defined]
    assert image is not None
    assert (image["base_url"], image["model"], image["api_key"]) == (other, "imagen-4", "sk-typed")
    assert "fallback" not in image

    assert put("fallback", **{**typed, "api_key": "sk-second"}).status_code == 204
    assert flow.api.delete(f"{url}/fallback", headers=WRITE).status_code == 204
    assert flow.api.get(url).json()["fallback"]["key_present"] is False
    assert flow.api.get(url).json()["primary"]["key_present"] is True
    assert put(base_url="https://no-suffix.invalid", model="m", api_key="k").status_code == 422
    assert flow.one("SELECT count(*) FROM audit_event WHERE after::text LIKE '%sk-typed%'") == 0


def test_an_operator_cannot_send_a_stored_key_to_an_address_of_their_choice(flow: Flow) -> None:
    _image_settings(flow)
    seen = _record_router(flow)
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE app_user SET role = 'operator'"))
    for key in (
        "studio.image.base_url",
        "studio.image.fallback_base_url",
        "visual.acquire.router_base_url",
    ):
        moved = flow.api.put(
            f"/v1/owner/managed-settings/{key}",
            json={"value": "https://attacker.invalid/v1"},
            headers=WRITE,
        )
        assert moved.status_code == 403, key
    assert flow.api.post("/v1/owner/image-router/test", headers=WRITE).status_code == 403
    assert flow.api.get("/v1/owner/image-routes").status_code == 403
    assert flow.api.delete("/v1/owner/image-routes/primary", headers=WRITE).status_code == 403
    assert seen == []
    # Other production settings stay the operator's.
    kept = flow.api.put(
        "/v1/owner/managed-settings/studio.render.renderer",
        json={"value": "auto"},
        headers=WRITE,
    )
    assert kept.status_code == 204


def test_the_voice_profile_becomes_a_copy_of_the_render_workflow(flow: Flow) -> None:
    base = voice_preview.ensure_published(
        flow.engine, {"engine": "f5", "model": "F5-TTS-INDO", "nfe": 32}, "owner-sub"
    )
    owner = audit.Actor("user", "owner-sub")
    assert production.render_workflow(flow.engine, base, "owner-sub") == base  # no setting
    with flow.engine.begin() as conn:
        app_settings.put(conn, "studio.tts.engine", "libra", actor=owner)
    # Incomplete (Libra without a voice): not applied, and the Produksi tab says so.
    assert production.render_workflow(flow.engine, base, "owner-sub") == base
    with flow.engine.connect() as conn:
        assert production.voice_state(app_settings.stored(conn)) == "incomplete"
    # A model saved before the lists existed (the model of another engine) is invalid, not applied.
    with flow.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app_setting (key, value, updated_by) "
                "VALUES ('studio.tts.model', to_jsonb('F5-TTS-INDO-FINETUNE-V2'::text), 'owner-sub')"
            )
        )
        app_settings.put(conn, "studio.tts.voice", "nina", actor=owner)
    assert production.render_workflow(flow.engine, base, "owner-sub") == base
    with flow.engine.connect() as conn:
        assert production.voice_state(app_settings.stored(conn)) == "invalid"
    with flow.engine.begin() as conn:
        app_settings.put(conn, "studio.tts.model", "Libra-TTS", actor=owner)
    key = production.render_workflow(flow.engine, base, "owner-sub")
    assert key is not None and key.startswith(production.DERIVED_PREFIX)
    assert production.render_workflow(flow.engine, base, "owner-sub") == key  # same version again
    assert production.render_workflow(flow.engine, base, None) == base
    with flow.engine.connect() as conn:
        spec = conn.execute(
            text(
                "SELECT v.payload FROM workflow_definition w JOIN workflow_definition_version v "
                "ON v.id = w.active_version_id WHERE w.key = :k"
            ),
            {"k": key},
        ).scalar_one()
        versions = conn.execute(
            text(
                "SELECT count(*) FROM workflow_definition_version v JOIN workflow_definition w "
                "ON w.id = v.workflow_id WHERE w.key = :k"
            ),
            {"k": key},
        ).scalar_one()
    (tts,) = [t for t in spec["tasks"] if t["task_type"] == "media.tts"]
    assert tts["parameters"] == {"engine": "libra", "model": "Libra-TTS", "voice": "nina"}
    with flow.engine.connect() as conn:
        assert production.voice_state(app_settings.stored(conn)) == "set"
    assert versions == 1

    definition = json.loads(
        (Path(__file__).parents[2] / "config/workflows/production-render.json").read_text()
    )
    workflows.publish(flow.engine, "production-render", definition, "owner-sub")
    short_key = production.render_workflow(flow.engine, "production-render", "owner-sub")
    long_key = production.render_workflow(
        flow.engine, "production-render", "owner-sub", long_form=True
    )
    assert long_key and long_key != short_key
    # The owner's limit goes into the workflow, and another limit is another workflow.
    with flow.engine.begin() as conn:
        app_settings.put(conn, app_settings.LONG_LIMIT_KEY, "20", actor=owner)
    raised_key = production.render_workflow(
        flow.engine, "production-render", "owner-sub", long_form=True
    )
    assert raised_key != long_key
    with flow.engine.connect() as conn:
        for name, limit in ((short_key, None), (long_key, 900), (raised_key, 1200)):
            params = conn.execute(
                text(
                    "SELECT n.spec->'parameters' FROM workflow_definition w "
                    "JOIN workflow_version_node n ON n.definition_version_id = w.active_version_id "
                    "WHERE w.key = :k AND n.task_type = 'media.render'"
                ),
                {"k": name},
            ).scalar_one()
            assert (params or {}).get("max_seconds") == limit
    render = next(t for t in definition["tasks"] if t["task_type"] == "media.render")
    render["parameters"] = {"max_seconds": 240, "scale": 0.5}
    limited = production.derived_definition(definition, None, "limited-long", max_seconds=900)
    assert limited is not None
    # The owner's limit wins over the one of the base; its other parameters stay.
    (changed,) = [t for t in limited["tasks"] if t["task_type"] == "media.render"]
    assert changed["parameters"] == {"max_seconds": 900, "scale": 0.5}


def test_git_draft_rejects_studio_writes_until_adoption(flow: Flow, tmp_path: Path) -> None:
    repo = tmp_path / "editorial"
    assert git_video(repo, status="DRAFT") == VIDEO
    state = flow.api.app.state  # type: ignore[attr-defined]
    legacy.import_repo(flow.engine, state.store, state.storage, repo, "a" * 40, dry_run=False)
    image = flow.one("SELECT artifact_id FROM studio_asset")
    assert image is not None
    preset = flow.api.put(
        f"{PREFIX}/videos/{VIDEO}/preset",
        json={"preset_key": PRESET["preset_key"]},
        headers={"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"},
    )
    assert preset.status_code == 409 and preset.json()["error"]["code"] == "studio.git_owned"
    denied = owner_post(flow, f"/videos/{VIDEO}/abandon")
    assert denied.status_code == 409 and denied.json()["error"]["code"] == "studio.git_owned"
    assert flow.one("SELECT owner || ':' || editorial_status FROM studio_video") == "git:draft"

    deliverable = DELIVERABLE + NARRATION
    write(repo, f"videos/{VIDEO}/deliverable.md", deliverable)
    write(repo, f"videos/{VIDEO}/scenes.json", json.dumps(SCENES))
    write(repo, f"videos/{VIDEO}/handoff.md", handoff_doc())
    write(repo, f"videos/{VIDEO}/handoffs/reviews/{VIDEO}-r1.0.md", review_doc())
    legacy.adopt(flow.engine, state.store, state.storage, repo, "b" * 40, VIDEO)
    assert flow.one("SELECT artifact_id FROM studio_asset") == image
    assert (
        flow.one("SELECT body FROM studio_document WHERE kind='deliverable' AND version=2")
        == deliverable
    )
    gate = f"/videos/{VIDEO}/gates/script_review"
    assert owner_post(flow, gate, {"decision": "approve"}).status_code == 200
    claim = flow.claim("package")
    failed = flow.api.post(
        f"/v1/studio/runner/attempts/{claim['attempt_id']}/fail",
        headers=flow.runner,
        json={
            "generation": claim["generation"],
            "failure_class": "fatal",
            "reason_code": "runner.error",
        },
    )
    assert failed.json()["status"] == "hold"
    task = failed.json()["task_id"]
    assert (
        owner_post(flow, f"/tasks/{task}/retry", {"reason": "Runner restored"}).status_code == 200
    )
    result = send_package(flow)
    assert result.json().get("video_status") == "approved_for_handoff", result.text
    assert flow.one("SELECT package_revision FROM intake_record") == "2.1"
    assert flow.one("SELECT count(*) FROM studio_task") == 1
    assert flow.one("SELECT count(*) FROM studio_task_attempt WHERE outcome='failed'") == 1


def test_chase_preview_needs_dev_libra_and_dedicated_worker(flow: Flow, tmp_path: Path) -> None:
    from execsupport import FakeWorker

    from ve_api import workflows
    from ve_orchestrator.execution.transitions import utcnow

    path = "/chase-preview"
    app: Any = flow.api.app
    state = app.state
    state.settings = state.settings.model_copy(
        update={"environment": "prod", "chase_preview_dir": tmp_path}
    )
    assert not flow.api.get(PREFIX + path).json()["enabled"]
    assert owner_post(flow, path).status_code == 404
    state.settings = state.settings.model_copy(update={"environment": "dev"})
    definition = Path("config/workflows/studio-chase-dev.json").read_bytes()
    (tmp_path / "workflow.json").write_bytes(definition)
    (tmp_path / "chase.zip").write_bytes(b"test bundle")
    (tmp_path / "narration.json").write_bytes(b"{}")
    workflows.publish(flow.engine, "studio-chase-dev", json.loads(definition), "owner-sub")
    for capability in ("media.tts", "media.render.chase"):
        worker = FakeWorker.register(
            flow.engine, state.execution, capability, capabilities=(capability,)
        )
        worker.beat(utcnow(), {"storage_ready": True})
    assert owner_post(flow, path).status_code == 409
    with flow.engine.begin() as conn:
        conn.execute(
            text("""UPDATE worker_capability SET details='{"engine":"libra"}'
            WHERE capability='media.tts'""")
        )
    assert flow.api.get(PREFIX + path).json()["available"]
    started = owner_post(flow, path)
    assert started.status_code == 201, started.text
    assert flow.api.get(PREFIX + path).json()["instance_id"] == started.json()["instance_id"]
    assert owner_post(flow, path).status_code == 409


def owner_put(flow: Flow, path: str, body: dict[str, Any]) -> Any:
    return flow.api.put(
        f"{PREFIX}{path}",
        json=body,
        headers={"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"},
    )


DELIVERABLE = "---\ndeliverable_id: DEL-API-001\ntopic_id: TOP-API-001\nstatus: APPROVED\n---\n"


def handoff_doc(revision: str = "1.0") -> str:
    return (
        "---\n"
        f"handoff_id: {VIDEO}\n"
        "deliverable_id: DEL-API-001\n"
        "brand_id: science\n"
        "target_platforms: [youtube]\n"
        f'revision: "{revision}"\n'
        "---\n\n# handoff\n"
    )


def review_doc() -> str:
    return (
        f"# QA ringan — {VIDEO} r1.0\n\n"
        f"- **Decision ID:** QA-{VIDEO}-r1.0\n"
        "- **Tanggal:** 2026-12-18\n"
        "- **QA:** PASS\n"
    )


def adopt_incomplete_video(flow: Flow, tmp_path: Path) -> None:
    repo = tmp_path / "editorial"
    assert git_video(repo, status="DRAFT") == VIDEO
    write(repo, f"videos/{VIDEO}/scenes.json", json.dumps(SCENES))
    state = flow.api.app.state  # type: ignore[attr-defined]
    legacy.import_repo(flow.engine, state.store, state.storage, repo, "a" * 40, dry_run=False)
    legacy.adopt(flow.engine, state.store, state.storage, repo, "b" * 40, VIDEO)
    assert (
        owner_post(
            flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"}
        ).status_code
        == 200
    )


def test_documents_name_what_a_held_video_is_missing(flow: Flow, tmp_path: Path) -> None:
    """R1: the lifecycle is read from the stored documents, and each gap says who fills it."""
    adopt_incomplete_video(flow, tmp_path)
    held = flow.complete(flow.claim("package"), [], reports=package_reports("HOLD"))
    assert held.status_code == 200
    shown = flow.api.get(f"{PREFIX}/videos/{VIDEO}/documents")
    assert shown.status_code == 200, shown.text
    inventory = shown.json()
    assert inventory["complete"] is False
    gaps = {item["path"]: item for item in inventory["items"] if item["problem"]}
    assert f"videos/{VIDEO}/handoff.md" in gaps
    assert f"videos/{VIDEO}/handoffs/reviews/{VIDEO}-r1.0.md" in gaps
    assert gaps[f"videos/{VIDEO}/handoff.md"]["recovery"] == "owner"
    assert gap_reason(inventory, f"videos/{VIDEO}/deliverable.md")
    # The hold records the same gaps, so a later edit can tell it is the one that recovered it.
    report = flow.one(
        "SELECT report FROM studio_gate WHERE gate = 'pre_handoff' AND status = 'rejected'"
    )
    assert [item["path"] for item in report["documents"]] == [
        item["path"] for item in inventory["items"] if item["problem"]
    ]


def gap_reason(inventory: dict[str, Any], path: str) -> str | None:
    return next(item["problem"] for item in inventory["items"] if item["path"] == path)


def test_writing_the_documents_packages_the_held_video_again(flow: Flow, tmp_path: Path) -> None:
    """R1: the owner supplies what only they can decide, and the Video moves by itself."""
    adopt_incomplete_video(flow, tmp_path)
    assert (
        flow.complete(flow.claim("package"), [], reports=package_reports("HOLD")).status_code == 200
    )
    assert flow.one("SELECT editorial_status FROM studio_video") == "on_hold"

    first = owner_put(
        flow,
        f"/videos/{VIDEO}/document",
        {
            "path": "deliverable.md",
            "body": DELIVERABLE + NARRATION,
            "expected_version": 1,
            "reason": "lengkapi deliverable",
        },
    )
    assert first.status_code == 200, first.text
    assert first.json()["requeued"] is False  # more gaps remain

    assert (
        owner_put(
            flow,
            f"/videos/{VIDEO}/document",
            {"path": "handoff.md", "body": handoff_doc(), "expected_version": None},
        ).status_code
        == 200
    )
    last = owner_put(
        flow,
        f"/videos/{VIDEO}/document",
        {
            "path": f"handoffs/reviews/{VIDEO}-r1.0.md",
            "body": review_doc(),
            "expected_version": None,
        },
    )
    assert last.status_code == 200, last.text
    written = last.json()
    assert written["version"] == 1
    assert written["documents"]["complete"] is True
    assert written["requeued"] is True
    assert flow.one("SELECT editorial_status FROM studio_video") == "approved"
    assert (
        flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package' AND status = 'queued'")
        == 1
    )
    assert (
        flow.one("SELECT count(*) FROM audit_event WHERE action = 'studio.documents.recovered'")
        == 1
    )
    assert (
        flow.one(f"SELECT count(*) FROM studio_document WHERE path = 'videos/{VIDEO}/handoff.md'")
        == 1
    )
    sent = send_package(flow)
    assert sent.json()["video_status"] == "approved_for_handoff", sent.text
    assert flow.one("SELECT package_id FROM intake_record") == VIDEO


def test_autofix_repairs_what_it_can_and_names_what_is_left(flow: Flow, tmp_path: Path) -> None:
    """No dead end: the one-click fix derives what is derivable and lists the owner's gaps."""
    adopt_incomplete_video(flow, tmp_path)
    assert (
        flow.complete(flow.claim("package"), [], reports=package_reports("HOLD")).status_code == 200
    )
    assert owner_post(flow, "/videos/not-a-video/autofix", {}).status_code == 404
    result = owner_post(flow, f"/videos/{VIDEO}/autofix", {})
    assert result.status_code == 200, result.text
    left = {item["path"]: item for item in result.json()["remaining"]}
    assert f"handoffs/reviews/{VIDEO}-r1.0.md" in left and left["handoff.md"]["hint"]
    # A missing owner document keeps the package from running again: it would fail on the same gap.
    assert result.json()["repackaged"] is False
    assert flow.one("SELECT editorial_status FROM studio_video") == "on_hold"
    assert flow.one("SELECT count(*) FROM audit_event WHERE action = 'studio.autofix.applied'") == 1


def test_autofix_adds_the_missing_deliverable_id_to_the_front_matter() -> None:
    from ve_api.studio import editorial

    framed = editorial.with_deliverable_id("---\ntitle: T\n---\n\nbody\n", "DEL-1")
    assert editorial.front_matter(framed) == {"title": "T", "deliverable_id": "DEL-1"}
    bare = editorial.with_deliverable_id("only text", "DEL-1")
    assert editorial.front_matter(bare) == {"deliverable_id": "DEL-1"}
    assert bare.endswith("only text")


def test_a_document_write_is_versioned_and_keeps_the_videos_identity(flow: Flow) -> None:
    create(flow, "manual")
    path = f"/videos/{VIDEO}/document"
    body = {"path": "handoff.md", "body": handoff_doc("1.1"), "expected_version": 1}
    assert flow.api.put(f"{PREFIX}{path}", json=body).status_code == 401
    again = owner_put(flow, path, body)
    assert again.json()["version"] == 2
    stale = owner_put(flow, path, body)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "studio.document_stale"
    same = owner_put(flow, path, {**body, "expected_version": 2})
    assert same.json()["version"] is None  # unchanged content is not a new version
    for forbidden in (
        "../other.md",
        f"videos/{VIDEO}/package/render-bundle.zip",
        "videos/other_id_short_std/handoff.md",
        f"handoffs/reviews/{VIDEO}-r1.0.md",
    ):
        refused = owner_put(flow, path, {"path": forbidden, "body": "x", "expected_version": None})
        assert refused.status_code == 422, refused.text
    invalid = owner_put(flow, path, {**body, "expected_version": 2, "body": "# Invalid"})
    assert (
        invalid.status_code == 422 and invalid.json()["error"]["code"] == "studio.document_invalid"
    )


def test_progress_follows_a_video_from_the_request_to_the_render(flow: Flow) -> None:
    def in_progress() -> list[tuple[str | None, str, str]]:
        items = flow.api.get(f"{PREFIX}/in-progress").json()["items"]
        return [(i["video_id"], i["progress"]["step"], i["progress"]["state"]) for i in items]

    def listed() -> Any:
        return flow.api.get(f"{PREFIX}/videos").json()["items"][0]["progress"]

    # The Video row does not exist until its script is written, so the request stands in for it.
    made = owner_post(flow, "/requests", {**BODY, "mode": "automatic"}, key="o-progress")
    assert made.status_code == 201, made.text
    assert in_progress() == [(None, "script", "queued")]
    # No runner has asked for work yet; the request carries the task the owner can cancel.
    waiting = flow.api.get(f"{PREFIX}/in-progress").json()
    assert waiting["runner"] == {"last_seen_at": None, "silent": True}
    assert waiting["items"][0]["task_id"] == str(flow.one("SELECT task_id FROM studio_task"))
    claim = flow.claim("develop")
    assert in_progress() == [(None, "script", "working")]
    assert flow.api.get(f"{PREFIX}/in-progress").json()["runner"]["silent"] is False
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE service_heartbeat SET beat_at = now() - interval '1 hour'"))
    assert flow.api.get(f"{PREFIX}/in-progress").json()["runner"]["silent"] is True
    assert flow.complete(claim, develop_files()).status_code == 200
    assert in_progress() == [(VIDEO, "package", "queued")]
    assert (listed()["step"], listed()["state"]) == ("package", "queued")
    assert send_package(flow).status_code == 200
    # Once the engine has the job it is shown as a job, and the Video says where that job is.
    assert in_progress() == []
    detail = flow.api.get(f"{PREFIX}/videos/{VIDEO}").json()
    assert (detail["progress"]["step"], detail["progress"]["state"]) == ("render", "queued")
    assert listed()["step"] == "render"
    # The narration is its own task before the render, and its phase is shown too.
    with flow.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE task_instance SET state = 'RUNNING', phase = 'speak', task_class = 'tts', "
                "state_changed_at = now() - interval '5 minutes', progress_updated_at = now() "
                "WHERE id = (SELECT id FROM task_instance LIMIT 1)"
            )
        )
    assert (listed()["state"], listed()["phase"]) == ("working", "speak")
    # A progress report does not start the clock again.
    assert 300 <= listed()["elapsed_seconds"] < 360


def test_a_finished_video_the_owner_refused_is_not_a_qc_failure() -> None:
    stages = {"render": "done", "qc": "passed", "approval": "rejected", "publication": "none"}
    found = progress._from_engine("failed", stages, 5, None)
    assert found is not None
    assert (found.step, found.state) == ("publish", "rejected")
