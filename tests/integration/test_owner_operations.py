"""The owner's operational views and actions over HTTP (issues #45, #46, #62)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from execsupport import (
    FakeWorker,
    at,
    chain_definition,
    publish,
    ready_destination,
    start_instance,
    task_ids,
)
from fastapi.testclient import TestClient
from sqlalchemy import Engine, insert, text
from test_owner_api import _settings
from test_publication_gate import CFG, report, running_check

from ve_api.app import create_app
from ve_artifacts import FilesystemStore, object_key
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_persistence.schema import intake_record, owner_session, submitter_credential

pytestmark = pytest.mark.integration

ORIGIN = "https://lan.internal:8443"
SESSION, CSRF = "operations-session", "operations-csrf"


@dataclass
class Owner:
    client: TestClient
    engine: Engine
    store: FilesystemStore

    def get(self, path: str, **params: Any) -> Any:
        response = self.client.get(f"/v1/owner{path}", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        return self.client.post(
            f"/v1/owner{path}",
            json=body or {},
            headers={"Origin": ORIGIN, "X-CSRF-Token": CSRF},
        )


@pytest.fixture
def owner(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[Owner]:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    ready_destination(engine, "youtube")
    with engine.begin() as conn:
        conn.execute(
            owner_session.insert().values(
                token_sha256=hashlib.sha256(SESSION.encode()).hexdigest(),
                csrf_sha256=hashlib.sha256(CSRF.encode()).hexdigest(),
                subject="owner-sub",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
    app = create_app(
        _settings(fresh_database_url), StorageSettings(dir=store.root, provider="test")
    )
    with TestClient(app, base_url=ORIGIN) as client:
        client.cookies.set("ve_owner_session", SESSION, domain="lan.internal", path="/")
        client.cookies.set("ve_owner_csrf", CSRF, domain="lan.internal", path="/")
        yield Owner(client, engine, store)


def test_instance_list_filters_by_intake_package_id(owner: Owner) -> None:
    """The owner audit can locate exactly the workflow for one editorial package."""
    publish(owner.engine, "package-filter-test", chain_definition())
    first = start_instance(owner.engine, "package-filter-test")
    second = start_instance(owner.engine, "package-filter-test")
    token_hash = hashlib.sha256(b"test-submit-token").hexdigest()
    with owner.engine.begin() as conn:
        credential_id = conn.execute(
            insert(submitter_credential)
            .values(name="test_submitter", token_sha256=token_hash)
            .returning(submitter_credential.c.id)
        ).scalar_one()
        for package_id, instance_id, suffix in (
            ("PH-PACKAGE-ONE", first, "ONE"),
            ("PH-PACKAGE-TWO", second, "TWO"),
        ):
            conn.execute(
                insert(intake_record).values(
                    package_id=package_id,
                    package_revision="1.0",
                    content_sha256=hashlib.sha256(package_id.encode()).hexdigest(),
                    package={"package_id": package_id},
                    decision_record={"decision_id": f"DEC-{suffix}"},
                    decision_id=f"DEC-{suffix}",
                    assets=[],
                    warnings=[],
                    submitter_credential_id=credential_id,
                    workflow_instance_id=instance_id,
                )
            )

    one = owner.get("/instances", package_id="PH-PACKAGE-ONE")["items"]
    two = owner.get("/instances", package_id="PH-PACKAGE-TWO")["items"]
    missing = owner.get("/instances", package_id="PH-NOT-FOUND")["items"]
    assert len(one) == len(two) == 1
    assert one[0]["package_id"] == "PH-PACKAGE-ONE"
    assert two[0]["package_id"] == "PH-PACKAGE-TWO"
    assert one[0]["id"] != two[0]["id"]
    assert missing == []


def test_a_missing_publishing_destination_does_not_stop_a_retry(owner: Owner) -> None:
    """Rendering again needs no destination; approval and publishing still ask for one."""
    publish(owner.engine, "retry-no-destination", chain_definition())
    instance = start_instance(owner.engine, "retry-no-destination")
    package = {"package_id": "PH-NOWHERE", "brand_id": "science", "target_platforms": ["tiktok"]}
    task = task_ids(owner.engine, instance)["t0"]
    with owner.engine.begin() as conn:
        credential_id = conn.execute(
            insert(submitter_credential)
            .values(name="test_submitter", token_sha256="a" * 64)
            .returning(submitter_credential.c.id)
        ).scalar_one()
        conn.execute(
            insert(intake_record).values(
                package_id="PH-NOWHERE",
                package_revision="1.0",
                content_sha256="b" * 64,
                package=package,
                decision_record={"decision_id": "DEC-1"},
                decision_id="DEC-1",
                assets=[],
                warnings=[],
                submitter_credential_id=credential_id,
                workflow_instance_id=instance,
            )
        )
        conn.execute(text("UPDATE task_instance SET state = 'HOLD' WHERE id = :t"), {"t": task})
    shown = owner.get(f"/tasks/{task}")["task"]
    assert shown["destination_blocker"]["code"] == "destination.unresolved"
    assert "retry" in shown["actions"]
    answer = owner.post(f"/tasks/{task}/retry", {"reason": "render again"})
    assert answer.json() == {"state": "READY"}, answer.text


def test_every_operational_route_needs_the_owner(owner: Owner) -> None:
    paths = owner.client.app.openapi()["paths"]  # type: ignore[attr-defined]
    owner.client.cookies.clear()
    checked = 0
    for path, methods in paths.items():
        # Public on purpose: the sign-in screen reads it before anyone signs in.
        if not path.startswith("/v1/owner/") or path.endswith(
            ("/login", "/login/password", "/callback", "/environment", "/password-policy")
        ):
            continue
        # Public on purpose: the platform has no session; the signed link is the permission.
        if path.startswith("/v1/owner/publishing/instagram/source/"):
            response = owner.client.get(path.replace("{name}", "nope.mp4"))
            assert response.status_code == 404, response.text
            checked += 1
            continue
        url = path
        for name in ("workflow_id", "instance_id", "task_id", "artifact_id"):
            url = url.replace("{" + name + "}", str(uuid4()))
        for method in methods:
            body: dict[str, Any] = {
                "reason": "x",
                "key": "demo",
                "display_name": "Demo",
                "schema_version": 2,
                "version_id": str(uuid4()),
                "artifact_id": str(uuid4()),
                "destination": "youtube",
                "decision": "APPROVED",
            }
            for headers in ({}, {"Authorization": "Bearer ves_not-an-owner"}):
                response = owner.client.request(
                    method.upper(),
                    url,
                    json=body if method in ("post", "put") else None,
                    headers={**headers, "If-Match": '"1"'},
                )
                assert response.status_code == 401, (method, path, response.text)
            checked += 1
    assert checked >= 20


def test_a_write_without_the_csrf_token_changes_nothing(owner: Owner) -> None:
    production = running_check(owner.engine)
    production.complete(report(production.video))
    body = {"artifact_id": str(production.video), "destination": "youtube", "decision": "APPROVED"}
    for headers in (
        {},
        {"Origin": ORIGIN},
        {"Origin": "https://evil.example", "X-CSRF-Token": CSRF},
    ):
        assert (
            owner.client.post("/v1/owner/approvals", json=body, headers=headers).status_code == 401
        )
    assert not production.rows("SELECT 1 FROM approval")


def test_review_approval_and_handoff(owner: Owner) -> None:
    production = running_check(owner.engine)
    production.complete(report(production.video))
    (review,) = owner.get("/reviews")["items"]
    assert review["artifact"]["id"] == str(production.video)
    assert review["qc_passed"] and review["qc"][0]["checker"] == "media.qc"
    assert review["decisions"] == [] and review["publications"] == []
    target = {"artifact_id": str(production.video), "destination": "youtube"}

    early = owner.post("/publications", target)
    assert (early.status_code, early.json()["error"]["code"]) == (409, "publication.not_approved")
    approved = owner.post("/approvals", {**target, "decision": "APPROVED", "reason": "watched"})
    assert approved.status_code == 201, approved.text
    done = owner.post("/publications", target)
    assert done.status_code == 201 and done.json()["created"] is True

    (review,) = owner.get("/reviews")["items"]
    assert [d["decision"] for d in review["decisions"]] == ["APPROVED"]
    assert review["decisions"][0]["decided_by"] == "owner-sub"
    assert [p["destination"] for p in review["publications"]] == ["youtube"]
    events = owner.get("/audit", entity_type="artifact", entity_id=str(production.video))
    assert [e["action"] for e in events["items"]] == [
        "publication.handoff",
        "approval.decided",
        "qc.recorded",
    ]
    assert {e["subject_href"] for e in events["items"]} == {"#/artifacts"}
    exported = owner.client.get(
        "/v1/owner/audit/export",
        params={"entity_type": "artifact", "entity_id": str(production.video)},
    )
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert exported.headers["content-disposition"] == 'attachment; filename="audit.csv"'
    lines = exported.text.splitlines()
    assert lines[0] == (
        "occurred_at,action,subject_label,subject_href,actor_name,actor_type,actor_id,"
        "reason_code,reason,before,after"
    )
    assert [line.split(",")[1] for line in lines[1:]] == [
        "publication.handoff",
        "approval.decided",
        "qc.recorded",
    ]


def test_a_failed_check_is_reviewed_and_overridden_through_the_api(owner: Owner) -> None:
    """QC never hides a Video: the held output stays visible, watchable, and overridable."""
    production = running_check(owner.engine)
    production.complete(report(production.video, "FAIL", severity="critical"))
    (review,) = owner.get("/reviews")["items"]
    assert review["artifact"]["id"] == str(production.video)
    assert review["qc_passed"] is False
    target = {"artifact_id": str(production.video), "destination": "youtube"}
    plain = owner.post("/approvals", {**target, "decision": "APPROVED"})
    assert (plain.status_code, plain.json()["error"]["code"]) == (
        409,
        "approval.not_reviewable",
    )
    overridden = owner.post(
        "/approvals",
        {
            **target,
            "decision": "APPROVED",
            "reason": "watched it, defect acceptable",
            "qc_override": True,
        },
    )
    assert overridden.status_code == 201, overridden.text
    (review,) = owner.get("/reviews")["items"]
    assert review["decisions"][0]["qc_override"] is True
    assert review["decisions"][0]["reason"] == "watched it, defect acceptable"
    assert owner.post("/publications", target).status_code == 201


def test_another_owners_work_is_not_visible_or_actionable(owner: Owner) -> None:
    production = running_check(owner.engine)
    production.complete(report(production.video))
    with owner.engine.begin() as conn:
        conn.execute(text("UPDATE workflow_definition SET owner_subject = 'someone-else'"))
    assert owner.get("/instances")["items"] == []
    assert owner.get("/tasks")["items"] == []
    assert owner.get("/reviews")["items"] == []
    assert owner.client.get(f"/v1/owner/instances/{production.instance}").status_code == 404
    refused = owner.post(
        "/approvals",
        {"artifact_id": str(production.video), "destination": "youtube", "decision": "APPROVED"},
    )
    assert refused.status_code == 404


def test_instances_tasks_workers_and_the_actions_on_them(owner: Owner) -> None:
    publish(owner.engine, "chain", chain_definition(2))
    first = start_instance(owner.engine, "chain")
    second = start_instance(owner.engine, "chain")
    worker = FakeWorker.register(owner.engine, CFG)
    page = owner.get("/instances", limit=1)
    assert [i["id"] for i in page["items"]] == [str(second)] and page["next"] == str(second)
    rest = owner.get("/instances", limit=1, before=page["next"])
    assert [i["id"] for i in rest["items"]] == [str(first)] and rest["next"] is None

    # A chosen order covers the whole list, so its cursor continues across pages.
    for order, expected in (("asc", [first, second]), ("desc", [second, first])):
        for sort in ("title", "workflow", "state", "updated", "created"):
            listed = owner.get("/instances", sort=sort, order=order)["items"]
            assert len(listed) == 2, sort
        head = owner.get("/instances", sort="created", order=order, limit=1)
        tail = owner.get("/instances", sort="created", order=order, limit=1, before=head["next"])
        assert [head["items"][0]["id"], tail["items"][0]["id"]] == [str(i) for i in expected]
        assert tail["next"] is None
    injected = owner.client.get("/v1/owner/instances", params={"sort": "id; drop table"})
    assert injected.status_code == 422

    ids = task_ids(owner.engine, first)
    with owner.engine.begin() as conn:
        conn.execute(text("UPDATE task_instance SET priority = 90 WHERE id = :t"), {"t": ids["t0"]})
        assert dispatch_ready(conn, CFG, now=at(1)) == 1
    attempt = worker.current_attempt(ids["t0"])
    claimed = worker.claim(attempt.id, at(2))
    worker.start(attempt.id, claimed.generation, at(3))
    worker.progress(attempt.id, claimed.generation, "decode", None, at(4))

    detail = owner.get(f"/instances/{first}")
    tasks = {t["node_id"]: t for t in detail["tasks"]}
    assert tasks["t0"]["phase"] == "decode" and tasks["t0"]["progress_percent"] is None
    assert tasks["t0"]["last_heartbeat_at"] and tasks["t0"]["actions"] == ["cancel"]
    assert tasks["t1"]["depends_on"] == ["t0"] and detail["can_cancel"]
    seen = owner.get(f"/tasks/{ids['t0']}")
    assert seen["attempts"][0]["worker_name"] == "w1"
    (listed,) = owner.get("/workers")["items"]
    assert listed["active_attempts"] == 1
    assert listed["capabilities"] == [{"capability": "test.echo", "status": "validated"}]

    worker.fail(attempt.id, claimed.generation, at(5), failure_class="fatal", reason_code="x.y")
    (held,) = owner.get("/tasks", state="HOLD")["items"]
    assert held["state_reason_code"] == "x.y" and held["actions"] == ["retry", "cancel"]
    assert owner.post(f"/tasks/{ids['t0']}/retry", {}).status_code == 422  # a reason is required
    assert owner.post(f"/tasks/{ids['t0']}/retry", {"reason": "fixed"}).json() == {"state": "READY"}
    again = owner.post(f"/tasks/{ids['t0']}/retry", {"reason": "twice"})
    assert again.status_code == 409
    assert owner.post(f"/tasks/{ids['t0']}/cancel").json() == {"state": "CANCELLED"}
    root = f"/tasks/{ids['t0']}"
    assert owner.get(root)["task"]["actions"] == ["retry"]
    assert owner.post(f"{root}/retry", {"reason": "  "}).status_code == 422
    assert owner.post(f"{root}/retry", {"reason": "Resume narration"}).json() == {"state": "READY"}
    assert owner.post(f"{root}/retry", {"reason": "Duplicate"}).status_code == 409
    restarted = owner.get(f"/instances/{first}")
    assert {t["node_id"]: t["state"] for t in restarted["tasks"]} == {
        "t0": "READY",
        "t1": "PENDING",
    }
    assert len(owner.get(root)["attempts"]) == 1
    child = f"/tasks/{ids['t1']}"
    assert owner.post(f"{child}/cancel").status_code == 200
    assert owner.get(child)["task"]["actions"] == []
    assert owner.post(f"{child}/retry", {"reason": "Skip dependency"}).status_code == 409
    cancelled = owner.post(f"/instances/{second}/cancel", {"reason": "not needed"})
    assert cancelled.json() == {"state": "CANCELLED"}
    closed = f"/tasks/{task_ids(owner.engine, second)['t0']}"
    assert owner.get(closed)["task"]["actions"] == []
    assert owner.post(f"{closed}/retry", {"reason": "Reopen"}).status_code == 409
    assert owner.get("/instances", state="CANCELLED")["items"][0]["id"] == str(second)
    events = owner.get("/audit", limit=100)["items"]
    assert "workflow_instance.cancel_requested" in {e["action"] for e in events}
    (restart,) = [e for e in events if e["reason_code"] == "owner.restart"]
    assert restart["before"]["state"] == "CANCELLED"
    assert restart["after"]["reason"] == "Resume narration"


@pytest.mark.parametrize(
    ("media_type", "served", "disposition"),
    [("video/mp4", "video/mp4", "inline"), ("text/html", "application/octet-stream", "attachment")],
)
@pytest.mark.parametrize("state", ["PROMOTED", "QUARANTINED"])
def test_artifact_content_never_runs_a_stored_document(
    owner: Owner, media_type: str, served: str, disposition: str, state: str
) -> None:
    artifact_id = uuid4()
    upload = owner.store.upload(100)
    upload.write(b"<script>x</script>")
    measured = upload.seal()
    upload.commit(object_key(artifact_id))
    with owner.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO artifact (id, artifact_type, media_type, state, storage_provider, "
                "object_key, size_bytes, sha256, promoted_at) VALUES (:i, 'media.video', :m, "
                ":st, 'test', :k, :s, :h, now())"
            ),
            {
                "st": state,
                "i": artifact_id,
                "m": media_type,
                "k": object_key(artifact_id),
                "s": measured.size_bytes,
                "h": measured.sha256,
            },
        )
    url = f"/v1/owner/artifacts/{artifact_id}/content"
    response = owner.client.get(url)
    assert response.status_code == 200 and response.content == b"<script>x</script>"
    assert response.headers["content-type"].startswith(served)
    assert response.headers["content-disposition"].startswith(disposition)
    if served == "video/mp4":
        assert response.headers["content-disposition"] == "inline"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in response.headers["content-security-policy"]
    partial = owner.client.get(url, headers={"Range": "bytes=1-3"})
    assert (partial.status_code, partial.content) == (206, b"scr")
    assert owner.client.get(f"/v1/owner/artifacts/{uuid4()}/content").status_code == 404
    assert owner.get("/artifacts", artifact_type="media.video")["items"][0]["id"] == str(
        artifact_id
    )
    for sort in ("type", "status", "size", "origin", "created"):
        head = owner.get("/artifacts", sort=sort, order="asc", limit=1)
        seen = [head["items"][0]["id"]]
        while head["next"]:
            head = owner.get("/artifacts", sort=sort, order="asc", limit=1, before=head["next"])
            seen.append(head["items"][0]["id"])
        everything = owner.get("/artifacts", sort=sort)["items"]
        assert seen == [a["id"] for a in everything][::-1], sort


def test_the_summary_counts_what_waits_and_who_is_alive(owner: Owner) -> None:
    from ve_orchestrator.loop import record_beat

    quiet = owner.get("/summary")
    assert quiet["orchestrator_active"] is False and quiet["orchestrator_last_pass"] is None
    assert quiet["storage_ready"] is True
    production = running_check(owner.engine)
    running = owner.get("/summary")
    assert (running["active_productions"], running["awaiting_review"]) == (1, 0)
    (listed,) = owner.get("/instances", active=True)["items"]
    assert listed["current_task"]["node_id"] == "check"
    assert listed["current_task"]["state"] == "RUNNING"
    assert listed["title"] == "reviewed" and listed["width"] is None

    production.complete(report(production.video))
    record_beat(owner.engine)
    waiting = owner.get("/summary")
    assert (waiting["active_productions"], waiting["awaiting_review"]) == (1, 1)
    assert waiting["orchestrator_active"] is True
    assert owner.get("/instances", active=True)["items"][0]["awaiting_review"] is True
    (review,) = owner.get("/reviews")["items"]
    assert review["title"] == "reviewed" and review["duration_seconds"] is None
    owner.post(
        "/approvals",
        {"artifact_id": str(production.video), "destination": "youtube", "decision": "REJECTED"},
    )
    decided = owner.get("/summary")
    assert (decided["active_productions"], decided["awaiting_review"]) == (0, 0)
    assert owner.get("/instances", active=True)["items"] == []
    events = owner.get("/audit", entity_type="artifact", entity_id=str(production.video))
    assert events["items"][0]["workflow_instance_id"] == str(production.instance)
    assert events["items"][0]["title"] == "reviewed"


def test_a_checked_upload_does_not_keep_a_job_waiting(owner: Owner) -> None:
    """Only an output of the job can be approved, so only that can make it wait."""
    production = running_check(owner.engine)
    production.complete(report(production.video))
    with owner.engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET produced_by_attempt_id = NULL WHERE id = :v"),
            {"v": production.video},
        )
    assert owner.get("/summary")["awaiting_review"] == 0
    assert owner.get("/reviews")["items"] == []


def test_a_retired_worker_leaves_the_inventory_but_an_offline_one_stays(owner: Owner) -> None:
    """Retirement is a lifecycle state, not a delete: the row and its history stay."""
    kept = FakeWorker.register(owner.engine, CFG, name="kept")
    retired = FakeWorker.register(owner.engine, CFG, name="retired")
    kept.beat(datetime.now(UTC))
    with owner.engine.begin() as conn:
        conn.execute(text("UPDATE worker SET state = 'DISABLED' WHERE id = :w"), {"w": retired.id})
        still_there = conn.execute(
            text("SELECT state FROM worker WHERE id = :w"), {"w": retired.id}
        ).scalar_one()
    assert still_there == "DISABLED"
    assert [w["name"] for w in owner.get("/workers")["items"]] == ["kept"]
    summary = owner.get("/summary")
    assert (summary["workers_online"], summary["workers_total"]) == (1, 1)


def test_a_worker_is_online_only_while_it_reports(owner: Owner) -> None:
    worker = FakeWorker.register(owner.engine, CFG)
    worker.beat(datetime.now(UTC), {"cpu_cores_free": 1.5, "memory_mb_free": 1024})
    (live,) = owner.get("/workers")["items"]
    assert live["online"] is True
    assert (live["cpu_cores_total"], live["cpu_cores_free"]) == (4, 1.5)
    assert (live["memory_mb_total"], live["memory_mb_free"]) == (4096, 1024)
    worker.beat(datetime.now(UTC) - timedelta(minutes=10))
    (gone,) = owner.get("/workers")["items"]
    assert gone["online"] is False and gone["cpu_cores_free"] is None
    assert owner.get("/summary")["workers_online"] == 0
    assert owner.get("/settings")["storage_provider"] == "test"
