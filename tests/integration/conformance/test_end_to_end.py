"""End to end (issue #47): editorial package to publishing handoff on a live cluster.

Intake over HTTP, version pinning, a DAG that transcodes the package video with real FFmpeg and
checks the result, promotion in the artifact store, then the owner's review, approval, and
handoff over the owner API. The Gateway, the dispatch agent, Redis, the scheduler, and the
media worker all run for real.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from execsupport import publish, ready_destination
from fastapi.testclient import TestClient
from harness import Cluster, RunningWorker
from pydantic import SecretStr
from test_media_transcode import make_clip, video_stream
from test_owner_api import _settings

from ve_api import submitters
from ve_api.app import create_app
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence.schema import owner_session
from ve_worker import Worker
from ve_worker_gateway import enroll
from ve_worker_media.adapter import MediaAdapter

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]

VIDEO = {"artifact_type": "media.video", "contract_version": 1}
REPORT = {"artifact_type": "qc.report", "contract_version": 1}
ORIGIN = "https://lan.internal:8443"


def definition(width: int) -> dict[str, Any]:
    return {
        "schema_version": 2,
        "name": "production",
        "instance_inputs": [dict(VIDEO, id="master", asset={"role": "master"})],
        "tasks": [
            {
                "id": "transcode",
                "task_type": "media.transcode",
                "task_class": "ffmpeg",
                "requires": {"capabilities": ["media.transcode"]},
                "parameters": {"width": 160, "height": 90, "preset": "ultrafast"},
                "inputs": [dict(VIDEO, name="source", instance_input="master")],
                "outputs": [dict(VIDEO, name="video")],
            },
            {
                "id": "check",
                "task_type": "media.qc",
                "task_class": "qc",
                "requires": {"capabilities": ["media.qc"]},
                "parameters": {"width": width, "height": 90, "require_audio": True},
                "inputs": [dict(VIDEO, name="video")],
                "outputs": [dict(REPORT, name="report")],
            },
        ],
        "edges": [
            {
                "id": "e",
                "from": "transcode",
                "to": "check",
                "artifacts": [dict(VIDEO, name="video")],
            }
        ],
    }


@pytest.mark.parametrize(("expected_width", "passes"), [(160, True), (1080, False)])
def test_a_package_becomes_an_approved_publishing_handoff(
    cluster: Cluster, fresh_database_url: str, tmp_path: Path, expected_width: int, passes: bool
) -> None:
    publish(cluster.engine, "production", definition(expected_width))
    ready_destination(cluster.engine, "youtube", brand="science")
    session, csrf = "e2e-session", "e2e-csrf"
    with cluster.engine.begin() as conn:
        submitter = submitters.enroll_submitter(conn, "video-editorial")
        _, token = enroll.enroll_worker(conn, cluster.node, "media")
        conn.execute(
            owner_session.insert().values(
                token_sha256=hashlib.sha256(session.encode()).hexdigest(),
                csrf_sha256=hashlib.sha256(csrf.encode()).hexdigest(),
                subject="owner-sub",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        # execsupport publishes as the test owner; the owner API shows that owner's work.
        conn.exec_driver_sql("UPDATE workflow_definition SET owner_subject = 'owner-sub'")
    settings = cluster.settings.model_copy(
        update={"worker_token": SecretStr(token), "scratch_dir": tmp_path / "media-scratch"}
    )  # fmt: skip
    app = create_app(
        _settings(fresh_database_url).model_copy(update={"intake_workflow_key": "production"}),
        StorageSettings(dir=cluster.storage_dir),
    )
    clip = make_clip(tmp_path / "master.mp4").read_bytes()
    media = RunningWorker(Worker(settings, MediaAdapter(settings)))
    media.start()
    try:
        with TestClient(app, base_url=ORIGIN) as api:
            bearer = {"Authorization": f"Bearer {submitter}"}
            asset = api.put(
                f"/v1/assets/{hashlib.sha256(clip).hexdigest()}",
                params={"artifact_type": "media.video"},
                content=clip,
                headers={**bearer, "content-type": "video/mp4"},
            ).json()
            accepted = api.post("/v1/intake", json=package(asset["artifact_ref"]), headers=bearer)
            assert accepted.status_code == 201, accepted.text
            instance = accepted.json()["workflow_instance_id"]
            cluster.wait("success", lambda: cluster.instance_state(instance) == "SUCCEEDED", 90)

            api.cookies.set("ve_owner_session", session, domain="lan.internal", path="/")
            api.cookies.set("ve_owner_csrf", csrf, domain="lan.internal", path="/")
            write = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
            (review,) = api.get("/v1/owner/reviews").json()["items"]
            assert review["package_id"] == "PH-E2E-001" and review["qc_passed"] is passes
            video = review["artifact"]
            target = {"artifact_id": video["id"], "destination": "youtube"}
            early = api.post("/v1/owner/publications", json=target, headers=write)
            assert early.json()["error"]["code"] == "publication.not_approved"
            decided = api.post(
                "/v1/owner/approvals", json={**target, "decision": "APPROVED"}, headers=write
            )
            if not passes:
                assert decided.json()["error"]["code"] == "approval.qc_failed"
                refused = api.post("/v1/owner/publications", json=target, headers=write)
                assert refused.status_code == 409
                return
            assert decided.status_code == 201, decided.text
            handed = api.post("/v1/owner/publications", json=target, headers=write)
            assert handed.status_code == 201 and handed.json()["created"] is True
            content = api.get(f"/v1/owner/artifacts/{video['id']}/content").content
    finally:
        media.stop()

    assert hashlib.sha256(content).hexdigest() == video["sha256"]
    produced = tmp_path / "approved.mp4"
    produced.write_bytes(content)
    assert video_stream(produced) == "h264,160,90,10/1"
    (pinned,) = cluster.query(
        "SELECT i.normalized_schema_version AS schema, v.version_number AS version "
        "FROM workflow_instance i JOIN workflow_definition_version v "
        "ON v.id = i.definition_version_id"
    )
    assert (pinned.schema, pinned.version) == (2, 1)
    actions = [r.action for r in cluster.query("SELECT action FROM audit_event ORDER BY id")]
    for action in ("intake.accepted", "qc.recorded", "approval.decided", "publication.handoff"):
        assert action in actions
    assert list((tmp_path / "media-scratch").iterdir()) == []


def package(artifact_ref: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "package": {
            "id": "PH-E2E-001",
            "revision": "1",
            "status": "APPROVED_FOR_HANDOFF",
            "title": "End to end",
            "package_revision": "1.0",
            "deliverable_id": "DEL-E2E-001",
            "brand_id": "science",
            "assets": [
                {
                    "asset_id": "AST-1",
                    "required": True,
                    "role": "master",
                    "artifact_ref": artifact_ref,
                }
            ],
            "decision": {
                "outcome": "AUTO_ACCEPT",
                "decision_id": "DEC-E2E",
                "policy_version": "balanced-0.1",
            },
        },
        "decision_record": {
            "decision_id": "DEC-E2E",
            "package_id": "PH-E2E-001",
            "package_revision": "1.0",
            "contract_version": "0.2.1-draft",
            "policy_version": "balanced-0.1",
            "rubric_version": "r1",
            "outcome": "AUTO_ACCEPT",
            "decided_at": "2026-12-01T10:00:00Z",
            "decided_by": "policy-evaluator",
        },
    }
