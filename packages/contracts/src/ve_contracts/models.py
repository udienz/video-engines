"""Pydantic models for the contracts in ``ve_contracts/schemas``.

Each model mirrors one JSON Schema file and must accept and reject the same
documents; tests/contract enforces that. Models are strict (no type coercion),
forbid unknown fields, and are immutable.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]
DottedName = Annotated[
    str, Field(max_length=128, pattern=r"^[a-z][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)+$")
]
UuidText = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]
Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, populate_by_name=True)

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null(cls, data: Any) -> Any:
        # The JSON Schemas never allow null; optional fields are simply omitted.
        if isinstance(data, dict):
            nulls = sorted(str(key) for key, value in data.items() if value is None)
            if nulls:
                raise ValueError(f"null is not allowed for: {', '.join(nulls)}")
        return data


class ArtifactSlot(Contract):
    name: Identifier
    artifact_type: DottedName
    contract_version: Annotated[int, Field(ge=1)]


class Requirements(Contract):
    capabilities: list[DottedName]
    allow_cpu_fallback: bool = False


class Preferences(Contract):
    capabilities: list[DottedName] = []


class Resources(Contract):
    cpu_cores: Annotated[float, Field(gt=0)] | None = None
    memory_mb: Annotated[int, Field(ge=1)] | None = None
    scratch_mb: Annotated[int, Field(ge=0)] | None = None
    devices: list[Identifier] = []


class TaskNode(Contract):
    id: Identifier
    task_type: DottedName
    task_class: Identifier
    requires: Requirements
    prefers: Preferences = Preferences()
    resources: Resources = Resources()
    parameters: dict[str, Any] = {}
    inputs: list[ArtifactSlot] = []
    outputs: list[ArtifactSlot] = []


class Edge(Contract):
    id: Identifier
    source: Identifier = Field(alias="from")
    target: Identifier = Field(alias="to")
    artifacts: list[ArtifactSlot] = []


class WorkflowDefinitionV1(Contract):
    """Structural contract only; graph rules belong to the strict publish validator."""

    schema_version: Literal[1]
    name: Identifier
    description: Annotated[str, Field(max_length=2000)] | None = None
    tasks: Annotated[list[TaskNode], Field(min_length=1)]
    edges: list[Edge] = []


class DispatchMessageV1(Contract):
    schema_version: Literal[1]
    task_id: UuidText
    attempt_id: UuidText
    worker_id: UuidText | None = None  # routing hint for the node agent, never authority


class ArtifactRefV1(Contract):
    schema_version: Literal[1]
    artifact_id: UuidText
    artifact_type: DottedName
    sha256: Sha256Hex


class ProductionRequestV1(Contract):
    """Internal and temporary: replaced by editorial intake (decision D7, issue #24)."""

    schema_version: Literal[1]
    workflow_key: Identifier
    parameters: dict[str, Any] = {}


MODELS: dict[tuple[str, int], type[Contract]] = {
    ("workflow-definition", 1): WorkflowDefinitionV1,
    ("dispatch-message", 1): DispatchMessageV1,
    ("artifact-ref", 1): ArtifactRefV1,
    ("production-request", 1): ProductionRequestV1,
}
