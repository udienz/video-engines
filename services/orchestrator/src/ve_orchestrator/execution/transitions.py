"""The only place a task changes state.

``transition_task`` checks the transition table, writes the new state, records
an audit event, and then applies the consequences in the same transaction:

- SUCCEEDED marks the dependencies it satisfies and readies successors whose
  predecessors have all succeeded;
- HOLD writes a notification;
- every transition refreshes the workflow state, which is derived and never set
  on its own.

Everything runs inside the caller's transaction and never commits.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, delete, func, select, update

from ve_orchestrator import notifications
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.execution.states import EXECUTING, Event, State, next_state
from ve_orchestrator.instances import derive_workflow_state
from ve_orchestrator.metrics import TRANSITIONS
from ve_persistence import audit
from ve_persistence.schema import task_artifact, task_dependency, task_instance, workflow_instance
from ve_shared.logging import bind_correlation

SYSTEM = audit.Actor("system", "orchestrator")


def utcnow() -> datetime:
    return datetime.now(UTC)


def lock_task(conn: Connection, task_id: UUID) -> Any:
    row = conn.execute(
        select(task_instance).where(task_instance.c.id == task_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise NotFoundError("Task not found", code="task.not_found")
    return row


def transition_task(
    conn: Connection,
    task_id: UUID,
    event: Event,
    *,
    actor: audit.Actor,
    now: datetime | None = None,
    reason_code: str | None = None,
    fields: Mapping[str, Any] | None = None,
    detail: Mapping[str, Any] | None = None,
) -> Any:
    """Apply ``event`` to the task, or raise ``task.invalid_transition``.

    ``fields`` are further columns changed together with the state (for example
    ``ready_at`` or ``next_eligible_at``). Returns the updated row.
    """
    now = now or utcnow()
    task = lock_task(conn, task_id)
    current = State(task.state)
    target = next_state(current, event)
    if target is None:
        raise ConflictError(
            f"Task in {current} cannot take {event}",
            code="task.invalid_transition",
            details={"from": current.value, "event": event.value},
        )
    values: dict[str, Any] = {
        "state": target.value,
        "state_reason_code": reason_code,
        "state_changed_at": now,
        "updated_at": now,
        **(fields or {}),
    }
    updated = conn.execute(
        update(task_instance)
        .where(task_instance.c.id == task_id)
        .values(**values)
        .returning(task_instance)
    ).one()
    with bind_correlation(task_id=str(task_id), workflow_id=str(task.workflow_instance_id)):
        audit.record(
            conn,
            actor=actor,
            action="task.transition",
            entity_type="task_instance",
            entity_id=task_id,
            before={"state": current.value},
            after={"state": target.value, "event": event.value, **(dict(detail) if detail else {})},
            reason_code=reason_code,
        )
    TRANSITIONS.labels(target.value).inc()
    if target is State.SUCCEEDED:
        satisfy_dependencies(conn, task_id, actor=actor, now=now)
    elif target is State.HOLD:
        notifications.enqueue_hold(conn, updated, now=now)
    refresh_workflow_state(conn, task.workflow_instance_id, actor=actor, now=now)
    return updated


def satisfy_dependencies(
    conn: Connection, task_id: UUID, *, actor: audit.Actor, now: datetime
) -> None:
    """Mark the edges out of a succeeded task, and ready successors with nothing left to wait for.

    A successor needs every predecessor to have succeeded, and the artifacts the
    edge requires to be promoted (checked when the result was accepted).
    """
    successors = (
        conn.execute(
            update(task_dependency)
            .where(
                task_dependency.c.predecessor_task_id == task_id,
                task_dependency.c.satisfied_at.is_(None),
            )
            .values(satisfied_at=now)
            .returning(task_dependency.c.successor_task_id)
        )
        .scalars()
        .all()
    )
    for successor_id in sorted(set(successors)):
        successor = lock_task(conn, successor_id)
        if successor.state != State.PENDING:
            continue
        waiting = conn.execute(
            select(func.count())
            .select_from(task_dependency)
            .where(
                task_dependency.c.successor_task_id == successor_id,
                task_dependency.c.satisfied_at.is_(None),
            )
        ).scalar_one()
        if waiting == 0:
            transition_task(
                conn,
                successor_id,
                Event.DEPENDENCIES_SATISFIED,
                actor=actor,
                now=now,
                fields={"ready_at": now},
            )


def reopen_successors(
    conn: Connection, task_id: UUID, *, actor: audit.Actor, now: datetime, reason_code: str
) -> bool:
    """Send everything downstream of ``task_id`` back to waiting, before it runs again.

    A task that runs again produces a new artifact, so the tasks after it are no longer
    valid: their dependency edges are unsolved and a succeeded successor goes back to
    PENDING. Nothing is reset when a successor is executing or held for a person: that
    would throw away work in flight, so the caller decides what to do instead.
    """
    reachable: list[UUID] = []
    seen = {task_id}
    pending = [task_id]
    while pending:
        current = pending.pop()
        for successor_id in conn.execute(
            select(task_dependency.c.successor_task_id).where(
                task_dependency.c.predecessor_task_id == current
            )
        ).scalars():
            if successor_id in seen:
                continue
            seen.add(successor_id)
            reachable.append(successor_id)
            pending.append(successor_id)
    states = {
        row.id: row.state
        for row in conn.execute(
            select(task_instance.c.id, task_instance.c.state).where(
                task_instance.c.id.in_(reachable)
            )
        )
    }
    if any(
        state in EXECUTING or state in (State.HOLD, State.CANCEL_REQUESTED)
        for state in states.values()
    ):
        return False
    conn.execute(
        update(task_dependency)
        .where(
            task_dependency.c.predecessor_task_id.in_([task_id, *reachable]),
            task_dependency.c.satisfied_at.is_not(None),
        )
        .values(satisfied_at=None)
    )
    for successor_id in reachable:
        if states[successor_id] == State.SUCCEEDED:
            transition_task(
                conn,
                successor_id,
                Event.REPAIR_PENDING,
                actor=actor,
                now=now,
                reason_code=reason_code,
                fields={"phase": None, "progress_percent": None},
            )
            # The successor writes its outputs again; the link name is unique per task.
            conn.execute(
                delete(task_artifact).where(
                    task_artifact.c.task_id == successor_id, task_artifact.c.role == "output"
                )
            )
    return True


def refresh_workflow_state(
    conn: Connection, instance_id: UUID, *, actor: audit.Actor, now: datetime
) -> str:
    """Recompute the workflow state from its tasks; audit a change."""
    instance = conn.execute(
        select(workflow_instance).where(workflow_instance.c.id == instance_id).with_for_update()
    ).one()
    states = (
        conn.execute(
            select(task_instance.c.state).where(task_instance.c.workflow_instance_id == instance_id)
        )
        .scalars()
        .all()
    )
    cancelling = instance.state in ("CANCEL_REQUESTED", "CANCELLED")
    new = derive_workflow_state(states, cancel_requested=cancelling)
    if new == instance.state:
        return str(new)
    terminal = new in ("SUCCEEDED", "FAILED", "CANCELLED")
    conn.execute(
        update(workflow_instance)
        .where(workflow_instance.c.id == instance_id)
        .values(state=new, updated_at=now, completed_at=now if terminal else None)
    )
    audit.record(
        conn,
        actor=actor,
        action="workflow_instance.state",
        entity_type="workflow_instance",
        entity_id=instance_id,
        before={"state": instance.state},
        after={"state": new},
    )
    return str(new)
