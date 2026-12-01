from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

import httpx
from fastapi import FastAPI
from prometheus_client import CollectorRegistry

from ve_orchestrator import SERVICE_NAME
from ve_orchestrator.config import OrchestratorSettings
from ve_orchestrator.execution.dispatch import DramatiqPublisher
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.loop import run_scheduler
from ve_orchestrator.metrics import REGISTRY, StateCollector
from ve_orchestrator.notifications import NotificationSettings, senders_from_settings
from ve_persistence.db import make_engine
from ve_persistence.readiness import schema_check
from ve_shared.config import load_settings
from ve_shared.health import postgres_check, redis_check
from ve_shared.service import create_service_app


def create_app(settings: OrchestratorSettings) -> FastAPI:
    timeout = settings.dependency_timeout_seconds
    execution = load_settings(ExecutionSettings)
    notify = load_settings(NotificationSettings)
    engine = make_engine(settings.database_url.get_secret_value())
    publisher = DramatiqPublisher(settings.redis_url.get_secret_value(), execution.dispatch_queue)
    http = httpx.Client()
    senders = senders_from_settings(notify, http)
    state = CollectorRegistry()
    state.register(StateCollector(engine))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()
        scheduler = (
            asyncio.create_task(run_scheduler(engine, publisher, senders, notify, execution, stop))
            if settings.scheduler_enabled
            else None
        )
        try:
            yield
        finally:
            stop.set()
            if scheduler is not None:
                await scheduler
            for close in (http.close, publisher.close, engine.dispose):
                await asyncio.to_thread(close)

    return create_service_app(
        service=SERVICE_NAME,
        version=version("ve-orchestrator"),
        checks=[
            postgres_check(settings.database_url.get_secret_value(), timeout),
            schema_check(settings.database_url.get_secret_value(), timeout),
            redis_check(settings.redis_url.get_secret_value(), timeout),
        ],
        dependency_timeout_seconds=timeout,
        registries=[REGISTRY, state],
        lifespan=lifespan,
    )
