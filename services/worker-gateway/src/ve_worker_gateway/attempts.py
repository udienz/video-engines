"""Attempt operations for an authenticated worker.

Every function here delegates to the fenced service layer in
``ve_orchestrator.execution.attempts``. The Gateway adds only what the transport
needs: the worker's identity, the inputs of a claimed task, and artifact handoff to the
Artifact Storage Manager.
"""

from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, select, text

from ve_artifacts import ArtifactStore, Measured, StorageError
from ve_orchestrator import artifacts, qc
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.execution import attempts as core
from ve_orchestrator.execution.inputs import task_inputs
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence.schema import artifact
from ve_worker_gateway.auth import WorkerIdentity
from ve_worker_gateway.schemas import ArtifactHandoff, InputArtifact

REASON_NOT_ACCEPTING = "worker.not_accepting"
MAX_REPORT_BYTES = 256 * 1024
# A just-promoted object must be readable at once; a store that answers slowly or briefly says
# nothing is retried before the completion is refused.
REPORT_READ_ATTEMPTS = 3
REPORT_READ_PAUSE_SECONDS = 0.1


def current_worker_state(conn: Connection, worker_id: UUID) -> str:
    return str(
        conn.execute(text("SELECT state FROM worker WHERE id = :w"), {"w": worker_id}).scalar_one()
    )


def inputs_of(conn: Connection, task_id: UUID, wanted: set[str]) -> list[InputArtifact]:
    """What this task declared as inputs: predecessor outputs and pinned instance assets."""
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
        for r in task_inputs(conn, task_id)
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


def _read_report(store: ArtifactStore, row: Any, copy: Path) -> dict[str, Any] | None:
    """The report behind one output, or ``None`` when its content cannot be read as one.

    Storage is retried: an object that was promoted a moment ago is occasionally not answered on
    the first read, and a completion refused for that reason fails the task for good with a code
    that blames the report. A store that keeps failing is reported as a storage error, so the
    attempt names the real fault instead.
    """
    last = StorageError()
    for attempt in range(REPORT_READ_ATTEMPTS):
        if attempt:
            time.sleep(REPORT_READ_PAUSE_SECONDS)
        try:
            store.fetch(row.object_key, copy, Measured(row.size_bytes, row.sha256))
            document = json.loads(copy.read_bytes())
            return document if isinstance(document, dict) else None
        except StorageError as exc:
            last = exc
        except (ValueError, RecursionError):
            return None  # the bytes are not a document: the report itself is unusable
    raise artifacts.api_error(last)


def read_reports(
    conn: Connection, store: ArtifactStore, outputs: Mapping[str, UUID]
) -> dict[UUID, dict[str, Any]]:
    """The content of the outputs that are QC reports. An unreadable one is left out."""
    rows = conn.execute(
        select(
            artifact.c.id, artifact.c.object_key, artifact.c.size_bytes, artifact.c.sha256
        ).where(
            artifact.c.id.in_(list(outputs.values())),
            artifact.c.artifact_type == qc.REPORT_TYPE,
            artifact.c.state == "PROMOTED",
        )
    ).all()
    reports: dict[UUID, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory(prefix="ve-report-") as scratch:
        for row in rows:
            if row.size_bytes > MAX_REPORT_BYTES:
                continue
            document = _read_report(store, row, Path(scratch) / str(row.id))
            if document is not None:
                reports[row.id] = document
    return reports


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


def live_task(
    conn: Connection, identity: WorkerIdentity, attempt_id: UUID, generation: int, operation: str
) -> Any:
    """The task of an attempt this worker holds right now, or the same refusal as any other call."""
    attempt, task = core.load_attempt(conn, attempt_id)
    core.require_current(
        attempt, task, worker_id=identity.worker_id, generation=generation, operation=operation
    )
    return task


def input_of(
    conn: Connection, identity: WorkerIdentity, attempt_id: UUID, generation: int, name: str
) -> InputArtifact:
    """One declared input of the task this worker holds. Anything else is not found."""
    task = live_task(conn, identity, attempt_id, generation, "input")
    declared = {slot["name"] for slot in core.task_spec(conn, task).get("inputs", [])}
    found = inputs_of(conn, task.id, {name} & declared)
    if not found:
        raise NotFoundError("No such input", code="input.not_found")
    return found[0]


def output_slot(
    conn: Connection, identity: WorkerIdentity, attempt_id: UUID, generation: int, slot: str
) -> None:
    """Refuse an upload for a slot the task does not declare, before any byte is read."""
    task = live_task(conn, identity, attempt_id, generation, "upload")
    declared = {s["name"] for s in core.task_spec(conn, task).get("outputs", [])}
    if slot not in declared:
        raise NotFoundError("No such output slot", code="output.not_found")


def next_assignment(
    conn: Connection, identity: WorkerIdentity, *, now: datetime | None = None
) -> dict[str, Any] | None:
    """The oldest attempt placed on this worker that nobody has claimed yet, as a dispatch message.

    It grants nothing: the claim still checks the assignment. A worker that is not accepting
    work is offered none.
    """
    if current_worker_state(conn, identity.worker_id) != "ONLINE":
        return None
    row = conn.execute(
        text(
            "SELECT a.id, a.task_id FROM task_attempt a "
            "JOIN task_instance t ON t.id = a.task_id AND t.current_attempt_id = a.id "
            "WHERE a.worker_id = :w AND a.state = 'DISPATCHED' AND a.lease_expires_at > :now "
            "ORDER BY a.created_at, a.id LIMIT 1"
        ),
        {"w": identity.worker_id, "now": now or utcnow()},
    ).one_or_none()
    if row is None:
        return None
    return {
        "schema_version": 1,
        "task_id": str(row.task_id),
        "attempt_id": str(row.id),
        "worker_id": str(identity.worker_id),
    }
