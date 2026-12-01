from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge

REGISTRY = CollectorRegistry(auto_describe=True)

MESSAGES = Counter(
    "ve_agent_messages_total",
    "Dispatch messages by outcome",
    ["outcome"],  # delivered, rejected_no_worker, rejected_invalid
    registry=REGISTRY,
)
BROKER_ERRORS = Counter(
    "ve_agent_broker_errors_total", "Consumer failures talking to Redis", registry=REGISTRY
)
WAITING_WORKERS = Gauge(
    "ve_agent_waiting_workers", "Workers currently waiting for a wake-up", registry=REGISTRY
)
