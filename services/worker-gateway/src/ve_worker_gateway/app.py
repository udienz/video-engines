from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI
from sqlalchemy import Engine

from ve_artifacts import ArtifactStore
from ve_orchestrator import artifacts
from ve_orchestrator.app_settings import ExecutionView
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.metrics import REGISTRY
from ve_persistence.db import make_engine
from ve_persistence.readiness import schema_check
from ve_shared.config import load_settings
from ve_shared.health import postgres_check
from ve_shared.service import create_service_app
from ve_worker_gateway import SERVICE_NAME
from ve_worker_gateway.config import WorkerGatewaySettings
from ve_worker_gateway.footage import router as footage_router
from ve_worker_gateway.routes import router

log = logging.getLogger(SERVICE_NAME)


async def maintain_storage(
    engine: Engine, store: ArtifactStore, settings: StorageSettings, stop: asyncio.Event
) -> None:
    """Recover interrupted promotions and clear finished staging, once per interval."""
    while not stop.is_set():
        try:
            done = await asyncio.to_thread(artifacts.recover, engine, store, settings)
            if any(vars(done).values()):
                log.info("storage maintenance", extra={"fields": vars(done)})
        except Exception as exc:  # the next pass retries; details may hold host paths
            log.warning(
                "storage maintenance failed", extra={"fields": {"error": type(exc).__name__}}
            )
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), settings.maintenance_interval_seconds)


def create_app(settings: WorkerGatewaySettings, storage: StorageSettings | None = None) -> FastAPI:
    timeout = settings.dependency_timeout_seconds
    storage = storage or load_settings(StorageSettings)
    store = storage.store()
    engine = make_engine(settings.database_url.get_secret_value())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()
        maintenance = asyncio.create_task(maintain_storage(engine, store, storage, stop))
        try:
            yield
        finally:
            stop.set()
            await maintenance

    app = create_service_app(
        service=SERVICE_NAME,
        version=version("ve-worker-gateway"),
        checks=[
            postgres_check(settings.database_url.get_secret_value(), timeout),
            schema_check(settings.database_url.get_secret_value(), timeout),
            artifacts.storage_check(store),
        ],
        dependency_timeout_seconds=timeout,
        registries=[REGISTRY],
        lifespan=lifespan,
    )
    app.state.engine = engine
    app.state.store = store
    app.state.storage = storage
    app.state.execution = load_settings(ExecutionSettings)
    app.state.execution_view = ExecutionView(app.state.execution)
    app.include_router(router)
    app.include_router(footage_router)
    return app
