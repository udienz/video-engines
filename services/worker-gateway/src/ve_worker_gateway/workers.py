"""Worker-level operations: registration, liveness, and the capability set.

A worker's capabilities are what it last reported. The scheduler places work only
on ``validated`` ones, so a worker that has not proven a capability never gets it.
A capability dropped from a report is revoked, not forgotten, and keeps its reason.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ve_orchestrator.execution.attempts import worker_actor
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.schema import node, worker, worker_capability
from ve_worker_gateway.auth import WorkerIdentity
from ve_worker_gateway.schemas import CapabilityReport, RegisterRequest, WorkerHeartbeat

REASON_NOT_REPORTED = "capability.not_reported"
REASON_PROBE_FAILED = "capability.probe_failed"

# The scheduler reads these keys (execution/scheduling.py); the Gateway fills in only what a worker
# did not send, so a minimal worker still passes the telemetry freshness check.
_TELEMETRY_DEFAULTS: dict[str, Any] = {"storage_ready": True}


def sync_capabilities(
    conn: Connection,
    worker_id: Any,
    reports: Sequence[CapabilityReport],
    *,
    now: datetime,
) -> None:
    seen: set[str] = set()
    for report in reports:
        if report.capability in seen:
            continue  # the first report of a name wins
        seen.add(report.capability)
        status = {"advertised": "advertised", "validated": "validated", "failed": "revoked"}[
            report.status
        ]
        details = dict(report.details)
        if report.status == "failed":
            details["reason_code"] = report.reason_code or REASON_PROBE_FAILED
        values = {
            "worker_id": worker_id,
            "capability": report.capability,
            "capability_version": report.version,
            "status": status,
            "validated_at": now if status == "validated" else None,
            "details": details,
        }
        stmt = pg_insert(worker_capability).values(**values)
        conn.execute(
            stmt.on_conflict_do_update(
                index_elements=["worker_id", "capability"],
                set_={k: stmt.excluded[k] for k in values if k not in ("worker_id", "capability")},
            )
        )
    existing = (
        conn.execute(
            text(
                "SELECT capability FROM worker_capability "
                "WHERE worker_id = :w AND status <> 'revoked'"
            ),
            {"w": worker_id},
        )
        .scalars()
        .all()
    )
    for capability in existing:
        if capability not in seen:
            conn.execute(
                text(
                    "UPDATE worker_capability SET status = 'revoked', validated_at = NULL, "
                    "details = jsonb_build_object('reason_code', CAST(:r AS text)) "
                    "WHERE worker_id = :w AND capability = :c"
                ),
                {"w": worker_id, "c": capability, "r": REASON_NOT_REPORTED},
            )


def register(
    conn: Connection,
    identity: WorkerIdentity,
    request: RegisterRequest,
    *,
    now: datetime | None = None,
) -> None:
    """Bring a worker online with its limits and what it can prove."""
    now = now or utcnow()
    conn.execute(
        update(worker)
        .where(worker.c.id == identity.worker_id)
        .values(
            state="ONLINE",
            max_concurrency=request.max_concurrency,
            runtime=request.runtime,
            last_heartbeat_at=now,
            telemetry=_TELEMETRY_DEFAULTS,
            telemetry_at=now,
        )
    )
    conn.execute(
        update(node).where(node.c.id == identity.node_id).values(state="ONLINE", last_seen_at=now)
    )
    sync_capabilities(conn, identity.worker_id, request.capabilities, now=now)
    audit.record(
        conn,
        actor=worker_actor(identity.worker_id),
        action="worker.registered",
        entity_type="worker",
        entity_id=identity.worker_id,
        after={
            "node": identity.node_name,
            "max_concurrency": request.max_concurrency,
            "capabilities": {c.capability: c.status for c in request.capabilities},
        },
    )


def heartbeat(
    conn: Connection,
    identity: WorkerIdentity,
    request: WorkerHeartbeat,
    *,
    now: datetime | None = None,
) -> None:
    """Liveness and telemetry. A DRAINING worker stays draining; anything else is ONLINE."""
    now = now or utcnow()
    conn.execute(
        update(worker)
        .where(worker.c.id == identity.worker_id)
        .values(
            state=text("CASE WHEN worker.state = 'DRAINING' THEN 'DRAINING' ELSE 'ONLINE' END"),
            last_heartbeat_at=now,
            telemetry={**_TELEMETRY_DEFAULTS, **request.telemetry},
            telemetry_at=now,
        )
    )
    conn.execute(
        update(node).where(node.c.id == identity.node_id).values(state="ONLINE", last_seen_at=now)
    )
    if request.capabilities is not None:
        sync_capabilities(conn, identity.worker_id, request.capabilities, now=now)
