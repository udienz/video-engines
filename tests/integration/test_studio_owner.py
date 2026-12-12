"""What the owner does in the dashboard: review the script, ask for changes, send, and manage tasks."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest
from fastapi.testclient import TestClient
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

from ve_api.studio import voice_preview
from ve_orchestrator import app_settings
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
        _doc(f"videos/{VIDEO}/deliverable.md", f"# Script\n\n“{narration}”\n"),
        _doc(f"videos/{VIDEO}/scenes.json", json.dumps(scenes)),
    ]


def test_assisted_review_asks_for_changes_then_approves(flow: Flow) -> None:
    create(flow, "assisted")
    assert flow.one("SELECT editorial_status FROM studio_video") == "in_review"
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "pending"
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package'") == 0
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

    revised = "Api lilin bulat di ruang hampa."
    done = flow.complete(flow.claim("revise"), revised_files(revised))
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


def test_reject_closes_the_video_and_abandon_stops_an_open_one(flow: Flow) -> None:
    create(flow, "assisted")
    gate = f"/videos/{VIDEO}/gates/script_review"
    rejected = owner_post(flow, gate, {"decision": "reject", "notes": "Salah arah."})
    assert rejected.json()["editorial_status"] == "rejected"
    assert owner_post(flow, f"/videos/{VIDEO}/abandon").status_code == 409  # already closed


def test_abandon_cancels_what_is_queued(flow: Flow) -> None:
    create(flow, "automatic")  # the package task is queued
    assert flow.one("SELECT count(*) FROM studio_task WHERE status = 'queued'") == 1
    assert owner_post(flow, f"/videos/{VIDEO}/abandon").json()["editorial_status"] == "rejected"
    assert flow.one("SELECT count(*) FROM studio_task WHERE status IN ('queued', 'hold')") == 0


def test_manual_mode_waits_for_the_owner_before_sending(flow: Flow) -> None:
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
    sent = owner_post(flow, f"/videos/{VIDEO}/gates/pre_handoff", {"decision": "approve"})
    assert sent.json()["editorial_status"] == "approved_for_handoff", sent.text
    assert flow.one("SELECT count(*) FROM intake_record") == 1


def test_retry_and_cancel_only_apply_to_the_right_tasks(flow: Flow) -> None:
    flow.request()
    task = flow.one("SELECT task_id FROM studio_task")
    assert owner_post(flow, f"/tasks/{task}/retry").status_code == 409  # queued, not on hold
    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task SET status = 'hold', hold_reason = 'x', attempts = 3")
        )
    assert owner_post(flow, f"/tasks/{task}/retry").json()["status"] == "queued"
    assert flow.one("SELECT max_attempts FROM studio_task") == 4
    assert owner_post(flow, f"/tasks/{task}/cancel").json()["status"] == "cancelled"
    assert owner_post(flow, f"/tasks/{task}/cancel").status_code == 409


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
    bundle = bundle_zip({"schema_version": 2, "renderer": "hyperframes"})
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
        "renderer": {"name": "hyperframes", "source": "bundle"},
    }
    assert flow.api.get(f"{PREFIX}/videos/nope_id_short_std/production-info").status_code == 404
