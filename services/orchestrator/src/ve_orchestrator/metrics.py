"""Prometheus metrics for the Orchestrator (decision: docs/decisions/mvp-observability.md).

Counters live in the process and reset on restart; Prometheus handles that. The
gauges that describe the queue are computed from PostgreSQL when scraped, so
they stay correct across restarts (see ``StateCollector``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator

from prometheus_client import CollectorRegistry, Counter, Histogram
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector
from sqlalchemy import Engine, text

REGISTRY = CollectorRegistry(auto_describe=True)

TRANSITIONS = Counter(
    "ve_task_transitions_total", "Task state transitions", ["to_state"], registry=REGISTRY
)
STALE_REJECTIONS = Counter(
    "ve_stale_rejections_total",
    "Worker calls rejected because the attempt or generation is no longer current",
    ["operation"],
    registry=REGISTRY,
)
RETRIES = Counter(
    "ve_task_retries_total", "Transient failures scheduled for retry", registry=REGISTRY
)
LEASE_EXPIRIES = Counter(
    "ve_lease_expiries_total", "Attempts fenced after a lease expired", registry=REGISTRY
)
RECONCILE_ACTIONS = Counter(
    "ve_reconcile_actions_total",
    "Actions taken by the reconciliation pass",
    ["action"],
    registry=REGISTRY,
)
OUTBOX_PUBLISH_FAILURES = Counter(
    "ve_outbox_publish_failures_total",
    "Dispatch messages that could not be published",
    registry=REGISTRY,
)
NOTIFICATION_FAILURES = Counter(
    "ve_notification_failures_total", "Notification deliveries that failed", registry=REGISTRY
)
TICK_FAILURES = Counter("ve_tick_failures_total", "Scheduler passes that raised", registry=REGISTRY)
# Observed when the call is processed: a call whose transaction later rolls back counts once more
# when the worker repeats it. Buckets are starting values, not measurements.
QUEUE_WAIT = Histogram(
    "ve_task_queue_wait_seconds",
    "Time a task waited from ready to claimed",
    ["task_class"],
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600),
    registry=REGISTRY,
)
ATTEMPT_SECONDS = Histogram(
    "ve_attempt_duration_seconds",
    "Time from start to the result an attempt reported",
    ["task_class", "outcome"],
    buckets=(5, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200),
    registry=REGISTRY,
)
TRANSFER_SECONDS = Histogram(
    "ve_artifact_transfer_seconds",
    "Time the Gateway took to receive one artifact from a worker",
    ["direction"],
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 900),
    registry=REGISTRY,
)
TRANSFER_BYTES = Counter(
    "ve_artifact_transfer_bytes_total",
    "Artifact bytes moved through the Gateway",
    ["direction"],
    registry=REGISTRY,
)
TRANSFER_FAILURES = Counter(
    "ve_artifact_transfer_failures_total",
    "Artifact transfers through the Gateway that did not complete, by stable code",
    ["direction", "code"],
    registry=REGISTRY,
)

_log = logging.getLogger(__name__)

_QUEUE_SQL = text(
    """
    SELECT
      COALESCE(EXTRACT(EPOCH FROM now() - MIN(created_at)), 0) AS outbox_oldest_age,
      COUNT(*) AS outbox_unpublished
    FROM dispatch_outbox WHERE published_at IS NULL
    """
)
_READY_SQL = text(
    """
    SELECT COUNT(*) AS n, COALESCE(EXTRACT(EPOCH FROM now() - MIN(ready_at)), 0) AS oldest_age
    FROM task_instance
    WHERE state = 'READY' AND (next_eligible_at IS NULL OR next_eligible_at <= now())
    """
)
_STATES_SQL = text("SELECT state, COUNT(*) AS n FROM task_instance GROUP BY state")
_ATTEMPTS_SQL = text(
    """
    SELECT COUNT(*) FILTER (WHERE state IN ('DISPATCHED','CLAIMED','RUNNING')) AS active,
           COUNT(*) FILTER (
             WHERE state IN ('CLAIMED','RUNNING') AND lease_expires_at < now()
           ) AS lease_overdue
    FROM task_attempt
    """
)
_WORKERS_SQL = text(
    """
    SELECT w.name, w.max_concurrency,
           EXTRACT(EPOCH FROM now() - w.last_heartbeat_at) AS heartbeat_age,
           COUNT(a.id) FILTER (WHERE a.state IN ('DISPATCHED','CLAIMED','RUNNING')) AS used
    FROM worker w LEFT JOIN task_attempt a ON a.worker_id = w.id
    GROUP BY w.id
    """
)
_NOTIFY_SQL = text("SELECT COUNT(*) FROM notification WHERE sent_at IS NULL")


class StateCollector(Collector):
    """Queue and capacity gauges read from PostgreSQL at scrape time."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def collect(self) -> Iterable[Metric]:
        try:
            yield from self._collect()
        except Exception:  # a scrape must never take the service down
            _log.exception("metrics scrape failed")

    def _collect(self) -> Iterator[Metric]:
        with self._engine.connect() as conn:
            outbox = conn.execute(_QUEUE_SQL).one()
            ready = conn.execute(_READY_SQL).one()
            states = conn.execute(_STATES_SQL).all()
            attempts = conn.execute(_ATTEMPTS_SQL).one()
            workers = conn.execute(_WORKERS_SQL).all()
            pending_notifications = conn.execute(_NOTIFY_SQL).scalar_one()

        def gauge(name: str, doc: str, value: float) -> Metric:
            g = GaugeMetricFamily(name, doc)
            g.add_metric([], float(value))
            return g

        yield gauge(
            "ve_dispatch_outbox_oldest_age_seconds",
            "Age of the oldest unpublished dispatch message",
            outbox.outbox_oldest_age,
        )
        yield gauge(
            "ve_dispatch_outbox_unpublished",
            "Dispatch messages waiting to be published",
            outbox.outbox_unpublished,
        )
        yield gauge("ve_tasks_ready_undispatched", "Ready tasks not yet dispatched", ready.n)
        yield gauge(
            "ve_tasks_ready_oldest_age_seconds",
            "Age of the longest-waiting ready task",
            ready.oldest_age,
        )
        by_state = GaugeMetricFamily("ve_tasks", "Tasks by state", labels=["state"])
        for row in states:
            by_state.add_metric([row.state], float(row.n))
        yield by_state
        yield gauge(
            "ve_attempts_active", "Attempts dispatched, claimed, or running", attempts.active
        )
        yield gauge(
            "ve_attempts_lease_overdue",
            "Claimed or running attempts past their lease",
            attempts.lease_overdue,
        )
        slots = GaugeMetricFamily(
            "ve_worker_slots", "Worker concurrency slots", labels=["worker", "kind"]
        )
        for row in workers:
            slots.add_metric([row.name, "total"], float(row.max_concurrency))
            slots.add_metric([row.name, "used"], float(row.used))
        yield slots
        beat = GaugeMetricFamily(
            "ve_worker_heartbeat_age_seconds",
            "Seconds since a worker's last heartbeat (absent before the first)",
            labels=["worker"],
        )
        for row in workers:
            if row.heartbeat_age is not None:
                beat.add_metric([row.name], float(row.heartbeat_age))
        yield beat
        yield gauge(
            "ve_notifications_pending", "Notifications not yet delivered", pending_notifications
        )
