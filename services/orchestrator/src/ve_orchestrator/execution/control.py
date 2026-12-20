"""Owner operations on tasks and workflows: cancellation, retry and explicit restart.

Cancellation is a durable Orchestrator transition, not a deleted message
(cancellation decision). Work that has not started stops at once. Work that has
started becomes CANCEL_REQUESTED and ends only when the worker confirms, or when
its lease expires and the execution is fenced.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, select, update

from ve_orchestrator import supersession
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution.attempts import fence_attempt
from ve_orchestrator.execution.states import (
    EXECUTING,
    REASON_CANCEL_OWNER,
    REASON_QC_REPAIR,
    REASON_TIMEOUT,
    TERMINAL,
    Event,
    State,
)
from ve_orchestrator.execution.transitions import (
    lock_task,
    refresh_workflow_state,
    reopen_successors,
    transition_task,
    utcnow,
)
from ve_persistence import audit
from ve_persistence.schema import task_attempt, task_dependency, task_instance, workflow_instance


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


def _refuse_superseded(conn: Connection, task_id: UUID) -> None:
    """A task of a superseded production never runs again: the later revision is the active one."""
    instance_id = conn.scalar(
        select(task_instance.c.workflow_instance_id).where(task_instance.c.id == task_id)
    )
    if instance_id is not None and supersession.is_superseded(conn, instance_id):
        raise ConflictError(
            "A later package revision of this Video is the active one",
            code="task.superseded_revision",
            details={"workflow_instance_id": str(instance_id)},
        )


def retry_held_task(
    conn: Connection,
    task_id: UUID,
    *,
    actor: audit.Actor,
    reason: str,
    now: datetime | None = None,
    reason_code: str = "owner.retry",
) -> State:
    """After the cause is gone, run a held task again with a fresh retry budget."""
    _refuse_superseded(conn, task_id)
    now = now or utcnow()
    transition_task(
        conn,
        task_id,
        Event.RETRY_HELD,
        actor=actor,
        now=now,
        reason_code=reason_code,
        fields={"attempt_count": 0, "ready_at": now, "next_eligible_at": None},
        detail={"reason": reason},
    )
    # A task held after a QC quarantine already succeeded once: what ran after it is no
    # longer valid, so it goes back to waiting with the task.
    reopen_successors(conn, task_id, actor=actor, now=now, reason_code=REASON_QC_REPAIR)
    return State.READY


def can_restart(state: str, reason_code: str | None, workflow: str, waiting: bool) -> bool:
    return (
        state == State.CANCELLED
        and reason_code == REASON_CANCEL_OWNER
        and workflow in ("BLOCKED", "RUNNING")
        and not waiting
    )


def restart_cancelled_task(
    conn: Connection, task_id: UUID, *, actor: audit.Actor, reason: str, now: datetime | None = None
) -> State:
    """Restart only an individually cancelled task, after all its dependencies succeeded."""
    if not reason.strip():
        raise UnprocessableError("Provide a restart reason", code="task.reason_required")
    _refuse_superseded(conn, task_id)
    # Lock the parent first, in the same order as cancel_workflow.
    workflow = conn.execute(
        select(workflow_instance.c.state)
        .join(task_instance, task_instance.c.workflow_instance_id == workflow_instance.c.id)
        .where(task_instance.c.id == task_id)
        .with_for_update(of=workflow_instance)
    ).scalar_one_or_none()
    if workflow is None:
        raise NotFoundError("Task not found", code="task.not_found")
    task = lock_task(conn, task_id)
    waiting = conn.scalar(
        select(task_dependency.c.successor_task_id)
        .where(
            task_dependency.c.successor_task_id == task_id, task_dependency.c.satisfied_at.is_(None)
        )
        .limit(1)
    )
    if not can_restart(task.state, task.state_reason_code, workflow, waiting is not None):
        raise ConflictError("Task cannot be restarted", code="task.invalid_transition")
    now = now or utcnow()
    transition_task(
        conn,
        task_id,
        Event.RESTART_CANCELLED,
        actor=actor,
        now=now,
        reason_code="owner.restart",
        fields={
            "attempt_count": 0,
            "ready_at": now,
            "next_eligible_at": None,
            "current_attempt_id": None,
            "cancel_requested_at": None,
            "cancel_requested_by": None,
            "phase": None,
            "progress_percent": None,
            "progress_updated_at": None,
        },
        detail={"reason": reason.strip()},
    )
    return State.READY
