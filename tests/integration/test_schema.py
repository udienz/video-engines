"""Database constraints and triggers of the initial migration, against real PostgreSQL."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from alembic import command
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from ve_contracts.canonical import sha256_hex
from ve_persistence import readiness
from ve_persistence.db import make_engine
from ve_persistence.migrate import alembic_config, code_head
from ve_shared.health import run_checks

pytestmark = pytest.mark.integration

DEFINITION = {
    "schema_version": 1,
    "name": "demo",
    "tasks": [
        {
            "id": "a",
            "task_type": "test.echo",
            "task_class": "echo",
            "requires": {"capabilities": []},
        },
        {
            "id": "b",
            "task_type": "test.echo",
            "task_class": "echo",
            "requires": {"capabilities": []},
        },
    ],
    "edges": [{"id": "a-b", "from": "a", "to": "b"}],
}
FINGERPRINT = "0" * 64


@pytest.fixture
def migrated_url(fresh_database_url: str) -> str:
    command.upgrade(alembic_config(fresh_database_url), "head")
    return fresh_database_url


@pytest.fixture
def conn(migrated_url: str) -> Iterator[Connection]:
    engine = make_engine(migrated_url)
    with engine.connect() as connection:
        yield connection
    engine.dispose()


def insert(conn: Connection, table: str, **values: Any) -> Any:
    columns = ", ".join(values)
    params = ", ".join(f":{k}" for k in values)
    row = conn.execute(
        text(f"INSERT INTO {table} ({columns}) VALUES ({params}) RETURNING *"),
        {k: json.dumps(v) if isinstance(v, dict | list) else v for k, v in values.items()},
    )
    conn.commit()
    return row.one()


def expect_violation(conn: Connection, sql: str, message: str = "", **params: Any) -> None:
    with pytest.raises((IntegrityError, DBAPIError)) as caught:
        conn.execute(text(sql), params)
    conn.rollback()
    assert message in str(caught.value)


def published_version(conn: Connection, number: int = 1) -> tuple[Any, Any]:
    workflow = conn.execute(
        text("SELECT * FROM workflow_definition WHERE key = 'demo'")
    ).one_or_none()
    if workflow is None:
        workflow = insert(
            conn, "workflow_definition", key="demo", display_name="Demo", owner_subject="sub-1"
        )
    version = insert(
        conn,
        "workflow_definition_version",
        workflow_id=workflow.id,
        version_number=number,
        schema_version=1,
        payload=DEFINITION,
        payload_sha256=sha256_hex(DEFINITION),
        validator_version="test",
        published_by="sub-1",
    )
    for node_id in ("a", "b"):
        insert(
            conn,
            "workflow_version_node",
            definition_version_id=version.id,
            node_id=node_id,
            task_type="test.echo",
            task_class="echo",
            spec={},
        )
    return workflow, version


def instance(conn: Connection, workflow: Any, version: Any) -> Any:
    return insert(
        conn,
        "workflow_instance",
        workflow_id=workflow.id,
        definition_version_id=version.id,
        normalized_schema_version=1,
        chain_fingerprint=FINGERPRINT,
        created_by="sub-1",
    )


def test_migrations_build_a_clean_database_without_drift(migrated_url: str) -> None:
    config = alembic_config(migrated_url)
    command.check(config)  # raises when schema.py and the migrations differ
    command.upgrade(config, "head")  # running again is a no-op
    engine = make_engine(migrated_url)
    with engine.connect() as connection:
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
            == code_head()
        )
    engine.dispose()


def test_published_version_is_immutable_and_retained(conn: Connection) -> None:
    _, version = published_version(conn)
    expect_violation(
        conn,
        "UPDATE workflow_definition_version SET payload = '{}'::jsonb WHERE id = :id",
        "ve.version_immutable",
        id=version.id,
    )
    expect_violation(
        conn,
        "DELETE FROM workflow_definition_version WHERE id = :id",
        "ve.version_immutable",
        id=version.id,
    )
    expect_violation(conn, "TRUNCATE workflow_definition_version CASCADE", "ve.version_immutable")


def test_version_numbers_are_unique_per_workflow(conn: Connection) -> None:
    published_version(conn, 1)
    with pytest.raises(IntegrityError):
        published_version(conn, 1)
    conn.rollback()


def test_audit_is_append_only(conn: Connection) -> None:
    event = insert(
        conn,
        "audit_event",
        actor_type="user",
        actor_id="sub-1",
        action="workflow.publish",
        entity_type="workflow_definition_version",
        entity_id="x",
    )
    expect_violation(
        conn,
        "UPDATE audit_event SET reason = 'x' WHERE id = :id",
        "ve.audit_append_only",
        id=event.id,
    )
    expect_violation(
        conn, "DELETE FROM audit_event WHERE id = :id", "ve.audit_append_only", id=event.id
    )
    expect_violation(conn, "TRUNCATE audit_event", "ve.audit_append_only")


def test_projections_and_normalizations_are_rebuilt_not_edited(conn: Connection) -> None:
    _, version = published_version(conn)
    expect_violation(
        conn,
        "UPDATE workflow_version_node SET task_class = 'x' WHERE definition_version_id = :id",
        "ve.derived_immutable",
        id=version.id,
    )
    normalized = insert(
        conn,
        "workflow_definition_normalization",
        definition_version_id=version.id,
        target_schema_version=1,
        chain_fingerprint=FINGERPRINT,
        source_payload_sha256=sha256_hex(DEFINITION),
        normalized_payload=DEFINITION,
        normalized_sha256=sha256_hex(DEFINITION),
    )
    expect_violation(
        conn,
        "UPDATE workflow_definition_normalization SET target_schema_version = 2 WHERE id = :id",
        "ve.derived_immutable",
        id=normalized.id,
    )
    conn.execute(
        text("DELETE FROM workflow_definition_normalization WHERE id = :id"), {"id": normalized.id}
    )
    conn.execute(
        text("DELETE FROM workflow_version_node WHERE definition_version_id = :id"),
        {"id": version.id},
    )
    conn.commit()


def test_edges_must_join_existing_distinct_nodes(conn: Connection) -> None:
    _, version = published_version(conn)
    sql = (
        "INSERT INTO workflow_version_edge (definition_version_id, edge_id, source_node_id, target_node_id) "
        "VALUES (:id, :edge, :src, :dst)"
    )
    expect_violation(conn, sql, "no_self_loop", id=version.id, edge="e1", src="a", dst="a")
    expect_violation(
        conn, sql, "fk_workflow_version_edge", id=version.id, edge="e2", src="a", dst="zzz"
    )
    conn.execute(text(sql), {"id": version.id, "edge": "e3", "src": "a", "dst": "b"})
    conn.commit()


def test_instance_stays_pinned_to_its_version(conn: Connection) -> None:
    workflow, v1 = published_version(conn, 1)
    _, v2 = published_version(conn, 2)
    row = instance(conn, workflow, v1)
    expect_violation(
        conn,
        "UPDATE workflow_instance SET definition_version_id = :v2 WHERE id = :id",
        "ve.instance_pinned",
        v2=v2.id,
        id=row.id,
    )
    conn.execute(
        text("UPDATE workflow_instance SET state = 'RUNNING' WHERE id = :id"), {"id": row.id}
    )
    conn.commit()


def test_task_must_use_its_instance_version_and_a_known_node(conn: Connection) -> None:
    workflow, v1 = published_version(conn, 1)
    _, v2 = published_version(conn, 2)
    row = instance(conn, workflow, v1)
    sql = (
        "INSERT INTO task_instance (workflow_instance_id, definition_version_id, node_id, task_class) "
        "VALUES (:wi, :dv, :node, 'echo')"
    )
    expect_violation(conn, sql, "fk_task_instance", wi=row.id, dv=v2.id, node="a")
    expect_violation(conn, sql, "fk_task_instance", wi=row.id, dv=v1.id, node="missing")
    conn.execute(text(sql), {"wi": row.id, "dv": v1.id, "node": "a"})
    conn.commit()
    expect_violation(
        conn,
        "UPDATE task_instance SET state = 'PAUSED' WHERE workflow_instance_id = :wi",
        "ck_task_instance_state_valid",
        wi=row.id,
    )
    expect_violation(
        conn,
        "UPDATE task_instance SET progress_percent = 101 WHERE workflow_instance_id = :wi",
        "ck_task_instance_progress_range",
        wi=row.id,
    )


def test_one_draft_per_workflow(conn: Connection) -> None:
    workflow, _ = published_version(conn)
    values = {
        "workflow_id": workflow.id,
        "schema_version": 1,
        "payload": DEFINITION,
        "updated_by": "sub-1",
    }
    insert(conn, "workflow_draft", **values)
    with pytest.raises(IntegrityError):
        insert(conn, "workflow_draft", **values)
    conn.rollback()


@pytest.mark.parametrize(
    "key", ["/mnt/nas/master.mp4", "renders/../etc/passwd", "C:\\renders\\x.mp4", ".."]
)
def test_artifact_object_key_cannot_be_a_host_path(conn: Connection, key: str) -> None:
    expect_violation(
        conn,
        "INSERT INTO artifact (artifact_type, storage_provider, object_key) VALUES ('video.master', 'nas', :key)",
        "ck_artifact_object_key_not_a_path",
        key=key,
    )


def test_validated_artifact_needs_integrity_data(conn: Connection) -> None:
    sql = (
        "INSERT INTO artifact (artifact_type, storage_provider, object_key, state, sha256, size_bytes) "
        "VALUES ('video.master', 'nas', :key, 'VALIDATED', :sha, :size)"
    )
    expect_violation(
        conn, sql, "ck_artifact_validated_has_integrity", key="a/1", sha=None, size=None
    )
    conn.execute(text(sql), {"key": "a/2", "sha": "f" * 64, "size": 10})
    conn.commit()


def test_one_outbox_entry_per_attempt(conn: Connection) -> None:
    workflow, v1 = published_version(conn)
    row = instance(conn, workflow, v1)
    task = insert(
        conn,
        "task_instance",
        workflow_instance_id=row.id,
        definition_version_id=v1.id,
        node_id="a",
        task_class="echo",
    )
    attempt = insert(conn, "task_attempt", task_id=task.id, attempt_number=1, generation=1)
    message = {"schema_version": 1, "task_id": str(task.id), "attempt_id": str(attempt.id)}
    insert(conn, "dispatch_outbox", task_id=task.id, attempt_id=attempt.id, message=message)
    with pytest.raises(IntegrityError):
        insert(conn, "dispatch_outbox", task_id=task.id, attempt_id=attempt.id, message=message)
    conn.rollback()
    with pytest.raises(IntegrityError):
        insert(conn, "task_attempt", task_id=task.id, attempt_number=2, generation=1)
    conn.rollback()


async def test_schema_readiness_check(
    fresh_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    (missing,) = await run_checks([readiness.schema_check(fresh_database_url, 2.0)], 3.0)
    assert missing.reason_code == readiness.SCHEMA_MISSING

    command.upgrade(alembic_config(fresh_database_url), "head")
    (ok,) = await run_checks([readiness.schema_check(fresh_database_url, 2.0)], 3.0)
    assert ok.ok

    monkeypatch.setattr(readiness, "code_head", lambda: "9999")
    (outdated,) = await run_checks([readiness.schema_check(fresh_database_url, 2.0)], 3.0)
    assert outdated.reason_code == readiness.SCHEMA_OUTDATED

    monkeypatch.undo()
    engine = make_engine(fresh_database_url)
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE alembic_version SET version_num = :v"), {"v": uuid.uuid4().hex[:8]}
        )
    engine.dispose()
    (ahead,) = await run_checks([readiness.schema_check(fresh_database_url, 2.0)], 3.0)
    assert ahead.reason_code == readiness.SCHEMA_AHEAD
