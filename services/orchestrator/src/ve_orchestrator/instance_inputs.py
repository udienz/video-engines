"""Inputs a workflow instance brings with it: verified assets pinned to task input slots.

Design: docs/architecture/workflow-instance-assets.md. The caller passes the assets it
verified; the artifact row is checked again in the transaction that creates the instance,
and the result is pinned as ``task_artifact`` rows with the role ``input``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, select

from ve_orchestrator.errors import UnprocessableError
from ve_persistence.schema import artifact

ASSET_MISSING = "workflow.instance_asset_missing"
ASSET_AMBIGUOUS = "workflow.instance_asset_ambiguous"
ASSET_INVALID = "workflow.instance_asset_invalid"
CODES = frozenset({ASSET_MISSING, ASSET_AMBIGUOUS, ASSET_INVALID})


@dataclass(frozen=True)
class InstanceAsset:
    asset_id: str
    artifact_id: UUID
    sha256: str
    role: str | None = None
    # A master whose quality check failed may still be protected for the owner to judge.
    allow_quarantined: bool = False


def _refuse(code: str, message: str, declaration: dict[str, Any]) -> UnprocessableError:
    return UnprocessableError(
        message,
        code=code,
        details={"instance_input": declaration["id"], "selector": dict(declaration["asset"])},
    )


def resolve(
    conn: Connection,
    declarations: Sequence[dict[str, Any]],
    assets: Sequence[InstanceAsset],
    storage_provider: str | None,
) -> dict[str, UUID]:
    """The artifact for every declared instance input, or a refusal naming the declaration."""
    resolved: dict[str, UUID] = {}
    for declaration in declarations:
        ((selector, wanted),) = declaration["asset"].items()
        found = [a for a in assets if getattr(a, selector) == wanted]
        if not found:
            raise _refuse(ASSET_MISSING, "No verified asset matches", declaration)
        if len(found) > 1:
            raise _refuse(ASSET_AMBIGUOUS, "More than one asset matches", declaration)
        asset = found[0]
        row = conn.execute(
            select(artifact).where(artifact.c.id == asset.artifact_id).with_for_update(read=True)
        ).one_or_none()
        usable = ("PROMOTED", "QUARANTINED") if asset.allow_quarantined else ("PROMOTED",)
        if (
            row is None
            or row.state not in usable
            or row.storage_provider != storage_provider
            or row.sha256 != asset.sha256
            or row.artifact_type != declaration["artifact_type"]
        ):
            raise _refuse(
                ASSET_INVALID,
                "The asset is not a promoted artifact of the declared type with that content",
                declaration,
            )
        resolved[declaration["id"]] = asset.artifact_id
    return resolved
