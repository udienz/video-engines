"""Attempt operations for an authenticated worker.

Every function here delegates to the fenced service layer in
``ve_orchestrator.execution.attempts``. The Gateway adds only what the transport
needs: the worker's identity, the inputs of a claimed task, and artifact handoff.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, insert, select, text

from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.execution import attempts as core
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.schema import artifact
from ve_worker_gateway.auth import WorkerIdentity
from ve_worker_gateway.schemas import ArtifactHandoff, InputArtifact

REASON_NOT_ACCEPTING = "worker.not_accepting"


def current_worker_state(conn: Connection, worker_id: UUID) -> str:
    return str(
        conn.execute(text("SELECT state FROM worker WHERE id = :w"), {"w": worker_id}).scalar_one()
    )


def inputs_of(conn: Connection, task_id: UUID, wanted: set[str]) -> list[InputArtifact]:
    """Outputs of the predecessors that this task declared as inputs."""
    rows = conn.execute(
        text(
            "SELECT ta.name, a.id, a.artifact_type, a.sha256, a.storage_provider, a.object_key, "
            "a.size_bytes FROM task_dependency d "
            "JOIN task_artifact ta ON ta.task_id = d.predecessor_task_id AND ta.role = 'output' "
            "JOIN artifact a ON a.id = ta.artifact_id "
            "WHERE d.successor_task_id = :t ORDER BY ta.name"
        ),
        {"t": task_id},
    ).all()
    return [
        InputArtifact(
            name=r.name,
            artifact_id=r.id,
            artifact_type=r.artifact_type,
            sha256=r.sha256,
            storage_provider=r.storage_provider,
            object_key=r.object_key,
            size_bytes=r.size_bytes,
        )
        for r in rows
        if r.name in wanted
    ]


def claim(
    conn: Connection,
    identity: WorkerIdentity,
    attempt_id: UUID,
    settings: ExecutionSettings,
    *,
    now: datetime | None = None,
) -> tuple[core.ClaimResult, list[InputArtifact]]:
    """A queue message alone grants nothing: the attempt must be assigned to this worker."""
    if current_worker_state(conn, identity.worker_id) != "ONLINE":
        raise ConflictError(
            "This worker is not accepting new work",
            code=REASON_NOT_ACCEPTING,
            details={"attempt_id": str(attempt_id)},
        )
    result = core.claim(conn, attempt_id, identity.worker_id, settings, now=now)
    wanted = {slot["name"] for slot in result.spec.get("inputs", [])}
    return result, inputs_of(conn, result.task_id, wanted)


def hand_off_artifact(
    conn: Connection,
    identity: WorkerIdentity,
    attempt_id: UUID,
    body: ArtifactHandoff,
    *,
    now: datetime | None = None,
) -> tuple[UUID, str]:
    """Register an output the worker wrote. Repeating the same handoff returns the same artifact.

    ``durable`` is the worker's statement that the object is already in durable storage; only then
    is the artifact PROMOTED and able to satisfy a dependency. Milestone 6 replaces that statement
    with promotion and verification by the Artifact Storage Manager.
    """
    now = now or utcnow()
    attempt, task = core.load_attempt(conn, attempt_id)
    core.require_current(
        attempt,
        task,
        worker_id=identity.worker_id,
        generation=body.generation,
        operation="artifact",
        states=("RUNNING",),
    )
    slots = {s["name"]: s for s in core.task_spec(conn, task).get("outputs", [])}
    slot = slots.get(body.name)
    if slot is None or slot["artifact_type"] != body.artifact_type:
        raise UnprocessableError(
            f"Output {body.name!r} is not declared with type {body.artifact_type!r}",
            code="artifact.not_declared",
            details={"slot": body.name},
        )
    existing = conn.execute(
        select(
            artifact.c.id,
            artifact.c.state,
            artifact.c.sha256,
            artifact.c.produced_by_attempt_id,
        ).where(
            artifact.c.storage_provider == body.storage_provider,
            artifact.c.object_key == body.object_key,
        )
    ).one_or_none()
    if existing is not None:
        if existing.produced_by_attempt_id != attempt_id or existing.sha256 != body.sha256:
            raise ConflictError(
                "That object key already holds a different artifact",
                code="artifact.conflict",
                details={"object_key": body.object_key},
            )
        return existing.id, str(existing.state)
    state = "PROMOTED" if body.durable else "VALIDATED"
    artifact_id = conn.execute(
        insert(artifact)
        .values(
            artifact_type=body.artifact_type,
            media_type=body.media_type,
            state=state,
            storage_provider=body.storage_provider,
            object_key=body.object_key,
            size_bytes=body.size_bytes,
            sha256=body.sha256,
            produced_by_attempt_id=attempt_id,
            provenance=body.provenance,
            promoted_at=now if body.durable else None,
        )
        .returning(artifact.c.id)
    ).scalar_one()
    audit.record(
        conn,
        actor=core.worker_actor(identity.worker_id),
        action="artifact.handed_off",
        entity_type="artifact",
        entity_id=artifact_id,
        after={"state": state, "slot": body.name, "attempt_id": str(attempt_id)},
    )
    return artifact_id, state
