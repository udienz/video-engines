"""Editorial intake over HTTP, against a real PostgreSQL and a store on disk."""

from __future__ import annotations

import copy
import hashlib
import json
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from execsupport import chain_definition, publish
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from ve_api import submitters
from ve_api.app import create_app
from ve_api.config import ApiSettings
from ve_artifacts import FilesystemStore
from ve_artifacts.filesystem import FilesystemUpload
from ve_contracts.models import IntakeResultV1
from ve_orchestrator.artifacts import StorageSettings

pytestmark = pytest.mark.integration

VIDEO = b"a small asset"
SHA = hashlib.sha256(VIDEO).hexdigest()


class Api:
    def __init__(self, client: TestClient, engine: Engine, store: FilesystemStore) -> None:
        self.client, self.engine, self.store = client, engine, store
        with engine.begin() as conn:
            token = submitters.enroll_submitter(conn, "video-editorial")
        self.headers = {"Authorization": f"Bearer {token}"}

    def upload(self, data: bytes = VIDEO, sha: str | None = None, **headers: str) -> Any:
        return self.client.put(
            f"/v1/assets/{sha or hashlib.sha256(data).hexdigest()}",
            params={"artifact_type": "media.video"},
            content=data,
            headers={**self.headers, "content-type": "video/mp4", **headers},
        )

    def submit(self, document: Any) -> Any:
        body = document if isinstance(document, bytes) else json.dumps(document).encode()
        return self.client.post("/v1/intake", content=body, headers=self.headers)

    def rows(self, sql: str, **params: Any) -> list[Any]:
        with self.engine.connect() as conn:
            return list(conn.execute(text(sql), params))

    def count(self, table: str) -> int:
        return int(self.rows(f"SELECT count(*) AS n FROM {table}")[0].n)

    def package(self, **changes: Any) -> dict[str, Any]:
        """A request whose one required asset is registered."""
        ref = self.upload().json()["artifact_ref"]
        document = {
            "schema_version": 1,
            "package": {
                "id": "PH-DEMO-001",
                "revision": "1",
                "status": "APPROVED_FOR_HANDOFF",
                "title": "Demo",
                "package_revision": "1.0",
                "deliverable_id": "DEL-DEMO-001",
                "assets": [{"asset_id": "AST-1", "required": True, "artifact_ref": ref}],
                "decision": {
                    "outcome": "AUTO_ACCEPT",
                    "decision_id": "DEC-1",
                    "policy_version": "balanced-0.1",
                },
            },
            "decision_record": {
                "decision_id": "DEC-1",
                "package_id": "PH-DEMO-001",
                "package_revision": "1.0",
                "contract_version": "0.2.1-draft",
                "policy_version": "balanced-0.1",
                "rubric_version": "r1",
                "outcome": "AUTO_ACCEPT",
                "decided_at": "2026-12-01T10:00:00Z",
                "decided_by": "policy-evaluator",
            },
            "correlation_id": "run-42",
        }
        for path, value in changes.items():
            target: Any = document
            *parents, last = path.split("__")
            for part in parents:
                target = target[int(part)] if part.isdigit() else target[part]
            target[last] = value
        return document


def revise(document: dict[str, Any], revision: str, decision: str) -> dict[str, Any]:
    changed = copy.deepcopy(document)
    changed["package"]["package_revision"] = revision
    changed["package"]["decision"]["decision_id"] = decision
    changed["decision_record"]["package_revision"] = revision
    changed["decision_record"]["decision_id"] = decision
    return changed


def make_client(
    url: str, root: Path, workflow: str | None = "production", **settings: Any
) -> TestClient:
    return TestClient(
        create_app(
            ApiSettings(database_url=url, intake_workflow_key=workflow, **settings),  # type: ignore[arg-type]
            StorageSettings(dir=root),
        )
    )


@pytest.fixture
def api(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[Api]:
    publish(engine, "production", chain_definition(1, with_artifacts=False))
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    with make_client(fresh_database_url, store.root) as client:
        yield Api(client, engine, store)


def codes(response: Any) -> list[str]:
    result = IntakeResultV1.model_validate(response.json())
    assert result.status == "REJECTED"
    return sorted({e.code for e in result.errors})


# --- authentication and asset registration ----------------------------------------------------


def test_intake_and_assets_need_a_live_service_credential(api: Api) -> None:
    for headers in ({}, {"Authorization": "Bearer nope"}):
        assert api.client.post("/v1/intake", json={}, headers=headers).status_code == 401
        r = api.client.put(
            f"/v1/assets/{SHA}",
            params={"artifact_type": "media.video"},
            content=VIDEO,
            headers=headers,
        )
        assert r.status_code == 401
    with api.engine.begin() as conn:
        assert submitters.revoke_submitter(conn, "video-editorial") == 1
    assert api.upload().status_code == 401
    assert api.count("artifact") == 0


def test_a_worker_token_is_not_a_submitter_token(api: Api) -> None:
    from ve_worker_gateway import enroll

    with api.engine.begin() as conn:
        _, worker_token = enroll.enroll_worker(conn, "n1", "w1")
    r = api.client.post("/v1/intake", json={}, headers={"Authorization": f"Bearer {worker_token}"})
    assert r.status_code == 401


def test_the_same_asset_is_registered_once(api: Api) -> None:
    first = api.upload()
    assert first.status_code == 201
    again = api.upload()
    assert again.status_code == 200 and again.json() == first.json()
    (row,) = api.rows("SELECT * FROM artifact")
    assert (row.state, row.sha256, row.media_type) == ("PROMOTED", SHA, "video/mp4")
    assert (api.store.root / row.object_key).read_bytes() == VIDEO
    assert row.provenance == {"registered_by": "submitter:video-editorial"}


def test_reupload_of_existing_asset_with_different_bytes_is_refused(api: Api) -> None:
    first = api.upload()
    assert first.status_code == 201
    before = {p.name for p in (api.store.root / "objects").iterdir()}

    response = api.upload(data=b"different", sha=SHA)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "artifact.integrity_mismatch"
    assert api.count("artifact") == 1
    (row,) = api.rows("SELECT * FROM artifact")
    assert (api.store.root / row.object_key).read_bytes() == VIDEO
    assert {p.name for p in (api.store.root / "objects").iterdir()} == before


def test_oversized_reupload_of_existing_asset_is_refused(api: Api) -> None:
    first = api.upload()
    assert first.status_code == 201
    api.client.app.state.storage = StorageSettings(  # type: ignore[attr-defined]
        dir=api.store.root, max_artifact_bytes=len(VIDEO) - 1
    )
    before = {p.name for p in (api.store.root / "objects").iterdir()}

    response = api.upload()

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "artifact.too_large"
    assert api.count("artifact") == 1
    (row,) = api.rows("SELECT * FROM artifact")
    assert (api.store.root / row.object_key).read_bytes() == VIDEO
    assert {p.name for p in (api.store.root / "objects").iterdir()} == before


def test_concurrent_uploads_of_one_asset_register_it_once(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = FilesystemUpload.commit

    def slow_commit(upload: FilesystemUpload, key: str) -> None:
        time.sleep(0.5)  # long enough for every other upload to look for the asset
        commit(upload, key)

    monkeypatch.setattr(FilesystemUpload, "commit", slow_commit)
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: api.upload(), range(4)))
    assert sorted(a.status_code for a in answers) == [200, 200, 200, 201]
    assert len({a.json()["artifact_id"] for a in answers}) == 1
    assert api.count("artifact") == 1


def test_an_upload_with_other_bytes_than_declared_registers_nothing(api: Api) -> None:
    r = api.upload(sha="0" * 64)
    assert r.status_code == 422 and r.json()["error"]["code"] == "artifact.integrity_mismatch"
    assert api.count("artifact") == 0
    assert [p.name for p in (api.store.root / "objects").iterdir()] == [".ve-store"]


def test_uploads_are_bounded_and_refused_without_storage(api: Api, fresh_database_url: str) -> None:
    api.client.app.state.storage = StorageSettings(dir=api.store.root, max_artifact_bytes=4)  # type: ignore[attr-defined]
    r = api.upload()
    assert r.status_code == 413 and r.json()["error"]["code"] == "artifact.too_large"
    (api.store.root / "objects" / ".ve-store").unlink()
    r = api.upload()
    assert r.status_code == 503 and r.json()["error"]["code"] == "storage.unavailable"
    assert api.client.get("/readyz").status_code == 503
    assert api.count("artifact") == 0


# --- accepting ---------------------------------------------------------------------------------


def test_an_approved_package_starts_one_production(api: Api) -> None:
    r = api.submit(api.package(package__brand_id="kept-as-received"))
    assert r.status_code == 201, r.text
    result = IntakeResultV1.model_validate(r.json())
    assert result.status == "ACCEPTED" and not result.replayed and result.warnings == []
    assert result.correlation_id == "run-42"
    (instance,) = api.rows("SELECT * FROM workflow_instance")
    assert str(instance.id) == result.workflow_instance_id
    assert instance.created_by == "submitter:video-editorial"
    assert instance.request["package_id"] == "PH-DEMO-001"
    assert instance.request["assets"][0]["sha256"] == SHA
    (record,) = api.rows("SELECT * FROM intake_record")
    assert record.package["brand_id"] == "kept-as-received"
    assert record.decision_record["rubric_version"] == "r1"
    (accepted,) = api.rows("SELECT * FROM audit_event WHERE action = 'intake.accepted'")
    assert accepted.correlation["correlation_id"] == "run-42"
    assert accepted.correlation["request_id"]
    assert accepted.after["policy_version"] == "balanced-0.1"
    # Intake creates production records only; publishing has its own gate (Milestone 7).
    assert api.count("task_instance") == 1


def test_a_repeated_submission_returns_the_first_answer(api: Api) -> None:
    document = api.package()
    first = api.submit(document).json()
    again = api.submit({**document, "correlation_id": "retry-2"})
    assert again.status_code == 200
    assert again.json() == {**first, "replayed": True}
    assert api.count("workflow_instance") == 1 and api.count("intake_record") == 1
    assert len(api.rows("SELECT 1 FROM audit_event WHERE action = 'intake.replayed'")) == 1


def test_a_repeat_is_answered_even_while_storage_is_down(api: Api) -> None:
    document = api.package()
    api.submit(document)
    (api.store.root / "objects" / ".ve-store").unlink()
    assert api.submit(document).status_code == 200


def test_other_content_under_an_accepted_revision_is_a_conflict(api: Api) -> None:
    document = api.package()
    api.submit(document)
    r = api.submit({**document, "package": {**document["package"], "title": "Changed"}})
    assert r.status_code == 409 and codes(r) == ["intake.revision_conflict"]
    assert api.count("workflow_instance") == 1


def _with_metadata(document: dict[str, Any], **fields: Any) -> dict[str, Any]:
    changed = copy.deepcopy(document)
    changed["package"].update(fields)
    return changed


def _effective(api: Api) -> dict[str, Any]:
    row = api.rows(
        "SELECT r.package || coalesce(um.metadata, '{}'::jsonb) AS package FROM intake_record r "
        "LEFT JOIN LATERAL (SELECT u.metadata FROM intake_metadata_update u "
        "WHERE u.intake_record_id = r.id ORDER BY u.id DESC LIMIT 1) um ON true"
    )[0]
    return dict(row[0])


def test_a_change_of_publication_metadata_alone_updates_it_without_a_new_production(
    api: Api,
) -> None:
    document = _with_metadata(api.package(), description="First", tags=["a"])
    first = api.submit(document).json()
    before = api.count("workflow_instance"), api.count("task_instance")

    changed = _with_metadata(document, description="Second", tags=["a", "b"], license="standard")
    r = api.submit(changed)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["replayed"] is False and body["intake_id"] == first["intake_id"]
    assert [w["code"] for w in body["warnings"]] == ["intake.metadata_updated"]
    assert (api.count("workflow_instance"), api.count("task_instance")) == before
    assert _effective(api)["description"] == "Second"
    assert _effective(api)["tags"] == ["a", "b"] and _effective(api)["license"] == "standard"
    assert api.rows("SELECT action FROM audit_event WHERE action = 'intake.metadata_updated'") == [
        ("intake.metadata_updated",)
    ]

    again = api.submit(changed)  # the same change again is a replay, not a second row
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert api.count("intake_metadata_update") == 1

    back = api.submit(document)  # going back to the first values is a change too
    assert back.status_code == 200 and back.json()["replayed"] is False
    assert _effective(api)["description"] == "First" and api.count("intake_metadata_update") == 2
    # the record itself is never rewritten
    assert api.rows("SELECT package ->> 'description' FROM intake_record")[0][0] == "First"


def test_metadata_changes_are_append_only_and_leave_what_is_produced_alone(api: Api) -> None:
    document = _with_metadata(api.package(), description="First")
    api.submit(document)
    api.submit(_with_metadata(document, description="Second"))
    with pytest.raises(DBAPIError, match="intake_immutable"), api.engine.begin() as conn:
        conn.execute(text("UPDATE intake_metadata_update SET submitted_by = 'x'"))
    other = _with_metadata(document, description="Third", title="Changed")  # also a title change
    r = api.submit(other)
    assert r.status_code == 409 and codes(r) == ["intake.revision_conflict"]
    assert api.count("intake_metadata_update") == 1


def test_metadata_cannot_change_once_the_revision_was_handed_off(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ve_api import intake

    document = _with_metadata(api.package(), description="First")
    api.submit(document)
    monkeypatch.setattr(intake, "_handed_off", lambda *_: True)
    r = api.submit(_with_metadata(document, description="Second"))
    assert r.status_code == 409 and codes(r) == ["intake.metadata_final"]
    assert api.count("intake_metadata_update") == 0
    same = api.submit(document)  # a replay stays a replay, whatever the handoff state
    assert same.status_code == 200 and same.json()["replayed"] is True


def test_a_new_revision_starts_its_own_production_and_leaves_the_earlier_one(api: Api) -> None:
    document = api.package()
    first = api.submit(document).json()
    before = api.rows("SELECT * FROM workflow_instance")
    r = api.submit(revise(document, "1.1", "DEC-2"))
    assert r.status_code == 201
    assert [w["code"] for w in r.json()["warnings"]] == [
        "intake.earlier_revision_exists",
        "intake.render_input_unchanged",
    ]
    assert r.json()["workflow_instance_id"] != first["workflow_instance_id"]
    earlier = api.rows(
        "SELECT * FROM workflow_instance WHERE id = :i", i=first["workflow_instance_id"]
    )
    assert earlier == before


def test_concurrent_submissions_of_one_revision_start_one_production(api: Api) -> None:
    document = api.package()
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: api.submit(document), range(4)))
    assert sorted(a.status_code for a in answers) == [200, 200, 200, 201]
    assert len({a.json()["workflow_instance_id"] for a in answers}) == 1
    assert api.count("workflow_instance") == 1


def test_an_accepted_record_cannot_be_changed(api: Api) -> None:
    api.submit(api.package())
    for statement in ("UPDATE intake_record SET decision_id = 'x'", "DELETE FROM intake_record"):
        with pytest.raises(DBAPIError, match=r"ve\.intake_immutable"), api.engine.begin() as conn:
            conn.execute(text(statement))


# --- refusing ----------------------------------------------------------------------------------


def refused(api: Api, document: Any, *expected: str, status: int = 422) -> None:
    r = api.submit(document)
    assert r.status_code == status, r.text
    assert codes(r) == sorted(expected)
    assert api.count("workflow_instance") == 0 and api.count("intake_record") == 0
    assert api.rows("SELECT 1 FROM audit_event WHERE action = 'intake.rejected'")


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"package__status": "DRAFT"}, "intake.status_not_approved"),
        ({"decision_record__package_id": "PH-OTHER-001"}, "intake.decision_binding_mismatch"),
        ({"decision_record__package_revision": "2.0"}, "intake.decision_binding_mismatch"),
        ({"decision_record__decision_id": "DEC-9"}, "intake.decision_binding_mismatch"),
        ({"decision_record__policy_version": "other"}, "intake.decision_binding_mismatch"),
        (
            {"package__decision": {"outcome": "AUTO_ACCEPT"}},
            "intake.decision_binding_mismatch",
        ),
    ],
    ids=["status", "package", "revision", "decision", "policy", "package-without-decision-id"],
)
def test_a_decision_not_bound_to_this_revision_is_refused(
    api: Api, changes: dict[str, Any], code: str
) -> None:
    refused(api, api.package(**changes), code)


@pytest.mark.parametrize("outcome", ["HOLD", "REJECT"])
def test_hold_and_reject_never_enter_production(api: Api, outcome: str) -> None:
    document = api.package(package__decision__outcome=outcome, decision_record__outcome=outcome)
    refused(api, document, "intake.decision_not_eligible")


def test_an_override_needs_a_rationale(api: Api) -> None:
    changes = {
        "package__decision__outcome": "AUTHORIZED_OVERRIDE",
        "decision_record__outcome": "AUTHORIZED_OVERRIDE",
    }
    refused(api, api.package(**changes), "intake.override_incomplete")
    r = api.submit(api.package(**changes, decision_record__rationale="the owner reviewed it"))
    assert r.status_code == 201


def test_one_decision_approves_one_revision(api: Api) -> None:
    document = api.package()
    api.submit(document)
    r = api.submit(revise(document, "1.1", "DEC-1"))
    assert r.status_code == 422 and codes(r) == ["intake.decision_reused"]
    assert api.count("workflow_instance") == 1


UNKNOWN = "artifact:00000000-0000-4000-8000-000000000000@sha256:" + SHA


@pytest.mark.parametrize(
    ("asset", "code"),
    [
        ({}, "intake.asset_missing"),
        ({"artifact_ref": "/mnt/nas/file.mp4"}, "intake.asset_ref_invalid"),
        ({"artifact_ref": UNKNOWN}, "intake.asset_unregistered"),
    ],
    ids=["no-reference", "host-path", "unregistered"],
)
def test_a_required_asset_must_be_registered(api: Api, asset: dict[str, Any], code: str) -> None:
    document = api.package(package__assets=[{"asset_id": "AST-1", "required": True, **asset}])
    refused(api, document, code)


def test_the_claimed_hash_must_be_the_registered_one(api: Api) -> None:
    document = api.package()
    asset = document["package"]["assets"][0]
    asset["artifact_ref"] = asset["artifact_ref"].replace(SHA, "0" * 64)
    refused(api, document, "intake.asset_identity_mismatch")


@pytest.mark.parametrize("damage", ["changed", "removed"])
def test_the_stored_bytes_are_verified_not_the_record(api: Api, damage: str) -> None:
    document = api.package()
    path = api.store.root / api.rows("SELECT object_key FROM artifact")[0].object_key
    path.chmod(0o644)
    if damage == "changed":
        path.write_bytes(VIDEO[::-1])
    else:
        path.unlink()
    refused(api, document, "intake.asset_integrity_failed")


def test_a_broken_optional_asset_is_left_out_with_a_warning(api: Api) -> None:
    document = api.package()
    document["package"]["assets"] += [
        {"asset_id": "AST-2", "required": False, "artifact_ref": UNKNOWN},
        {"asset_id": "AST-3", "required": False},
    ]
    r = api.submit(document)
    assert r.status_code == 201
    assert [(w["code"], w["path"]) for w in r.json()["warnings"]] == [
        ("intake.optional_asset_omitted", "package.assets[1].artifact_ref")
    ]
    assert [a["asset_id"] for a in api.rows("SELECT assets FROM intake_record")[0].assets] == [
        "AST-1"
    ]


def test_an_asset_id_used_twice_is_refused(api: Api) -> None:
    document = api.package()
    document["package"]["assets"] *= 2
    refused(api, document, "intake.asset_duplicate")


def test_storage_down_is_a_retry_not_a_rejection(api: Api) -> None:
    document = api.package()
    (api.store.root / "objects" / ".ve-store").unlink()
    r = api.submit(document)
    assert r.status_code == 503 and r.json()["error"]["code"] == "storage.unavailable"
    assert not api.rows("SELECT 1 FROM audit_event WHERE action = 'intake.rejected'")
    api.store.initialize()
    assert api.submit(document).status_code == 201


@pytest.mark.parametrize("workflow", [None, "missing"])
def test_without_a_production_workflow_nothing_is_recorded(
    api: Api, fresh_database_url: str, workflow: str | None
) -> None:
    document = api.package()
    with make_client(fresh_database_url, api.store.root, workflow) as client:
        r = client.post("/v1/intake", json=document, headers=api.headers)
    assert r.status_code == 503 and r.json()["error"]["code"] == "intake.not_configured"
    assert api.count("intake_record") == 0 and api.count("workflow_instance") == 0


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b'{"schema_version": NaN}',
        b'{"schema_version": 1, "package": "\\u0000"}',
        b"[" * 100_000,
        b'{"schema_version": 1}',
    ],
    ids=["text", "nan", "nul", "deeply-nested", "incomplete"],
)
def test_a_body_outside_the_contract_gets_a_structured_refusal(api: Api, body: bytes) -> None:
    refused(api, body, "intake.contract_invalid")


def test_an_oversized_request_is_refused(api: Api, fresh_database_url: str) -> None:
    with make_client(fresh_database_url, api.store.root, intake_max_body_bytes=100) as client:
        r = client.post("/v1/intake", content=b"x" * 101, headers=api.headers)
    assert r.status_code == 413 and r.json()["error"]["code"] == "intake.too_large"


# --- enrollment --------------------------------------------------------------------------------


def test_enrolling_a_submitter_is_safe_to_repeat_and_rotates_on_request(
    engine: Engine, fresh_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    path = tmp_path / "token"
    args = ["enroll", "--name", "video-editorial", "--token-file", str(path)]
    assert submitters.main(args) == 0
    first = path.read_text()
    assert path.stat().st_mode & 0o777 == 0o400 and first.startswith("ves_")
    assert submitters.main(args) == 0 and path.read_text() == first
    assert submitters.main([*args, "--rotate"]) == 0 and path.read_text() != first
    with engine.connect() as conn:
        live = conn.execute(
            text("SELECT token_sha256 FROM submitter_credential WHERE revoked_at IS NULL")
        ).scalars()
        assert list(live) == [hashlib.sha256(path.read_text().strip().encode()).hexdigest()]


# --- restart -----------------------------------------------------------------------------------


def test_a_restarted_api_answers_a_repeat_without_a_second_production(
    api: Api, fresh_database_url: str
) -> None:
    """The API holds no state of its own: a caller that lost the answer simply asks again."""
    document = api.package()
    first = api.submit(document)
    assert first.status_code == 201
    with make_client(fresh_database_url, api.store.root) as restarted:
        again = restarted.post("/v1/intake", content=json.dumps(document), headers=api.headers)
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert again.json()["workflow_instance_id"] == first.json()["workflow_instance_id"]
    assert api.count("workflow_instance") == 1


# --- status for the submitter -------------------------------------------------------------------


def _status(api: Api, package: str = "PH-DEMO-001", revision: str = "1.0", **headers: str) -> Any:
    return api.client.get(f"/v1/intake/{package}/{revision}", headers=headers or api.headers)


def test_a_submitter_reads_the_status_of_its_package(api: Api) -> None:
    result = IntakeResultV1.model_validate(api.submit(api.package()).json())
    body = _status(api).json()
    assert body["status"] == "accepted" and body["stage"] is None
    assert body["workflow_instance_id"] == result.workflow_instance_id
    api.rows("SELECT 1")
    with api.engine.begin() as conn:
        conn.execute(text("UPDATE task_instance SET state = 'HOLD', state_reason_code = 'x.y'"))
    held = _status(api).json()
    assert held["status"] == "hold" and held["reason_code"] == "x.y"
    assert "key" not in json.dumps(held).lower()


def test_another_submitters_package_looks_like_a_missing_one(api: Api) -> None:
    api.submit(api.package())
    with api.engine.begin() as conn:
        other = submitters.enroll_submitter(conn, "someone-else")
    foreign = _status(api, Authorization=f"Bearer {other}")
    missing = _status(api, package="PH-NONE-001")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["error"]["code"] == missing.json()["error"]["code"] == "intake.not_found"
    assert _status(api, Authorization="Bearer ves_wrong").status_code == 401
