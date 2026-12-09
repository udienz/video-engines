"""Request and result shapes of ``POST /v1/inventory``.

The producer is never part of the body: it comes from the credential. ``extra="forbid"``
turns a ``source`` field, or any other unknown one, into a 422.
"""

from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

EditorialStatus = Literal["draft", "not_ready", "ready", "rejected", "cancelled"]

MAX_EVENTS = 100
MAX_DETAIL_BYTES = 8 * 1024
Identifier = Annotated[str, Field(min_length=1, max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RepositoryInfo(_Strict):
    url: Identifier
    path: Identifier
    branch: Identifier | None = None
    commit: Identifier | None = None


class InventoryEvent(_Strict):
    event_id: Identifier
    kind: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", max_length=100)]
    occurred_at: AwareDatetime
    to_status: EditorialStatus | None = None
    detail: dict[str, object] | None = None

    @field_validator("detail")
    @classmethod
    def _detail_is_small(cls, value: dict[str, object] | None) -> dict[str, object] | None:
        if value is not None and len(json.dumps(value).encode()) > MAX_DETAIL_BYTES:
            raise ValueError(f"detail is larger than {MAX_DETAIL_BYTES} bytes")
        return value


class RegisterRequest(_Strict):
    schema_version: Literal[1]
    package_id: Identifier
    package_revision: Identifier
    title: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    repository: RepositoryInfo | None = None
    events: Annotated[list[InventoryEvent], Field(max_length=MAX_EVENTS)] = []


class EventOutcome(BaseModel):
    event_id: str
    outcome: Literal["recorded", "late", "duplicate"]


class RegisterResult(BaseModel):
    result: Literal["created", "updated", "unchanged", "duplicate_event"]
    package_id: str
    package_revision: str
    events: list[EventOutcome]
