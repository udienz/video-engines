from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

import httpx
from fastapi import FastAPI
from prometheus_client import CollectorRegistry

from ve_orchestrator import SERVICE_NAME, app_settings
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.config import OrchestratorSettings
from ve_orchestrator.execution.dispatch import DramatiqPublisher
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.footage_providers import default_providers
from ve_orchestrator.loop import run_footage, run_publisher, run_scheduler
from ve_orchestrator.metrics import REGISTRY, StateCollector
from ve_orchestrator.notifications import (
    NotificationSettings,
    Sender,
    resolved_settings,
    senders_from_settings,
)
from ve_orchestrator.publishing import Adapter, YouTubeAdapter
from ve_orchestrator.vault import Vault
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
    publisher = DramatiqPublisher(settings.redis_url.get_secret_value())
    http = httpx.Client()
    senders = senders_from_settings(notify, http)
    vault = Vault(settings.credential_key) if settings.credential_key else None

    def resolve() -> tuple[list[Sender], NotificationSettings, ExecutionSettings]:
        with engine.connect() as conn:
            current = resolved_settings(conn, notify, vault)
            running = app_settings.execution(conn, execution)
        return senders_from_settings(current, http), current, running

    adapters: dict[str, Adapter] = {"youtube": YouTubeAdapter(http)}
    storage = load_settings(StorageSettings)
    store = storage.store()
    providers = default_providers(http)
    state = CollectorRegistry()
    state.register(StateCollector(engine))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()
        scheduler = (
            asyncio.create_task(
                run_scheduler(engine, publisher, senders, notify, execution, stop, resolve)
            )
            if settings.scheduler_enabled
            else None
        )
        uploads = asyncio.create_task(run_publisher(engine, vault, adapters, store, stop))
        footage = asyncio.create_task(run_footage(engine, vault, providers, store, storage, stop))
        try:
            yield
        finally:
            stop.set()
            await uploads
            await footage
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
