"""Workflow engine against real PostgreSQL: drafts, publish, rollback, projections, instances."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest
from alembic import command
from sqlalchemy import Engine, func, select, text

from ve_contracts.models import ProductionRequestV1
from ve_orchestrator.definitions import authoring, projection
from ve_orchestrator.errors import (
    ConflictError,
    NotFoundError,
    UnavailableError,
    UnprocessableError,
)
from ve_orchestrator.instances import create_instance, derive_workflow_state
from ve_persistence.audit import Actor
from ve_persistence.db import make_engine
from ve_persistence.migrate import alembic_config
from ve_persistence.schema import (
    audit_event,
    task_dependency,
    task_instance,
    workflow_definition,
    workflow_definition_version,
    workflow_draft,
    workflow_instance,
    workflow_version_node,
)

pytestmark = pytest.mark.integration

OWNER = Actor("user", "owner-sub")
SLOT = {"artifact_type": "test.echo", "contract_version": 1}


def echo(
    task_id: str, inputs: tuple[str, ...] = (), outputs: tuple[str, ...] = ("out",)
) -> dict[str, Any]:
    return {
        "id": task_id,
        "task_type": "test.echo",
        "task_class": "echo",
        "requires": {"capabilities": ["test.echo"]},
        "inputs": [dict(SLOT, name=n) for n in inputs],
        "outputs": [dict(SLOT, name=n) for n in outputs],
    }


def definition(name: str = "demo") -> dict[str, Any]:
    """a -> b, a -> c, b -> d, c -> d."""
    return {
        "schema_version": 1,
        "name": name,
        "tasks": [
            echo("a", outputs=("x",)),
            echo("b", inputs=("x",), outputs=("y",)),
            echo("c", inputs=("x",), outputs=("z",)),
            echo("d", inputs=("y", "z")),
        ],
        "edges": [
            {"id": "a-b", "from": "a", "to": "b", "artifacts": [dict(SLOT, name="x")]},
            {"id": "a-c", "from": "a", "to": "c", "artifacts": [dict(SLOT, name="x")]},
            {"id": "b-d", "from": "b", "to": "d", "artifacts": [dict(SLOT, name="y")]},
            {"id": "c-d", "from": "c", "to": "d", "artifacts": [dict(SLOT, name="z")]},
        ],
    }


@pytest.fixture
def engine(fresh_database_url: str) -> Iterator[Engine]:
    command.upgrade(alembic_config(fresh_database_url), "head")
    eng = make_engine(fresh_database_url)
    yield eng
    eng.dispose()


def new_workflow(engine: Engine, key: str = "demo") -> UUID:
    with engine.begin() as conn:
        return authoring.create_workflow(conn, key=key, display_name=key.title(), actor=OWNER)


def publish(
    engine: Engine, workflow_id: UUID, payload: dict[str, Any]
) -> authoring.PublishedVersion:
    with engine.begin() as conn:
        current = conn.execute(
            select(workflow_draft.c.revision).where(workflow_draft.c.workflow_id == workflow_id)
        ).scalar_one_or_none()
        revision = authoring.save_draft(
            conn, workflow_id=workflow_id, payload=payload, expected_revision=current, actor=OWNER
        )
    with engine.begin() as conn:
        return authoring.publish_draft(
            conn,
            workflow_id=workflow_id,
            expected_revision=revision,
            actor=OWNER,
            allow_test_types=True,
        )


def start(engine: Engine, key: str = "demo") -> UUID:
    with engine.begin() as conn:
        return create_instance(
            conn, ProductionRequestV1(schema_version=1, workflow_key=key), actor=OWNER
        )


def count(engine: Engine, table: Any, *where: Any) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(table).where(*where)).scalar_one())


# --- drafts -----------------------------------------------------------------


def test_draft_revisions_reject_stale_updates(engine: Engine) -> None:
    wf = new_workflow(engine)
    with engine.begin() as conn:
        assert (
            authoring.save_draft(
                conn, workflow_id=wf, payload=definition(), expected_revision=None, actor=OWNER
            )
            == 1
        )
    with engine.begin() as conn:
        assert (
            authoring.save_draft(
                conn, workflow_id=wf, payload=definition(), expected_revision=1, actor=OWNER
            )
            == 2
        )
    with pytest.raises(ConflictError) as stale, engine.begin() as conn:
        authoring.save_draft(
            conn, workflow_id=wf, payload=definition(), expected_revision=1, actor=OWNER
        )
    assert stale.value.code == "draft.revision_conflict"
    assert stale.value.details == {"current_revision": 2}
    with pytest.raises(ConflictError), engine.begin() as conn:
        authoring.save_draft(
            conn, workflow_id=wf, payload=definition(), expected_revision=None, actor=OWNER
        )


def test_draft_needs_existing_workflow_and_schema_version(engine: Engine) -> None:
    wf = new_workflow(engine)
    with pytest.raises(UnprocessableError) as no_version, engine.begin() as conn:
        authoring.save_draft(
            conn, workflow_id=wf, payload={"name": "x"}, expected_revision=None, actor=OWNER
        )
    assert no_version.value.code == "definition.schema_version_missing"
    with pytest.raises(NotFoundError) as missing, engine.begin() as conn:
        authoring.save_draft(
            conn, workflow_id=wf, payload=definition(), expected_revision=3, actor=OWNER
        )
    assert missing.value.code == "draft.not_found"


def test_validate_draft_on_demand_returns_paths(engine: Engine) -> None:
    wf = new_workflow(engine)
    bad = definition()
    bad["edges"].append({"id": "d-a", "from": "d", "to": "a"})
    with engine.begin() as conn:
        authoring.save_draft(conn, workflow_id=wf, payload=bad, expected_revision=None, actor=OWNER)
        issues = authoring.validate_draft(conn, workflow_id=wf, allow_test_types=True)
    assert [(i.code, i.path) for i in issues] == [("graph.cycle", "edges")]


# --- publish ----------------------------------------------------------------


def test_publish_creates_version_projection_audit_and_pointer_together(engine: Engine) -> None:
    wf = new_workflow(engine)
    published = publish(engine, wf, definition())
    assert published.version_number == 1
    with engine.connect() as conn:
        assert (
            conn.execute(
                select(workflow_definition.c.active_version_id).where(
                    workflow_definition.c.id == wf
                )
            ).scalar_one()
            == published.id
        )
        assert projection.check_projection(conn, published.id).ok
    assert (
        count(
            engine,
            workflow_version_node,
            workflow_version_node.c.definition_version_id == published.id,
        )
        == 4
    )
    assert (
        count(engine, workflow_draft) == 0
    )  # the draft is consumed; the next edit starts a new one
    assert count(engine, audit_event, audit_event.c.action == "workflow.publish") == 1
    assert publish(engine, wf, definition()).version_number == 2


def test_invalid_publish_changes_nothing(engine: Engine) -> None:
    wf = new_workflow(engine)
    first = publish(engine, wf, definition())
    bad = definition()
    bad["tasks"][0]["task_type"] = "render.remotion"
    with engine.begin() as conn:
        revision = authoring.save_draft(
            conn, workflow_id=wf, payload=bad, expected_revision=None, actor=OWNER
        )
    with pytest.raises(UnprocessableError) as caught, engine.begin() as conn:
        authoring.publish_draft(
            conn, workflow_id=wf, expected_revision=revision, actor=OWNER, allow_test_types=True
        )
    assert caught.value.code == "definition.invalid"
    assert caught.value.details["issues"][0]["code"] == "task.unknown_type"
    assert caught.value.details["issues"][0]["path"] == "tasks[0].task_type"
    assert count(engine, workflow_definition_version) == 1
    with engine.connect() as conn:
        assert (
            conn.execute(select(workflow_definition.c.active_version_id)).scalar_one() == first.id
        )
    assert count(engine, workflow_draft) == 1  # the draft stays for correction
    assert count(engine, audit_event, audit_event.c.action == "workflow.publish") == 1


def test_test_only_task_types_are_refused_by_default(engine: Engine) -> None:
    wf = new_workflow(engine)
    with engine.begin() as conn:
        revision = authoring.save_draft(
            conn, workflow_id=wf, payload=definition(), expected_revision=None, actor=OWNER
        )
    with pytest.raises(UnprocessableError) as caught, engine.begin() as conn:
        authoring.publish_draft(conn, workflow_id=wf, expected_revision=revision, actor=OWNER)
    assert {i["code"] for i in caught.value.details["issues"]} == {"task.test_type_not_allowed"}


# --- rollback ---------------------------------------------------------------


def test_rollback_reactivates_an_older_version_without_touching_instances(engine: Engine) -> None:
    wf = new_workflow(engine)
    v1 = publish(engine, wf, definition())
    v2 = publish(engine, wf, definition())
    on_v2 = start(engine)
    with engine.begin() as conn:
        assert authoring.reactivate_version(
            conn,
            workflow_id=wf,
            version_id=v1.id,
            actor=OWNER,
            reason="v2 misbehaves",
            allow_test_types=True,
        )
    with engine.begin() as conn:  # already active: no change, no audit
        assert not authoring.reactivate_version(
            conn, workflow_id=wf, version_id=v1.id, actor=OWNER, allow_test_types=True
        )
    on_v1 = start(engine)
    with engine.connect() as conn:
        pinned = dict(
            conn.execute(
                select(workflow_instance.c.id, workflow_instance.c.definition_version_id)
            ).all()
        )
        event = conn.execute(
            select(audit_event).where(audit_event.c.action == "workflow.reactivate")
        ).one()
    assert pinned == {on_v2: v2.id, on_v1: v1.id}
    assert event.reason == "v2 misbehaves"
    assert event.before == {"active_version_id": str(v2.id)}


def test_rollback_refuses_a_version_with_a_broken_projection(engine: Engine) -> None:
    wf = new_workflow(engine)
    v1 = publish(engine, wf, definition())
    publish(engine, wf, definition())
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM workflow_version_projection WHERE definition_version_id = :v"),
            {"v": v1.id},
        )
    with pytest.raises(UnprocessableError) as caught, engine.begin() as conn:
        authoring.reactivate_version(
            conn, workflow_id=wf, version_id=v1.id, actor=OWNER, allow_test_types=True
        )
    assert caught.value.code == "rollback.not_eligible"
    assert caught.value.details == {"reason_code": "projection.missing"}


def test_rollback_refuses_a_version_that_fails_current_validation(engine: Engine) -> None:
    wf = new_workflow(engine)
    v1 = publish(engine, wf, definition())
    publish(engine, wf, definition())
    with pytest.raises(UnprocessableError) as caught, engine.begin() as conn:
        # Test-only task types are not allowed outside tests, so v1 is not eligible there.
        authoring.reactivate_version(conn, workflow_id=wf, version_id=v1.id, actor=OWNER)
    assert caught.value.details["reason_code"] == "version.invalid"


# --- instances --------------------------------------------------------------


def test_instance_materializes_tasks_and_all_of_dependencies(engine: Engine) -> None:
    wf = new_workflow(engine)
    v1 = publish(engine, wf, definition())
    instance_id = start(engine)
    with engine.connect() as conn:
        inst = conn.execute(
            select(workflow_instance).where(workflow_instance.c.id == instance_id)
        ).one()
        tasks = {r.node_id: r for r in conn.execute(select(task_instance)).all()}
        deps = conn.execute(select(task_dependency)).all()
    assert inst.definition_version_id == v1.id
    assert len(inst.chain_fingerprint) == 64 and inst.normalized_schema_version == 1
    assert inst.state == "RUNNING"
    assert {n: t.state for n, t in tasks.items()} == {
        "a": "READY",
        "b": "PENDING",
        "c": "PENDING",
        "d": "PENDING",
    }
    assert tasks["a"].ready_at is not None and tasks["b"].ready_at is None
    by_id = {t.id: n for n, t in tasks.items()}
    assert sorted((by_id[d.predecessor_task_id], by_id[d.successor_task_id]) for d in deps) == [
        ("a", "b"),
        ("a", "c"),
        ("b", "d"),
        ("c", "d"),
    ]
    join = [d for d in deps if by_id[d.successor_task_id] == "d"]
    assert sorted(a["name"] for d in join for a in d.required_artifacts) == ["y", "z"]


def test_instance_needs_a_published_workflow(engine: Engine) -> None:
    with pytest.raises(NotFoundError):
        start(engine, "missing")
    new_workflow(engine, "empty")
    with pytest.raises(UnavailableError) as caught:
        start(engine, "empty")
    assert caught.value.code == "workflow.no_active_version"


# --- projection drift -------------------------------------------------------


def test_drift_blocks_new_instances_until_rebuild(engine: Engine) -> None:
    wf = new_workflow(engine)
    v1 = publish(engine, wf, definition())
    existing = start(engine)  # tasks now reference the projection's nodes
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM workflow_version_edge WHERE edge_id = 'c-d'"))
        assert projection.check_projection(conn, v1.id).reason_code == "projection.count_mismatch"
    with pytest.raises(UnavailableError) as blocked:
        start(engine)
    assert blocked.value.details == {"reason_code": "projection.count_mismatch"}

    with engine.begin() as conn:
        assert projection.rebuild_projection(conn, v1.id, actor=OWNER).ok
    with engine.begin() as conn:  # idempotent: nothing to do, no second audit event
        assert projection.rebuild_projection(conn, v1.id, actor=OWNER).ok
    assert count(engine, audit_event, audit_event.c.action == "projection.rebuild") == 1
    assert start(engine) != existing
    assert count(engine, task_instance, task_instance.c.workflow_instance_id == existing) == 4


def test_interrupted_rebuild_leaves_the_previous_rows(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    wf = new_workflow(engine)
    v1 = publish(engine, wf, definition())
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM workflow_version_edge WHERE edge_id = 'a-b'"))

    def crash(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("power cut")

    monkeypatch.setattr(projection, "write_projection", crash)
    with pytest.raises(RuntimeError), engine.begin() as conn:
        projection.rebuild_projection(conn, v1.id, actor=OWNER)
    assert count(engine, workflow_version_node) == 4  # the delete was rolled back
    monkeypatch.undo()
    with engine.begin() as conn:
        assert projection.rebuild_projection(conn, v1.id, actor=OWNER).ok


def test_failed_rebuild_keeps_the_definition_blocked(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    wf = new_workflow(engine)
    v1 = publish(engine, wf, definition())
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM workflow_version_projection"))
    from ve_orchestrator.definitions import upgrade

    broken = upgrade.UpgradeRegistry(
        (), current=2, validate=lambda p: None
    )  # v1 now lacks a step to v2
    monkeypatch.setattr(projection, "REGISTRY", broken)
    with pytest.raises(UnavailableError) as caught, engine.begin() as conn:
        projection.rebuild_projection(conn, v1.id, actor=OWNER)
    assert caught.value.code == "projection.rebuild_failed"
    assert caught.value.details == {"reason_code": "definition.upgrade_step_missing"}
    with engine.connect() as conn:
        assert (
            projection.check_projection(conn, v1.id).reason_code
            == "definition.upgrade_step_missing"
        )


# --- aggregate state --------------------------------------------------------


@pytest.mark.parametrize(
    ("states", "cancel", "expected"),
    [
        (["SUCCEEDED", "SUCCEEDED"], False, "SUCCEEDED"),
        (["SUCCEEDED", "READY"], False, "RUNNING"),
        (["FAILED", "RUNNING"], False, "RUNNING"),
        (["FAILED", "RETRY_WAIT"], False, "RUNNING"),
        (["FAILED", "PENDING"], False, "FAILED"),
        (["HOLD", "PENDING"], False, "FAILED"),
        (["HOLD", "RUNNING"], False, "RUNNING"),
        (["HOLD", "SUCCEEDED"], False, "FAILED"),
        (["CANCELLED", "PENDING"], False, "BLOCKED"),
        (["SUCCEEDED", "RUNNING"], True, "CANCEL_REQUESTED"),
        (["SUCCEEDED", "CANCELLED"], True, "CANCELLED"),
        (["SUCCEEDED", "HOLD"], True, "CANCEL_REQUESTED"),
    ],
)
def test_derive_workflow_state(states: list[str], cancel: bool, expected: str) -> None:
    assert derive_workflow_state(states, cancel_requested=cancel) == expected


def test_definition_payload_is_stored_unchanged(engine: Engine) -> None:
    wf = new_workflow(engine)
    original = definition()
    v1 = publish(engine, wf, copy.deepcopy(original))
    with engine.connect() as conn:
        stored = conn.execute(
            select(workflow_definition_version.c.payload).where(
                workflow_definition_version.c.id == v1.id
            )
        ).scalar_one()
    assert stored == original
