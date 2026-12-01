"""Which ready task runs where: priority with aging, hard gates, then ranking.

Order of decisions (priority and worker-selection decisions):

1. Order the ready tasks by effective priority (priority plus bounded aging),
   oldest first among equals.
2. For each task, drop every worker that fails a hard gate: liveness,
   validated capabilities, concurrency slot, fresh telemetry and enough
   resources, storage readiness.
3. Rank only the survivors. A score never makes an ineligible worker eligible.

Worker telemetry fields used here (to be formalized with the Worker Gateway in
Milestone 5): ``cpu_cores_free``, ``cpu_cores_total``, ``memory_mb_free``,
``memory_mb_total``, ``scratch_mb_free``, ``devices_free`` (list),
``storage_ready`` (bool), ``cached_artifacts`` (list of artifact IDs).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.execution.states import ACTIVE_ATTEMPT_STATES

REJECT_NOT_LIVE = "worker.not_live"
REJECT_CAPABILITY = "capability.missing"
REJECT_FULL = "concurrency.full"
REJECT_TELEMETRY = "telemetry.stale"
REJECT_RESOURCES = "resources.insufficient"
REJECT_STORAGE = "storage.not_ready"
NO_ELIGIBLE_WORKER = "scheduling.no_eligible_worker"


@dataclass
class WorkerView:
    id: UUID
    name: str
    max_concurrency: int
    last_heartbeat_at: datetime | None
    telemetry: Mapping[str, Any] | None
    telemetry_at: datetime | None
    capabilities: frozenset[str]
    active: int = 0
    node_name: str = ""


@dataclass(frozen=True)
class Rejection:
    worker_id: UUID
    reason_code: str
    detail: str | None = None


@dataclass(frozen=True)
class Candidate:
    worker: WorkerView
    score: float
    factors: Mapping[str, float]


@dataclass
class Placement:
    selected: WorkerView | None
    candidates: list[Candidate] = field(default_factory=list)
    rejected: list[Rejection] = field(default_factory=list)

    def explain(self) -> dict[str, Any]:
        return {
            "selected": str(self.selected.id) if self.selected else None,
            "candidates": [
                {
                    "worker_id": str(c.worker.id),
                    "score": round(c.score, 4),
                    "factors": dict(c.factors),
                }
                for c in self.candidates
            ],
            "rejected": [
                {"worker_id": str(r.worker_id), "reason_code": r.reason_code, "detail": r.detail}
                for r in self.rejected
            ],
        }


def effective_priority(
    priority: int, ready_at: datetime, now: datetime, settings: ExecutionSettings
) -> float:
    """Priority plus aging: whole minutes of eligible waiting, capped. The stored priority stays."""
    waited_minutes = max(0.0, (now - ready_at).total_seconds() / 60)
    aging = min(settings.aging_cap, int(waited_minutes * settings.aging_per_minute))
    return priority + aging


def load_workers(conn: Connection) -> list[WorkerView]:
    rows = conn.execute(
        text(
            """
            SELECT w.id, w.name, n.name AS node_name, w.max_concurrency, w.last_heartbeat_at,
                   w.telemetry, w.telemetry_at,
                   COALESCE(
                     array_agg(c.capability) FILTER (WHERE c.status = 'validated'), '{}'
                   ) AS caps,
                   (SELECT COUNT(*) FROM task_attempt a
                     WHERE a.worker_id = w.id AND a.state = ANY(:active)) AS active
            FROM worker w JOIN node n ON n.id = w.node_id
            LEFT JOIN worker_capability c ON c.worker_id = w.id
            WHERE w.state = 'ONLINE'
            GROUP BY w.id, n.name ORDER BY w.id
            """
        ),
        {"active": list(ACTIVE_ATTEMPT_STATES)},
    ).all()
    return [
        WorkerView(
            r.id,
            r.name,
            r.max_concurrency,
            r.last_heartbeat_at,
            r.telemetry,
            r.telemetry_at,
            frozenset(r.caps),
            int(r.active),
            r.node_name,
        )
        for r in rows
    ]


def _telemetry_fresh(worker: WorkerView, now: datetime, settings: ExecutionSettings) -> bool:
    return (
        worker.telemetry is not None
        and worker.telemetry_at is not None
        and now - worker.telemetry_at <= timedelta(seconds=settings.telemetry_stale_seconds)
    )


def check_eligibility(
    spec: Mapping[str, Any], worker: WorkerView, now: datetime, settings: ExecutionSettings
) -> Rejection | None:
    """The hard gates. Returns why the worker cannot take the task, or None."""
    if worker.last_heartbeat_at is None or now - worker.last_heartbeat_at > timedelta(
        seconds=settings.lease_seconds
    ):
        return Rejection(worker.id, REJECT_NOT_LIVE)
    required = spec.get("requires", {}).get("capabilities", [])
    missing = sorted(set(required) - worker.capabilities)
    if missing:
        return Rejection(worker.id, REJECT_CAPABILITY, ",".join(missing))
    if worker.active >= worker.max_concurrency:
        return Rejection(worker.id, REJECT_FULL)
    resources = {k: v for k, v in (spec.get("resources") or {}).items() if v}
    needs_storage = bool(spec.get("inputs") or spec.get("outputs"))
    if resources or needs_storage:
        if not _telemetry_fresh(worker, now, settings):
            return Rejection(worker.id, REJECT_TELEMETRY)
        t = worker.telemetry or {}
        if needs_storage and t.get("storage_ready") is not True:
            return Rejection(worker.id, REJECT_STORAGE)
        for need, have in (
            ("cpu_cores", "cpu_cores_free"),
            ("memory_mb", "memory_mb_free"),
            ("scratch_mb", "scratch_mb_free"),
        ):
            if resources.get(need) and (t.get(have) is None or t[have] < resources[need]):
                return Rejection(worker.id, REJECT_RESOURCES, need)
        devices = set(resources.get("devices", []))
        if devices - set(t.get("devices_free", [])):
            return Rejection(worker.id, REJECT_RESOURCES, "devices")
    return None


def score(
    spec: Mapping[str, Any],
    worker: WorkerView,
    input_artifacts: frozenset[str],
    settings: ExecutionSettings,
) -> Candidate:
    """Hybrid score in [0, 1] from headroom, load, data locality, and device fit."""
    t = worker.telemetry or {}
    ratios = [
        t[free] / t[total]
        for free, total in (
            ("cpu_cores_free", "cpu_cores_total"),
            ("memory_mb_free", "memory_mb_total"),
        )
        if t.get(free) is not None and t.get(total)
    ]
    headroom = sum(ratios) / len(ratios) if ratios else 0.0
    load = 1 - worker.active / worker.max_concurrency
    cached = set(t.get("cached_artifacts", []))
    locality = len(input_artifacts & cached) / len(input_artifacts) if input_artifacts else 0.0
    preferred = set((spec.get("prefers") or {}).get("capabilities", []))
    device = len(preferred & worker.capabilities) / len(preferred) if preferred else 0.0
    factors = {"headroom": headroom, "load": load, "locality": locality, "device": device}
    total_weight = (
        settings.weight_headroom
        + settings.weight_load
        + settings.weight_locality
        + settings.weight_device
    )
    value = (
        settings.weight_headroom * headroom
        + settings.weight_load * load
        + settings.weight_locality * locality
        + settings.weight_device * device
    ) / (total_weight or 1)
    return Candidate(worker, value, factors)


def place(
    spec: Mapping[str, Any],
    workers: list[WorkerView],
    input_artifacts: frozenset[str],
    now: datetime,
    settings: ExecutionSettings,
) -> Placement:
    """Hard gates first, then the highest score; ties go to the lowest worker ID."""
    placement = Placement(selected=None)
    for worker in workers:
        rejection = check_eligibility(spec, worker, now, settings)
        if rejection is not None:
            placement.rejected.append(rejection)
        else:
            placement.candidates.append(score(spec, worker, input_artifacts, settings))
    if placement.candidates:
        placement.candidates.sort(key=lambda c: (-c.score, str(c.worker.id)))
        placement.selected = placement.candidates[0].worker
    return placement
