"""Accept QC reports: bind each one to the artifact it checked and the attempt that wrote it.

A report is accepted only as part of the result of the task that produced it, and only when
its subject is one of that task's inputs with the same content. Contract: ``qc-report`` v1.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Connection, insert

from ve_contracts.models import QcReportV1
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.execution.inputs import task_inputs
from ve_persistence import audit
from ve_persistence.schema import qc_result

REPORT_TYPE = "qc.report"
REPORT_INVALID = "result.report_invalid"


def _refuse(message: str, slot: str) -> UnprocessableError:
    return UnprocessableError(message, code=REPORT_INVALID, details={"slot": slot})


def record_report(
    conn: Connection,
    *,
    task_id: UUID,
    attempt_id: UUID,
    slot: str,
    report_artifact_id: UUID,
    document: Mapping[str, Any] | None,
    actor: audit.Actor,
) -> QcReportV1:
    if document is None:
        raise _refuse("The report cannot be read", slot)
    try:
        report = QcReportV1.model_validate(dict(document))
    except ValidationError:
        raise _refuse("The report does not satisfy the qc-report contract", slot) from None
    subject = UUID(report.subject.artifact_id)
    if not any(
        i.id == subject and i.sha256 == report.subject.sha256 for i in task_inputs(conn, task_id)
    ):
        raise _refuse("The report is about something other than an input of this task", slot)
    conn.execute(
        insert(qc_result).values(
            task_id=task_id,
            attempt_id=attempt_id,
            report_artifact_id=report_artifact_id,
            subject_artifact_id=subject,
            checker=report.checker,
            checker_version=report.checker_version,
            verdict=report.verdict,
            findings=[f.model_dump(exclude_none=True) for f in report.findings],
        )
    )
    audit.record(
        conn,
        actor=actor,
        action="qc.recorded",
        entity_type="artifact",
        entity_id=subject,
        after={
            "checker": report.checker,
            "checker_version": report.checker_version,
            "verdict": report.verdict,
            "report_artifact_id": str(report_artifact_id),
        },
    )
    return report
