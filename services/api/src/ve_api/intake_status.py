"""What a submitter may learn about a package it sent: one status, derived from the workflow.

The status is computed from the workflow instance, its tasks, and the owner's approval, never
stored, so it cannot drift from them. See ``docs/decisions/mvp-intake-status.md``.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel
from sqlalchemy import Connection, text

from ve_orchestrator.errors import NotFoundError

Status = Literal[
    "accepted", "in_progress", "awaiting_approval", "hold", "done", "failed", "cancelled"
]
Stage = Literal["rendering", "checking"]

_CODE = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_MESSAGES: dict[str, str] = {
    "accepted": "The package was accepted and has not started yet.",
    "in_progress": "The video is being produced.",
    "awaiting_approval": "The video passed its checks and waits for the owner's decision.",
    "hold": "Production is held until the owner resolves it.",
    "done": "The owner approved the video.",
    "failed": "Production did not finish.",
    "cancelled": "Production was cancelled.",
}


class IntakeStatus(BaseModel):
    """The ``GET /v1/intake/{package_id}/{revision}`` reply."""

    package_id: str
    package_revision: str
    status: Status
    stage: Stage | None = None
    reason_code: str | None = None
    message: str
    workflow_instance_id: UUID
    accepted_at: AwareDatetime
    updated_at: AwareDatetime
    completed_at: AwareDatetime | None = None


def _safe(code: str | None) -> str | None:
    """A reason code is an identifier; anything else is not shown."""
    return code if code and _CODE.match(code) else None


def derive(
    instance_state: str,
    instance_reason: str | None,
    tasks: list[tuple[str, str, str | None]],
    decision: str | None,
) -> tuple[Status, Stage | None, str | None]:
    """Map workflow facts to a status.

    ``tasks`` holds ``(task_class, state, reason_code)``; ``decision`` is the latest approval
    decision, or ``None`` before the owner has decided.
    """
    held = next((reason for _, state, reason in tasks if state == "HOLD"), None)
    if any(state == "HOLD" for _, state, _ in tasks):
        return "hold", None, _safe(held)
    if instance_state == "BLOCKED":
        return "hold", None, _safe(instance_reason) or "workflow.blocked"
    if instance_state == "FAILED":
        return "failed", None, _safe(instance_reason)
    if instance_state == "CANCELLED":
        return "cancelled", None, None
    if instance_state == "SUCCEEDED":
        if decision == "APPROVED":
            return "done", None, None
        if decision == "REJECTED":
            return "failed", None, "approval.rejected"
        return "awaiting_approval", None, None
    started = [(klass, state) for klass, state, _ in tasks if state not in ("PENDING", "READY")]
    if not started:
        return "accepted", None, None
    # A check that is ready means the render is done, even though READY is not "started".
    checking = any(klass == "qc" and state != "PENDING" for klass, state, _ in tasks)
    return "in_progress", "checking" if checking else "rendering", None


def read(conn: Connection, package_id: str, revision: str, credential_id: UUID) -> IntakeStatus:
    """The status of one revision, only when this credential sent it.

    Another submitter's package and a missing package give the same answer.
    """
    record = conn.execute(
        text(
            "SELECT r.workflow_instance_id AS instance_id, r.created_at AS accepted_at, "
            "i.state, i.state_reason_code, i.updated_at, i.completed_at "
            "FROM intake_record r JOIN workflow_instance i ON i.id = r.workflow_instance_id "
            "WHERE r.package_id = :p AND r.package_revision = :r "
            "AND r.submitter_credential_id = :c"
        ),
        {"p": package_id, "r": revision, "c": credential_id},
    ).one_or_none()
    if record is None:
        raise NotFoundError("No such package revision", code="intake.not_found")
    tasks = [
        (row.task_class, row.state, row.state_reason_code)
        for row in conn.execute(
            text(
                "SELECT task_class, state, state_reason_code FROM task_instance "
                "WHERE workflow_instance_id = :i"
            ),
            {"i": record.instance_id},
        )
    ]
    decision = conn.execute(
        text(
            "SELECT decision FROM approval WHERE workflow_instance_id = :i ORDER BY id DESC LIMIT 1"
        ),
        {"i": record.instance_id},
    ).scalar()
    status, stage, reason = derive(record.state, record.state_reason_code, tasks, decision)
    updated: datetime = record.updated_at
    latest = conn.execute(
        text(
            "SELECT max(greatest(state_changed_at, progress_updated_at)) FROM task_instance "
            "WHERE workflow_instance_id = :i"
        ),
        {"i": record.instance_id},
    ).scalar()
    if latest is not None and latest > updated:
        updated = latest
    return IntakeStatus(
        package_id=package_id,
        package_revision=revision,
        status=status,
        stage=stage,
        reason_code=reason,
        message=_MESSAGES[status],
        workflow_instance_id=record.instance_id,
        accepted_at=record.accepted_at,
        updated_at=updated,
        completed_at=record.completed_at,
    )
