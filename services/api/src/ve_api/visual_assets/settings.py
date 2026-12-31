"""Bounds and switches for the Visual Asset Studio, read once from ``VE_VISUAL_*``.

The defaults are the limits the execution runbook names: fifty candidates per batch, a hundred
mebibytes per file, a 4k texture edge. They are settings, not constants, because a smaller worker
may tighten them, and the owner changes five of them on the page (``effective``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import Field
from pydantic_settings import SettingsConfigDict
from sqlalchemy import Connection

from ve_orchestrator import app_settings
from ve_shared.config import CommonSettings

MIB = 1024 * 1024


class VisualAssetSettings(CommonSettings):
    """``VE_VISUAL_*``: import bounds, the coordinator's cadence, and the preview contract."""

    model_config = SettingsConfigDict(env_prefix="VE_VISUAL_", extra="ignore", frozen=True)

    # Import bounds (plan section 20 and execution runbook B01).
    max_batch_items: int = Field(default=50, ge=1, le=500)
    max_item_bytes: int = Field(default=100 * MIB, gt=0)
    max_image_pixels: int = Field(default=40_000_000, gt=0)
    max_texture_dimension: int = Field(default=4096, ge=16)
    max_svg_bytes: int = Field(default=8 * MIB, gt=0)
    download_timeout_seconds: float = Field(default=30, gt=0, le=120)
    download_max_redirects: int = Field(default=3, ge=0, le=10)

    # The visual gate. On by default: a Video waits for a required asset it cannot draw, and the
    # need becomes a demand. An explicit 0/false switches either off; registry lookup always runs.
    assets_enabled: bool = True
    asset_demands_enabled: bool = True

    # Register and approve the characters that ship with the release (humanoids.seed) at start.
    seed_humanoids: bool = True
    # Add the reviewed scientific library (science.seed_one), one entry per coordinator pass.
    seed_science: bool = True

    # Coordinator (execution runbook B03).
    jobs_enabled: bool = True
    jobs_interval_seconds: float = Field(default=30, gt=0, le=3600)
    jobs_batch: int = Field(default=20, ge=1, le=200)
    job_lease_seconds: int = Field(default=120, ge=30, le=3600)
    job_max_attempts: int = Field(default=3, ge=1, le=10)
    job_backoff_seconds: tuple[int, ...] = (120, 240, 600)
    # A provider retry hint longer than this is escalated instead of waited out.
    job_retry_horizon_seconds: int = Field(default=3600, ge=60, le=86400)
    preview_concurrency: int = Field(default=1, ge=1, le=4)

    # Production-first protection: a trusted status file, or the mark "permissive" to skip every
    # check. Without a configured file only the host's memory and disk are checked.
    resource_gate: Literal["enforced", "permissive"] = "enforced"
    resource_status_file: Path | None = None
    # A status file older than this is not trusted: a publisher that stopped says nothing about
    # production, and the lab waits instead of guessing. The timer publishes every minute.
    resource_status_max_age_seconds: float = Field(default=300, gt=0)
    # Unset: a quarter of this machine's memory, between 1.5 and 8 GiB (jobs.memory_floor).
    min_available_memory_bytes: int | None = Field(default=None, gt=0)
    min_free_disk_bytes: int = Field(default=2 * 1024 * MIB, gt=0)

    # Preview contract (B02): a short silent clip and one still.
    preview_seconds: float = Field(default=5, ge=1, le=20)
    preview_fps: int = Field(default=30, ge=24, le=30)
    preview_width: int = Field(default=1080, ge=360)
    preview_height: int = Field(default=1920, ge=360)
    preview_contact_frames: int = Field(default=6, ge=2, le=12)
    preview_contact_columns: int = Field(default=3, ge=1, le=6)

    # Acquisition (Wave F, F-A1/F-A7). On by default: without a router the catalog search still
    # works, and a job that needs a model step ends in needs_action. Bounds are finite and copied
    # into each job.
    acquire_enabled: bool = True
    acquire_router_base_url: str = ""
    acquire_router_model: str = ""
    acquire_max_turns: int = Field(default=12, ge=1, le=12)
    acquire_max_tool_calls: int = Field(default=30, ge=0, le=30)
    acquire_max_corrections: int = Field(default=2, ge=0, le=2)
    acquire_max_documents: int = Field(default=20, ge=1, le=20)
    acquire_max_download_bytes: int = Field(default=100 * MIB, ge=1, le=100 * MIB)
    acquire_max_tokens: int = Field(default=60_000, ge=1000, le=60_000)
    acquire_max_active_seconds: int = Field(default=900, ge=30, le=900)
    acquire_skills_dir: str = ""
    acquire_provenance_path: str = ""


def effective(conn: Connection, settings: VisualAssetSettings) -> VisualAssetSettings:
    """These settings with the limits the owner stored on the page (``app_settings``) over them."""
    stored = app_settings.stored(conn)
    changes: dict[str, Any] = {
        name: stored[key]
        for name, key in (
            ("max_batch_items", app_settings.IMPORT_ITEMS_KEY),
            ("max_texture_dimension", app_settings.IMPORT_TEXTURE_KEY),
            ("preview_seconds", app_settings.PREVIEW_SECONDS_KEY),
        )
        if key in stored
    }
    for name, key, unit in (
        ("acquire_max_tokens", app_settings.ACQUIRE_TOKENS_KEY, 1),
        ("acquire_max_active_seconds", app_settings.ACQUIRE_MINUTES_KEY, 60),
        ("acquire_max_download_bytes", app_settings.ACQUIRE_DOWNLOAD_KEY, MIB),
        ("min_available_memory_bytes", app_settings.GATE_MEMORY_KEY, 1024 * MIB),
        ("min_free_disk_bytes", app_settings.GATE_DISK_KEY, 1024 * MIB),
    ):
        if key in stored:
            changes[name] = stored[key] * unit
    if app_settings.IMPORT_FILE_KEY in stored:
        changes["max_item_bytes"] = stored[app_settings.IMPORT_FILE_KEY] * MIB
    if app_settings.PREVIEW_SIZE_KEY in stored:
        width, height = stored[app_settings.PREVIEW_SIZE_KEY].split("x")
        changes |= {"preview_width": int(width), "preview_height": int(height)}
    return settings.model_copy(update=changes)
