from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from importlib.metadata import version

import httpx
from fastapi import FastAPI
from prometheus_client import CollectorRegistry

from ve_orchestrator import SERVICE_NAME, app_settings, switches
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.config import OrchestratorSettings
from ve_orchestrator.execution.dispatch import DramatiqPublisher
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.instagram import InstagramAdapter
from ve_orchestrator.loop import (
    run_publisher,
    run_scheduler,
    run_staged_publisher,
    run_tiktok_publisher,
    run_zernio_publisher,
)
from ve_orchestrator.metrics import REGISTRY, StateCollector
from ve_orchestrator.notifications import (
    NotificationSettings,
    Sender,
    resolved_settings,
    senders_from_settings,
)
from ve_orchestrator.publishing import Adapter, YouTubeAdapter
from ve_orchestrator.tiktok import TikTokAdapter
from ve_orchestrator.vault import Vault
from ve_persistence.db import make_engine
from ve_persistence.readiness import schema_check
from ve_shared import media_fetch
from ve_shared.config import load_settings
from ve_shared.health import postgres_check, redis_check
from ve_shared.service import create_service_app


def _media_fallback(settings: OrchestratorSettings) -> Callable[[str], str] | None:
    """A short-lived public link for one artifact, only when both the origin and key are known."""
    key = settings.credential_key.get_secret_value() if settings.credential_key else None
    origin = (settings.owner_public_origin or "").rstrip("/")
    if not key or not origin:
        return None

    def url(artifact_id: str) -> str:
        return media_fetch.source_url(key, origin, artifact_id, int(time.time()))

    return url


def create_app(settings: OrchestratorSettings) -> FastAPI:
    timeout = settings.dependency_timeout_seconds
    execution = load_settings(ExecutionSettings)
    notify = load_settings(NotificationSettings)
    engine = make_engine(settings.database_url.get_secret_value())
    switches.configure(engine)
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
    store = load_settings(StorageSettings).store()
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
        reels = asyncio.create_task(
            run_staged_publisher(
                engine,
                vault,
                InstagramAdapter(http),
                store,
                stop,
                fallback_url=_media_fallback(settings),
            )
        )
        tiktok = asyncio.create_task(
            run_tiktok_publisher(engine, vault, TikTokAdapter(http), store, stop)
        )
        zernio = asyncio.create_task(run_zernio_publisher(engine, vault, store, stop))
        try:
            yield
        finally:
            stop.set()
            await uploads
            await reels
            await tiktok
            await zernio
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
