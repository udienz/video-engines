"""What a failed quality check does next (decisions D15 and D30).

A report that passes, or that only fails ``info`` and ``warning`` checks, changes nothing
here: the findings stay recorded and the video may go on.

A failed ``failure`` check is a repairable defect. The task that produced the checked
artifact runs again, at most ``qc_repair_limit`` times per workflow instance, and the
tasks downstream of it go back to waiting so the check runs again on the new artifact.

A ``failure`` that only concerns the video or audio codec is not repaired by rendering again:
the protection step re-encodes the master and its own check judges the copy.

A failed ``critical`` check, or a repair budget that is spent, quarantines the artifact and
holds its producer for a person. The artifact row and its report are kept: the evidence is
what the person acts on, and publication is refused for anything that is not promoted.
Other workflows are untouched — a quarantine stops one production, not the queue.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection, delete, func, select, update

from ve_contracts.models import QcReportV1
from ve_orchestrator import protection_rules
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.execution.states import (
    REASON_QC_QUARANTINE,
    REASON_QC_REPAIR,
    Event,
    State,
)
from ve_orchestrator.execution.transitions import (
    lock_task,
    reopen_successors,
    transition_task,
)
from ve_persistence import audit
from ve_persistence.schema import artifact, audit_event, task_artifact, task_attempt, task_instance

QUARANTINED = "QUARANTINED"
REPAIR_ACTION = "qc.repair_requested"
QUARANTINE_ACTION = "artifact.quarantined"

Action = Literal["none", "repair", "quarantine", "transcode"]

# Codec findings that the protection step corrects: it re-encodes every master to H.264 video and
# AAC audio and checks the copy with the production's own limits. A master that fails only these
# is not rendered again.
TRANSCODE_RULES = frozenset({"media.video_codec", "media.audio_codec"})
TRANSCODE_ACTION = "qc.transcode_deferred"


@dataclass(frozen=True)
class Outcome:
    action: Action
    artifact_id: UUID
    task_id: UUID | None = None
    rules: list[str] = field(default_factory=list)
    repairs: int = 0


def _failed(report: QcReportV1, severity: str) -> list[str]:
    return [f.rule for f in report.findings if not f.passed and f.severity == severity]


def repairs_used(conn: Connection, instance_id: UUID) -> int:
    """How many times this production already sent a producer back for repair."""
    return int(
        conn.scalar(
            select(func.count())
            .select_from(audit_event)
            .where(
                audit_event.c.action == REPAIR_ACTION,
                audit_event.c.entity_type == "workflow_instance",
                audit_event.c.entity_id == str(instance_id),
            )
        )
        or 0
    )


def _producing_task(conn: Connection, artifact_id: UUID) -> UUID | None:
    return conn.scalar(
        select(task_attempt.c.task_id)
        .join(artifact, artifact.c.produced_by_attempt_id == task_attempt.c.id)
        .where(artifact.c.id == artifact_id)
    )


def _drop_outputs(conn: Connection, task_id: UUID) -> None:
    """Forget the task's output links: the next execution writes them again.

    The artifact rows stay. A quarantined artifact keeps its report and its bytes; only
    the link that a successor resolves as its input is replaced, and (task_id, role, name)
    is unique, so the new execution needs the row gone.
    """
    conn.execute(
        delete(task_artifact).where(
            task_artifact.c.task_id == task_id, task_artifact.c.role == "output"
        )
    )


def _quarantine(
    conn: Connection,
    *,
    report: QcReportV1,
    reason: str,
    rules: list[str],
    producer: UUID | None,
    actor: audit.Actor,
    now: datetime,
) -> None:
    subject = UUID(report.subject.artifact_id)
    row = conn.execute(
        select(artifact.c.state, artifact.c.artifact_type).where(artifact.c.id == subject)
    ).one_or_none()
    if row is not None and row.state == "PROMOTED":
        conn.execute(update(artifact).where(artifact.c.id == subject).values(state=QUARANTINED))
    if producer is not None:
        _drop_outputs(conn, producer)
        held = lock_task(conn, producer)
        if held.state == State.SUCCEEDED:
            transition_task(
                conn,
                producer,
                Event.QUARANTINE,
                actor=actor,
                now=now,
                reason_code=REASON_QC_QUARANTINE,
                detail={"reason": reason, "rules": rules, "artifact_id": str(subject)},
            )
    audit.record(
        conn,
        actor=actor,
        action=QUARANTINE_ACTION,
        entity_type="artifact",
        entity_id=subject,
        after={
            "state": QUARANTINED,
            "checker": report.checker,
            "rules": rules,
            "reason": reason,
            "producing_task_id": None if producer is None else str(producer),
        },
        reason_code=REASON_QC_QUARANTINE,
    )


def _repair(
    conn: Connection,
    *,
    report: QcReportV1,
    rules: list[str],
    producer: UUID,
    repairs: int,
    actor: audit.Actor,
    now: datetime,
) -> None:
    subject = UUID(report.subject.artifact_id)
    held = lock_task(conn, producer)
    if held.state != State.SUCCEEDED:
        raise ConflictError(
            "The producer of the checked artifact is not in a state that can run again",
            code="qc.repair_unavailable",
            details={"task_state": str(held.state)},
        )
    _drop_outputs(conn, producer)
    instance_id = held.workflow_instance_id
    audit.record(
        conn,
        actor=actor,
        action=REPAIR_ACTION,
        entity_type="workflow_instance",
        entity_id=instance_id,
        after={
            "artifact_id": str(subject),
            "producing_task_id": str(producer),
            "rules": rules,
            "repair": repairs + 1,
        },
        reason_code=REASON_QC_REPAIR,
    )
    transition_task(
        conn,
        producer,
        Event.REPAIR,
        actor=actor,
        now=now,
        reason_code=REASON_QC_REPAIR,
        fields={
            "attempt_count": 0,
            "ready_at": now,
            "next_eligible_at": None,
            "phase": None,
            "progress_percent": None,
        },
        detail={"rules": rules},
    )
    if not reopen_successors(conn, producer, actor=actor, now=now, reason_code=REASON_QC_REPAIR):
        raise ConflictError(
            "A task after the producer is still executing",
            code="qc.repair_blocked",
            details={"producing_task_id": str(producer)},
        )


def apply(
    conn: Connection,
    *,
    report: QcReportV1,
    settings: ExecutionSettings,
    actor: audit.Actor,
    now: datetime,
) -> Outcome:
    """Act on one accepted report. The report itself is already recorded."""
    subject = UUID(report.subject.artifact_id)
    if report.verdict == "PASS":
        return Outcome("none", subject)
    critical = _failed(report, "critical")
    repairable = _failed(report, "failure")
    if not critical and not repairable:  # a PASS/Fail pair the contract already refuses
        return Outcome("none", subject)
    producer = _producing_task(conn, subject)
    instance_id = (
        None
        if producer is None
        else conn.scalar(
            select(task_instance.c.workflow_instance_id).where(task_instance.c.id == producer)
        )
    )
    repairs = 0 if instance_id is None else repairs_used(conn, instance_id)
    if critical:
        _quarantine(
            conn,
            report=report,
            reason="a critical check failed: the artifact cannot be used",
            rules=critical,
            producer=producer,
            actor=actor,
            now=now,
        )
        return Outcome("quarantine", subject, producer, critical, repairs)
    if producer is None:
        _quarantine(
            conn,
            report=report,
            reason="no task produced the checked artifact, so nothing can repair it",
            rules=repairable,
            producer=None,
            actor=actor,
            now=now,
        )
        return Outcome("quarantine", subject, None, repairable, repairs)
    if set(repairable) <= TRANSCODE_RULES and protection_rules.enabled():
        audit.record(
            conn,
            actor=actor,
            action=TRANSCODE_ACTION,
            entity_type="artifact",
            entity_id=subject,
            after={"rules": repairable, "producing_task_id": str(producer)},
            reason_code="qc.transcode_deferred",
        )
        return Outcome("transcode", subject, producer, repairable, repairs)
    if repairs >= settings.qc_repair_limit:
        _quarantine(
            conn,
            report=report,
            reason=f"the repair budget ({settings.qc_repair_limit}) is spent",
            rules=repairable,
            producer=producer,
            actor=actor,
            now=now,
        )
        return Outcome("quarantine", subject, producer, repairable, repairs)
    _repair(
        conn,
        report=report,
        rules=repairable,
        producer=producer,
        repairs=repairs,
        actor=actor,
        now=now,
    )
    return Outcome("repair", subject, producer, repairable, repairs + 1)
