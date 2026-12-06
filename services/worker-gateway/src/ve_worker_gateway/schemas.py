"""Request and response bodies of the Worker Gateway protocol (version 1)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

CapabilityStatus = Literal["advertised", "validated", "failed"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CapabilityReport(Body):
    """One capability and how far the worker has proven it.

    ``validated`` means the worker's own startup probe passed; ``failed`` withdraws a
    capability with a reason code. Acceleration is a capability of its own
    (for example ``ffmpeg.vaapi``), so CPU fallback never hides as hardware.
    """

    capability: str = Field(min_length=1, max_length=128)
    version: str | None = Field(default=None, max_length=64)
    status: CapabilityStatus
    reason_code: str | None = Field(default=None, max_length=128)
    details: dict[str, Any] = Field(default_factory=dict)


class RegisterRequest(Body):
    max_concurrency: int = Field(ge=1, le=64)
    runtime: dict[str, Any] = Field(default_factory=dict)
    capabilities: list[CapabilityReport] = Field(max_length=256)


class RegisterResponse(Body):
    worker_id: UUID
    node: str
    heartbeat_interval_seconds: float
    lease_seconds: float


class WorkerHeartbeat(Body):
    """Worker-level liveness and telemetry, separate from attempt heartbeats."""

    telemetry: dict[str, Any]
    capabilities: list[CapabilityReport] | None = Field(default=None, max_length=256)


class Generation(Body):
    generation: int = Field(ge=1)


class InputArtifact(Body):
    name: str
    artifact_id: UUID
    artifact_type: str
    sha256: str
    storage_provider: str
    object_key: str
    size_bytes: int | None


class ClaimResponse(Body):
    task_id: UUID
    attempt_id: UUID
    generation: int
    timeout_seconds: int
    lease_expires_at: datetime
    heartbeat_interval_seconds: float
    spec: dict[str, Any]
    inputs: list[InputArtifact]


class StartResponse(Body):
    deadline_at: datetime


class HeartbeatResponse(Body):
    lease_expires_at: datetime
    cancel_requested: bool
    cancel_grace_seconds: float


class ProgressRequest(Generation):
    phase: str = Field(min_length=1, max_length=128)
    percent: float | None = Field(default=None, ge=0, le=100)


class ArtifactHandoff(Generation):
    """An output the worker has staged under its attempt and this slot name.

    The size and hash say what the worker wrote; the Gateway verifies them before it
    publishes anything. The worker never chooses where the artifact is stored.
    """

    name: str = Field(min_length=1, max_length=63)
    artifact_type: str = Field(min_length=1, max_length=128)
    media_type: str | None = Field(default=None, max_length=128)
    size_bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    provenance: dict[str, Any] = Field(default_factory=dict)


class ArtifactResponse(Body):
    artifact_id: UUID
    state: str


class CompleteRequest(Generation):
    outputs: dict[str, UUID] = Field(default_factory=dict)


class FailRequest(Generation):
    failure_class: Literal["transient", "fatal", "unknown"]
    reason_code: str = Field(min_length=1, max_length=128)
    detail: dict[str, Any] | None = None


class StateResponse(Body):
    task_state: str


class StagedObject(Body):
    """What the Gateway received for a slot: the same size and hash the worker declared."""

    slot: str
    size_bytes: int
    sha256: str
