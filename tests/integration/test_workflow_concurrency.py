"""Races in the workflow engine (issue #26), against real PostgreSQL.

Each test holds one transaction open, starts the competing operation in a
thread, checks that it waits, then commits and checks the outcome.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any
from uuid import UUID

import pytest
from alembic import command
from sqlalchemy import Engine, func, select, text

from ve_contracts.models import ProductionRequestV1
from ve_orchestrator.definitions import authoring, projection
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.instances import create_instance
from ve_persistence.audit import Actor
from ve_persistence.db import make_engine
from ve_persistence.migrate import alembic_config
from ve_persistence.schema import audit_event, workflow_definition_version, workflow_instance

pytestmark = pytest.mark.integration

OWNER = Actor("user", "owner-sub")
WAIT = 0.5  # long enough to see that a competing transaction is blocked

DEFINITION = {
    "schema_version": 1,
    "name": "race",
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


@pytest.fixture
def engine(fresh_database_url: str) -> Iterator[Engine]:
    command.upgrade(alembic_config(fresh_database_url), "head")
    eng = make_engine(fresh_database_url)
    yield eng
    eng.dispose()


@pytest.fixture
def pool() -> Iterator[ThreadPoolExecutor]:
    with ThreadPoolExecutor(max_workers=4) as executor:
        yield executor


def workflow(engine: Engine) -> UUID:
    with engine.begin() as conn:
        return authoring.create_workflow(conn, key="race", display_name="Race", actor=OWNER)


def draft(engine: Engine, wf: UUID) -> int:
    with engine.begin() as conn:
        return authoring.save_draft(
            conn, workflow_id=wf, payload=DEFINITION, expected_revision=None, actor=OWNER
        )


def publish(engine: Engine, wf: UUID) -> UUID:
    revision = draft(engine, wf)
    with engine.begin() as conn:
        return authoring.publish_draft(
            conn, workflow_id=wf, expected_revision=revision, actor=OWNER, allow_test_types=True
        ).id


def start(engine: Engine) -> UUID:
    with engine.begin() as conn:
        return create_instance(
            conn, ProductionRequestV1(schema_version=1, workflow_key="race"), actor=OWNER
        )


def together[T](pool: ThreadPoolExecutor, *calls: Callable[[], T]) -> list[Future[T]]:
    """Start the calls at the same moment."""
    barrier = threading.Barrier(len(calls))

    def gated(call: Callable[[], T]) -> T:
        barrier.wait()
        return call()

    return [pool.submit(gated, c) for c in calls]


def outcome(future: Future[Any]) -> Any:
    try:
        return future.result(timeout=30)
    except Exception as exc:
        return exc


def test_simultaneous_publish_of_one_draft(engine: Engine, pool: ThreadPoolExecutor) -> None:
    wf = workflow(engine)
    revision = draft(engine, wf)

    def attempt() -> UUID:
        with engine.begin() as conn:
            return authoring.publish_draft(
                conn, workflow_id=wf, expected_revision=revision, actor=OWNER, allow_test_types=True
            ).id

    results = [outcome(f) for f in together(pool, attempt, attempt, attempt)]
    winners = [r for r in results if isinstance(r, UUID)]
    losers = [r for r in results if not isinstance(r, UUID)]
    assert len(winners) == 1
    assert all(isinstance(r, NotFoundError) and r.code == "draft.not_found" for r in losers)
    with engine.connect() as conn:
        assert conn.execute(
            select(workflow_definition_version.c.version_number)
        ).scalars().all() == [1]
        publishes = conn.execute(
            select(func.count())
            .select_from(audit_event)
            .where(audit_event.c.action == "workflow.publish")
        ).scalar_one()
    assert publishes == 1


def test_consecutive_publishes_get_consecutive_numbers(
    engine: Engine, pool: ThreadPoolExecutor
) -> None:
    wf = workflow(engine)
    for _ in range(3):
        publish(engine, wf)
    with engine.connect() as conn:
        numbers = (
            conn.execute(
                select(workflow_definition_version.c.version_number).order_by(
                    workflow_definition_version.c.version_number
                )
            )
            .scalars()
            .all()
        )
    assert numbers == [1, 2, 3]


def test_stale_draft_edits(engine: Engine, pool: ThreadPoolExecutor) -> None:
    wf = workflow(engine)
    draft(engine, wf)

    def edit() -> int:
        with engine.begin() as conn:
            return authoring.save_draft(
                conn, workflow_id=wf, payload=DEFINITION, expected_revision=1, actor=OWNER
            )

    results = [outcome(f) for f in together(pool, edit, edit, edit)]
    assert sorted(r for r in results if isinstance(r, int)) == [2]
    conflicts = [r for r in results if isinstance(r, ConflictError)]
    assert len(conflicts) == 2
    assert all(c.details == {"current_revision": 2} for c in conflicts)


def test_rollback_and_instance_creation_serialize(engine: Engine, pool: ThreadPoolExecutor) -> None:
    wf = workflow(engine)
    v1 = publish(engine, wf)
    v2 = publish(engine, wf)

    # Rollback first: an instance requested meanwhile waits and pins the rolled-back version.
    with engine.connect() as conn, conn.begin() as tx:
        authoring.reactivate_version(
            conn, workflow_id=wf, version_id=v1, actor=OWNER, allow_test_types=True
        )
        waiting = pool.submit(start, engine)
        time.sleep(WAIT)
        assert not waiting.done()
        tx.commit()
    first = waiting.result(timeout=30)

    # Instance first: a rollback requested meanwhile waits; the instance keeps the version it saw.
    with engine.connect() as conn, conn.begin() as tx:
        second = create_instance(
            conn, ProductionRequestV1(schema_version=1, workflow_key="race"), actor=OWNER
        )

        def roll_forward() -> bool:
            with engine.begin() as other:
                return authoring.reactivate_version(
                    other, workflow_id=wf, version_id=v2, actor=OWNER, allow_test_types=True
                )

        rollback = pool.submit(roll_forward)
        time.sleep(WAIT)
        assert not rollback.done()
        tx.commit()
    assert rollback.result(timeout=30) is True

    with engine.connect() as conn:
        pinned = dict(
            conn.execute(
                select(workflow_instance.c.id, workflow_instance.c.definition_version_id)
            ).all()
        )
    assert pinned == {first: v1, second: v1}


def test_projection_rebuild_and_instance_creation_serialize(
    engine: Engine, pool: ThreadPoolExecutor
) -> None:
    wf = workflow(engine)
    version = publish(engine, wf)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM workflow_version_edge"))  # drift

    # Rebuild first: the instance waits, then sees the repaired projection.
    with engine.connect() as conn, conn.begin() as tx:
        assert projection.rebuild_projection(conn, version, actor=OWNER).ok
        waiting = pool.submit(start, engine)
        time.sleep(WAIT)
        assert not waiting.done()
        tx.commit()
    instance_id = waiting.result(timeout=30)
    assert isinstance(instance_id, UUID)

    # Instance first: a rebuild waits until the instance's transaction ends.
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM workflow_version_edge"))
    with engine.connect() as conn, conn.begin() as tx:
        conn.execute(text("SELECT 1"))  # open the transaction
        projection.lock_version(conn, version, exclusive=False)

        def rebuild() -> bool:
            with engine.begin() as other:
                return projection.rebuild_projection(other, version, actor=OWNER).ok

        rebuilding = pool.submit(rebuild)
        time.sleep(WAIT)
        assert not rebuilding.done()
        tx.commit()
    assert rebuilding.result(timeout=30) is True
