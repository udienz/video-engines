"""Request and preset bodies. They are the contract models: one definition, no copy."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from ve_contracts.models import StudioPresetV1, StudioRequestV1

__all__ = ["RequestOutcome", "StudioPresetV1", "StudioRequestV1"]


@dataclass(frozen=True)
class RequestOutcome:
    request_id: UUID
    status: str
    video_id: str | None
    replayed: bool
    notes: tuple[str, ...] = ()
