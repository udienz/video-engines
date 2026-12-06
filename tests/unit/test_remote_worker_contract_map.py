"""The job and worker contract of a remote render worker is the existing schema and protocol.

`docs/architecture/remote-render-worker.md` lists, field by field, where each part of a render
job lives. This test fails when one of those fields disappears or changes name, so the document
cannot drift from the code and a remote worker cannot lose a field it relies on.
"""

from __future__ import annotations

import pytest

from ve_contracts.models import DispatchMessageV1
from ve_persistence import schema
from ve_worker_gateway.schemas import (
    ArtifactHandoff,
    ClaimResponse,
    CompleteRequest,
    FailRequest,
    InputArtifact,
    ProgressRequest,
    RegisterRequest,
)

COLUMNS = {
    "worker": ["id", "node_id", "name", "state", "runtime", "last_heartbeat_at", "telemetry"],
    "worker_capability": ["worker_id", "capability", "capability_version", "status", "details"],
    "worker_credential": ["worker_id", "token_sha256", "revoked_at"],
    "task_instance": [
        "id",
        "state",
        "generation",
        "attempt_count",
        "ready_at",
        "state_changed_at",
        "phase",
        "progress_percent",
        "timeout_seconds",
        "workflow_instance_id",
    ],
    "task_attempt": [
        "id",
        "task_id",
        "attempt_number",
        "generation",
        "state",
        "worker_id",
        "lease_expires_at",
        "last_heartbeat_at",
        "claimed_at",
        "started_at",
        "deadline_at",
        "finished_at",
        "failure_class",
        "failure_reason_code",
        "failure_detail",
    ],
    "dispatch_outbox": ["attempt_id", "message", "queue", "published_at"],
}

MESSAGE_FIELDS = {
    ClaimResponse: ["task_id", "attempt_id", "generation", "timeout_seconds", "spec", "inputs"],
    InputArtifact: ["name", "artifact_id", "sha256", "object_key", "size_bytes"],
    ArtifactHandoff: ["generation", "name", "artifact_type", "size_bytes", "sha256", "provenance"],
    CompleteRequest: ["generation", "outputs"],
    FailRequest: ["generation", "failure_class", "reason_code", "detail"],
    ProgressRequest: ["generation", "phase", "percent"],
    RegisterRequest: ["max_concurrency", "runtime", "capabilities"],
}


@pytest.mark.parametrize("table", COLUMNS)
def test_documented_columns_exist(table: str) -> None:
    present = {column.name for column in schema.metadata.tables[table].columns}
    assert set(COLUMNS[table]) <= present


@pytest.mark.parametrize("model", MESSAGE_FIELDS, ids=lambda m: m.__name__)
def test_documented_message_fields_exist(model: type) -> None:
    assert set(MESSAGE_FIELDS[model]) <= set(model.model_fields)


def test_the_lifecycle_has_the_documented_states() -> None:
    walk = ["READY", "DISPATCHED", "CLAIMED", "RUNNING", "SUCCEEDED"]
    assert set(walk) <= set(schema.TASK_STATES)
    assert {"RETRY_WAIT", "HOLD", "FAILED", "CANCELLED"} <= set(schema.TASK_STATES)
    assert "UPLOADING" not in schema.TASK_STATES  # uploading is a progress phase, not a state
    assert {"SUCCEEDED", "FAILED", "CANCELLED"} <= set(schema.ATTEMPT_STATES)


def test_a_pull_assignment_is_a_dispatch_message() -> None:
    """The pull route returns the existing dispatch-message contract, not a new document."""
    body = {
        "schema_version": 1,
        "task_id": "00000000-0000-4000-8000-000000000001",
        "attempt_id": "00000000-0000-4000-8000-000000000002",
        "worker_id": "00000000-0000-4000-8000-000000000003",
    }
    assert DispatchMessageV1.model_validate(body).worker_id == body["worker_id"]
