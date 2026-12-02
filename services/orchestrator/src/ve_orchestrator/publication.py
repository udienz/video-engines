"""The approval gate: a person decides, and only then is an artifact handed to a destination.

Design: docs/architecture/qc-and-approval.md. This module is the only writer of ``approval``
and ``publication``; database triggers refuse a handoff without a governing approval even if
some other code tries. QC passing is necessary and never sufficient.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, insert, select, text

from ve_orchestrator import destinations
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_persistence import audit
from ve_persistence.schema import (
    approval,
    artifact,
    intake_record,
    publication,
    qc_result,
    task_attempt,
    task_instance,
    workflow_instance,
)

Decision = Literal["APPROVED", "REJECTED"]


@dataclass(frozen=True)
class Handoff:
    publication_id: UUID
    approval_id: int
    created: bool


def _require_person(actor: audit.Actor) -> None:
    if actor.type != "user":
        raise ConflictError("Only a person can approve or publish", code="approval.requires_owner")


def _lock(conn: Connection, artifact_id: UUID, destination: str) -> None:
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"publication:{artifact_id}:{destination}"},
    )


def reviewable(conn: Connection, artifact_id: UUID) -> Any:
    """The promoted output of a workflow that succeeded, with the instance that made it."""
    row = conn.execute(
        select(
            artifact.c.state,
            artifact.c.sha256,
            workflow_instance.c.id.label("instance_id"),
            workflow_instance.c.state.label("instance_state"),
        )
        .select_from(artifact)
        .join(task_attempt, task_attempt.c.id == artifact.c.produced_by_attempt_id)
        .join(task_instance, task_instance.c.id == task_attempt.c.task_id)
        .join(workflow_instance, workflow_instance.c.id == task_instance.c.workflow_instance_id)
        .where(artifact.c.id == artifact_id)
    ).one_or_none()
    if row is None:
        raise NotFoundError("No task output with this ID", code="artifact.not_found")
    if row.state != "PROMOTED" or row.instance_state != "SUCCEEDED":
        raise ConflictError(
            "Only an output of a workflow that succeeded can be reviewed",
            code="approval.not_reviewable",
            details={"artifact_state": row.state, "workflow_state": row.instance_state},
        )
    return row


def passing_qc(conn: Connection, artifact_id: UUID, instance_id: UUID) -> list[int]:
    """Every QC result of the artifact must pass, and its own production must have checked it.

    A later pass never hides a failure: two checks may share a checker and apply other rules.
    """
    results = conn.execute(
        select(
            qc_result.c.id,
            qc_result.c.checker,
            qc_result.c.verdict,
            task_instance.c.workflow_instance_id,
        )
        .join(task_instance, task_instance.c.id == qc_result.c.task_id)
        .where(qc_result.c.subject_artifact_id == artifact_id)
        .order_by(qc_result.c.id)
    ).all()
    if not any(r.workflow_instance_id == instance_id for r in results):
        raise ConflictError("No QC result for this artifact", code="approval.qc_missing")
    failed = sorted({r.checker for r in results if r.verdict != "PASS"})
    if failed:
        raise ConflictError(
            "QC did not pass", code="approval.qc_failed", details={"checkers": failed}
        )
    return [int(r.id) for r in results]


def _require_brand(
    conn: Connection, instance_id: UUID, destination: destinations.Destination
) -> None:
    """A package from editorial names its brand, and the destination must serve that brand.

    A production that did not come from an intake has no package, so there is nothing to
    compare. A package without ``brand_id`` has no destination: nothing falls back to a default.
    """
    package = conn.execute(
        select(intake_record.c.package).where(intake_record.c.workflow_instance_id == instance_id)
    ).scalar_one_or_none()
    if package is None:
        return
    brand = package.get("brand_id")
    if brand is None:
        raise ConflictError(
            "The package does not name its brand, so it has no destination",
            code="destination.brand_unknown",
            details={"destination": destination.id},
        )
    if brand != destination.brand_id:
        raise ConflictError(
            "The destination serves another brand than the package",
            code="destination.brand_mismatch",
            details={
                "destination": destination.id,
                "package_brand": brand,
                "destination_brand": destination.brand_id,
            },
        )


def _published(conn: Connection, artifact_id: UUID, destination: str) -> Any:
    return conn.execute(
        select(publication).where(
            publication.c.artifact_id == artifact_id, publication.c.destination == destination
        )
    ).one_or_none()


def _governing(conn: Connection, artifact_id: UUID, destination: str) -> Any:
    return conn.execute(
        select(approval)
        .where(approval.c.artifact_id == artifact_id, approval.c.destination == destination)
        .order_by(approval.c.id.desc())
        .limit(1)
    ).one_or_none()


def decide(
    conn: Connection,
    *,
    artifact_id: UUID,
    destination: str,
    decision: Decision,
    actor: audit.Actor,
    reason: str | None = None,
) -> int:
    """Record the owner's decision. An approval needs passing QC and a ready destination."""
    _require_person(actor)
    _lock(conn, artifact_id, destination)
    target = reviewable(conn, artifact_id)
    if _published(conn, artifact_id, destination) is not None:
        raise ConflictError(
            "The artifact was already handed off to this destination",
            code="approval.already_handed_off",
        )
    if decision == "APPROVED":
        # Before the owner approves, the destination must exist, be enabled, and hold a credential.
        ready = destinations.require_ready(conn, destination)
        _require_brand(conn, target.instance_id, ready)
    evidence = passing_qc(conn, artifact_id, target.instance_id) if decision == "APPROVED" else []
    previous = _governing(conn, artifact_id, destination)
    approval_id: int = conn.execute(
        insert(approval)
        .values(
            workflow_instance_id=target.instance_id,
            artifact_id=artifact_id,
            artifact_sha256=target.sha256,
            destination=destination,
            decision=decision,
            decided_by=actor.id,
            reason=reason,
            qc_result_ids=evidence,
        )
        .returning(approval.c.id)
    ).scalar_one()
    audit.record(
        conn,
        actor=actor,
        action="approval.decided",
        entity_type="artifact",
        entity_id=artifact_id,
        before={"decision": previous.decision} if previous is not None else None,
        after={
            "approval_id": approval_id,
            "decision": decision,
            "destination": destination,
            "sha256": target.sha256,
            "qc_result_ids": evidence,
        },
        reason=reason,
    )
    return approval_id


def hand_off(
    conn: Connection, *, artifact_id: UUID, destination: str, actor: audit.Actor
) -> Handoff:
    """Hand an approved artifact to a destination. Repeating it returns the first handoff."""
    _require_person(actor)
    _lock(conn, artifact_id, destination)
    done = _published(conn, artifact_id, destination)
    if done is not None:
        return Handoff(done.id, done.approval_id, created=False)
    governing = _governing(conn, artifact_id, destination)
    if governing is None or governing.decision != "APPROVED":
        raise ConflictError(
            "The artifact is not approved for this destination", code="publication.not_approved"
        )
    target = reviewable(conn, artifact_id)
    # A failing check recorded after the approval withdraws its ground.
    passing_qc(conn, artifact_id, target.instance_id)
    publication_id: UUID = conn.execute(
        insert(publication)
        .values(
            approval_id=governing.id,
            artifact_id=artifact_id,
            destination=destination,
            created_by=actor.id,
        )
        .returning(publication.c.id)
    ).scalar_one()
    audit.record(
        conn,
        actor=actor,
        action="publication.handoff",
        entity_type="artifact",
        entity_id=artifact_id,
        after={
            "publication_id": str(publication_id),
            "approval_id": governing.id,
            "destination": destination,
        },
    )
    return Handoff(publication_id, governing.id, created=True)
