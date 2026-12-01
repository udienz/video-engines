"""The Orchestrator's scheduler loop: run ``tick`` on an interval until stopped."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from sqlalchemy import Engine

from ve_orchestrator.execution.dispatch import Publisher
from ve_orchestrator.execution.reconcile import tick
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.metrics import TICK_FAILURES
from ve_orchestrator.notifications import NotificationSettings, Sender

log = logging.getLogger(__name__)


async def run_scheduler(
    engine: Engine,
    publisher: Publisher,
    senders: Sequence[Sender],
    notify_settings: NotificationSettings,
    settings: ExecutionSettings,
    stop: asyncio.Event,
) -> None:
    while not stop.is_set():
        try:
            await asyncio.to_thread(tick, engine, publisher, senders, notify_settings, settings)
        except Exception:
            TICK_FAILURES.inc()
            log.exception("scheduler pass failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.tick_interval_seconds)
        except TimeoutError:
            continue
