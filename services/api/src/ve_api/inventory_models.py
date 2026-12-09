"""Request and result shapes of ``POST /v1/inventory``.

The producer is never part of the body: it comes from the credential. ``extra="forbid"``
turns a ``source`` field, or any other unknown one, into a 422.
"""

from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

EditorialStatus = Literal[
    "draft",
    "in_research",
    "in_review",
    "revision_required",
    "approved",
    "approved_for_handoff",
    "on_hold",
    "rejected",
    "superseded",
]
ArtifactType = Literal["topic", "research", "concept", "treatment", "deliverable", "handoff"]

LabelKind = Literal["topic", "series", "family"]

MAX_EVENTS = 100
MAX_LABELS = 20
MAX_DETAIL_BYTES = 8 * 1024
# PostgreSQL text refuses a NUL.
Text200 = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00]+$")]
# The owner route carries the package key in its path, so the key may not contain "/".
Identifier = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^/\x00]+$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RepositoryInfo(_Strict):
    url: Text200
    path: Text200
    branch: Text200 | None = None
    commit: Text200 | None = None


class InventoryEvent(_Strict):
    event_id: Text200
    kind: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", max_length=100)]
    occurred_at: AwareDatetime
    to_status: EditorialStatus | None = None
    detail: dict[str, object] | None = None

    @field_validator("detail")
    @classmethod
    def _detail_is_small(cls, value: dict[str, object] | None) -> dict[str, object] | None:
        if value is None:
            return value
        # NaN and Infinity are not JSON, and PostgreSQL jsonb refuses a NUL in any string.
        if "\\u0000" in json.dumps(value, allow_nan=False):
            raise ValueError("detail may not contain a NUL character")
        if len(json.dumps(value, allow_nan=False, ensure_ascii=False).encode()) > MAX_DETAIL_BYTES:
            raise ValueError(f"detail is larger than {MAX_DETAIL_BYTES} bytes")
        return value


class Label(_Strict):
    kind: LabelKind
    id: Text200
    title: Annotated[str, Field(min_length=1, max_length=500, pattern=r"^[^\x00]+$")]


class RegisterRequest(_Strict):
    # Version 2 adds video_id and labels; a version 1 body that carries them is a 422.
    schema_version: Literal[1, 2]
    package_id: Identifier
    package_revision: Identifier
    # Either producer may name the stage and the Topic. Without artifact_type the stage is taken
    # from the ID prefix (TOP-, RES-, CON-, TRT-, DEL-, PH-) when the item is created.
    artifact_type: ArtifactType | None = None
    topic_id: Text200 | None = None
    # The Video the artifact belongs to; set once, like topic_id.
    video_id: Text200 | None = None
    # Readable titles for Topic, Series, and Family ids; video_editorial only.
    labels: Annotated[list[Label], Field(max_length=MAX_LABELS)] = []
    title: Annotated[str, Field(min_length=1, max_length=500, pattern=r"^[^\x00]+$")] | None = None
    repository: RepositoryInfo | None = None
    # When the producer saw the title or repository. A value older than the stored one is ignored,
    # so a replay cannot bring back an old title or commit.
    observed_at: AwareDatetime | None = None
    events: Annotated[list[InventoryEvent], Field(max_length=MAX_EVENTS)] = []

    @model_validator(mode="after")
    def _observed_at_goes_with_the_values(self) -> RegisterRequest:
        if self.schema_version == 1 and (self.video_id is not None or self.labels):
            raise ValueError("video_id and labels need schema_version 2")
        if (self.title is not None or self.repository is not None or bool(self.labels)) != (
            self.observed_at is not None
        ):
            raise ValueError(
                "observed_at is required with title, repository, or labels, and only then"
            )
        return self


class EventOutcome(BaseModel):
    event_id: str
    outcome: Literal["recorded", "late", "duplicate"]


class RegisterResult(BaseModel):
    result: Literal["created", "updated", "unchanged", "duplicate_event"]
    package_id: str
    package_revision: str
    events: list[EventOutcome]
