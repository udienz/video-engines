"""Attempt operations for an authenticated worker.

Every function here delegates to the fenced service layer in
``ve_orchestrator.execution.attempts``. The Gateway adds only what the transport
needs: the worker's identity, the inputs of a claimed task, and artifact handoff to the
Artifact Storage Manager.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from ve_artifacts import ArtifactStore, Measured
from ve_orchestrator import artifacts
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.execution import attempts as core
from ve_orchestrator.execution.settings import ExecutionSettings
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
    engine: Engine,
    store: ArtifactStore,
    settings: StorageSettings,
    identity: WorkerIdentity,
    attempt_id: UUID,
    body: ArtifactHandoff,
) -> UUID:
    """Promote an output the worker staged. Repeating the same handoff returns the same artifact."""
    return artifacts.hand_off_output(
        engine,
        store,
        settings,
        attempt_id=attempt_id,
        worker_id=identity.worker_id,
        generation=body.generation,
        output=artifacts.OutputClaim(
            slot=body.name,
            artifact_type=body.artifact_type,
            expected=Measured(body.size_bytes, body.sha256),
            media_type=body.media_type,
            provenance=body.provenance,
        ),
    )
