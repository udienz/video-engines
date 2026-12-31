"""The coordinator that runs the visual asset work: imports, previews and schedules.

The rows are the state. A pass claims the jobs that are due, runs one bounded unit, and writes
what happened back, so a restart resumes from the same rows without a broker or a second daemon.
A lease with a generation fences a runner that came back late: the claim bumps the generation, and
a result is written only for the attempt the row still names.

Nothing heavy runs while production may need the machine. The gate reads what the host publishes
about itself and the pass defers, leaving the queue as it was, with the reason on the job.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from ve_api.studio import cron as cron_parser
from ve_api.studio import visuals
from ve_api.visual_assets import (
    acquisition,
    demand_search,
    generated,
    generation,
    imports,
    looks,
    previews,
    registry,
    science,
    stills,
    validation,
)
from ve_api.visual_assets.imports import Deps, Outcome
from ve_api.visual_assets.settings import MIB, VisualAssetSettings, effective
from ve_orchestrator import app_settings
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_persistence import audit

log = logging.getLogger("ve_api.visual_assets.jobs")

LOCK_KEY = "visual-asset-studio-coordinator"
SYSTEM_ACTOR = audit.Actor("system", "visual-asset-studio")
# A schedule fires a job from its kind and params alone. Import needs a batch item, and preview
# needs a version, so only validate finds work without an owner in front of it; the others would
# fire jobs that cannot run.
SCHEDULABLE_KINDS = ("validate",)
POLL_SECONDS = 5.0
# What an optimization does beside the engine run: the download, the comparison and the import.
OPTIMIZE_MARGIN_SECONDS = 600
# How many recipe jobs run side by side. A step is mostly waiting for the model; a build takes
# seconds, in a process with its own memory limit.
GENERATORS = 3
# The longest engine run, and what follows it. A model call extends this by itself.
GENERATE_LEASE_SECONDS = 600
RETRYABLE = frozenset(
    {
        "visual.url_unreachable",
        "visual.preview_pending",
        "acquire.router_rate_limited",
        "acquire.router_unavailable",
        "acquire.router_timeout",
        "acquire.router_unreachable",
    }
)
VALIDATOR_VERSION = "visual.assets.workers@1"


# --- the resource gate -------------------------------------------------------------------------


@dataclass(frozen=True)
class Gate:
    """Whether heavy work may run now, and the code that says why not."""

    ok: bool
    code: str
    detail: dict[str, Any]

    def as_view(self) -> dict[str, Any]:
        return {"ok": self.ok, "code": self.code, "detail": self.detail}


def _meminfo(name: str) -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith(f"{name}:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def memory_floor(settings: VisualAssetSettings) -> int:
    """The memory that must be free before more work starts. By default it follows the machine: a
    fixed amount would keep a small one waiting forever."""
    if settings.min_available_memory_bytes is not None:
        return settings.min_available_memory_bytes
    total = _meminfo("MemTotal") or 0
    return min(max(total // 4, 1536 * MIB), 8 * 1024 * MIB)


def check_gate(settings: VisualAssetSettings, storage_dir: Path | None = None) -> Gate:
    """Read the host's own numbers, and the status file when production is beside us."""
    if settings.resource_gate == "permissive":
        return Gate(True, "resource.permissive", {})
    detail: dict[str, Any] = {}
    status_file = settings.resource_status_file
    # No configured file means nobody publishes a status here; a configured one must be trusted.
    if status_file is not None:
        if not status_file.is_file():
            return Gate(False, "resource.unknown", {"reason": "no status file"})
        try:
            published = json.loads(status_file.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            return Gate(False, "resource.unknown", {"reason": f"unreadable: {type(exc).__name__}"})
        detail["published"] = published
        try:
            age = max(0.0, time.time() - status_file.stat().st_mtime)
        except OSError as exc:
            return Gate(False, "resource.unknown", {"reason": f"unreadable: {type(exc).__name__}"})
        detail["status_age_seconds"] = round(age, 1)
        if age > settings.resource_status_max_age_seconds:
            # A publisher that stopped is not evidence that production is idle. The work waits for
            # a fresh status, and the reason names the age so the owner can see the writer died.
            return Gate(False, "resource.status_stale", detail)
        if published.get("production_busy"):
            return Gate(False, "resource.production_busy", detail)
    return _headroom(settings, storage_dir, detail)


def _headroom(
    settings: VisualAssetSettings, storage_dir: Path | None, detail: dict[str, Any]
) -> Gate:
    """Whether this host has the memory and the disk for more work."""
    status_file = settings.resource_status_file
    available, required = _meminfo("MemAvailable"), memory_floor(settings)
    detail["mem_available_bytes"] = available
    detail["mem_required_bytes"] = required
    if available is not None and available < required:
        return Gate(False, "resource.memory_low", detail)
    target = storage_dir or (status_file.parent if status_file is not None else Path("/"))
    try:
        free = shutil.disk_usage(target).free
    except OSError:
        free = None
    detail["disk_free_bytes"] = free
    if free is not None and free < settings.min_free_disk_bytes:
        return Gate(False, "resource.disk_low", detail)
    return Gate(True, "resource.ok", detail)


# --- schedules ----------------------------------------------------------------------------------


def _cron(text_value: str) -> cron_parser.Cron:
    try:
        return cron_parser.parse(text_value)
    except ValueError as exc:
        raise UnprocessableError(str(exc), code="visual.cron_invalid") from exc


def next_fire(cron_text: str, after: datetime) -> datetime:
    return cron_parser.next_after(_cron(cron_text), after)


def create_schedule(
    conn: Connection,
    *,
    name: str,
    cron_text: str,
    kind: str,
    params: dict[str, Any],
    enabled: bool,
    actor: audit.Actor,
    now: datetime,
) -> UUID:
    if kind not in SCHEDULABLE_KINDS:
        raise UnprocessableError(
            f"A schedule cannot fire a {kind} job: it needs an item the owner picks first",
            code="visual.schedule_kind_unsupported",
        )
    taken = conn.execute(
        text("SELECT 1 FROM visual_asset_schedule WHERE name = :name"), {"name": name}
    ).one_or_none()
    if taken is not None:
        raise ConflictError("A schedule with that name exists", code="visual.schedule_name_taken")
    schedule_id = registry_uuid()
    nxt = next_fire(cron_text, now) if enabled else None
    conn.execute(
        text(
            "INSERT INTO visual_asset_schedule (id, name, cron, kind, params, enabled, "
            "next_fire_at, created_by, created_at, updated_at) VALUES (:id, :name, :cron, :kind, "
            "CAST(:params AS jsonb), :enabled, :next, :by, :now, :now)"
        ),
        {
            "id": schedule_id,
            "name": name,
            "cron": cron_text,
            "kind": kind,
            "params": json.dumps(params),
            "enabled": enabled,
            "next": nxt,
            "by": f"{actor.type}:{actor.id}",
            "now": now,
        },
    )
    audit.record(
        conn,
        actor=actor,
        action="visual_asset.schedule.created",
        entity_type="visual_asset_schedule",
        entity_id=schedule_id,
        after={"name": name, "cron": cron_text, "kind": kind, "enabled": enabled},
    )
    return schedule_id


def update_schedule(
    conn: Connection,
    *,
    schedule_id: UUID,
    enabled: bool | None,
    cron_text: str | None,
    params: dict[str, Any] | None,
    actor: audit.Actor,
    now: datetime,
) -> None:
    row = conn.execute(
        text("SELECT name, cron, enabled FROM visual_asset_schedule WHERE id = :id FOR UPDATE"),
        {"id": schedule_id},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such schedule", code="visual.schedule_not_found")
    chosen_cron = cron_text or str(row.cron)
    chosen_enabled = bool(row.enabled) if enabled is None else enabled
    nxt = next_fire(chosen_cron, now) if chosen_enabled else None
    conn.execute(
        text(
            "UPDATE visual_asset_schedule SET cron = :cron, enabled = :enabled, "
            "params = CAST(:params AS jsonb), next_fire_at = :next, updated_at = :now "
            "WHERE id = :id"
        ),
        {
            "id": schedule_id,
            "cron": chosen_cron,
            "enabled": chosen_enabled,
            "params": json.dumps(params if params is not None else {}),
            "next": nxt,
            "now": now,
        },
    )
    audit.record(
        conn,
        actor=actor,
        action="visual_asset.schedule.updated",
        entity_type="visual_asset_schedule",
        entity_id=schedule_id,
        after={"cron": chosen_cron, "enabled": chosen_enabled},
    )


def delete_schedule(conn: Connection, *, schedule_id: UUID, actor: audit.Actor) -> None:
    done = conn.execute(
        text("DELETE FROM visual_asset_schedule WHERE id = :id RETURNING name"),
        {"id": schedule_id},
    ).one_or_none()
    if done is None:
        raise NotFoundError("No such schedule", code="visual.schedule_not_found")
    audit.record(
        conn,
        actor=actor,
        action="visual_asset.schedule.deleted",
        entity_type="visual_asset_schedule",
        entity_id=schedule_id,
        after={"name": done.name},
    )


def fire_schedules(conn: Connection, now: datetime) -> int:
    """Create the jobs of the schedules whose instant has come. A repeated tick fires once."""
    rows = list(
        conn.execute(
            text(
                "SELECT id, cron, kind, params, last_fire_key, next_fire_at "
                "FROM visual_asset_schedule WHERE enabled AND "
                "(next_fire_at IS NULL OR next_fire_at <= :now) "
                "ORDER BY next_fire_at NULLS FIRST FOR UPDATE SKIP LOCKED"
            ),
            {"now": now},
        )
    )
    fired = 0
    for row in rows:
        if row.kind not in SCHEDULABLE_KINDS:
            # A row saved before the kinds were narrowed never produced a usable job: stop it
            # rather than fire a failure on every tick.
            conn.execute(
                text(
                    "UPDATE visual_asset_schedule SET enabled = false, next_fire_at = NULL, "
                    "updated_at = :now WHERE id = :id"
                ),
                {"id": row.id, "now": now},
            )
            audit.record(
                conn,
                actor=SYSTEM_ACTOR,
                action="visual_asset.schedule.disabled",
                entity_type="visual_asset_schedule",
                entity_id=row.id,
                after={"kind": row.kind, "reason": "visual.schedule_kind_unsupported"},
            )
            continue
        instant = row.next_fire_at or now
        fire_key = instant.astimezone(UTC).isoformat()
        if row.last_fire_key == fire_key:
            conn.execute(
                text(
                    "UPDATE visual_asset_schedule SET next_fire_at = :next, updated_at = :now "
                    "WHERE id = :id"
                ),
                {"id": row.id, "next": next_fire(row.cron, instant), "now": now},
            )
            continue
        job_id = registry_uuid()
        conn.execute(
            text(
                "INSERT INTO visual_asset_job (id, kind, status, params, attempts, "
                "next_attempt_at, generation, created_by, created_at, updated_at) VALUES "
                "(:id, :kind, 'queued', CAST(:params AS jsonb), 0, :now, 0, :by, :now, :now)"
            ),
            {
                "id": job_id,
                "kind": row.kind,
                "params": json.dumps({**(row.params or {}), "schedule_id": str(row.id)}),
                "by": f"schedule:{row.id}",
                "now": now,
            },
        )
        conn.execute(
            text(
                "UPDATE visual_asset_schedule SET last_fire_key = :key, last_fired_at = :now, "
                "next_fire_at = :next, updated_at = :now WHERE id = :id"
            ),
            {"id": row.id, "key": fire_key, "next": next_fire(row.cron, instant), "now": now},
        )
        fired += 1
    return fired


# --- claiming and finishing ---------------------------------------------------------------------


@dataclass(frozen=True)
class Claim:
    id: UUID
    kind: str
    version_id: UUID | None
    batch_item_id: UUID | None
    params: dict[str, Any]
    result: dict[str, Any]
    attempts: int
    generation: int
    created_by: str
    started_at: datetime | None


def _claimed(
    conn: Connection,
    now: datetime,
    limit: int,
    settings: VisualAssetSettings,
    lane: str = "work",
    lease_seconds: int | None = None,
) -> list[Claim]:
    """Claim due jobs of one lane: ``generate``, ``optimize``, or ``work`` for all the others.
    Never two lanes in one claim, because a slow job would outlast the lease of one beside it."""
    rows = list(
        conn.execute(
            text(
                """
                WITH due AS (
                    SELECT id FROM visual_asset_job
                     WHERE CASE WHEN kind = 'generate' THEN 'generate'
                                WHEN result->>'lane' = 'optimize' THEN 'optimize'
                                ELSE 'work' END = :lane
                       AND ((status IN ('queued', 'retry_wait')
                            AND next_attempt_at <= :now
                            AND (lease_expires_at IS NULL OR lease_expires_at < :now))
                        -- A running row is only claimable again when its lease has expired:
                        -- a live lease means another runner is still executing this attempt.
                        OR (status = 'running'
                            AND lease_expires_at IS NOT NULL
                            AND lease_expires_at < :now))
                     ORDER BY next_attempt_at, created_at
                     FOR UPDATE SKIP LOCKED
                     LIMIT :limit
                )
                UPDATE visual_asset_job job
                   SET status = 'running', lease_owner = :owner,
                       lease_expires_at = :lease,
                       generation = job.generation + 1,
                       started_at = COALESCE(job.started_at, :now),
                       -- A job that is running has no reason to show: the gate's word or the
                       -- previous refusal belonged to an earlier attempt.
                       reason = NULL,
                       updated_at = :now
                  FROM due
                 WHERE job.id = due.id
                RETURNING job.id, job.kind, job.version_id, job.batch_item_id, job.params,
                          job.result, job.attempts, job.generation, job.created_by, job.started_at
                """
            ),
            {
                "now": now,
                "limit": limit,
                "lane": lane,
                "owner": LOCK_KEY,
                "lease": now + timedelta(seconds=lease_seconds or settings.job_lease_seconds),
            },
        )
    )
    return [
        Claim(
            id=row.id,
            kind=row.kind,
            version_id=row.version_id,
            batch_item_id=row.batch_item_id,
            params=dict(row.params or {}),
            result=dict(row.result or {}),
            attempts=row.attempts,
            generation=row.generation,
            created_by=row.created_by,
            started_at=row.started_at,
        )
        for row in rows
    ]


def _fence(conn: Connection, claim: Claim, now: datetime) -> bool:
    """Whether this attempt may still write: the row names it and its lease has not expired."""
    row = conn.execute(
        text(
            "SELECT generation, lease_owner, lease_expires_at FROM visual_asset_job "
            "WHERE id = :id FOR UPDATE"
        ),
        {"id": claim.id},
    ).one_or_none()
    if row is None or row.generation != claim.generation or row.lease_owner != LOCK_KEY:
        return False
    return row.lease_expires_at is None or row.lease_expires_at >= now


def _retry_after_hint(detail: dict[str, Any] | None) -> float | None:
    """A provider retry hint in seconds, when the failure detail carries a valid one."""
    raw = (detail or {}).get("retry_after_seconds")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw) if raw >= 0 else None


def _finish(
    conn: Connection,
    claim: Claim,
    *,
    ok: bool,
    code: str | None,
    detail: dict[str, Any] | None,
    now: datetime,
    settings: VisualAssetSettings,
) -> None:
    """Settle one attempt: success, a wait before another try, or a final failure."""
    # The lease is checked against the real clock at the moment of the write, not the instant the
    # tick began: a dispatch can outlive its lease while it is still doing work.
    checked_at = max(now, datetime.now(UTC))
    if not _fence(conn, claim, checked_at):
        log.info("attempt of job %s is stale; leaving the row to its owner", claim.id)
        return
    if ok:
        conn.execute(
            text(
                "UPDATE visual_asset_job SET status = 'succeeded', finished_at = :now, "
                "result = CAST(:result AS jsonb), reason = NULL, lease_owner = NULL, "
                "lease_expires_at = NULL, updated_at = :now WHERE id = :id"
            ),
            {"id": claim.id, "now": now, "result": json.dumps(detail or {})},
        )
        # The job row keeps the full schedule history. Only a scheduled check that
        # observed no change is quiet. Manual runs, new results and failures stay audited.
        if (
            claim.kind == "validate"
            and claim.created_by.startswith("schedule:")
            and detail is not None
            and detail.get("changed") == 0
        ):
            return
        audit.record(
            conn,
            actor=SYSTEM_ACTOR,
            action="visual_asset.job.succeeded",
            entity_type="visual_asset_job",
            entity_id=claim.id,
            after=detail or {},
        )
        return
    attempts = claim.attempts + 1
    retryable = code in RETRYABLE and attempts < settings.job_max_attempts
    hint = _retry_after_hint(detail)
    if hint is not None and hint > settings.job_retry_horizon_seconds:
        # A provider cooldown past the recovery horizon is escalated, not waited out or ignored.
        retryable = False
        detail = {**(detail or {}), "next_action": "wait for the provider to recover, then retry"}
    if retryable:
        backoff = settings.job_backoff_seconds[
            min(attempts - 1, len(settings.job_backoff_seconds) - 1)
        ]
        delay = max(float(backoff), hint or 0.0)
        conn.execute(
            text(
                "UPDATE visual_asset_job SET status = 'retry_wait', attempts = :attempts, "
                "reason = :code, finished_at = NULL, lease_owner = NULL, lease_expires_at = NULL, "
                "next_attempt_at = :next, updated_at = :now WHERE id = :id"
            ),
            {
                "id": claim.id,
                "attempts": attempts,
                "code": code,
                "next": now + timedelta(seconds=delay),
                "now": now,
            },
        )
    else:
        conn.execute(
            text(
                "UPDATE visual_asset_job SET status = 'failed', attempts = :attempts, "
                "reason = :code, finished_at = :now, "
                "result = CAST(:result AS jsonb), lease_owner = NULL, lease_expires_at = NULL, "
                "updated_at = :now WHERE id = :id"
            ),
            {
                "id": claim.id,
                "attempts": attempts,
                "code": code,
                "now": now,
                # The last refusal is what the owner acts on, so it stays on the row.
                "result": json.dumps(
                    {"error": {"code": code, "detail": detail or {}, "attempts": attempts}}
                ),
            },
        )
    audit.record(
        conn,
        actor=SYSTEM_ACTOR,
        action="visual_asset.job.failed",
        entity_type="visual_asset_job",
        entity_id=claim.id,
        reason=code,
        after={"detail": detail or {}, "attempts": attempts, "retry": retryable},
    )


def _defer(conn: Connection, gate: Gate, now: datetime) -> None:
    """Say on the due jobs why they were not claimed, so the queue shows the truth."""
    conn.execute(
        text(
            "UPDATE visual_asset_job SET reason = :code, updated_at = :now "
            "WHERE status = 'queued' AND next_attempt_at <= :now "
            "AND (reason IS NULL OR reason <> :code)"
        ),
        {"code": gate.code, "now": now},
    )


# --- one unit -----------------------------------------------------------------------------------


def _validate_version(deps: Deps, version_id: UUID, actor: audit.Actor, now: datetime) -> Outcome:
    """Re-run the technical checks of a version and record the answer as a validation."""
    with deps.engine.connect() as conn:
        source = previews.source_of(conn, deps.store, version_id)
    with tempfile.TemporaryDirectory(prefix="visual-validate-") as scratch:
        path = Path(scratch) / f"version.{source.format or 'bin'}"
        path.write_bytes(source.data)
        check = validation.inspect(
            path,
            declared=source.format or None,
            max_bytes=deps.settings.max_item_bytes,
            max_pixels=deps.settings.max_image_pixels,
            max_texture=deps.settings.max_texture_dimension,
            max_svg_bytes=deps.settings.max_svg_bytes,
        )
    with deps.engine.begin() as conn:
        registry.version(conn, version_id)
        # A version's bytes never change and this constant versions the validator, so the same
        # answer is not worth a second row or audit event: a schedule running this check again
        # and again would otherwise bury every other event in the log.
        previous = conn.execute(
            text(
                "SELECT id, result, detail FROM visual_asset_validation "
                "WHERE version_id = :v AND validator_version = :vv AND kind = 'technical' "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"v": version_id, "vv": VALIDATOR_VERSION},
        ).one_or_none()
        if (
            previous is not None
            and previous.result == check.result
            and dict(previous.detail) == check.detail
        ):
            return Outcome(
                ok=check.result != "fail",
                version_id=version_id,
                code=None if check.result != "fail" else "visual.validation_failed",
                detail={"validation_id": str(previous.id), "result": check.result, "reused": True},
            )
        validation_id = registry.record_validation(
            conn,
            version_id=version_id,
            validator_version=VALIDATOR_VERSION,
            kind="technical",
            result=check.result,
            detail=check.detail,
        )
        audit.record(
            conn,
            actor=actor,
            action="visual_asset.version.validated",
            entity_type="visual_asset_version",
            entity_id=version_id,
            after={"validation_id": str(validation_id), "result": check.result},
        )
    return Outcome(
        ok=check.result != "fail",
        version_id=version_id,
        code=None if check.result != "fail" else "visual.validation_failed",
        detail={"validation_id": str(validation_id), "result": check.result, **check.detail},
    )


def _run_validate(deps: Deps, claim: Claim, actor: audit.Actor, now: datetime) -> Outcome:
    version_ids: list[UUID] = []
    if claim.version_id is not None:
        version_ids.append(claim.version_id)
    else:
        with deps.engine.connect() as conn:
            version_ids = [
                row.id
                for row in conn.execute(
                    text(
                        "SELECT id FROM visual_asset_version WHERE status = 'draft' "
                        "ORDER BY created_at LIMIT 25"
                    )
                )
            ]
    outcomes = [_validate_version(deps, version_id, actor, now) for version_id in version_ids]
    failed = [out for out in outcomes if not out.ok]
    return Outcome(
        ok=not failed,
        code=failed[0].code if failed else None,
        detail={
            "checked": len(outcomes),
            "failed": len(failed),
            "changed": sum(out.detail.get("reused") is not True for out in outcomes),
        },
    )


def _actor_of(created_by: str) -> audit.Actor:
    kind, _, ident = created_by.partition(":")
    return audit.Actor("user" if kind == "user" else "system", ident or created_by)


def _dispatch_acquire(deps: Deps, claim: Claim, actor: audit.Actor) -> None:
    """Run the acquisition steps remaining in the persisted checkpoint of this attempt."""
    from ve_api.visual_assets import router_client

    attempt_now = datetime.now(UTC)
    with deps.engine.connect() as conn:
        enabled = acquisition.acquire_enabled(conn, deps.settings)
    if not enabled:
        with deps.engine.begin() as conn:
            acquisition.mark_outcome(
                conn,
                claim.id,
                claim.generation,
                acquisition.StepOutcome(
                    "needs_action",
                    "acquire.disabled",
                    {"next_action": "turn on visual.acquire.enabled in Settings, then retry"},
                ),
                attempt_now,
            )
        return
    fallback_count = 0
    caller = deps.acquire_router
    # An entry a demand search already matched has no model step, so it needs no router.
    if caller is None and not (claim.params or {}).get("chosen"):
        code = "acquire.router_unconfigured"
        detail: dict[str, Any] = {}
        target = None
        with deps.engine.connect() as conn:
            try:
                target = acquisition.default_router(conn, deps.vault, deps.settings)
                target.validated()
                fallback_count = len(target.fallbacks)
            except Exception as exc:  # vault unavailable is an explicit refusal, not a crash
                code = getattr(exc, "code", "acquire.router_unconfigured")
                target = None
                detail = {"reason": type(exc).__name__}
        if target is None:
            with deps.engine.begin() as conn:
                acquisition.mark_outcome(
                    conn,
                    claim.id,
                    claim.generation,
                    acquisition.StepOutcome(
                        "needs_action",
                        str(code),
                        {
                            "next_action": "set the router URL, model and key in Settings, "
                            "then retry",
                            **detail,
                        },
                    ),
                    attempt_now,
                )
            return

        def still_owned() -> bool:
            with deps.engine.begin() as conn:
                return _fence(conn, claim, datetime.now(UTC))

        def caller(step: str, payload: dict[str, Any], limits: Any, budget: Any) -> Any:
            return router_client.complete_json(
                target,
                can_retry=still_owned,
                step=step,
                system=acquisition.SYSTEM_PROMPTS[step],
                payload=payload,
                schema=acquisition.STEP_SCHEMAS[step],
                timeout_seconds=min(60.0, float(limits.max_active_seconds)),
                max_attempts=int(budget.get("max_attempts", 2)),
            )

    outcome = acquisition.advance(
        # A plain namespace keeps the router callable an object, not a bound method.
        SimpleNamespace(
            engine=deps.engine,
            store=deps.store,
            storage=deps.storage,
            settings=deps.settings,
            vault=deps.vault,
            fallback_count=fallback_count,
            acquire_router=caller,
            acquire_fetch=deps.acquire_fetch,
        ),
        claim,
        actor,
        attempt_now,
    )
    if outcome.status == "succeeded":
        return
    if outcome.status == "deferred":
        _queue_optimization(deps, claim)
        return
    if outcome.status == "needs_action":
        with deps.engine.begin() as conn:
            acquisition.mark_outcome(conn, claim.id, claim.generation, outcome, datetime.now(UTC))
        return
    if outcome.code in ("acquire.cancelled", "acquire.lease_lost"):
        return
    with deps.engine.begin() as conn:
        _finish(
            conn,
            claim,
            ok=False,
            code=outcome.code,
            detail=outcome.detail or {},
            now=datetime.now(UTC),
            settings=deps.settings,
        )


def _queue_optimization(deps: Deps, claim: Claim) -> None:
    """Hand the job to the optimizer lane. No Video waits for a model that is being shrunk."""
    now = datetime.now(UTC)
    demand_id = claim.params.get("demand_id")
    with deps.engine.begin() as conn:
        if not _fence(conn, claim, now):
            return
        conn.execute(
            text(
                "UPDATE visual_asset_job SET status = 'queued', reason = :code, "
                "next_attempt_at = :now, lease_owner = NULL, lease_expires_at = NULL, "
                "updated_at = :now WHERE id = :id"
            ),
            {"id": claim.id, "now": now, "code": acquisition.OPTIMIZING},
        )
        if demand_id:
            demand_search.optimizing(conn, UUID(demand_id), now)
        audit.record(
            conn,
            actor=SYSTEM_ACTOR,
            action="visual_asset.job.optimization_queued",
            entity_type="visual_asset_job",
            entity_id=claim.id,
            after={"demand_id": demand_id},
        )


def _dispatch_generate(deps: Deps, claim: Claim) -> None:
    """One step of a generated model; a job with more to do is queued again with its checkpoint."""
    step = generation.run(deps, claim)
    now = datetime.now(UTC)
    with deps.engine.begin() as conn:
        if step.again:
            if not _fence(conn, claim, now):
                return
            conn.execute(
                text(
                    "UPDATE visual_asset_job SET status = 'queued', "
                    "result = CAST(:result AS jsonb), next_attempt_at = :now, lease_owner = NULL, "
                    "lease_expires_at = NULL, updated_at = :now WHERE id = :id"
                ),
                {"id": claim.id, "now": now, "result": json.dumps(step.checkpoint)},
            )
            return
        if step.code in RETRYABLE:  # the checkpoint stays for the next try
            conn.execute(
                text("UPDATE visual_asset_job SET result = CAST(:r AS jsonb) WHERE id = :id"),
                {"id": claim.id, "r": json.dumps(step.checkpoint)},
            )
        _finish(
            conn,
            claim,
            ok=step.ok,
            code=step.code,
            # The recipe text is kept with the registered model, not in the audit trail.
            detail={k: v for k, v in step.checkpoint.items() if k not in ("recipe", "previous")},
            now=now,
            settings=deps.settings,
        )


def _dispatch(deps: Deps, claim: Claim, now: datetime) -> None:
    """Run one claimed unit, outside the claim transaction."""
    actor = _actor_of(claim.created_by)
    if claim.kind == "acquire":
        _dispatch_acquire(deps, claim, actor)
        return
    if claim.kind == "generate":
        _dispatch_generate(deps, claim)
        return
    if claim.kind == "import":
        if claim.batch_item_id is None:
            with deps.engine.begin() as conn:
                _finish(
                    conn,
                    claim,
                    ok=False,
                    code="visual.batch_item_missing",
                    detail={},
                    now=now,
                    settings=deps.settings,
                )
            return
        outcome = imports.process_item(
            deps, batch_item_id=claim.batch_item_id, actor=actor, now=now
        )
        with deps.engine.begin() as conn:
            _finish(
                conn,
                claim,
                ok=outcome.ok,
                code=outcome.code,
                detail={
                    "asset_id": str(outcome.asset_id) if outcome.asset_id else None,
                    "version_id": str(outcome.version_id) if outcome.version_id else None,
                    "reused": outcome.reused,
                    "quarantined": outcome.quarantined,
                    **outcome.detail,
                },
                now=now,
                settings=deps.settings,
            )
        return
    if claim.kind == "validate":
        outcome = _run_validate(deps, claim, actor, now)
        with deps.engine.begin() as conn:
            _finish(
                conn,
                claim,
                ok=outcome.ok,
                code=outcome.code,
                detail=outcome.detail,
                now=now,
                settings=deps.settings,
            )
        return
    # A preview: start it once, then poll the instance it started.
    if not (claim.result or {}).get("instance_id"):
        if claim.version_id is None:
            with deps.engine.begin() as conn:
                _finish(
                    conn,
                    claim,
                    ok=False,
                    code="visual.version_missing",
                    detail={},
                    now=now,
                    settings=deps.settings,
                )
            return
        try:
            started = previews.start(deps, job_id=claim.id, actor=actor, now=now)
        except Exception as exc:  # a refusal is a normal outcome, not a crashed pass
            code = getattr(exc, "code", "visual.preview_start_failed")
            detail = getattr(exc, "details", {}) or {"message": str(exc)}
            with deps.engine.begin() as conn:
                _finish(
                    conn, claim, ok=False, code=code, detail=detail, now=now, settings=deps.settings
                )
            return
        with deps.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE visual_asset_job SET next_attempt_at = :next, lease_owner = NULL, "
                    "lease_expires_at = :next, updated_at = :now WHERE id = :id"
                ),
                {"id": claim.id, "next": now + timedelta(seconds=POLL_SECONDS), "now": now},
            )
        log.info("preview %s started instance %s", claim.id, started.instance_id)
        return
    progress = previews.advance(deps, job_id=claim.id, now=now)
    if progress.state == "pending":
        with deps.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE visual_asset_job SET next_attempt_at = :next, lease_owner = NULL, "
                    "lease_expires_at = :next, updated_at = :now WHERE id = :id"
                ),
                {"id": claim.id, "next": now + timedelta(seconds=POLL_SECONDS), "now": now},
            )
        return
    if progress.state == "succeeded":
        with deps.engine.begin() as conn:
            audit.record(
                conn,
                actor=SYSTEM_ACTOR,
                action="visual_asset.job.succeeded",
                entity_type="visual_asset_job",
                entity_id=claim.id,
                after=progress.detail or {},
            )
        return
    with deps.engine.begin() as conn:
        _finish(
            conn,
            claim,
            ok=False,
            code=progress.code,
            detail=progress.detail or {},
            now=now,
            settings=deps.settings,
        )


# --- the pass -----------------------------------------------------------------------------------


def _generation_may_run(
    gate: Gate, settings: VisualAssetSettings, storage_dir: Path | None
) -> bool:
    """A recipe is one model call and a build of seconds, so it does not wait for production to be
    idle the way renders do. Too little memory or disk still stops it."""
    if gate.code in ("resource.memory_low", "resource.disk_low"):
        return False
    return _headroom(settings, storage_dir, {}).ok


def _run(deps: Deps, claims: list[Claim], now: datetime) -> int:
    ran = 0
    for claim in claims:
        try:
            _dispatch(deps, claim, now)
            ran += 1
        except Exception:
            log.exception("job %s failed in the coordinator", claim.id)
            with deps.engine.begin() as conn:
                _finish(
                    conn,
                    claim,
                    ok=False,
                    code="visual.job_crashed",
                    detail={"error": "the coordinator could not run this job"},
                    now=now,
                    settings=deps.settings,
                )
    return ran


def tick(deps: Deps, *, storage_dir: Path | None = None) -> int:
    """One pass: fire schedules, respect the gate, claim what is due, run it. Returns jobs run."""
    now = datetime.now(UTC)
    with deps.engine.connect() as conn:  # the owner's limits apply from this pass on
        deps = replace(deps, settings=effective(conn, deps.settings))
    try:  # the end of a Video's wait does not depend on a free machine
        with deps.engine.begin() as conn:
            visuals.release_waiting(conn, now)
    except Exception:
        log.exception("the Videos waiting for models could not be released")
    gate = check_gate(deps.settings, storage_dir)
    with deps.engine.begin() as conn:
        locked = conn.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"), {"key": LOCK_KEY}
        ).scalar()
        if not locked:
            return 0
        fire_schedules(conn, now)
        if not gate.ok:
            _defer(conn, gate, now)
            if not _generation_may_run(gate, deps.settings, storage_dir):
                return 0
        claims = _claimed(conn, now, deps.settings.jobs_batch, deps.settings) if gate.ok else []
    ran = _run(deps, claims, now)
    if gate.ok:
        demand_search.advance(deps, now)
    stills.render_one(deps, now)  # seconds of work a package may be waiting for
    if not gate.ok:
        return ran
    # The owner's own work goes first. A preview only waits for the render worker, for minutes at a
    # time, so it does not hold the library back.
    if (
        all(claim.kind == "preview" for claim in claims)
        and science.seed_one(deps) is None
        and generated.adopt_one(deps) is None
    ):
        looks.check_library(deps, now)
    return ran


def generate_one(deps: Deps, *, storage_dir: Path | None = None) -> bool:
    """Run one step of one recipe job. It is apart from ``tick``: a model call takes minutes, and
    a Video waits for its slowest drawing."""
    with deps.engine.connect() as conn:
        deps = replace(deps, settings=effective(conn, deps.settings))
    gate = check_gate(deps.settings, storage_dir)
    if not gate.ok and not _generation_may_run(gate, deps.settings, storage_dir):
        return False
    now = datetime.now(UTC)
    with deps.engine.begin() as conn:
        claims = _claimed(conn, now, 1, deps.settings, "generate", GENERATE_LEASE_SECONDS)
    _run(deps, claims, now)
    return bool(claims)


def optimize_one(deps: Deps, *, storage_dir: Path | None = None) -> bool:
    """Run one due model optimization. It is apart from ``tick``: it takes tens of minutes."""
    with deps.engine.connect() as conn:
        deps = replace(deps, settings=effective(conn, deps.settings))
    if not check_gate(deps.settings, storage_dir).ok:
        return False
    now = datetime.now(UTC)
    with deps.engine.begin() as conn:
        minutes = app_settings.model3d(app_settings.stored(conn)).shrink_minutes
        lease = minutes * 60 + OPTIMIZE_MARGIN_SECONDS
        claims = _claimed(conn, now, 1, deps.settings, "optimize", lease)
        if not claims:
            return False
        claim = claims[0]
        # A run that dies with the process leaves no failure behind, so the runs are counted.
        runs = int(claim.result.get("runs") or 0) + 1
        claim = replace(claim, result={**claim.result, "runs": runs})
        conn.execute(
            text("UPDATE visual_asset_job SET result = CAST(:r AS jsonb) WHERE id = :id"),
            {"r": json.dumps(claim.result), "id": claim.id},
        )
        if runs > deps.settings.job_max_attempts:
            _finish(
                conn,
                claim,
                ok=False,
                code="visual.optimize_interrupted",
                detail={"runs": runs - 1},
                now=now,
                settings=deps.settings,
            )
            return True
    _run(deps, [claim], now)
    return True


async def _repeat(
    work: Callable[..., Any],
    deps: Deps,
    stop: asyncio.Event,
    storage_dir: Path | None,
    *,
    eager: bool = False,
) -> None:
    """Run passes until stopped. A failed pass is logged and the next one tries again.
    ``eager`` starts the next pass at once while there is work."""
    while not stop.is_set():
        try:
            worked = await asyncio.to_thread(work, deps, storage_dir=storage_dir)
            if eager and worked:
                continue
        except Exception:
            log.exception("visual asset pass failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=deps.settings.jobs_interval_seconds)
        except TimeoutError:
            continue


async def run_coordinator(deps: Deps, stop: asyncio.Event, storage_dir: Path | None = None) -> None:
    await _repeat(tick, deps, stop, storage_dir)


async def run_generators(deps: Deps, stop: asyncio.Event, storage_dir: Path | None = None) -> None:
    """Each loop takes the next due step on its own, so no job waits for another one's call."""
    await asyncio.gather(
        *(_repeat(generate_one, deps, stop, storage_dir, eager=True) for _ in range(GENERATORS))
    )


async def run_optimizer(deps: Deps, stop: asyncio.Event, storage_dir: Path | None = None) -> None:
    await _repeat(optimize_one, deps, stop, storage_dir)


# --- owner actions on a job ---------------------------------------------------------------------


def _job(conn: Connection, job_id: UUID) -> Any:
    row = conn.execute(
        text("SELECT id, kind, status FROM visual_asset_job WHERE id = :id FOR UPDATE"),
        {"id": job_id},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such job", code="visual.job_not_found")
    return row


def pause(conn: Connection, *, job_id: UUID, actor: audit.Actor, now: datetime) -> None:
    row = _job(conn, job_id)
    if row.status == "paused":
        return
    if row.status not in ("queued", "retry_wait"):
        raise ConflictError(
            "A running job cannot be paused; wait for it to finish or cancel it",
            code="visual.job_not_pausable",
        )
    conn.execute(
        text("UPDATE visual_asset_job SET status = 'paused', updated_at = :now WHERE id = :id"),
        {"id": job_id, "now": now},
    )
    audit.record(
        conn,
        actor=actor,
        action="visual_asset.job.paused",
        entity_type="visual_asset_job",
        entity_id=job_id,
        after={"from": row.status},
    )


def resume(conn: Connection, *, job_id: UUID, actor: audit.Actor, now: datetime) -> None:
    row = _job(conn, job_id)
    if row.status != "paused":
        raise ConflictError("Only a paused job resumes", code="visual.job_not_paused")
    conn.execute(
        text(
            "UPDATE visual_asset_job SET status = 'queued', reason = NULL, next_attempt_at = :now, "
            "updated_at = :now WHERE id = :id"
        ),
        {"id": job_id, "now": now},
    )
    audit.record(
        conn,
        actor=actor,
        action="visual_asset.job.resumed",
        entity_type="visual_asset_job",
        entity_id=job_id,
        after={},
    )


def cancel(
    conn: Connection, *, job_id: UUID, actor: audit.Actor, now: datetime, reason: str | None = None
) -> None:
    row = _job(conn, job_id)
    if "cancel" not in allowed_actions(row.status):
        raise ConflictError("The job is already finished", code="visual.job_not_cancellable")
    conn.execute(
        text(
            "UPDATE visual_asset_job SET status = 'cancelled', finished_at = :now, "
            "lease_owner = NULL, lease_expires_at = NULL, updated_at = :now WHERE id = :id"
        ),
        {"id": job_id, "now": now},
    )
    audit.record(
        conn,
        actor=actor,
        action="visual_asset.job.cancelled",
        entity_type="visual_asset_job",
        entity_id=job_id,
        after={"from": row.status},
        reason=reason,
    )


def retry(conn: Connection, *, job_id: UUID, actor: audit.Actor, now: datetime) -> None:
    row = _job(conn, job_id)
    if row.status not in ("failed", "cancelled", "needs_action"):
        raise ConflictError("Only a finished job is retried", code="visual.job_not_retryable")
    conn.execute(
        text(
            "UPDATE visual_asset_job SET status = 'queued', attempts = 0, reason = NULL, "
            "result = result - 'runs', "
            "next_attempt_at = :now, finished_at = NULL, updated_at = :now WHERE id = :id"
        ),
        {"id": job_id, "now": now},
    )
    audit.record(
        conn,
        actor=actor,
        action="visual_asset.job.retried",
        entity_type="visual_asset_job",
        entity_id=job_id,
        after={},
    )


def registry_uuid() -> UUID:
    from uuid import uuid4

    return uuid4()


def storage_dir_of() -> Path | None:
    """Where the artifact store writes, when it is a filesystem: the gate measures its disk."""
    directory = os.environ.get("VE_STORAGE_DIR")
    return Path(directory) if directory else None


def job_events(conn: Connection, job_id: UUID) -> list[dict[str, Any]]:
    rows = conn.execute(
        text(
            "SELECT action, reason, after, occurred_at, actor_type, actor_id FROM audit_event "
            "WHERE entity_type = 'visual_asset_job' AND entity_id = CAST(:id AS text) "
            "ORDER BY occurred_at LIMIT 200"
        ),
        {"id": job_id},
    )
    return [
        {
            "action": row.action,
            "reason": row.reason,
            "detail": dict(row.after or {}),
            "at": row.occurred_at,
            "actor": f"{row.actor_type}:{row.actor_id}",
        }
        for row in rows
    ]


def allowed_actions(status: str) -> list[str]:
    """What the owner may do with a job in this state. The page offers only these."""
    actions: list[str] = []
    if status in ("queued", "retry_wait"):
        actions.append("pause")
    if status == "paused":
        actions.append("resume")
    if status not in ("succeeded", "failed", "cancelled"):
        actions.append("cancel")
    if status in ("failed", "cancelled", "needs_action"):
        actions.append("retry")
    return actions


def job_view(conn: Connection, row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "status": row.status,
        "version_id": row.version_id,
        "batch_id": row.batch_id,
        "batch_item_id": row.batch_item_id,
        "fingerprint": row.fingerprint,
        "reason": row.reason,
        "attempts": row.attempts,
        "generation": row.generation,
        "params": dict(row.params or {}),
        "result": dict(row.result or {}),
        "next_attempt_at": row.next_attempt_at,
        "lease_expires_at": row.lease_expires_at,
        "created_at": row.created_at,
        "started_at": row.started_at,
        "finished_at": row.finished_at,
        "allowed_actions": allowed_actions(row.status),
    }
