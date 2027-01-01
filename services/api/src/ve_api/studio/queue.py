"""The editorial queue: claim, heartbeat, complete, fail, and lease expiry, with fencing.

A task is claimed by one runner at a time. Each claim is an attempt with a ``generation`` (the
task's attempt count). Every later call must carry that generation; a call for an attempt that
expired, failed, or finished is refused with 409 ``attempt.stale``. Expiry runs at the start of
``claim`` and ``heartbeat``; there is no timer.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from ve_api.studio import costs, recovery, schedule
from ve_orchestrator import app_settings, notifications
from ve_orchestrator.current_tasks import SUPERSEDED_SQL as SUPERSEDED_SQL
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

log = logging.getLogger("ve_api.studio.queue")


RUNNER_SERVICE = "studio-runner"
LEASE_SECONDS = 120
# Sessions that write documents take the owner's limit (``app_settings.SESSION_LIMIT_KEY``).
AUTHORING_KINDS = frozenset({"develop", "revise", "translate"})
TIMEOUT_SECONDS = {
    "package": 900,
    "discover": 900,
}
DEFAULT_TIMEOUT_SECONDS = 1800
BACKOFF_MIN_SECONDS = 120
BACKOFF_MAX_SECONDS = 600
SYSTEM = audit.Actor("system", "studio-queue")


@dataclass(frozen=True)
class Claim:
    attempt_id: UUID
    task_id: UUID
    kind: str
    generation: int
    lease_expires_at: datetime
    timeout_seconds: int
    video_id: str | None
    input: dict[str, Any]


@dataclass(frozen=True)
class Attempt:
    attempt_id: UUID
    task_id: UUID
    generation: int
    video_id: str | None
    kind: str
    task_status: str


def stale() -> ConflictError:
    return ConflictError("This attempt is no longer current", code="attempt.stale")


# The reason code of a task's newest attempt, for a query on ``studio_task t``.
LAST_CODE_SQL = (
    "(SELECT reason_code FROM studio_task_attempt a WHERE a.task_id = t.task_id "
    "ORDER BY generation DESC LIMIT 1)"
)


def _settle(
    conn: Connection,
    task_id: UUID,
    *,
    failure_class: str,
    reason_code: str,
    now: datetime,
    detail: str | None = None,
) -> str:
    """Move a task after a failed attempt. Returns the new task status."""
    task = conn.execute(
        text(
            "SELECT attempts, max_attempts, status, kind, video_id FROM studio_task "
            "WHERE task_id = :t"
        ),
        {"t": task_id},
    ).one()
    if task.status != "claimed":  # cancelled by the owner while it ran: it stays cancelled
        return str(task.status)
    if failure_class == "retryable" and task.attempts < task.max_attempts:
        delay = min(BACKOFF_MAX_SECONDS, BACKOFF_MIN_SECONDS * 2 ** (task.attempts - 1))
        conn.execute(
            text(
                "UPDATE studio_task SET status = 'queued', not_before = :nb, updated_at = :now "
                "WHERE task_id = :t AND status = 'claimed'"
            ),
            {"t": task_id, "nb": now + timedelta(seconds=delay), "now": now},
        )
        return "queued"
    reason = reason_code if failure_class != "retryable" else f"attempts_exhausted:{reason_code}"
    conn.execute(
        text(
            "UPDATE studio_task SET status = 'hold', hold_reason = :r, updated_at = :now "
            "WHERE task_id = :t AND status = 'claimed'"
        ),
        {"t": task_id, "r": detail or reason, "now": now},
    )
    # The code only: the runner's detail can be free text, and a message never carries content.
    notifications.enqueue_studio_task_failed(
        conn,
        task_id=task_id,
        task_kind=task.kind,
        video_id=task.video_id,
        reason_code=reason,
        attempts=task.attempts,
        now=now,
    )
    return "hold"


def expire_leases(conn: Connection, now: datetime) -> int:
    """Close every attempt whose lease ran out; the task is retried or held."""
    rows = conn.execute(
        text(
            "UPDATE studio_task_attempt SET outcome = 'expired', failure_class = 'retryable', "
            "reason_code = 'lease.expired' WHERE outcome IS NULL AND lease_expires_at < :now "
            "RETURNING attempt_id, task_id"
        ),
        {"now": now},
    ).all()
    for row in rows:
        status = _settle(
            conn, row.task_id, failure_class="retryable", reason_code="lease.expired", now=now
        )
        audit.record(
            conn,
            actor=SYSTEM,
            action="studio.attempt.expired",
            entity_type="studio_task",
            entity_id=row.task_id,
            after={"attempt_id": str(row.attempt_id), "task_status": status},
            reason_code="lease.expired",
        )
    return len(rows)


def recover_due(conn: Connection, now: datetime) -> int:
    """One bounded recovery pass in the existing lifecycle: expire leases, then repair eligible."""
    expired = expire_leases(conn, now)
    from ve_api.studio import autofix  # local: autofix reads SUPERSEDED_SQL from this module

    try:
        requeued = autofix.sweep(conn, now)
    except Exception:
        log.exception("automatic Studio recovery pass failed")
        requeued = 0
    return expired + requeued


def recovery_pass(engine: Engine, now: datetime) -> int:
    """Run one recovery pass in its own transaction; used by the API lifecycle loop."""
    with engine.begin() as conn:
        return recover_due(conn, now)


async def run_recovery_loop(app: Any, stop: asyncio.Event, interval: float = 60.0) -> None:
    """Settle expired editorial leases and run automatic recovery without a runner claiming.

    The runner's claim path does the same work; this loop keeps lease expiry and eligible repairs
    moving while no runner is active, without adding a service or a second scheduler.
    """
    while not stop.is_set():
        try:
            from ve_api.skill_routes import recover_dependencies
            from ve_api.skill_sync import run_if_due as run_skill_sync

            await asyncio.to_thread(recovery_pass, app.state.engine, utcnow())
            await asyncio.to_thread(recover_dependencies, app)
            await asyncio.to_thread(run_skill_sync, app)
        except Exception:
            log.exception("Studio recovery loop pass failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            continue


def mark_runner_seen(conn: Connection, now: datetime) -> None:
    """Record that a runner asked for work or kept a lease, for the owner's status view."""
    conn.execute(
        text(
            "INSERT INTO service_heartbeat (service, beat_at) VALUES (:s, :n) "
            "ON CONFLICT (service) DO UPDATE SET beat_at = EXCLUDED.beat_at"
        ),
        {"s": RUNNER_SERVICE, "n": now},
    )


def claim(conn: Connection, runner: str, kinds: list[str], now: datetime) -> Claim | None:
    expire_leases(conn, now)
    schedule.fire_due(conn, now)
    from ve_api.studio import autofix  # local: autofix reads SUPERSEDED_SQL from this module

    try:
        autofix.sweep(conn, now)
    except Exception:
        log.exception("automatic Studio recovery pass failed")
    held = costs.blocked(conn, now)
    if held["all"]:
        kinds = [k for k in kinds if k not in costs.AI_KINDS]
    task = conn.execute(
        text(
            "SELECT t.task_id, t.kind, t.video_id, t.input FROM studio_task t "
            "LEFT JOIN studio_video v USING (video_id) "
            "WHERE t.status = 'queued' AND t.kind = ANY(:kinds) "
            "AND (t.not_before IS NULL OR t.not_before <= :now) "
            "AND NOT (t.kind = ANY(:ai) AND (v.preset_key = ANY(:presets) "
            "OR t.video_id = ANY(:videos))) "
            "ORDER BY t.priority, t.created_at FOR UPDATE OF t SKIP LOCKED LIMIT 1"
        ),
        {
            "kinds": kinds,
            "now": now,
            "ai": list(costs.AI_KINDS),
            "presets": held["presets"],
            "videos": held["videos"],
        },
    ).one_or_none()
    if task is None:
        return None
    attempt_id, generation, lease = start_attempt(
        conn, task.task_id, runner, now, actor=audit.Actor("system", f"studio-runner:{runner}")
    )
    return Claim(
        attempt_id,
        task.task_id,
        task.kind,
        generation,
        lease,
        _timeout_seconds(conn, task.kind),
        task.video_id,
        task.input,
    )


def start_attempt(
    conn: Connection, task_id: UUID, runner: str, now: datetime, *, actor: audit.Actor
) -> tuple[UUID, int, datetime]:
    """Give a task to ``runner``: its attempt id, generation, and lease."""
    generation: int = conn.execute(
        text(
            "UPDATE studio_task SET status = 'claimed', attempts = attempts + 1, "
            "updated_at = :now WHERE task_id = :t RETURNING attempts"
        ),
        {"t": task_id, "now": now},
    ).scalar_one()
    lease = now + timedelta(seconds=LEASE_SECONDS)
    attempt_id: UUID = conn.execute(
        text(
            "INSERT INTO studio_task_attempt (task_id, generation, runner, lease_expires_at, "
            "heartbeat_at) VALUES (:t, :g, :r, :lease, :now) RETURNING attempt_id"
        ),
        {"t": task_id, "g": generation, "r": runner, "lease": lease, "now": now},
    ).scalar_one()
    audit.record(
        conn,
        actor=actor,
        action="studio.task.claimed",
        entity_type="studio_task",
        entity_id=task_id,
        after={"attempt_id": str(attempt_id), "generation": generation},
    )
    return attempt_id, generation, lease


def _timeout_seconds(conn: Connection, kind: str) -> int:
    if kind not in AUTHORING_KINDS:
        return TIMEOUT_SECONDS.get(kind, DEFAULT_TIMEOUT_SECONDS)
    stored = app_settings.stored(conn).get(app_settings.SESSION_LIMIT_KEY)
    return int(stored or app_settings.SESSION_LIMIT_DEFAULT) * 60


def refuse_cancelled(attempt: Attempt) -> None:
    """A task the owner cancelled while it ran cannot finish or fail: its result is dropped."""
    if attempt.task_status == "cancelled":
        raise stale()


def current_attempt(conn: Connection, attempt_id: UUID, generation: int) -> Attempt:
    """The open attempt, or 409 ``attempt.stale``. Locks the attempt row."""
    row = conn.execute(
        text(
            "SELECT a.attempt_id, a.task_id, a.generation, a.outcome, a.lease_expires_at, "
            "t.video_id, t.kind, "
            "t.status AS task_status FROM studio_task_attempt a "
            "JOIN studio_task t USING (task_id) WHERE a.attempt_id = :a FOR UPDATE OF a, t"
        ),
        {"a": attempt_id},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such attempt", code="attempt.not_found")
    if row.outcome is not None or row.generation != generation or row.lease_expires_at <= utcnow():
        raise stale()
    return Attempt(
        row.attempt_id, row.task_id, row.generation, row.video_id, row.kind, row.task_status
    )


def heartbeat(
    conn: Connection, attempt_id: UUID, generation: int, now: datetime
) -> tuple[datetime, bool]:
    """Extend the lease. Returns the new expiry and whether the task was cancelled."""
    expire_leases(conn, now)
    attempt = current_attempt(conn, attempt_id, generation)
    lease = now + timedelta(seconds=LEASE_SECONDS)
    conn.execute(
        text(
            "UPDATE studio_task_attempt SET lease_expires_at = :l, heartbeat_at = :now "
            "WHERE attempt_id = :a"
        ),
        {"a": attempt_id, "l": lease, "now": now},
    )
    return lease, attempt.task_status == "cancelled"


def complete(conn: Connection, attempt: Attempt, *, usage: dict[str, Any], now: datetime) -> None:
    conn.execute(
        text(
            "UPDATE studio_task_attempt SET outcome = 'succeeded', usage = CAST(:u AS jsonb) "
            "WHERE attempt_id = :a"
        ),
        {"a": attempt.attempt_id, "u": json.dumps(usage)},
    )
    costs.record(conn, attempt.attempt_id, attempt.task_id, usage, now)
    conn.execute(
        text(
            "UPDATE studio_task SET status = 'succeeded', updated_at = :now "
            "WHERE task_id = :t AND status = 'claimed'"
        ),
        {"t": attempt.task_id, "now": now},
    )
    audit.record(
        conn,
        actor=SYSTEM,
        action="studio.task.succeeded",
        entity_type="studio_task",
        entity_id=attempt.task_id,
        after={"attempt_id": str(attempt.attempt_id)},
    )


def _repair_files(files: dict[str, str] | None) -> dict[str, str]:
    """The refused documents a repair run starts from: text documents of the Video's own folders."""
    from ve_api.studio import ingest

    kept: dict[str, str] = {}
    for path, body in (files or {}).items():
        try:
            placed = ingest.place(path)
        except UnprocessableError:  # an unplaceable path is simply not kept
            continue
        if not placed.is_asset and "/package/" not in path:
            kept[path] = body
    return kept


KEPT_PICTURES = 40  # the pictures of a failed attempt that a retry starts with


def _keep_pictures(conn: Connection, attempt: Attempt, pictures: dict[str, str] | None) -> None:
    """Remember the pictures a failed authoring attempt uploaded, so the next run need not redo them.

    Only a path of the Video's own asset folders and a blob this service already holds count. The
    pictures are stored again, and judged again, when the next attempt completes.
    """
    from ve_api.studio import ingest

    if not pictures or attempt.kind not in ("develop", "revise"):
        return
    kept: dict[str, str] = {}
    for path, digest in list(pictures.items())[:KEPT_PICTURES]:
        try:
            placed = ingest.place(path)
        except UnprocessableError:
            continue
        held = conn.execute(
            text(
                "SELECT 1 FROM artifact WHERE sha256 = :s AND artifact_type = :t "
                "AND state = 'PROMOTED' AND produced_by_attempt_id IS NULL LIMIT 1"
            ),
            {"s": digest, "t": ingest.artifact_type_for(placed)},
        ).one_or_none()
        if placed.is_asset and "/package/" not in path and held is not None:
            kept[path] = digest
    if kept:
        conn.execute(
            text(
                "UPDATE studio_task SET input = jsonb_set(input, '{repair_pictures}', "
                "CAST(:p AS jsonb)) WHERE task_id = :t"
            ),
            {"t": attempt.task_id, "p": json.dumps(kept)},
        )


def _grant_repair(
    conn: Connection,
    attempt: Attempt,
    reason_code: str,
    detail: str | None,
    files: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Give a failed authoring attempt one short repair run, with the errors in its input."""
    task = conn.execute(
        text("SELECT status, input -> 'repair' AS repair FROM studio_task WHERE task_id = :t"),
        {"t": attempt.task_id},
    ).one()
    if task.status != "claimed":
        return None
    repair = recovery.repair_for(attempt.kind, reason_code, detail, task.repair)
    if repair is None:
        return None
    conn.execute(
        text(
            "UPDATE studio_task SET input = jsonb_set(input, '{repair}', CAST(:r AS jsonb)), "
            "max_attempts = GREATEST(max_attempts, attempts + 1) WHERE task_id = :t"
        ),
        {"t": attempt.task_id, "r": json.dumps(repair)},
    )
    kept = _repair_files(files)
    if kept:
        conn.execute(
            text(
                "UPDATE studio_task SET input = jsonb_set(input, '{repair_files}', "
                "CAST(:f AS jsonb)) WHERE task_id = :t"
            ),
            {"t": attempt.task_id, "f": json.dumps(kept)},
        )
    audit.record(
        conn,
        actor=SYSTEM,
        action="studio.task.repair_granted",
        entity_type="studio_task",
        entity_id=attempt.task_id,
        after={"attempt_id": str(attempt.attempt_id), "kind": attempt.kind},
        reason_code=reason_code,
    )
    return repair


def fail(
    conn: Connection,
    attempt: Attempt,
    *,
    failure_class: str,
    reason_code: str,
    detail: str | None,
    now: datetime,
    files: dict[str, str] | None = None,
    pictures: dict[str, str] | None = None,
) -> str:
    _keep_pictures(conn, attempt, pictures)
    repair = _grant_repair(conn, attempt, reason_code, detail, files)
    if repair is not None:
        failure_class = "retryable"
    conn.execute(
        text(
            "UPDATE studio_task_attempt SET outcome = 'failed', failure_class = :f, "
            "reason_code = :r WHERE attempt_id = :a"
        ),
        {"a": attempt.attempt_id, "f": failure_class, "r": reason_code},
    )
    status = _settle(
        conn,
        attempt.task_id,
        failure_class=failure_class,
        reason_code=reason_code,
        now=now,
        detail=detail,
    )
    audit.record(
        conn,
        actor=SYSTEM,
        action="studio.task.failed",
        entity_type="studio_task",
        entity_id=attempt.task_id,
        after={
            "attempt_id": str(attempt.attempt_id),
            "task_status": status,
            "classification": recovery.assess(failure_class, reason_code).classification,
            "next_action": recovery.assess(failure_class, reason_code).next_action,
        },
        reason=detail,
        reason_code=reason_code,
    )
    return status
