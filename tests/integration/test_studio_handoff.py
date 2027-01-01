"""Studio from a developed Video to intake: identity, the script gate, the package, and the send."""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from execsupport import FakeWorker, chain_definition, publish, settings, task_ids
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_owner_api import _register_owner_session, _settings
from test_studio_requests import BODY, PRESET, _write_presets

from ve_api import submitters
from ve_api.app import create_app
from ve_api.inventory_producers import enroll_producer
from ve_api.studio import animation, production
from ve_api.studio.credentials import enroll
from ve_api.studio.presets import sync_presets
from ve_artifacts import FilesystemStore
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence.schema import app_setting

pytestmark = pytest.mark.integration

ORIGIN = "https://lan.internal:8443"
SLUG = "api-lilin"
VIDEO = f"{SLUG}_id_short_std"
FAMILY_ID = "fam_01M9J3QWCD4WAD6FKB613Q5R90"
NARRATION = "Api lilin meruncing di Bumi."
SCENES = {
    "language": "id-ID",
    "title": "t",
    "width": 1080,
    "height": 1920,
    "fps": 30,
    "scenes": [{"id": "S1", "narration": NARRATION}],
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _doc(path: str, body: str) -> dict[str, str]:
    return {
        "path": path,
        "sha256": _sha(body.encode()),
        "media_type": "text/markdown",
        "body": body,
    }


def develop_files(narration: str = NARRATION) -> list[dict[str, str]]:
    deliverable = f"---\ndeliverable_id: DEL-API-001\n---\n# Script\n\n“{narration}”\n"
    return [
        _doc(
            f"videos/{VIDEO}/VIDEO.md",
            f"---\nvideo_id: {VIDEO}\nfamily_id: {FAMILY_ID}\nlanguage: id-ID\nformat: short\nedition: std\nvideo_revision: 1\n---\n",
        ),
        _doc(
            f"families/{SLUG}/FAMILY.md",
            f"---\nfamily_id: {FAMILY_ID}\nfamily_slug: {SLUG}\ntitle: Api lilin\ntopic_id: TOP-API-001\n---\n",
        ),
        _doc(f"videos/{VIDEO}/deliverable.md", deliverable),
        _doc(f"videos/{VIDEO}/storyboard.md", "| S1 | api | - |\n"),
        _doc(f"videos/{VIDEO}/scenes.json", json.dumps(SCENES)),
        _doc("topics/TOP-API-001-api-lilin.md", "---\ntopic_id: TOP-API-001\n---\n"),
        _doc(
            f"videos/{VIDEO}/handoff.md",
            f"---\nhandoff_id: {VIDEO}\ndeliverable_id: DEL-API-001\nbrand_id: science\n"
            'target_platforms: [youtube]\nrevision: "1.0"\n---\n',
        ),
        _doc(
            f"videos/{VIDEO}/handoffs/reviews/{VIDEO}-r1.0.md",
            "- **Decision ID:** qa-1\n- **Tanggal:** 2026-12-18\n- **QA:** PASS\n",
        ),
    ]


@pytest.fixture
def api(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[TestClient]:
    publish(engine, "production", chain_definition(1, with_artifacts=False))
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    settings = _settings(fresh_database_url).model_copy(
        update={"intake_workflow_key": "production"}
    )
    app = create_app(settings, StorageSettings(dir=store.root))
    with engine.begin() as conn:
        _write_presets(tmp_path / "presets", PRESET)
        sync_presets(conn, tmp_path / "presets", "a" * 40)
        submitters.enroll_submitter(conn, "studio")
        enroll_producer(conn, "studio")
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        yield client


class Flow:
    def __init__(self, api: TestClient, engine: Engine) -> None:
        self.api, self.engine = api, engine
        with engine.begin() as conn:
            self.runner = {"Authorization": f"Bearer {enroll(conn, 'runner', 'runner')}"}
            self.agent = {"Authorization": f"Bearer {enroll(conn, 'agent', 'request')}"}

    def request(self, key: str = "k1") -> None:
        r = self.api.post(
            "/v1/studio/requests", json=BODY, headers={**self.agent, "Idempotency-Key": key}
        )
        assert r.status_code == 201, r.text

    def claim(self, kind: str) -> dict[str, Any]:
        r = self.api.post("/v1/studio/runner/claim", headers=self.runner, params={"kinds": kind})
        assert r.status_code == 200, r.text
        return dict(r.json())

    def complete(self, claim: dict[str, Any], files: list[dict[str, Any]], **extra: Any) -> Any:
        url = f"/v1/studio/runner/attempts/{claim['attempt_id']}/complete"
        return self.api.post(
            url,
            headers=self.runner,
            json={"generation": claim["generation"], "files": files, **extra},
        )

    def upload(self, claim: dict[str, Any], path: str, data: bytes) -> None:
        r = self.api.put(
            f"/v1/studio/runner/attempts/{claim['attempt_id']}/assets/{_sha(data)}",
            content=data,
            headers={**self.runner, "X-VE-Generation": str(claim["generation"]), "X-VE-Path": path},
        )
        assert r.status_code in (200, 201), r.text

    def one(self, sql: str) -> Any:
        with self.engine.connect() as conn:
            return conn.execute(text(sql)).scalar_one_or_none()


@pytest.fixture
def flow(api: TestClient, engine: Engine) -> Flow:
    return Flow(api, engine)


def package_reports(outcome: str = "AUTO_ACCEPT") -> dict[str, Any]:
    package = {
        "id": VIDEO,
        "revision": "1.0",
        "status": "APPROVED_FOR_HANDOFF",
        "title": "t",
        "package_revision": "1.0",
        "video_revision": 1,
        "family_id": FAMILY_ID,
        "family_slug": SLUG,
        "topic_id": "TOP-API-001",
        "language": "id-ID",
        "format": "short",
        "edition": "std",
        "assets": [
            {
                "asset_id": "AST-RENDER-BUNDLE",
                "role": "render-bundle",
                "required": True,
                "rights": "own",
            },
            {
                "asset_id": "AST-NARRATION-SCRIPT",
                "role": "narration-script",
                "required": True,
                "rights": "own",
            },
        ],
        "decision": {"outcome": "AUTO_ACCEPT", "decision_id": "x", "policy_version": "light-0.1"},
    }
    decision = {
        "contract_version": "0.2.1-draft",
        "policy_version": "light-0.1",
        "rubric_version": "QA-1",
    }
    return {"gates": {"outcome": outcome, "gates": []}, "package": package, "decision": decision}


def finish_develop(flow: Flow) -> None:
    flow.request()
    done = flow.complete(flow.claim("develop"), develop_files())
    assert done.status_code == 200, done.text


def test_a_developed_video_gets_its_identity_and_an_automatic_script_gate(flow: Flow) -> None:
    flow.request()
    claim = flow.claim("develop")
    files = [f for f in develop_files() if not f["path"].endswith("/storyboard.md")]
    incomplete = flow.complete(claim, [f for f in files if "/reviews/" not in f["path"]])
    assert incomplete.status_code == 422, incomplete.text
    error = incomplete.json()["error"]
    assert error["code"] == "studio.documents_incomplete"
    assert [d["kind"] for d in error["details"]["documents"]] == ["qa_note"]
    assert flow.one("SELECT count(*) FROM studio_video") == 0
    assert flow.one("SELECT count(*) FROM studio_document WHERE scope_type = 'video'") == 0
    assert flow.complete(claim, files).status_code == 200
    assert flow.one("SELECT count(*) FROM studio_document WHERE kind = 'storyboard'") == 1
    assert flow.one("SELECT editorial_status FROM studio_video") == "approved"
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'script_review'") == "auto"
    # A request token's automatic Video runs to the automatic private upload.
    assert flow.one("SELECT gate_policy->>'stop_at' FROM studio_video") == "ready"
    assert flow.one("SELECT video_id FROM studio_request") == VIDEO
    assert (
        flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package' AND status = 'queued'")
        == 1
    )
    assert flow.one("SELECT count(*) FROM studio_document WHERE path LIKE '%.gitkeep'") == 0


def test_a_deliverable_without_an_id_takes_the_one_its_handoff_names(flow: Flow) -> None:
    """A session that forgets the deliverable_id line still gets its Video, not a lost attempt."""
    flow.request()
    files = [
        _doc(f["path"], f["body"].replace("deliverable_id: DEL-API-001\n", ""))
        if f["path"].endswith("/deliverable.md")
        else f
        for f in develop_files()
    ]
    done = flow.complete(flow.claim("develop"), files)
    assert done.status_code == 200, done.text
    assert flow.one("SELECT video_id FROM studio_request") == VIDEO
    body = flow.one(
        f"SELECT body FROM studio_document WHERE scope_id = '{VIDEO}' "
        "AND path LIKE '%/deliverable.md' ORDER BY version DESC LIMIT 1"
    )
    assert "deliverable_id: DEL-API-001" in body
    assert (
        flow.one(
            f"SELECT count(*) FROM studio_document WHERE scope_id = '{VIDEO}' "
            "AND path LIKE '%/deliverable.md'"
        )
        == 2
    )


@pytest.mark.parametrize("bad", ["fam_short", FAMILY_ID[:-2]])
def test_a_family_id_that_is_not_a_family_id_is_refused_at_develop(flow: Flow, bad: str) -> None:
    """A session writes FAMILY.md freely, so the engine checks the family id it will store."""
    flow.request()
    files = [_doc(file["path"], file["body"].replace(FAMILY_ID, bad)) for file in develop_files()]
    r = flow.complete(flow.claim("develop"), files)
    assert r.status_code == 422, r.text
    error = r.json()["error"]
    assert error["code"] == "studio.identity_invalid"
    assert bad in error["message"] and "26" in error["message"]
    assert flow.one("SELECT count(*) FROM studio_video") == 0
    assert flow.one("SELECT count(*) FROM studio_family") == 0


def test_a_package_intake_refuses_is_held_with_the_contract_issues(flow: Flow) -> None:
    """The owner gets the contract issues themselves, not a later symptom of the missing assets."""
    flow.request()
    files = [
        _doc(file["path"], file["body"].replace("TOP-API-001", "topic-1"))
        if file["path"].endswith("FAMILY.md")
        else file
        for file in develop_files()
    ]
    assert flow.complete(flow.claim("develop"), files).status_code == 200
    claim = flow.claim("package")
    bundle = b"zip-bytes"
    script = json.dumps({"scenes": [{"id": "S1", "narration": NARRATION}]}).encode()
    flow.upload(claim, f"videos/{VIDEO}/package/render-bundle.zip", bundle)
    flow.upload(claim, f"videos/{VIDEO}/package/narration-script.json", script)
    staged = [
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
    done = flow.complete(claim, staged, reports=package_reports())
    assert done.status_code == 200, done.text
    assert flow.one("SELECT editorial_status FROM studio_video") == "on_hold"
    assert flow.one("SELECT count(*) FROM intake_record") == 0
    assert flow.one("SELECT reason FROM studio_gate WHERE gate = 'pre_handoff'") == (
        "studio.package_contract_invalid"
    )
    report = flow.one(
        "SELECT report::text FROM studio_gate WHERE gate = 'pre_handoff' AND status = 'rejected'"
    )
    assert "package.topic_id" in report and "intake.contract_invalid" in report
    assert "owner_recovery" in report


def test_a_package_can_ask_whether_a_photo_carries_foreign_text(flow: Flow) -> None:
    """The writer chooses a photo by its source text, so somebody has to look at the picture."""
    flow.request()
    claim = flow.claim("develop")
    path = f"videos/{VIDEO}/assets/photo-1.jpg"
    flow.upload(claim, path, b"jpeg")
    photo = {"path": path, "sha256": _sha(b"jpeg"), "media_type": "image/jpeg"}
    assert flow.complete(claim, [*develop_files(), photo]).status_code == 200
    claim = flow.claim("package")
    url = f"/v1/studio/runner/attempts/{claim['attempt_id']}/photo-looks/{_sha(b'jpeg')}"

    def look(generation: int = claim["generation"]) -> Any:
        return flow.api.post(url, headers=flow.runner, json={"generation": generation})

    # Without a picture reader nothing is known, and nothing is refused.
    assert look().json() == {"checked": False, "problem": None}
    seen: list[bytes | None] = []

    def reader(step: str, payload: dict[str, Any], picture: bytes | None) -> dict[str, Any]:
        seen.append(picture)
        return {"foreign_text": True, "what": "a news caption cut off at both edges"}

    flow.api.app.state.look_router = reader  # type: ignore[attr-defined]
    assert look().json() == {"checked": True, "problem": "a news caption cut off at both edges"}
    assert seen == [b"jpeg"]
    assert look(claim["generation"] + 1).status_code == 409

    # A stone found under "ice" is refused too, in the same question.
    def stone(step: str, payload: dict[str, Any], picture: bytes | None) -> dict[str, Any]:
        assert payload == {"wanted": ["ice cube"]}
        return {"foreign_text": False, "what": "", "other_object": True, "shows": "a grey stone"}

    flow.api.app.state.look_router = stone  # type: ignore[attr-defined]
    asked = {"generation": claim["generation"], "wanted": ["ice cube"]}
    answer = flow.api.post(url, headers=flow.runner, json=asked)
    assert answer.json() == {"checked": True, "problem": "a grey stone instead of ice cube"}

    # An AI picture is asked about invented words and broken subjects, never about its object.
    def drawn(step: str, payload: dict[str, Any], picture: bytes | None) -> dict[str, Any]:
        assert step == "ai_picture_look" and payload == {}
        return {
            "foreign_text": False,
            "what": "",
            "malformed": True,
            "shows": "a hand with six fingers",
        }

    flow.api.app.state.look_router = drawn  # type: ignore[attr-defined]
    ai = {"generation": claim["generation"], "kind": "ai"}
    answer = flow.api.post(url, headers=flow.runner, json=ai)
    assert answer.json() == {"checked": True, "problem": "a hand with six fingers is malformed"}

    # A picture that a stranger could take for something indecent is refused before anything else.
    def bare(step: str, payload: dict[str, Any], picture: bytes | None) -> dict[str, Any]:
        return {"foreign_text": False, "what": "", "indecent": True, "shows": "a bare body"}

    flow.api.app.state.look_router = bare  # type: ignore[attr-defined]
    answer = flow.api.post(url, headers=flow.runner, json=asked)
    assert answer.json() == {"checked": True, "problem": "a bare body"}
    answer = flow.api.post(
        url, headers=flow.runner, json=ai
    )  # an AI picture is refused the same way
    assert answer.json() == {"checked": True, "problem": "a bare body"}


def test_a_narration_that_differs_from_the_deliverable_is_refused(flow: Flow) -> None:
    flow.request()
    files = develop_files()
    files[4] = _doc(
        f"videos/{VIDEO}/scenes.json",
        json.dumps({**SCENES, "scenes": [{"id": "S1", "narration": "Lain."}]}),
    )
    r = flow.complete(flow.claim("develop"), files)
    assert r.status_code == 422 and r.json()["error"]["code"] == "studio.narration_mismatch"
    assert flow.one("SELECT count(*) FROM studio_video") == 0


def test_a_passing_package_is_sent_to_intake_and_a_hold_is_not(flow: Flow) -> None:
    finish_develop(flow)
    claim = flow.claim("package")
    bundle, script = (
        b"zip-bytes",
        json.dumps({"scenes": [{"id": "S1", "narration": NARRATION}]}).encode(),
    )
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
    flow.upload(claim, f"videos/{VIDEO}/package/thumbnail.jpg", b"jpeg")
    files.append(
        {
            "path": f"videos/{VIDEO}/package/thumbnail.jpg",
            "sha256": _sha(b"jpeg"),
            "media_type": "image/jpeg",
        }
    )
    reports["package"]["assets"].append(
        {"asset_id": "AST-THUMBNAIL", "role": "thumbnail", "required": False, "rights": "own"}
    )
    done = flow.complete(claim, files, reports=reports)
    assert done.status_code == 200 and done.json()["video_status"] == "approved_for_handoff", (
        done.text
    )
    assert flow.one("SELECT count(*) FROM intake_record") == 1
    # The brand picks the channel, so it comes from the preset, not the runner's report.
    assert flow.one("SELECT package->>'brand_id' FROM intake_record") == "sains"
    assert (
        flow.one(
            "SELECT string_agg(x.artifact_type, ',' ORDER BY x.artifact_type) FROM studio_asset a "
            "JOIN artifact x ON x.id = a.artifact_id WHERE a.path LIKE '%/package/%'"
        )
        == "narration.script,render.bundle,studio.asset"
    )
    assert flow.one("SELECT editorial_status FROM studio_video") == "approved_for_handoff"
    assert flow.one("SELECT next_package_seq FROM studio_video") == 2
    assert flow.one("SELECT status FROM studio_gate WHERE gate = 'pre_handoff'") == "auto"
    assert (
        flow.one("SELECT count(*) FROM inventory_event WHERE producer = 'studio'") >= 3
    )  # in_review, approved, approved_for_handoff
    assert (
        flow.one(
            "SELECT to_status FROM inventory_event WHERE producer = 'studio' "
            "ORDER BY recorded_at DESC, id DESC LIMIT 1"
        )
        == "approved_for_handoff"
    )
    _register_owner_session(flow.engine, "owner-token", "owner-csrf")
    flow.api.cookies.set("ve_owner_session", "owner-token", domain="lan.internal", path="/")
    shown = flow.api.get(f"/v1/owner/studio/videos/{VIDEO}")
    assert shown.status_code == 200
    assert shown.json()["production"]["video_id"] == VIDEO
    # The media stages of the same Video: the workflow intake started, once it has run.
    now = utcnow()
    worker = FakeWorker.register(flow.engine, settings())
    worker.beat(now)
    with flow.engine.begin() as conn:
        dispatch_ready(conn, settings(), now=now)
    (instance,) = [flow.one("SELECT workflow_instance_id FROM intake_record")]
    ((_, task_id),) = task_ids(flow.engine, instance).items()
    worker.run(task_id, now)
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE workflow_instance SET completed_at = now()"))
    made = flow.api.get(f"/v1/owner/studio/production/{VIDEO}").json()
    (media,) = [s for s in made["stages"] if s["area"] == "media"]
    assert (media["attempts"], media["retries"], media["untimed_attempts"]) == (1, 0, 0)
    assert made["video"]["production_seconds"] >= 0 and made["video"]["workflow_state"]
    # A package takes no AI, so it is not an attempt with an unknown cost or unknown tokens.
    assert made["video"]["spend"]["unknown_attempts"] == 1
    assert made["video"]["tokens"]["unknown_attempts"] == 1

    # A repackage replaces that workflow. Its work stays current while the new one reuses it.
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_video SET editorial_status = 'approved'"))
    queued = flow.api.post(
        f"/v1/owner/studio/videos/{VIDEO}/tasks",
        headers={"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"},
        json={"kind": "package"},
    )
    assert queued.status_code < 300, queued.text
    again = flow.claim("package")
    flow.upload(again, f"videos/{VIDEO}/package/render-bundle.zip", b"zip-two")
    files[0]["sha256"] = _sha(b"zip-two")
    del files[2]  # a later build without a thumbnail is as complete as one with it
    reports = package_reports()
    reports["package"].update(revision="1.1", package_revision="1.1")
    assert flow.complete(again, files, reports=reports).status_code == 200
    old_stage = flow.api.get(f"/v1/owner/studio/production/{VIDEO}").json()
    assert [s for s in old_stage["stages"] if s["area"] == "media"] == []
    with flow.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO task_artifact (task_id, artifact_id, role, name) "
                "SELECT n.id, (SELECT artifact_id FROM studio_asset "
                "WHERE artifact_id IS NOT NULL LIMIT 1), 'output', 'kept' FROM task_instance n"
            )
        )
    kept = flow.api.get(f"/v1/owner/studio/production/{VIDEO}").json()
    assert [s["attempts"] for s in kept["stages"] if s["area"] == "media"] == [1]


def test_a_failed_gate_holds_the_video_and_sends_nothing(flow: Flow) -> None:
    finish_develop(flow)
    claim = flow.claim("package")
    done = flow.complete(claim, [], reports=package_reports("HOLD"))
    assert done.status_code == 200 and "video_status" not in done.json()
    assert flow.one("SELECT editorial_status FROM studio_video") == "on_hold"
    assert flow.one("SELECT count(*) FROM intake_record") == 0


def test_a_package_that_builds_nothing_holds_with_the_editorial_reason(flow: Flow) -> None:
    """Issue #422: a package task that writes no file says why, not "missing bundle"."""
    finish_develop(flow)
    claim = flow.claim("package")
    gates = {
        "handoff_id": VIDEO,
        "package_revision": "1.0",
        "policy_version": "light-0.1",
        "outcome": "HOLD",
        "gates": [
            {"gate": "contract", "result": "PASS", "reason": "front matter"},
            {"gate": "qa", "result": "PASS", "reason": "QA-1"},
            {"gate": "completeness", "result": "HOLD", "reason": "'asset_manifest'"},
        ],
    }
    done = flow.complete(claim, [], reports={"gates": gates})
    assert done.status_code == 200, done.text
    assert flow.one("SELECT editorial_status FROM studio_video") == "on_hold"
    assert (
        flow.one("SELECT reason FROM studio_gate ORDER BY created_at DESC, id DESC LIMIT 1")
        == "gate.pre_handoff_failed"
    )
    report = json.loads(
        flow.one("SELECT report::text FROM studio_gate ORDER BY created_at DESC, id DESC LIMIT 1")
    )
    problems = report["server"]["problems"]
    assert report["server"]["package_built"] is False
    assert "no package was built: editorial gates HOLD" in problems
    assert "completeness: 'asset_manifest'" in problems
    # The gate no longer reports the bundle of a package that was never built.
    assert not any("render-bundle.zip" in problem for problem in problems)
    assert report["editorial"]["outcome"] == "HOLD"


def test_a_package_task_carries_the_visual_style_of_its_video(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #422 root cause: Full 3D has no 2D template profile, and its style was dropped."""
    # A live 3D worker is a precondition of accepting the request; how it is dispatched is not
    # what this test is about.
    monkeypatch.setattr("ve_api.studio.preflight.worker_available", lambda *_a, **_k: True)
    r = flow.api.post(
        "/v1/studio/requests",
        json={**BODY, "overrides": {"visual_style": "full-3d"}},
        headers={**flow.agent, "Idempotency-Key": "k3d"},
    )
    assert r.status_code == 201, r.text
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    claim = flow.claim("package")
    assert claim["kind"] == "package"
    task_input = json.loads(flow.one("SELECT input::text FROM studio_task WHERE kind = 'package'"))
    assert task_input["visual_style"] == "full-3d"
    assert "render_bundle" not in task_input


def test_a_develop_that_reuses_an_existing_slug_is_retried_once_then_held(flow: Flow) -> None:
    """A session that picks an existing Family slug or Video id does not hold on the first refusal.

    The server owns the names a new Video may not reuse: they travel in the task input, the
    repeated name is added to it, the task runs once more, and a second repeat stays in hold.
    """
    finish_develop(flow)
    documents = flow.one("SELECT count(*) FROM studio_document")
    flow.request(key="k2")
    claim = flow.claim("develop")
    assert claim["timeout_seconds"] == 3600
    assert {"api-lilin", VIDEO} <= set(claim["input"]["existing_slugs"])
    first = flow.complete(claim, develop_files())
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "queued"
    assert flow.one("SELECT count(*) FROM studio_video") == 1
    assert flow.one("SELECT count(*) FROM studio_family") == 1
    assert flow.one("SELECT count(*) FROM studio_document") == documents
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_task SET not_before = NULL WHERE status = 'queued'"))
        conn.execute(
            app_setting.insert().values(
                key="studio.session.limit_minutes", value=90, updated_by="test"
            )
        )
    again = flow.claim("develop")
    assert again["timeout_seconds"] == 5400
    assert again["task_id"] == claim["task_id"]
    assert VIDEO in again["input"]["existing_slugs"]
    assert again["input"]["existing_slugs"].count(VIDEO) == 1
    second = flow.complete(again, develop_files())
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "hold"
    assert flow.one("SELECT count(*) FROM studio_video") == 1
    assert flow.one("SELECT count(*) FROM studio_document") == documents
    held = flow.one(f"SELECT hold_reason FROM studio_task WHERE task_id = '{claim['task_id']}'")
    assert VIDEO in held
    reasons = flow.one(
        "SELECT string_agg(reason_code, ',' ORDER BY generation) FROM studio_task_attempt "
        f"WHERE task_id = '{claim['task_id']}'"
    )
    assert reasons == "studio.duplicate_slug,studio.duplicate_slug"


def test_a_second_video_on_a_known_topic_joins_it_and_changes_nothing_else(flow: Flow) -> None:
    """Issue 638: another angle on a known subject writes the Topic document again."""
    finish_develop(flow)
    records = (
        "SELECT string_agg(concat_ws('|', path, version, body_sha256), ',' ORDER BY path, version) "
        "FROM studio_document WHERE scope_id NOT LIKE 'nyala-lilin%'"
    )
    first_video = f"SELECT to_jsonb(v)::text FROM studio_video v WHERE video_id = '{VIDEO}'"
    before = flow.one(records), flow.one(first_video)
    topic, research = "topics/TOP-API-001-api-lilin.md", "research/briefs/nyala-lilin.md"
    slug, family_id = "nyala-lilin", FAMILY_ID[:-1] + "1"
    files = [
        _doc(
            f["path"] if f["path"] == topic else f["path"].replace(SLUG, slug),
            f["body"]
            .replace(SLUG, slug)
            .replace(FAMILY_ID, family_id)
            .replace("DEL-API-001", "DEL-API-002")
            + ("Another angle.\n" if f["path"] == topic else ""),
        )
        for f in develop_files()
    ]
    flow.request(key="k2")
    done = flow.complete(flow.claim("develop"), [*files, _doc(research, "# Sources\n")])
    assert done.status_code == 200, done.text
    video = VIDEO.replace(SLUG, slug)
    assert done.json()["unchanged"] == 1
    assert flow.one("SELECT count(*) FROM studio_family WHERE topic_id = 'TOP-API-001'") == 2
    assert flow.one("SELECT count(*) FROM studio_topic") == 1
    # The first Video, its Family and the Topic document are byte for byte what they were.
    assert (flow.one(records), flow.one(first_video)) == before
    assert flow.one(f"SELECT count(*) FROM studio_document WHERE path = '{research}'") == 1
    # The production list has both, newest first unless the owner sorts it by title.
    _register_owner_session(flow.engine, "owner-token", "owner-csrf")
    flow.api.cookies.set("ve_owner_session", "owner-token", domain="lan.internal", path="/")
    url = "/v1/owner/studio/production"
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_family SET title = upper(title) || family_slug"))
    shown = [r["video_id"] for r in flow.api.get(url).json()["items"]]
    assert shown == [video, VIDEO]
    titles = {"sort": "title", "order": "asc", "page_size": 1}
    assert [
        flow.api.get(url, params={**titles, "page": n}).json()["items"][0]["video_id"]
        for n in (1, 2)
    ] == [VIDEO, video]
    # The package task of the new Video still gets the Topic document it shares.
    claims = [flow.claim("package"), flow.claim("package")]
    claim = next(c for c in claims if c["video_id"] == video)
    assert topic in {f["path"] for f in claim["materialize"]}


def test_a_video_id_already_known_to_intake_is_refused(flow: Flow) -> None:
    with flow.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO inventory_item (package_id, package_revision, artifact_type, "
                "created_by_producer) VALUES (:v, '1.0', 'handoff', 'video_editorial')"
            ),
            {"v": VIDEO},
        )
    flow.request()
    done = flow.complete(flow.claim("develop"), develop_files())
    assert done.status_code == 409 and done.json()["error"]["code"] == "studio.identity_conflict"
    assert flow.one("SELECT count(*) FROM studio_video") == 0


@pytest.mark.parametrize("brand", [None, "storytelling"])
def test_the_package_sent_is_built_from_studio_records_not_the_runner_report(
    flow: Flow, brand: str | None
) -> None:
    finish_develop(flow)
    claim = flow.claim("package")
    bundle, script = b"zip-bytes", b'{"scenes": []}'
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
    if brand is None:
        reports["package"]["assets"].append(
            {
                "asset_id": "AST-EXTRA",
                "required": False,
                "artifact_ref": "artifact:x@sha256:" + "0" * 64,
            }
        )
    else:  # a report naming another brand than the preset's would reach another channel
        reports["package"]["brand_id"] = brand
    reports["package"]["topic_id"] = "TOP-OTHER-999"
    done = flow.complete(claim, files, reports=reports)
    assert done.json()["video_status"] == "on_hold"
    assert flow.one("SELECT count(*) FROM intake_record") == 0
    assert flow.one("SELECT reason FROM studio_gate WHERE gate = 'pre_handoff'") == (
        "studio.package_assets_invalid" if brand is None else "studio.brand_mismatch"
    )


def test_identity_and_series_fields_of_the_report_are_not_sent(flow: Flow) -> None:
    finish_develop(flow)
    claim = flow.claim("package")
    bundle, script = b"zip-bytes", b'{"scenes": []}'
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
    reports["package"].update(topic_id="TOP-OTHER-999", series_id="SER-X", episode_number=4)
    done = flow.complete(claim, files, reports=reports)
    assert done.json()["video_status"] == "approved_for_handoff", done.text
    assert flow.one("SELECT topic_id FROM video_family") == "TOP-API-001"
    assert flow.one("SELECT series_id FROM video_family") is None


@pytest.mark.parametrize(
    ("style", "format_name", "size", "projection"),
    [
        ("cartoon-2d", "short", (1080, 1920), "flat"),
        ("cartoon-2.5d", "long", (1920, 1080), "layered"),
    ],
)
def test_compose_selects_isolated_animation_workflow(
    tmp_path: Path, style: str, format_name: str, size: tuple[int, int], projection: str
) -> None:
    path = tmp_path / "animation.zip"
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr(
            "bundle.json",
            json.dumps(
                {
                    "schema_version": 5,
                    "renderer": "remotion",
                    "fps": 30,
                    "width": size[0],
                    "height": size[1],
                    "scenes": [
                        {
                            "shots": [
                                {
                                    "template": "compose@1",
                                    "params": {"projection": projection},
                                }
                            ]
                        }
                    ],
                }
            ),
        )
    assert animation.bundle_templates(path) == ("compose@1",)
    assert animation.bundle_size(path) == size
    assert production.size_fits_format(size, format_name)
    assert "compose@1" in animation.templates_for_style(style)
    assert "compose@2" in animation.templates_for_style(style)
    assert animation.workflow_for_style(style) == "production-render-animation"
    assert (
        animation.template_capability("compose@1") == "media.render.animation.template.compose.v1"
    )
    assert (
        animation.template_capability("compose@2") == "media.render.animation.template.compose.v2"
    )


def test_pictures_of_a_taken_name_do_not_lose_the_attempt(flow: Flow) -> None:
    """Two requests made before any Video existed: the second learns the first one's names."""
    flow.request()
    flow.request(key="k2")
    assert flow.complete(flow.claim("develop"), develop_files()).status_code == 200
    claim = flow.claim("develop")
    assert {SLUG, VIDEO} <= set(claim["input"]["existing_slugs"])
    # A session that picks the name anyway: its pictures upload, complete runs the task again.
    flow.upload(claim, f"videos/{VIDEO}/assets/ai-s1.jpg", b"picture")
    done = flow.complete(claim, develop_files())
    assert (done.status_code, done.json()["status"]) == (200, "queued"), done.text
    assert flow.one("SELECT count(*) FROM studio_asset") == 0  # nothing reached the first Video
