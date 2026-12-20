"""One active production per Video: the latest accepted package revision wins.

A Video's package can be sent again as a newer revision (``1.2`` after ``1.1``). The engine
produces each accepted revision, but only the newest one may be reviewed, approved and
published; the earlier productions stay in the history with their artifacts and audits. A
superseded production is not a failure, a rejection or an owner cancellation: it has its own
columns (``superseded_at`` and ``superseded_by_instance_id``) and keeps its workflow state.

The order is the domain's own: a higher video revision first (intake refuses a lower one), then a
higher package sequence, then the later acceptance. Every read derives the same answer, so a
database that predates these columns still shows one production per Video; ``supersede_earlier``
persists the marker and stops the obsolete work that has not finished.

``stale_sql`` is the read-side predicate; ``is_superseded`` the same answer for one row.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text, update

from ve_persistence import audit
from ve_persistence.schema import workflow_instance

REASON_SUPERSEDED = "superseded.latest_revision"

# The video revision, then the package sequence ("1.2"), then the acceptance order.
_ORDER = """
    vp.video_revision DESC,
    CASE WHEN split_part(ir.package_revision, '.', 2) ~ '^[0-9]+$'
         THEN split_part(ir.package_revision, '.', 2)::int ELSE 0 END DESC,
    ir.created_at DESC,
    ir.id DESC
"""

_VIDEO_OF = f"""
SELECT vp.video_id, ir.id AS intake_id
FROM intake_record ir
JOIN video_package vp
  ON vp.package_id = ir.package_id AND vp.package_revision = ir.package_revision
WHERE ir.workflow_instance_id = :instance
ORDER BY {_ORDER}
LIMIT 1
"""  # noqa: S608 - fixed fragments only

_LATEST_OF_VIDEO = f"""
SELECT ir.id AS intake_id, ir.workflow_instance_id, ir.package_revision
FROM intake_record ir
JOIN video_package vp
  ON vp.package_id = ir.package_id AND vp.package_revision = ir.package_revision
WHERE vp.video_id = :video_id
ORDER BY {_ORDER}
LIMIT 1
"""  # noqa: S608 - fixed fragments only


def latest_of_video(conn: Connection, video_id: str) -> Any | None:
    """The accepted revision of ``video_id`` that is active now, or None before any intake."""
    return conn.execute(text(_LATEST_OF_VIDEO), {"video_id": video_id}).one_or_none()


def video_of_instance(conn: Connection, instance_id: UUID) -> Any | None:
    """The Video an instance produces, when it came from intake v2 (or an aliased legacy ID)."""
    return conn.execute(text(_VIDEO_OF), {"instance": instance_id}).one_or_none()


def is_superseded(conn: Connection, instance_id: UUID) -> bool:
    """True when a later accepted revision of the same Video is the active one."""
    mine = video_of_instance(conn, instance_id)
    if mine is None:
        return False
    latest = latest_of_video(conn, mine.video_id)
    return latest is not None and latest.intake_id != mine.intake_id


def stale_sql(instance: str = "i", record: str = "r") -> str:
    """SQL predicate: this instance was superseded by a later accepted revision of its Video.

    Reads the same order as ``latest_of_video``, so a row is stale exactly when it is not the
    latest accepted revision of its Video. The marker alone is not enough: a database that
    predates the marker still shows one production per Video.
    """
    return (
        f"({instance}.superseded_at IS NOT NULL OR EXISTS (\n"  # noqa: S608
        "  SELECT 1 FROM intake_record later\n"
        "  JOIN video_package lvp ON lvp.package_id = later.package_id\n"
        "    AND lvp.package_revision = later.package_revision\n"
        f"  JOIN intake_record {record}2 ON {record}2.id = {record}.id\n"
        "  JOIN video_package mvp ON mvp.package_id = "
        f"{record}2.package_id\n"
        f"    AND mvp.package_revision = {record}2.package_revision\n"
        "  WHERE lvp.video_id = mvp.video_id\n"
        "  AND (lvp.video_revision, CASE WHEN split_part(later.package_revision, '.', 2) "
        "~ '^[0-9]+$' THEN split_part(later.package_revision, '.', 2)::int ELSE 0 END,\n"
        "       later.created_at, later.id)\n"
        "    > (mvp.video_revision, CASE WHEN split_part("
        f"{record}2.package_revision, '.', 2) ~ '^[0-9]+$'\n"
        f"       THEN split_part({record}2.package_revision, '.', 2)::int ELSE 0 END,\n"
        f"       {record}2.created_at, {record}2.id)))"
    )


def supersede_earlier(
    conn: Connection,
    video_id: str,
    keep_instance_id: UUID,
    *,
    actor: audit.Actor,
    now: datetime | None = None,
) -> list[UUID]:
    """Mark the other productions of this Video superseded and stop the ones still running.

    Idempotent: an instance already carrying the marker is skipped, and the newest acceptance is
    always the keeper. Succeeded and finished instances keep their state and artifacts; only
    unfinished work is cancelled, through the same transitions an owner cancellation uses.
    """
    from ve_orchestrator.execution.control import cancel_workflow
    from ve_orchestrator.execution.transitions import utcnow

    now = now or utcnow()
    rows = conn.execute(
        text(
            "SELECT i.id, i.state FROM workflow_instance i "
            "JOIN intake_record ir ON ir.workflow_instance_id = i.id "
            "JOIN video_package vp ON vp.package_id = ir.package_id "
            "AND vp.package_revision = ir.package_revision "
            "WHERE vp.video_id = :video_id AND i.id <> :keep "
            "AND i.superseded_at IS NULL ORDER BY i.created_at, i.id"
        ),
        {"video_id": video_id, "keep": keep_instance_id},
    ).all()
    superseded: list[UUID] = []
    for row in rows:
        if row.state not in ("SUCCEEDED", "FAILED", "CANCELLED"):
            cancel_workflow(
                conn,
                row.id,
                actor=actor,
                reason="A later package revision of this Video is the active one",
                now=now,
            )
        conn.execute(
            update(workflow_instance)
            .where(workflow_instance.c.id == row.id)
            .values(superseded_at=now, superseded_by_instance_id=keep_instance_id, updated_at=now)
        )
        audit.record(
            conn,
            actor=actor,
            action="workflow_instance.superseded",
            entity_type="workflow_instance",
            entity_id=row.id,
            before={"state": row.state},
            after={"superseded_by": str(keep_instance_id)},
            reason_code=REASON_SUPERSEDED,
            reason="A later package revision of this Video is the active one",
        )
        superseded.append(row.id)
    return superseded
