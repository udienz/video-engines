"""Execution parameters (decision: docs/decisions/mvp-execution-defaults.md).

Every value is configuration (``VE_EXEC_*``). The defaults are starting values
accepted on 2026-12-01, not measurements; Milestone 8 replaces them.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import SettingsConfigDict

from ve_shared.config import CommonSettings


class ExecutionSettings(CommonSettings):
    model_config = SettingsConfigDict(env_prefix="VE_EXEC_", extra="ignore", frozen=True)

    # Read by the Worker Gateway and workers from Milestone 5: heartbeat interval, priority levels,
    # and the default hard concurrency. They live here so every value has one home.
    heartbeat_interval_seconds: float = Field(default=15, gt=0)
    lease_seconds: float = Field(default=60, gt=0)
    lease_grace_seconds: float = Field(default=15, ge=0)
    max_executions: int = Field(default=3, ge=1, description="First run plus retries")
    backoff_base_seconds: float = Field(default=30, gt=0)
    backoff_factor: float = Field(default=2, ge=1)
    backoff_jitter: float = Field(default=0.25, ge=0, le=1)
    backoff_cap_seconds: float = Field(default=600, gt=0)
    priority_levels: dict[str, int] = Field(
        default_factory=lambda: {"LOW": 10, "NORMAL": 50, "HIGH": 90}
    )
    aging_per_minute: float = Field(default=1, ge=0)
    aging_cap: float = Field(default=30, ge=0)
    worker_concurrency: int = Field(default=1, ge=1)
    telemetry_stale_seconds: float = Field(default=90, gt=0)
    cancel_grace_seconds: float = Field(default=30, gt=0)
    timeouts_seconds: dict[str, int] = Field(
        default_factory=lambda: {
            "echo": 60,
            "tts": 5400,
            "ffmpeg": 1800,
            "render": 5400,
            "qc": 900,
            "publishing": 900,
        }
    )
    qc_repair_limit: int = Field(
        default=1,
        ge=0,
        description="How often a QC failure sends its producer back for repair (decision D15)",
    )
    weight_headroom: float = Field(default=0.35, ge=0)
    weight_load: float = Field(default=0.25, ge=0)
    weight_locality: float = Field(default=0.25, ge=0)
    weight_device: float = Field(default=0.15, ge=0)
    tick_interval_seconds: float = Field(default=5, gt=0)
    dispatch_batch: int = Field(default=50, ge=1)
    hold_reminder_seconds: float = Field(default=86400, gt=0)
    dispatch_queue: str = "ve.dispatch"
    # Remote workers pull their assignments from the Worker Gateway (docs/decisions/
    # mvp-remote-render-worker.md). A node listed here gets no dispatch message in Redis: nothing
    # on it consumes one. Like dispatch_queue, it names infrastructure: environment only.
    pull_nodes: list[str] = Field(default_factory=list)
    assignment_poll_seconds: float = Field(default=2, gt=0)
    assignment_wait_max_seconds: float = Field(default=30, gt=0)
