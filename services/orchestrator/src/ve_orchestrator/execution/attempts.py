"""Worker-facing operations on an attempt, each fenced by generation.

The Worker Gateway (Milestone 5) will call these functions for a registered
worker. A call is accepted only when the attempt is the task's current one, its
generation matches the fencing token, and the caller is the assigned worker.
Anything else raises ``attempt.stale`` or ``attempt.not_assigned`` and changes
nothing, so a late or duplicate worker cannot report progress, results, or
artifacts for an execution that was fenced or replaced.

Heartbeat renews the lease and never extends the execution deadline; progress
never renews the lease.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, insert, select, update

from ve_orchestrator import qc
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution import qc_policy
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.execution.states import REASON_TIMEOUT, Event, State
from ve_orchestrator.execution.transitions import transition_task, utcnow
from ve_orchestrator.metrics import (
    ATTEMPT_SECONDS,
    LEASE_EXPIRIES,
    QUEUE_WAIT,
    RETRIES,
    STALE_REJECTIONS,
)
from ve_persistence import audit
from ve_persistence.schema import (
    artifact,
    task_artifact,
    task_attempt,
    task_instance,
    workflow_version_node,
)

FAILURE_CLASSES = ("transient", "fatal", "unknown")
REASON_RETRY_EXHAUSTED = "retry.exhausted"
REASON_LEASE_EXPIRED = "lease.expired"


def worker_actor(worker_id: UUID) -> audit.Actor:
    return audit.Actor("worker", str(worker_id))


@lru_cache(maxsize=1)
def default_settings() -> ExecutionSettings:
    """The configured policy, for a caller that did not pass its own."""
    return ExecutionSettings()


@dataclass(frozen=True)
class ClaimResult:
    task_id: UUID
    attempt_id: UUID
    generation: int
    timeout_seconds: int
    lease_expires_at: datetime
    spec: dict[str, Any]


@dataclass(frozen=True)
class HeartbeatResult:
    lease_expires_at: datetime
    cancel_requested: bool
    cancel_grace_seconds: float


def load_attempt(conn: Connection, attempt_id: UUID) -> tuple[Any, Any]:
    """The attempt and its task, both locked."""
    row = conn.execute(
        select(task_attempt).where(task_attempt.c.id == attempt_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise NotFoundError("Attempt not found", code="attempt.not_found")
    task = conn.execute(
        select(task_instance).where(task_instance.c.id == row.task_id).with_for_update()
    ).one()
    return row, task


def _stale(operation: str, attempt: Any) -> ConflictError:
    STALE_REJECTIONS.labels(operation).inc()
    return ConflictError(
        "This execution was replaced or stopped",
        code="attempt.stale",
        details={"attempt_id": str(attempt.id), "attempt_state": attempt.state},
    )


def require_current(
    attempt: Any,
    task: Any,
    *,
    worker_id: UUID,
    generation: int,
    operation: str,
    states: tuple[str, ...] = ("CLAIMED", "RUNNING"),
) -> None:
    """Reject anything that is not the live execution for this worker and generation."""
    if (
        attempt.state not in states
        or attempt.generation != generation
        or task.generation != generation
        or task.current_attempt_id != attempt.id
    ):
        raise _stale(operation, attempt)
    if attempt.worker_id != worker_id:
        raise ConflictError(
            "The attempt is assigned to another worker",
            code="attempt.not_assigned",
            details={"attempt_id": str(attempt.id)},
        )


def _observe_run(attempt: Any, task: Any, outcome: str, now: datetime) -> None:
    if attempt.started_at is not None:
        seconds = max(0.0, (now - attempt.started_at).total_seconds())
        ATTEMPT_SECONDS.labels(task.task_class, outcome).observe(seconds)


def claim(
    conn: Connection,
    attempt_id: UUID,
    worker_id: UUID,
    settings: ExecutionSettings,
    *,
    now: datetime | None = None,
) -> ClaimResult:
    """Validate the assignment and take it. Duplicate delivery of the same message is harmless."""
    now = now or utcnow()
    attempt, task = load_attempt(conn, attempt_id)
    spec = task_spec(conn, task)
    if (
        attempt.state in ("CLAIMED", "RUNNING")
        and attempt.worker_id == worker_id
        and task.current_attempt_id == attempt.id
    ):
        return ClaimResult(
            task.id,
            attempt.id,
            attempt.generation,
            task.timeout_seconds,
            attempt.lease_expires_at,
            spec,
        )
    if (
        attempt.state != "DISPATCHED"
        or task.current_attempt_id != attempt.id
        or task.state != State.DISPATCHED
    ):
        raise _stale("claim", attempt)
    if attempt.worker_id != worker_id:
        raise ConflictError(
            "The attempt is assigned to another worker",
            code="attempt.not_assigned",
            details={"attempt_id": str(attempt.id)},
        )
    if attempt.lease_expires_at is not None and attempt.lease_expires_at < now:
        raise ConflictError(
            "The dispatch expired before it was claimed",
            code="attempt.lease_expired",
            details={"attempt_id": str(attempt.id)},
        )
    lease = now + timedelta(seconds=settings.lease_seconds)
    conn.execute(
        update(task_attempt)
        .where(task_attempt.c.id == attempt.id)
        .values(state="CLAIMED", claimed_at=now, last_heartbeat_at=now, lease_expires_at=lease)
    )
    transition_task(
        conn,
        task.id,
        Event.CLAIM,
        actor=worker_actor(worker_id),
        now=now,
        fields={"attempt_count": task_instance.c.attempt_count + 1},
    )
    if task.ready_at is not None:
        QUEUE_WAIT.labels(task.task_class).observe(max(0.0, (now - task.ready_at).total_seconds()))
    return ClaimResult(task.id, attempt.id, attempt.generation, task.timeout_seconds, lease, spec)


def task_spec(conn: Connection, task: Any) -> dict[str, Any]:
    spec = conn.execute(
        select(workflow_version_node.c.spec).where(
            workflow_version_node.c.definition_version_id == task.definition_version_id,
            workflow_version_node.c.node_id == task.node_id,
        )
    ).scalar_one()
    return dict(spec)


def start(
    conn: Connection,
    attempt_id: UUID,
    worker_id: UUID,
    generation: int,
    settings: ExecutionSettings,
    *,
    now: datetime | None = None,
) -> datetime:
    """Begin executing; the timeout clock starts here. Returns the execution deadline."""
    now = now or utcnow()
    attempt, task = load_attempt(conn, attempt_id)
    require_current(attempt, task, worker_id=worker_id, generation=generation, operation="start")
    if attempt.state == "RUNNING":
        return attempt.deadline_at  # type: ignore[no-any-return]
    deadline = now + timedelta(seconds=task.timeout_seconds)
    conn.execute(
        update(task_attempt)
        .where(task_attempt.c.id == attempt.id)
        .values(
            state="RUNNING",
            started_at=now,
            deadline_at=deadline,
            last_heartbeat_at=now,
            lease_expires_at=now + timedelta(seconds=settings.lease_seconds),
        )
    )
    transition_task(conn, task.id, Event.START, actor=worker_actor(worker_id), now=now)
    return deadline


def lease_expired(
    attempt_state: str, lease: datetime | None, now: datetime, settings: ExecutionSettings
) -> bool:
    if lease is None:
        return False
    if attempt_state == "DISPATCHED":
        return lease < now
    return (
        attempt_state in ("CLAIMED", "RUNNING")
        and lease + timedelta(seconds=settings.lease_grace_seconds) < now
    )


def heartbeat(
    conn: Connection,
    attempt_id: UUID,
    worker_id: UUID,
    generation: int,
    settings: ExecutionSettings,
    *,
    now: datetime | None = None,
) -> HeartbeatResult:
    """Renew the lease. The reply tells the worker whether to stop."""
    now = now or utcnow()
    attempt, task = load_attempt(conn, attempt_id)
    require_current(
        attempt, task, worker_id=worker_id, generation=generation, operation="heartbeat"
    )
    if lease_expired(attempt.state, attempt.lease_expires_at, now, settings):
        raise ConflictError(
            "The heartbeat arrived after the lease and grace period expired",
            code="attempt.lease_expired",
            details={"attempt_id": str(attempt.id)},
        )
    lease = now + timedelta(seconds=settings.lease_seconds)
    conn.execute(
        update(task_attempt)
        .where(task_attempt.c.id == attempt.id)
        .values(last_heartbeat_at=now, lease_expires_at=lease)
    )
    return HeartbeatResult(
        lease, task.state == State.CANCEL_REQUESTED, settings.cancel_grace_seconds
    )


def report_progress(
    conn: Connection,
    attempt_id: UUID,
    worker_id: UUID,
    generation: int,
    *,
    phase: str,
    percent: float | None = None,
    now: datetime | None = None,
) -> None:
    """Record the phase, and a percentage only when the adapter has a trustworthy one."""
    if not phase:
        raise UnprocessableError("A phase is required", code="progress.invalid")
    if percent is not None and not 0 <= percent <= 100:
        raise UnprocessableError("Percent must be between 0 and 100", code="progress.invalid")
    now = now or utcnow()
    attempt, task = load_attempt(conn, attempt_id)
    require_current(attempt, task, worker_id=worker_id, generation=generation, operation="progress")
    conn.execute(
        update(task_instance)
        .where(task_instance.c.id == task.id)
        .values(phase=phase, progress_percent=percent, progress_updated_at=now)
    )


def complete(
    conn: Connection,
    attempt_id: UUID,
    worker_id: UUID,
    generation: int,
    outputs: Mapping[str, UUID],
    *,
    reports: Mapping[UUID, Mapping[str, Any]] | None = None,
    settings: ExecutionSettings | None = None,
    now: datetime | None = None,
) -> None:
    """Accept a result. Every declared output must be a promoted artifact of the right type.

    A result that arrives while a cancellation is pending wins: the validated
    artifacts are kept and the task succeeds (cancellation decision, race rule).
    ``reports`` holds the content of each ``qc.report`` output, keyed by artifact ID; the
    caller reads it from storage.
    """
    now = now or utcnow()
    attempt, task = load_attempt(conn, attempt_id)
    if (
        attempt.state == "SUCCEEDED"
        and attempt.worker_id == worker_id
        and attempt.generation == generation
    ):
        return  # duplicate report of the same result
    require_current(
        attempt,
        task,
        worker_id=worker_id,
        generation=generation,
        operation="complete",
        states=("RUNNING",),
    )
    declared = task_spec(conn, task).get("outputs", [])
    rows = []
    for slot in declared:
        artifact_id = outputs.get(slot["name"])
        found = (
            None
            if artifact_id is None
            else conn.execute(
                select(artifact.c.state, artifact.c.artifact_type).where(
                    artifact.c.id == artifact_id
                )
            ).one_or_none()
        )
        if (
            found is None
            or found.state != "PROMOTED"
            or found.artifact_type != slot["artifact_type"]
        ):
            raise UnprocessableError(
                f"Output {slot['name']!r} is missing, not promoted, or of another type",
                code="result.artifact_invalid",
                details={"slot": slot["name"]},
            )
        rows.append(
            {"task_id": task.id, "role": "output", "name": slot["name"], "artifact_id": artifact_id}
        )
    if rows:
        conn.execute(insert(task_artifact), rows)
    accepted = []
    for slot in declared:
        if slot["artifact_type"] == qc.REPORT_TYPE:
            accepted.append(
                qc.record_report(
                    conn,
                    task_id=task.id,
                    attempt_id=attempt.id,
                    slot=slot["name"],
                    report_artifact_id=outputs[slot["name"]],
                    document=(reports or {}).get(outputs[slot["name"]]),
                    actor=worker_actor(worker_id),
                )
            )
    conn.execute(
        update(task_attempt)
        .where(task_attempt.c.id == attempt.id)
        .values(state="SUCCEEDED", finished_at=now)
    )
    _observe_run(attempt, task, "succeeded", now)
    raced = task.state == State.CANCEL_REQUESTED
    transition_task(
        conn,
        task.id,
        Event.SUCCEED,
        actor=worker_actor(worker_id),
        now=now,
        reason_code="cancel.lost_race" if raced else None,
        fields={"phase": None, "progress_percent": None},
    )
    # After the task is recorded as succeeded, the report may still send the producer back
    # for repair or quarantine the artifact (decisions D15 and D30).
    for report in accepted:
        qc_policy.apply(
            conn,
            report=report,
            settings=settings or default_settings(),
            actor=worker_actor(worker_id),
            now=now,
        )


def backoff_seconds(
    executions: int, settings: ExecutionSettings, rng: Callable[[], float] = random.random
) -> float:
    """Exponential backoff with jitter, capped. ``executions`` counts executions started so far."""
    base = min(
        settings.backoff_cap_seconds,
        settings.backoff_base_seconds * settings.backoff_factor ** (executions - 1),
    )
    jitter = 1 + settings.backoff_jitter * (2 * rng() - 1)
    return min(settings.backoff_cap_seconds, base * jitter)


def fence_attempt(
    conn: Connection, attempt: Any, task: Any, *, final_state: str, now: datetime
) -> None:
    """End an attempt and advance the generation so the old execution can never report."""
    conn.execute(
        update(task_attempt)
        .where(task_attempt.c.id == attempt.id)
        .values(state=final_state, finished_at=now)
    )
    conn.execute(
        update(task_instance)
        .where(task_instance.c.id == task.id)
        .values(generation=task_instance.c.generation + 1)
    )


def record_failure_and_decide(
    conn: Connection,
    attempt: Any,
    task: Any,
    *,
    failure_class: str,
    reason_code: str,
    detail: Mapping[str, Any] | None,
    attempt_state: str,
    actor: audit.Actor,
    settings: ExecutionSettings,
    now: datetime,
    rng: Callable[[], float] = random.random,
) -> State:
    """Apply the failure policy: retry a transient failure within budget, otherwise HOLD.

    Fatal failures, unknown failures (conservative: no retry flag exists yet),
    and exhausted budgets go to HOLD for a person.
    """
    if failure_class not in FAILURE_CLASSES:
        raise UnprocessableError("Unknown failure class", code="failure.invalid_class")
    conn.execute(
        update(task_attempt)
        .where(task_attempt.c.id == attempt.id)
        .values(
            state=attempt_state,
            finished_at=now,
            failure_class=failure_class,
            failure_reason_code=reason_code,
            failure_detail=dict(detail) if detail else None,
        )
    )
    if attempt_state == "FENCED":
        conn.execute(
            update(task_instance)
            .where(task_instance.c.id == task.id)
            .values(generation=task_instance.c.generation + 1)
        )
    if failure_class == "transient" and task.attempt_count < settings.max_executions:
        wait = backoff_seconds(task.attempt_count, settings, rng)
        RETRIES.inc()
        transition_task(
            conn,
            task.id,
            Event.RETRY_LATER,
            actor=actor,
            now=now,
            reason_code=reason_code,
            fields={
                "next_eligible_at": now + timedelta(seconds=wait),
                "phase": None,
                "progress_percent": None,
            },
            detail={"retry_in_seconds": round(wait, 1)},
        )
        return State.RETRY_WAIT
    hold_reason = REASON_RETRY_EXHAUSTED if failure_class == "transient" else reason_code
    transition_task(
        conn,
        task.id,
        Event.HOLD,
        actor=actor,
        now=now,
        reason_code=hold_reason,
        fields={"phase": None, "progress_percent": None},
        detail={"failure_class": failure_class, "last_reason_code": reason_code},
    )
    return State.HOLD


def finish_cancel(conn: Connection, task: Any, *, actor: audit.Actor, now: datetime) -> State:
    """The execution is over: a timeout stop ends in HOLD, an owner cancellation in CANCELLED."""
    if task.state_reason_code == REASON_TIMEOUT:
        transition_task(conn, task.id, Event.HOLD, actor=actor, now=now, reason_code=REASON_TIMEOUT)
        return State.HOLD
    transition_task(
        conn,
        task.id,
        Event.CANCEL_CONFIRMED,
        actor=actor,
        now=now,
        reason_code=task.state_reason_code,
    )
    return State.CANCELLED


def fail(
    conn: Connection,
    attempt_id: UUID,
    worker_id: UUID,
    generation: int,
    settings: ExecutionSettings,
    *,
    failure_class: str,
    reason_code: str,
    detail: Mapping[str, Any] | None = None,
    now: datetime | None = None,
    rng: Callable[[], float] = random.random,
) -> State:
    """A worker reports that execution failed."""
    now = now or utcnow()
    attempt, task = load_attempt(conn, attempt_id)
    require_current(attempt, task, worker_id=worker_id, generation=generation, operation="fail")
    actor = worker_actor(worker_id)
    _observe_run(attempt, task, "failed", now)
    if task.state == State.CANCEL_REQUESTED:
        # The execution ended while a stop was pending: that is the confirmation.
        conn.execute(
            update(task_attempt)
            .where(task_attempt.c.id == attempt.id)
            .values(state="CANCELLED", finished_at=now)
        )
        return finish_cancel(conn, task, actor=actor, now=now)
    return record_failure_and_decide(
        conn,
        attempt,
        task,
        failure_class=failure_class,
        reason_code=reason_code,
        detail=detail,
        attempt_state="FAILED",
        actor=actor,
        settings=settings,
        now=now,
        rng=rng,
    )


def confirm_cancelled(
    conn: Connection,
    attempt_id: UUID,
    worker_id: UUID,
    generation: int,
    *,
    now: datetime | None = None,
) -> State:
    """A worker reports that it stopped. Only now does the task leave CANCEL_REQUESTED."""
    now = now or utcnow()
    attempt, task = load_attempt(conn, attempt_id)
    if (
        attempt.state == "CANCELLED"
        and attempt.worker_id == worker_id
        and attempt.generation == generation
    ):
        return State(task.state)  # duplicate confirmation
    require_current(
        attempt, task, worker_id=worker_id, generation=generation, operation="confirm_cancelled"
    )
    if task.state != State.CANCEL_REQUESTED:
        raise ConflictError(
            "No cancellation was requested",
            code="task.invalid_transition",
            details={"from": task.state, "event": Event.CANCEL_CONFIRMED.value},
        )
    conn.execute(
        update(task_attempt)
        .where(task_attempt.c.id == attempt.id)
        .values(state="CANCELLED", finished_at=now)
    )
    return finish_cancel(conn, task, actor=worker_actor(worker_id), now=now)


def expire_attempt(
    conn: Connection,
    attempt: Any,
    task: Any,
    settings: ExecutionSettings,
    *,
    now: datetime,
    rng: Callable[[], float] = random.random,
) -> State:
    """The worker went silent past lease and grace: fence the execution and recover.

    A stop that was already requested ends here (the old generation can no
    longer publish). Otherwise the loss is a transient failure.
    """
    LEASE_EXPIRIES.inc()
    actor = audit.Actor("system", "orchestrator")
    if task.state == State.CANCEL_REQUESTED:
        fence_attempt(conn, attempt, task, final_state="FENCED", now=now)
        return finish_cancel(conn, task, actor=actor, now=now)
    if attempt.state == "DISPATCHED":
        fence_attempt(conn, attempt, task, final_state="FENCED", now=now)
        transition_task(
            conn,
            task.id,
            Event.DISPATCH_EXPIRED,
            actor=actor,
            now=now,
            reason_code="dispatch.unclaimed",
        )
        return State.READY
    return record_failure_and_decide(
        conn,
        attempt,
        task,
        failure_class="transient",
        reason_code=REASON_LEASE_EXPIRED,
        detail=None,
        attempt_state="FENCED",
        actor=actor,
        settings=settings,
        now=now,
        rng=rng,
    )
