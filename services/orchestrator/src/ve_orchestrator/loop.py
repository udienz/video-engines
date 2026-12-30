"""The Orchestrator's scheduler loop: run ``tick`` on an interval until stopped."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence

from sqlalchemy import Engine, func
from sqlalchemy.dialects.postgresql import insert

from ve_artifacts import ArtifactStore
from ve_orchestrator import (
    SERVICE_NAME,
    footage,
    publication,
    publishing,
    staged,
    tiktok_publishing,
    zernio_publishing,
)
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.execution.dispatch import Publisher
from ve_orchestrator.execution.reconcile import tick
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.footage_providers import Provider
from ve_orchestrator.instagram import InstagramAdapter
from ve_orchestrator.metrics import TICK_FAILURES
from ve_orchestrator.notifications import NotificationSettings, Sender
from ve_orchestrator.publishing import Adapter
from ve_orchestrator.tiktok import TikTokAdapter
from ve_orchestrator.vault import Vault
from ve_persistence.schema import service_heartbeat

log = logging.getLogger(__name__)


def record_beat(engine: Engine) -> None:
    """Say that a pass completed. Informational: nothing is scheduled or fenced on it."""
    with engine.begin() as conn:
        conn.execute(
            insert(service_heartbeat)
            .values(service=SERVICE_NAME, beat_at=func.now())
            .on_conflict_do_update(index_elements=["service"], set_={"beat_at": func.now()})
        )


async def run_scheduler(
    engine: Engine,
    publisher: Publisher,
    senders: Sequence[Sender],
    notify_settings: NotificationSettings,
    settings: ExecutionSettings,
    stop: asyncio.Event,
    resolve: Callable[[], tuple[Sequence[Sender], NotificationSettings, ExecutionSettings]]
    | None = None,
) -> None:
    """Run passes until stopped. ``resolve`` re-reads what the dashboard manages on every pass."""
    while not stop.is_set():
        try:
            if resolve is not None:
                senders, notify_settings, settings = await asyncio.to_thread(resolve)
            await asyncio.to_thread(tick, engine, publisher, senders, notify_settings, settings)
            await asyncio.to_thread(record_beat, engine)
        except Exception:
            TICK_FAILURES.inc()
            log.exception("scheduler pass failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.tick_interval_seconds)
        except TimeoutError:
            continue


PUBLISH_INTERVAL_SECONDS = 10.0


async def run_publisher(
    engine: Engine,
    vault: Vault | None,
    adapters: Mapping[str, Adapter],
    store: ArtifactStore,
    stop: asyncio.Event,
) -> None:
    """Upload approved handoffs. A pass can take minutes, so it runs apart from the scheduler."""
    while not stop.is_set():
        try:
            await asyncio.to_thread(publication.auto_pass, engine)
            await asyncio.to_thread(publishing.run_pass, engine, vault, adapters, store)
        except Exception:
            log.exception("publisher pass failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=PUBLISH_INTERVAL_SECONDS)
        except TimeoutError:
            continue


async def run_staged_publisher(
    engine: Engine,
    vault: Vault | None,
    adapter: InstagramAdapter,
    store: ArtifactStore,
    stop: asyncio.Event,
    *,
    fallback_url: Callable[[str], str] | None = None,
) -> None:
    """The same for Instagram, on its own: a slow or broken Meta never holds YouTube back."""
    while not stop.is_set():
        try:
            await asyncio.to_thread(
                staged.run_pass, engine, vault, adapter, store, fallback_url=fallback_url
            )
        except Exception:
            log.exception("staged publisher pass failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=PUBLISH_INTERVAL_SECONDS)
        except TimeoutError:
            continue


async def run_tiktok_publisher(
    engine: Engine,
    vault: Vault | None,
    adapter: TikTokAdapter,
    store: ArtifactStore,
    stop: asyncio.Event,
) -> None:
    """TikTok has its own pass: one POST per generation and GET-only status checks."""
    while not stop.is_set():
        try:
            await asyncio.to_thread(tiktok_publishing.run_pass, engine, vault, adapter, store)
        except Exception:
            log.exception("tiktok publisher pass failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=PUBLISH_INTERVAL_SECONDS)
        except TimeoutError:
            continue


async def run_zernio_publisher(
    engine: Engine,
    vault: Vault | None,
    store: ArtifactStore,
    stop: asyncio.Event,
) -> None:
    """Zernio TikTok has its own pass: durable upload, one create, GET-only polling."""
    await zernio_publishing.run_zernio_publisher(engine, vault, store, stop)


FOOTAGE_INTERVAL_SECONDS = 5.0


async def run_footage(
    engine: Engine,
    vault: Vault | None,
    providers: Mapping[str, Provider],
    store: ArtifactStore,
    storage: StorageSettings,
    stop: asyncio.Event,
    *,
    remote: bool = False,
) -> None:
    """Work through footage requests. A pass makes provider calls and downloads, so it runs
    apart from the scheduler."""
    while not stop.is_set():
        try:
            await asyncio.to_thread(
                footage.run_pass, engine, vault, providers, store, storage, remote=remote
            )
        except Exception:
            log.exception("footage pass failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=FOOTAGE_INTERVAL_SECONDS)
        except TimeoutError:
            continue
