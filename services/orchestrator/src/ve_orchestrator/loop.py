"""The Orchestrator's scheduler loop: run ``tick`` on an interval until stopped."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence

from sqlalchemy import Engine, func
from sqlalchemy.dialects.postgresql import insert

from ve_orchestrator import SERVICE_NAME
from ve_orchestrator.execution.dispatch import Publisher
from ve_orchestrator.execution.reconcile import tick
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.metrics import TICK_FAILURES
from ve_orchestrator.notifications import NotificationSettings, Sender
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
    resolve_notifications: Callable[[], tuple[Sequence[Sender], NotificationSettings]]
    | None = None,
) -> None:
    """Run passes until stopped. ``resolve_notifications`` re-reads what the dashboard manages."""
    while not stop.is_set():
        try:
            if resolve_notifications is not None:
                senders, notify_settings = await asyncio.to_thread(resolve_notifications)
            await asyncio.to_thread(tick, engine, publisher, senders, notify_settings, settings)
            await asyncio.to_thread(record_beat, engine)
        except Exception:
            TICK_FAILURES.inc()
            log.exception("scheduler pass failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.tick_interval_seconds)
        except TimeoutError:
            continue
