"""Instance inputs: package assets that a task reads (issue #84)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from execsupport import (
    OWNER,
    SLOT,
    FakeWorker,
    at,
    chain_definition,
    echo_task,
    promoted_artifact,
    publish,
    settings,
    start_instance,
    task,
    task_ids,
)
from sqlalchemy import Engine, text
from test_intake import SHA, Api, codes, make_client

from ve_artifacts import FilesystemStore
from ve_orchestrator.definitions.projection import check_projection, project
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.instance_inputs import InstanceAsset
from ve_orchestrator.instances import create_instance
from ve_worker_gateway.attempts import inputs_of

pytestmark = pytest.mark.integration

CFG = settings(timeouts_seconds={"echo": 3600})
VIDEO_SLOT = {"artifact_type": "media.video", "contract_version": 1}


def asset_definition(selector: dict[str, str] | None = None) -> dict[str, Any]:
    """Two tasks: ``first`` reads the package video, ``second`` reads it and first's output."""
    first = echo_task("first", outputs=("note",))
    first["inputs"] = [dict(VIDEO_SLOT, name="source", instance_input="master")]
    second = echo_task("second", inputs=("note",))
    second["inputs"].append(dict(VIDEO_SLOT, name="source", instance_input="master"))
    return {
        "schema_version": 2,
        "name": "assets",
        "instance_inputs": [dict(VIDEO_SLOT, id="master", asset=selector or {"role": "master"})],
        "tasks": [first, second],
        "edges": [
            {"id": "e", "from": "first", "to": "second", "artifacts": [dict(SLOT, name="note")]}
        ],
    }


@pytest.fixture
def api(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[Api]:
    publish(engine, "production", asset_definition())
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    with make_client(fresh_database_url, store.root) as client:
        yield Api(client, engine, store)


def _nothing_was_created(api: Api) -> None:
    for table in ("workflow_instance", "task_instance", "task_dependency", "task_artifact"):
        assert api.count(table) == 0, table
    assert api.count("intake_record") == 0
    assert not api.rows("SELECT 1 FROM audit_event WHERE action = 'intake.accepted'")


def _inputs(engine: Engine, task_id: UUID) -> dict[str, UUID]:
    with engine.connect() as conn:
        found = inputs_of(conn, task_id, {"source", "note"})
    assert len(found) == len({i.name for i in found}), "one artifact per slot"
    return {i.name: i.artifact_id for i in found}


@pytest.mark.parametrize("selector", [{"role": "master"}, {"asset_id": "AST-1"}])
def test_an_accepted_package_pins_its_asset_and_the_tasks_receive_it(
    api: Api, selector: dict[str, str]
) -> None:
    if "asset_id" in selector:
        with api.engine.connect() as conn:
            workflow_id = conn.execute(text("SELECT id FROM workflow_definition")).scalar_one()
        _publish_next(api.engine, workflow_id, asset_definition(selector))
    package = api.package(package__assets__0__role="master")
    response = api.submit(package)
    assert response.status_code == 201, response.text
    instance = UUID(response.json()["workflow_instance_id"])
    (asset,) = api.rows("SELECT id, sha256 FROM artifact")
    ids = task_ids(api.engine, instance)

    pinned = api.rows("SELECT task_id, name, artifact_id FROM task_artifact WHERE role = 'input'")
    assert {(r.task_id, r.name, r.artifact_id) for r in pinned} == {
        (ids["first"], "source", asset.id),
        (ids["second"], "source", asset.id),
    }
    (record,) = api.rows("SELECT assets FROM intake_record")
    assert record.assets[0]["role"] == "master" and record.assets[0]["sha256"] == SHA

    worker = FakeWorker.register(api.engine, CFG)
    with api.engine.begin() as conn:
        assert dispatch_ready(conn, CFG, now=at(1)) == 1
    assert _inputs(api.engine, ids["first"]) == {"source": asset.id}
    note = promoted_artifact(api.engine)
    worker.run(ids["first"], at(2), outputs={"note": note})
    with api.engine.begin() as conn:
        assert dispatch_ready(conn, CFG, now=at(3)) == 1
    assert _inputs(api.engine, ids["second"]) == {"source": asset.id, "note": note}


def _publish_next(engine: Engine, workflow_id: UUID, definition: dict[str, Any]) -> None:
    from ve_orchestrator.definitions import authoring

    with engine.begin() as conn:
        revision = authoring.save_draft(
            conn, workflow_id=workflow_id, payload=definition, expected_revision=None, actor=OWNER
        )
        authoring.publish_draft(
            conn,
            workflow_id=workflow_id,
            expected_revision=revision,
            actor=OWNER,
            allow_test_types=True,
        )


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({}, "intake.workflow_input_missing"),  # no asset states the role
        ({"package__assets__0__role": "other"}, "intake.workflow_input_missing"),
        ({"package__assets__0__role": "twice"}, "intake.workflow_input_ambiguous"),
        ({"package__assets__0__role": "wrong-type"}, "intake.workflow_input_invalid"),
    ],
    ids=["no-role", "other-role", "ambiguous", "wrong-type"],
)
def test_a_package_that_cannot_fill_the_inputs_is_refused_and_creates_nothing(
    api: Api, changes: dict[str, str], code: str
) -> None:
    package = api.package(**changes)
    first = package["package"]["assets"][0]
    if first.get("role") == "twice":
        first["role"] = "master"
        package["package"]["assets"].append(dict(first, asset_id="AST-2"))
    if first.get("role") == "wrong-type":
        data = b"a script"
        ref = api.client.put(
            f"/v1/assets/{__import__('hashlib').sha256(data).hexdigest()}",
            params={"artifact_type": "text.script"},
            content=data,
            headers=api.headers,
        ).json()["artifact_ref"]
        first.update(role="master", artifact_ref=ref)
    response = api.submit(package)
    assert response.status_code == 422, response.text
    assert codes(response) == [code]
    _nothing_was_created(api)
    (event,) = api.rows("SELECT * FROM audit_event WHERE action = 'intake.rejected'")
    assert event.reason_code == code


def test_a_refused_revision_can_be_sent_again_once_corrected(api: Api) -> None:
    assert api.submit(api.package()).status_code == 422
    assert api.submit(api.package(package__assets__0__role="master")).status_code == 201


def test_an_omitted_optional_asset_does_not_fill_an_input(api: Api) -> None:
    package = api.package()
    package["package"]["assets"].append(
        {
            "asset_id": "AST-2",
            "required": False,
            "role": "master",
            "artifact_ref": "not-an-engine-ref",
        }
    )
    response = api.submit(package)
    assert codes(response) == ["intake.workflow_input_missing"]
    _nothing_was_created(api)


def test_a_role_must_be_an_identifier(api: Api) -> None:
    response = api.submit(api.package(package__assets__0__role="Not A Role"))
    assert codes(response) == ["intake.contract_invalid"]


@pytest.mark.parametrize(
    "broken",
    ["artifact", "state", "provider", "sha256", "type"],
)
def test_instance_creation_rechecks_the_artifact_it_pins(engine: Engine, broken: str) -> None:
    publish(engine, "assets", asset_definition())
    artifact_id = promoted_artifact(engine, "text.script" if broken == "type" else "media.video")
    if broken == "state":
        with engine.begin() as conn:
            conn.execute(text("UPDATE artifact SET state = 'INVALID'"))
    asset = InstanceAsset(
        "AST-1",
        uuid.uuid4() if broken == "artifact" else artifact_id,
        "b" * 64 if broken == "sha256" else "a" * 64,
        "master",
    )
    provider = "other" if broken == "provider" else "test"
    with pytest.raises(UnprocessableError) as refused, engine.begin() as conn:
        create_instance(conn, "assets", actor=OWNER, assets=[asset], storage_provider=provider)
    assert refused.value.code == "workflow.instance_asset_invalid"
    assert refused.value.details == {"instance_input": "master", "selector": {"role": "master"}}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM workflow_instance")).scalar_one() == 0


def test_a_task_whose_input_has_no_source_is_held_not_dispatched(engine: Engine) -> None:
    publish(engine, "assets", asset_definition())
    asset = InstanceAsset("AST-1", promoted_artifact(engine, "media.video"), "a" * 64, "master")
    with engine.begin() as conn:
        instance = create_instance(
            conn, "assets", actor=OWNER, assets=[asset], storage_provider="test"
        )
        conn.execute(text("DELETE FROM task_artifact WHERE role = 'input'"))
    first = task_ids(engine, instance)["first"]
    FakeWorker.register(engine, CFG)
    with engine.begin() as conn:
        assert dispatch_ready(conn, CFG, now=at(1)) == 0
    held = task(engine, first)
    assert (held.state, held.state_reason_code) == ("HOLD", "input.unresolved")


def test_only_the_edge_that_carries_a_slot_supplies_it(engine: Engine) -> None:
    """Two predecessors produce ``data``; the successor reads it from one of them."""
    publish(
        engine,
        "two",
        {
            "schema_version": 1,
            "name": "two",
            "tasks": [
                echo_task("a", outputs=("data",)),
                echo_task("b", outputs=("data",)),
                echo_task("c", inputs=("data",)),
            ],
            "edges": [
                {"id": "a-c", "from": "a", "to": "c", "artifacts": [dict(SLOT, name="data")]},
                {"id": "b-c", "from": "b", "to": "c"},
            ],
        },
    )
    ids = task_ids(engine, start_instance(engine, "two"))
    worker = FakeWorker.register(engine, CFG, max_concurrency=2)
    with engine.begin() as conn:
        assert dispatch_ready(conn, CFG, now=at(1)) == 2
    from_a, from_b = promoted_artifact(engine), promoted_artifact(engine)
    worker.run(ids["a"], at(2), outputs={"data": from_a})
    worker.run(ids["b"], at(2), outputs={"data": from_b})
    with engine.begin() as conn:
        assert dispatch_ready(conn, CFG, now=at(3)) == 1
        assert [(i.name, i.artifact_id) for i in inputs_of(conn, ids["c"], {"data"})] == [
            ("data", from_a)
        ]


def test_a_version_1_definition_still_projects_and_starts_after_version_2(engine: Engine) -> None:
    definition = chain_definition(2)
    publish(engine, "old", definition)
    instance = start_instance(engine, "old")
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT i.normalized_schema_version, v.schema_version, v.id, p.content_sha256 "
                "FROM workflow_instance i "
                "JOIN workflow_definition_version v ON v.id = i.definition_version_id "
                "JOIN workflow_version_projection p ON p.definition_version_id = v.id "
                "WHERE i.id = :i"
            ),
            {"i": instance},
        ).one()
        assert check_projection(conn, row.id).ok
    assert (row.schema_version, row.normalized_schema_version) == (1, 2)
    # The rows a version 1 engine wrote are the rows version 2 expects.
    assert row.content_sha256 == project(definition).content_sha256
