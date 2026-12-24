"""Dispatch: place ready tasks, write the dispatch intent, publish it.

The state change, the attempt, and the outbox row are one transaction, so a
commit cannot lose a dispatch (job-queue decision). A relay then publishes the
unpublished rows. Publishing is at-least-once: a crash after publishing and
before marking the row publishes it again, and the claim step makes duplicates
harmless.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

import dramatiq
from dramatiq.brokers.redis import RedisBroker
from sqlalchemy import Connection, func, insert, select, text, update

from ve_contracts.models import DispatchMessageV1
from ve_contracts.render_limits import render_timeout
from ve_orchestrator import destinations, notifications
from ve_orchestrator.definitions.projection import check_projection
from ve_orchestrator.execution.inputs import task_inputs
from ve_orchestrator.execution.scheduling import (
    NO_ELIGIBLE_WORKER,
    Placement,
    WorkerView,
    load_workers,
    place,
)
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.execution.states import Event
from ve_orchestrator.execution.transitions import SYSTEM, transition_task, utcnow
from ve_orchestrator.metrics import OUTBOX_PUBLISH_FAILURES
from ve_persistence import audit
from ve_persistence.schema import dispatch_outbox, task_attempt, task_instance

log = logging.getLogger(__name__)

REASON_NO_TIMEOUT = "timeout.unconfigured"
REASON_PROJECTION = "definition.projection_unavailable"
REASON_INPUT = "input.unresolved"
ACTOR_NAME = "dispatch-message"


class Publisher(Protocol):
    def publish(self, message: dict[str, Any], queue: str) -> None: ...


class DramatiqPublisher:
    """Publishes dispatch messages to Redis-backed Dramatiq queues, one per node.

    The consumer is the per-node dispatch agent. A message is only a wake-up
    signal; the worker still claims through the Worker Gateway.
    """

    def __init__(self, redis_url: str) -> None:
        self._broker = RedisBroker(url=redis_url)  # type: ignore[no-untyped-call]

    def publish(self, message: dict[str, Any], queue: str) -> None:
        self._broker.declare_queue(queue)  # idempotent; a new node needs no setup here
        self._broker.enqueue(
            dramatiq.Message(
                queue_name=queue, actor_name=ACTOR_NAME, args=(), kwargs=message, options={}
            )
        )

    def close(self) -> None:
        self._broker.close()


def _ready_tasks(conn: Connection, now: datetime, settings: ExecutionSettings) -> list[Any]:
    """Ready tasks in scheduling order: effective priority, then waiting time, then ID."""
    return list(
        conn.execute(
            text(
                """
                SELECT t.id, t.task_class, t.generation, t.state_reason_code,
                       t.workflow_instance_id, t.definition_version_id, n.spec
                FROM task_instance t
                JOIN workflow_version_node n
                  ON n.definition_version_id = t.definition_version_id AND n.node_id = t.node_id
                WHERE t.state = 'READY'
                  AND (t.next_eligible_at IS NULL OR t.next_eligible_at <= :now)
                ORDER BY t.priority + LEAST(
                             :cap,
                             FLOOR(EXTRACT(EPOCH FROM (:now - t.ready_at)) / 60 * :per_minute)
                         ) DESC,
                         t.ready_at ASC, t.id ASC
                LIMIT :limit
                FOR UPDATE OF t SKIP LOCKED
                """
            ),
            {
                "now": now,
                "cap": settings.aging_cap,
                "per_minute": settings.aging_per_minute,
                "limit": settings.dispatch_batch,
            },
        )
    )


def _destination_pending(
    conn: Connection, instance_id: UUID, blocker: destinations.Blocker, now: datetime
) -> None:
    """Record the destination a production cannot reach yet, once per package and reason.

    The notification is the record: its dedupe key is the package, the revision, and the reason,
    so a dispatch tick that sees the same thing again writes nothing.
    """
    row = conn.execute(
        text(
            "SELECT package_id, package_revision FROM intake_record "
            "WHERE workflow_instance_id = :i ORDER BY created_at DESC LIMIT 1"
        ),
        {"i": instance_id},
    ).one_or_none()
    if row is None:
        return
    detail = blocker.detail
    if notifications.enqueue_studio_destination_pending(
        conn,
        str(row.package_id),
        str(row.package_revision),
        code=blocker.code,
        platform=detail.get("platform"),
        brand_id=detail.get("brand_id"),
        now=now,
    ):
        audit.record(
            conn,
            actor=SYSTEM,
            action="publication.destination_pending",
            entity_type="workflow_instance",
            entity_id=str(instance_id),
            reason_code=blocker.code,
            after=dict(detail),
        )


def dispatch_ready(
    conn: Connection, settings: ExecutionSettings, *, now: datetime | None = None
) -> int:
    """Place and dispatch what can run now. Returns how many tasks were dispatched.

    A task with no eligible worker stays READY with a visible reason; it is not
    dispatched to an incompatible worker.
    """
    now = now or utcnow()
    tasks = _ready_tasks(conn, now, settings)
    if not tasks:
        return 0
    workers = load_workers(conn)
    dispatched = 0
    usable: dict[UUID, bool] = {}  # one projection check per definition version per pass
    blockers: dict[UUID, destinations.Blocker | None] = {}  # one destination check per instance
    for task in tasks:
        if task.definition_version_id not in usable:
            usable[task.definition_version_id] = check_projection(
                conn, task.definition_version_id
            ).ok
        if not usable[task.definition_version_id]:
            # A drifted projection is not trusted for scheduling; reconcile rebuilds it.
            if task.state_reason_code != REASON_PROJECTION:
                conn.execute(
                    update(task_instance)
                    .where(task_instance.c.id == task.id)
                    .values(state_reason_code=REASON_PROJECTION)
                )
            continue
        timeout = settings.timeouts_seconds.get(task.task_class)
        if timeout is None:
            transition_task(
                conn, task.id, Event.HOLD, actor=SYSTEM, now=now, reason_code=REASON_NO_TIMEOUT
            )
            continue
        if task.workflow_instance_id not in blockers:
            blockers[task.workflow_instance_id] = destinations.blocker(
                conn, task.workflow_instance_id
            )
        blocker = blockers[task.workflow_instance_id]
        if blocker is not None:
            # Where the video goes is a publishing question, not a rendering one: record the
            # platform that is not ready, tell the owner, and let the work run. Approval still
            # needs a ready destination (``publication.require_ready``), so nothing can go out
            # because of this.
            _destination_pending(conn, task.workflow_instance_id, blocker, now)
        inputs = task_inputs(conn, task.id)
        if sorted(r.name for r in inputs) != sorted(s["name"] for s in task.spec.get("inputs", [])):
            # A slot without exactly one source would fail every claim: hold it instead.
            transition_task(
                conn, task.id, Event.HOLD, actor=SYSTEM, now=now, reason_code=REASON_INPUT
            )
            continue
        placement = place(task.spec, workers, frozenset(str(r.id) for r in inputs), now, settings)
        if placement.selected is None:
            if task.state_reason_code != NO_ELIGIBLE_WORKER:
                conn.execute(
                    update(task_instance)
                    .where(task_instance.c.id == task.id)
                    .values(state_reason_code=NO_ELIGIBLE_WORKER)
                )
            log.debug("no eligible worker", extra={"fields": placement.explain()})
            continue
        _dispatch(conn, task, placement, render_timeout(timeout, task.spec), settings, now)
        placement.selected.active += 1  # keep the hard limit honest within this pass
        dispatched += 1
    return dispatched


def _dispatch(
    conn: Connection,
    task: Any,
    placement: Placement,
    timeout: int,
    settings: ExecutionSettings,
    now: datetime,
) -> None:
    worker: WorkerView = placement.selected  # type: ignore[assignment]
    generation = task.generation + 1
    number = conn.execute(
        select(func.coalesce(func.max(task_attempt.c.attempt_number), 0) + 1).where(
            task_attempt.c.task_id == task.id
        )
    ).scalar_one()
    attempt_id = conn.execute(
        insert(task_attempt)
        .values(
            task_id=task.id,
            attempt_number=number,
            generation=generation,
            state="DISPATCHED",
            worker_id=worker.id,
            lease_expires_at=now + timedelta(seconds=settings.lease_seconds),
            placement=placement.explain(),
        )
        .returning(task_attempt.c.id)
    ).scalar_one()
    transition_task(
        conn,
        task.id,
        Event.DISPATCH,
        actor=SYSTEM,
        now=now,
        fields={
            "generation": generation,
            "current_attempt_id": attempt_id,
            "timeout_seconds": timeout,
            "phase": None,
            "progress_percent": None,
            "progress_updated_at": None,
        },
        detail={"worker_id": str(worker.id), "attempt_id": str(attempt_id)},
    )
    if worker.node_name in settings.pull_nodes:
        return  # the worker pulls this attempt from the Gateway; no queue consumer exists
    message = DispatchMessageV1(
        schema_version=1,
        task_id=str(task.id),
        attempt_id=str(attempt_id),
        worker_id=str(worker.id),
    )
    conn.execute(
        insert(dispatch_outbox).values(
            task_id=task.id,
            attempt_id=attempt_id,
            message=message.model_dump(mode="json"),
            queue=f"{settings.dispatch_queue}.{worker.node_name}",
        )
    )


def relay_outbox(
    conn: Connection, publisher: Publisher, *, now: datetime | None = None, limit: int = 100
) -> int:
    """Publish unpublished dispatch messages; a failure leaves the row for the next pass."""
    now = now or utcnow()
    rows = conn.execute(
        select(dispatch_outbox)
        .where(dispatch_outbox.c.published_at.is_(None))
        .order_by(dispatch_outbox.c.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    published = 0
    for row in rows:
        try:
            publisher.publish(row.message, row.queue)
        except Exception as exc:  # the broker may be down; the next pass retries
            OUTBOX_PUBLISH_FAILURES.inc()
            conn.execute(
                update(dispatch_outbox)
                .where(dispatch_outbox.c.id == row.id)
                .values(
                    publish_attempts=dispatch_outbox.c.publish_attempts + 1,
                    last_error_code=type(exc).__name__,
                )
            )
            log.warning(
                "dispatch publish failed",
                extra={"fields": {"outbox_id": row.id, "error": type(exc).__name__}},
            )
            continue
        conn.execute(
            update(dispatch_outbox)
            .where(dispatch_outbox.c.id == row.id)
            .values(
                published_at=now,
                publish_attempts=dispatch_outbox.c.publish_attempts + 1,
                last_error_code=None,
            )
        )
        published += 1
    return published
