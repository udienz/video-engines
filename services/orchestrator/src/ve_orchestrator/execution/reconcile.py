"""Recovery from PostgreSQL, so a lost message, a dead worker, or a restart cannot strand work.

``reconcile`` runs idempotent corrections, each in its own small transaction
that re-checks its condition under the row lock. ``tick`` is one scheduler pass:
reconcile, dispatch, publish, deliver notifications. Nothing here depends on
what a previous pass remembered.
"""

from __future__ import annotations

import logging
import random
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from sqlalchemy import Engine, text

from ve_orchestrator import notifications
from ve_orchestrator.definitions.projection import check_projection, rebuild_projection
from ve_orchestrator.errors import ConflictError, NotFoundError, UnavailableError
from ve_orchestrator.execution import attempts
from ve_orchestrator.execution.control import request_timeout_stop
from ve_orchestrator.execution.dispatch import Publisher, dispatch_ready, relay_outbox
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.execution.states import Event, State
from ve_orchestrator.execution.transitions import SYSTEM, lock_task, transition_task, utcnow
from ve_orchestrator.metrics import RECONCILE_ACTIONS, TICK_FAILURES

log = logging.getLogger(__name__)

BACKOFF = "backoff_elapsed"
EXPIRED = "lease_expired"
TIMEOUT = "timeout_stop"
REMINDER = "hold_reminder"
PROJECTION_REBUILT = "projection_rebuilt"
PROJECTION_FAILED = "projection_rebuild_failed"


def _expired(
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


def reconcile(
    engine: Engine,
    settings: ExecutionSettings,
    *,
    now: datetime | None = None,
    rng: Callable[[], float] = random.random,
) -> Counter[str]:
    now = now or utcnow()
    done: Counter[str] = Counter()
    with engine.connect() as conn:
        backoff_ids = (
            conn.execute(
                text(
                    "SELECT id FROM task_instance "
                    "WHERE state = 'RETRY_WAIT' AND next_eligible_at <= :now ORDER BY id"
                ),
                {"now": now},
            )
            .scalars()
            .all()
        )
        attempt_ids = (
            conn.execute(
                text(
                    "SELECT id FROM task_attempt WHERE state IN ('DISPATCHED','CLAIMED','RUNNING') "
                    "AND lease_expires_at IS NOT NULL AND lease_expires_at < :horizon ORDER BY id"
                ),
                {"horizon": now},
            )
            .scalars()
            .all()
        )
        timeout_ids = (
            conn.execute(
                text(
                    "SELECT t.id FROM task_instance t "
                    "JOIN task_attempt a ON a.id = t.current_attempt_id "
                    "WHERE t.state = 'RUNNING' AND a.state = 'RUNNING' "
                    "AND a.deadline_at < :now ORDER BY t.id"
                ),
                {"now": now},
            )
            .scalars()
            .all()
        )
        version_ids = (
            conn.execute(
                text(
                    "SELECT DISTINCT definition_version_id FROM task_instance "
                    "WHERE state NOT IN ('SUCCEEDED','FAILED','CANCELLED') ORDER BY 1"
                )
            )
            .scalars()
            .all()
        )
        reminder_ids = (
            conn.execute(
                text(
                    "SELECT id FROM task_instance WHERE state = 'HOLD' "
                    "AND state_changed_at + make_interval(secs => :secs) <= :now ORDER BY id"
                ),
                {"secs": settings.hold_reminder_seconds, "now": now},
            )
            .scalars()
            .all()
        )

    for task_id in backoff_ids:
        with engine.begin() as conn:
            try:
                transition_task(
                    conn,
                    task_id,
                    Event.BACKOFF_ELAPSED,
                    actor=SYSTEM,
                    now=now,
                    fields={"ready_at": now},
                )
            except ConflictError:
                continue
        done[BACKOFF] += 1
    for attempt_id in attempt_ids:
        with engine.begin() as conn:
            try:
                attempt, task = attempts.load_attempt(conn, attempt_id)
            except NotFoundError:
                continue
            if not _expired(attempt.state, attempt.lease_expires_at, now, settings):
                continue
            attempts.expire_attempt(conn, attempt, task, settings, now=now, rng=rng)
        done[EXPIRED] += 1
    for task_id in timeout_ids:
        with engine.begin() as conn:
            if State(lock_task(conn, task_id).state) is not State.RUNNING:
                continue
            request_timeout_stop(conn, task_id, now=now)
        done[TIMEOUT] += 1
    for version_id in version_ids:
        with engine.connect() as conn:
            if check_projection(conn, version_id).ok:
                continue
        try:
            with engine.begin() as conn:
                rebuild_projection(conn, version_id, actor=SYSTEM)
            done[PROJECTION_REBUILT] += 1
        except UnavailableError:
            # The definition stays blocked; this error and the counter are the alert.
            log.error(
                "projection rebuild failed",
                extra={"fields": {"definition_version_id": str(version_id)}},
            )
            done[PROJECTION_FAILED] += 1
    for task_id in reminder_ids:
        with engine.begin() as conn:
            task = lock_task(conn, task_id)
            if task.state == State.HOLD and notifications.enqueue_reminder(conn, task, now=now):
                done[REMINDER] += 1
    for action, n in done.items():
        RECONCILE_ACTIONS.labels(action).inc(n)
    return done


def tick(
    engine: Engine,
    publisher: Publisher,
    senders: Sequence[notifications.Sender],
    notify_settings: notifications.NotificationSettings,
    settings: ExecutionSettings,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    """One scheduler pass. A failing stage is logged and does not stop the others."""
    now = now or utcnow()
    result: dict[str, int] = {}

    def stage(name: str, run: Callable[[], int]) -> None:
        try:
            result[name] = run()
        except Exception:
            TICK_FAILURES.inc()
            log.exception("scheduler stage failed", extra={"fields": {"stage": name}})

    def reconcile_stage() -> int:
        return sum(reconcile(engine, settings, now=now).values())

    def dispatch_stage() -> int:
        with engine.begin() as conn:
            return dispatch_ready(conn, settings, now=now)

    def relay_stage() -> int:
        with engine.begin() as conn:
            return relay_outbox(conn, publisher, now=now)

    def notify_stage() -> int:
        with engine.begin() as conn:
            return notifications.deliver_pending(conn, senders, notify_settings, now=now)

    def schedules_stage() -> int:
        with engine.begin() as conn:
            return notifications.enqueue_missed_schedules(conn, notify_settings, now=now)

    stage("reconciled", reconcile_stage)
    stage("dispatched", dispatch_stage)
    stage("published", relay_stage)

    def ready_stage() -> int:
        with engine.begin() as conn:
            return notifications.enqueue_ready_to_publish(conn, now=now)

    stage("schedules_checked", schedules_stage)
    stage("ready_checked", ready_stage)
    stage("notified", notify_stage)
    return result
