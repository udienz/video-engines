"""Attempt operations for an authenticated worker.

Every function here delegates to the fenced service layer in
``ve_orchestrator.execution.attempts``. The Gateway adds only what the transport
needs: the worker's identity, the inputs of a claimed task, and artifact handoff to the
Artifact Storage Manager.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, select, text

from ve_artifacts import ArtifactStore, Measured, StorageError, StorageUnavailableError
from ve_orchestrator import artifacts, qc
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.execution import attempts as core
from ve_orchestrator.execution.inputs import task_inputs
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_persistence.schema import artifact
from ve_worker_gateway.auth import WorkerIdentity
from ve_worker_gateway.schemas import ArtifactHandoff, InputArtifact

REASON_NOT_ACCEPTING = "worker.not_accepting"
MAX_REPORT_BYTES = 256 * 1024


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
            copy = Path(scratch) / str(row.id)
            try:
                store.fetch(row.object_key, copy, Measured(row.size_bytes, row.sha256))
                document = json.loads(copy.read_bytes())
            except StorageUnavailableError as exc:
                raise artifacts.api_error(exc) from None  # the worker retries the result
            except (StorageError, ValueError, RecursionError):
                continue
            if isinstance(document, dict):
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
