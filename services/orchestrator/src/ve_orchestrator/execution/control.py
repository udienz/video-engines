"""Owner operations on tasks and workflows: cancel, cancel a workflow, retry a held task.

Cancellation is a durable Orchestrator transition, not a deleted message
(cancellation decision). Work that has not started stops at once. Work that has
started becomes CANCEL_REQUESTED and ends only when the worker confirms, or when
its lease expires and the execution is fenced.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, select, update

from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.execution.attempts import fence_attempt
from ve_orchestrator.execution.states import (
    EXECUTING,
    REASON_CANCEL_OWNER,
    REASON_TIMEOUT,
    TERMINAL,
    Event,
    State,
)
from ve_orchestrator.execution.transitions import (
    lock_task,
    refresh_workflow_state,
    transition_task,
    utcnow,
)
from ve_persistence import audit
from ve_persistence.schema import task_attempt, task_instance, workflow_instance


def cancel_task(
    conn: Connection,
    task_id: UUID,
    *,
    actor: audit.Actor,
    reason: str | None = None,
    now: datetime | None = None,
    reason_code: str = REASON_CANCEL_OWNER,
) -> State:
    """Cancel a task. Idempotent: asking again changes nothing."""
    now = now or utcnow()
    task = lock_task(conn, task_id)
    state = State(task.state)
    if state in (State.CANCELLED, State.CANCEL_REQUESTED):
        return state
    if state in TERMINAL:
        raise ConflictError(
            "The task already finished",
            code="task.already_finished",
            details={"state": state.value},
        )
    if state in EXECUTING:
        transition_task(
            conn,
            task_id,
            Event.REQUEST_CANCEL,
            actor=actor,
            now=now,
            reason_code=reason_code,
            fields={"cancel_requested_at": now, "cancel_requested_by": actor.id},
            detail={"reason": reason} if reason else None,
        )
        return State.CANCEL_REQUESTED
    if state is State.DISPATCHED and task.current_attempt_id is not None:
        # Not started: the message may still arrive, but a claim will be refused.
        attempt = conn.execute(
            select(task_attempt).where(task_attempt.c.id == task.current_attempt_id)
        ).one()
        fence_attempt(conn, attempt, task, final_state="CANCELLED", now=now)
    transition_task(
        conn,
        task_id,
        Event.CANCEL,
        actor=actor,
        now=now,
        reason_code=reason_code,
        fields={"cancel_requested_at": now, "cancel_requested_by": actor.id},
        detail={"reason": reason} if reason else None,
    )
    return State.CANCELLED


def request_timeout_stop(conn: Connection, task_id: UUID, *, now: datetime) -> State:
    """The execution deadline passed: ask the worker to stop. The stop ends in HOLD, not a retry."""
    return cancel_task(
        conn,
        task_id,
        actor=audit.Actor("system", "orchestrator"),
        reason="execution deadline passed",
        now=now,
        reason_code=REASON_TIMEOUT,
    )


def cancel_workflow(
    conn: Connection,
    instance_id: UUID,
    *,
    actor: audit.Actor,
    reason: str | None = None,
    now: datetime | None = None,
) -> str:
    """Fan the cancellation out to every unfinished task; succeeded tasks and artifacts stay."""
    now = now or utcnow()
    instance = conn.execute(
        select(workflow_instance).where(workflow_instance.c.id == instance_id).with_for_update()
    ).one_or_none()
    if instance is None:
        raise NotFoundError("Workflow instance not found", code="workflow_instance.not_found")
    if instance.state in ("SUCCEEDED", "FAILED"):
        raise ConflictError(
            "The workflow already finished",
            code="workflow_instance.already_finished",
            details={"state": instance.state},
        )
    if instance.state not in ("CANCEL_REQUESTED", "CANCELLED"):
        conn.execute(
            update(workflow_instance)
            .where(workflow_instance.c.id == instance_id)
            .values(state="CANCEL_REQUESTED", updated_at=now)
        )
        audit.record(
            conn,
            actor=actor,
            action="workflow_instance.cancel_requested",
            entity_type="workflow_instance",
            entity_id=instance_id,
            before={"state": instance.state},
            after={"state": "CANCEL_REQUESTED"},
            reason=reason,
        )
    task_ids = (
        conn.execute(
            select(task_instance.c.id)
            .where(task_instance.c.workflow_instance_id == instance_id)
            .order_by(task_instance.c.id)
        )
        .scalars()
        .all()
    )
    for task_id in task_ids:
        if State(lock_task(conn, task_id).state) not in TERMINAL:
            cancel_task(conn, task_id, actor=actor, reason=reason, now=now)
    return refresh_workflow_state(conn, instance_id, actor=actor, now=now)


def retry_held_task(
    conn: Connection, task_id: UUID, *, actor: audit.Actor, reason: str, now: datetime | None = None
) -> State:
    """After the owner corrected the cause, run a held task again with a fresh retry budget."""
    now = now or utcnow()
    transition_task(
        conn,
        task_id,
        Event.RETRY_HELD,
        actor=actor,
        now=now,
        reason_code="owner.retry",
        fields={"attempt_count": 0, "ready_at": now, "next_eligible_at": None},
        detail={"reason": reason},
    )
    return State.READY
