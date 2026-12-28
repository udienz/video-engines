"""Shared setup for execution tests: a published workflow, fake workers, artifacts, simulated time.

The fake worker calls the same service-layer functions the Worker Gateway will
call in Milestone 5, so these tests exercise the real fencing and state rules.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, insert, select, text

from ve_orchestrator.definitions import authoring
from ve_orchestrator.execution import attempts
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.instances import create_instance
from ve_persistence.audit import Actor
from ve_persistence.schema import (
    artifact,
    node,
    task_attempt,
    task_instance,
    worker,
    worker_capability,
)

OWNER = Actor("user", "owner-sub")
SLOT = {"artifact_type": "test.echo", "contract_version": 1}
T0 = datetime.now(UTC)


def at(seconds: float) -> datetime:
    """Simulated time: seconds after the start of the test."""
    return T0 + timedelta(seconds=seconds)


def settings(**overrides: Any) -> ExecutionSettings:
    return ExecutionSettings(**overrides)


def echo_task(
    task_id: str,
    *,
    inputs: tuple[str, ...] = (),
    outputs: tuple[str, ...] = (),
    resources: dict[str, Any] | None = None,
) -> dict[str, Any]:
    task: dict[str, Any] = {
        "id": task_id,
        "task_type": "test.echo",
        "task_class": "echo",
        "requires": {"capabilities": ["test.echo"]},
        "inputs": [dict(SLOT, name=n) for n in inputs],
        "outputs": [dict(SLOT, name=n) for n in outputs],
    }
    if resources:
        task["resources"] = resources
    return task


def chain_definition(length: int = 2, *, with_artifacts: bool = True) -> dict[str, Any]:
    """t0 -> t1 -> ... each passing one artifact to the next."""
    tasks, edges = [], []
    for i in range(length):
        inputs = (f"a{i - 1}",) if with_artifacts and i > 0 else ()
        outputs = (f"a{i}",) if with_artifacts and i < length - 1 else ()
        tasks.append(echo_task(f"t{i}", inputs=inputs, outputs=outputs))
        if i > 0:
            artifacts = [dict(SLOT, name=f"a{i - 1}")] if with_artifacts else []
            edges.append(
                {"id": f"e{i}", "from": f"t{i - 1}", "to": f"t{i}", "artifacts": artifacts}
            )
    return {"schema_version": 1, "name": "chain", "tasks": tasks, "edges": edges}


def publish(engine: Engine, key: str, definition: dict[str, Any]) -> UUID:
    with engine.begin() as conn:
        workflow_id = authoring.create_workflow(conn, key=key, display_name=key, actor=OWNER)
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
    return workflow_id


def start_instance(engine: Engine, key: str, priority: int = 50) -> UUID:
    with engine.begin() as conn:
        return create_instance(conn, key, actor=OWNER, priority=priority)


def task_ids(engine: Engine, instance_id: UUID) -> dict[str, UUID]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(task_instance.c.node_id, task_instance.c.id).where(
                task_instance.c.workflow_instance_id == instance_id
            )
        ).all()
    return {r.node_id: r.id for r in rows}


def task(engine: Engine, task_id: UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(task_instance).where(task_instance.c.id == task_id)).one()


def attempts_of(engine: Engine, task_id: UUID) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(task_attempt)
                .where(task_attempt.c.task_id == task_id)
                .order_by(task_attempt.c.attempt_number)
            )
        )


def workflow_state(engine: Engine, instance_id: UUID) -> str:
    with engine.connect() as conn:
        return str(
            conn.execute(
                text("SELECT state FROM workflow_instance WHERE id = :i"), {"i": instance_id}
            ).scalar_one()
        )


def ready_destination(
    engine: Engine, destination: str = "youtube", brand: str | None = None
) -> None:
    """An enabled destination with a credential on file, written directly.

    Approval needs one (docs/decisions/mvp-publishing-destinations.md). The credential here is
    a placeholder: nothing opens it, because readiness only checks that one exists.
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_destination (id, platform, brand_id, label, enabled) "
                "VALUES (:d, 'youtube', :b, :d, true) ON CONFLICT DO NOTHING"
            ),
            {"d": destination, "b": brand or destination},
        )
        conn.execute(
            text(
                "INSERT INTO credential (name, ciphertext, key_id, updated_by) "
                "VALUES (:n, :c, 'test', 'test') ON CONFLICT DO NOTHING"
            ),
            {"n": f"destination:{destination}", "c": b"x" * 40},
        )


def ready_instagram(engine: Engine, destination: str, brand: str, account: str = "ig-main") -> None:
    """An enabled Instagram destination that publishes through a connected shared account."""
    with engine.begin() as conn:
        for sql in (
            "INSERT INTO publishing_account (id, platform, label, remote_id, handle, verified_at) "
            "VALUES (:a, 'instagram', :a, '178' || length(:a), :a, now()) ON CONFLICT DO NOTHING",
            "INSERT INTO publishing_destination "
            "(id, platform, brand_id, label, enabled, account_id) "
            "VALUES (:d, 'instagram', :b, :d, true, :a) ON CONFLICT DO NOTHING",
            "INSERT INTO credential (name, ciphertext, key_id, updated_by) "
            "VALUES ('account:' || :a, :c, 'test', 'test') ON CONFLICT DO NOTHING",
        ):
            values = {"a": account, "d": destination, "b": brand, "c": b"x" * 40}
            conn.execute(text(sql), {k: v for k, v in values.items() if f":{k}" in sql})


def promoted_artifact(engine: Engine, artifact_type: str = "test.echo") -> UUID:
    with engine.begin() as conn:
        return conn.execute(
            insert(artifact)
            .values(
                artifact_type=artifact_type,
                state="PROMOTED",
                storage_provider="test",
                object_key=f"a/{uuid.uuid4()}",
                size_bytes=1,
                sha256="a" * 64,
                promoted_at=datetime.now(UTC),
            )
            .returning(artifact.c.id)
        ).scalar_one()


@dataclass
class FakeWorker:
    """A worker registered in the database, driving the real attempt operations."""

    engine: Engine
    cfg: ExecutionSettings
    id: UUID
    name: str

    @classmethod
    def register(
        cls,
        engine: Engine,
        cfg: ExecutionSettings,
        name: str = "w1",
        *,
        capabilities: tuple[str, ...] = ("test.echo",),
        max_concurrency: int = 1,
        telemetry: Mapping[str, Any] | None = None,
    ) -> FakeWorker:
        with engine.begin() as conn:
            node_id = conn.execute(
                select(node.c.id).where(node.c.name == "n1")
            ).scalar_one_or_none()
            if node_id is None:
                node_id = conn.execute(
                    insert(node).values(name="n1", state="ONLINE").returning(node.c.id)
                ).scalar_one()
            worker_id = conn.execute(
                insert(worker)
                .values(
                    node_id=node_id,
                    name=name,
                    state="ONLINE",
                    max_concurrency=max_concurrency,
                )
                .returning(worker.c.id)
            ).scalar_one()
            for cap in capabilities:
                conn.execute(
                    insert(worker_capability).values(
                        worker_id=worker_id, capability=cap, status="validated", validated_at=T0
                    )
                )
        fake = cls(engine, cfg, worker_id, name)
        fake.beat(T0, telemetry)
        return fake

    def beat(self, now: datetime, telemetry: Mapping[str, Any] | None = None) -> None:
        """Worker-level liveness and telemetry (the Gateway does this in Milestone 5)."""
        values: dict[str, Any] = {"last_heartbeat_at": now}
        values["telemetry"] = {
            "storage_ready": True,
            "cpu_cores_free": 4,
            "cpu_cores_total": 4,
            "memory_mb_free": 4096,
            "memory_mb_total": 4096,
            **(telemetry or {}),
        }
        values["telemetry_at"] = now
        with self.engine.begin() as conn:
            conn.execute(worker.update().where(worker.c.id == self.id).values(**values))

    def current_attempt(self, task_id: UUID) -> Any:
        return attempts_of(self.engine, task_id)[-1]

    def claim(self, attempt_id: UUID, now: datetime) -> attempts.ClaimResult:
        with self.engine.begin() as conn:
            return attempts.claim(conn, attempt_id, self.id, self.cfg, now=now)

    def start(self, attempt_id: UUID, generation: int, now: datetime) -> datetime:
        with self.engine.begin() as conn:
            return attempts.start(conn, attempt_id, self.id, generation, self.cfg, now=now)

    def heartbeat(
        self, attempt_id: UUID, generation: int, now: datetime
    ) -> attempts.HeartbeatResult:
        with self.engine.begin() as conn:
            return attempts.heartbeat(conn, attempt_id, self.id, generation, self.cfg, now=now)

    def progress(
        self, attempt_id: UUID, generation: int, phase: str, percent: float | None, now: datetime
    ) -> None:
        with self.engine.begin() as conn:
            attempts.report_progress(
                conn, attempt_id, self.id, generation, phase=phase, percent=percent, now=now
            )

    def complete(
        self,
        attempt_id: UUID,
        generation: int,
        now: datetime,
        outputs: Mapping[str, UUID] | None = None,
    ) -> None:
        with self.engine.begin() as conn:
            attempts.complete(conn, attempt_id, self.id, generation, outputs or {}, now=now)

    def fail(
        self,
        attempt_id: UUID,
        generation: int,
        now: datetime,
        failure_class: str = "transient",
        reason_code: str = "test.failure",
        rng: Callable[[], float] = lambda: 0.5,
    ) -> Any:
        with self.engine.begin() as conn:
            return attempts.fail(
                conn,
                attempt_id,
                self.id,
                generation,
                self.cfg,
                failure_class=failure_class,
                reason_code=reason_code,
                now=now,
                rng=rng,
            )

    def confirm_cancelled(self, attempt_id: UUID, generation: int, now: datetime) -> Any:
        with self.engine.begin() as conn:
            return attempts.confirm_cancelled(conn, attempt_id, self.id, generation, now=now)

    def run(
        self, task_id: UUID, now: datetime, *, outputs: Mapping[str, UUID] | None = None
    ) -> tuple[UUID, int]:
        """Claim, start, and complete the current attempt of a dispatched task."""
        attempt = self.current_attempt(task_id)
        claimed = self.claim(attempt.id, now)
        self.start(attempt.id, claimed.generation, now)
        self.complete(attempt.id, claimed.generation, now, outputs)
        return attempt.id, claimed.generation
