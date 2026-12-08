"""The footage service process: ``python -m ve_orchestrator.footage_service``.

It runs the loop of `ve_orchestrator.footage` apart from the orchestrator. The orchestrator holds
the platform credentials and mounts the artifact store read-only (CI checks that); this process
needs a writable store to keep the candidates it downloads, the provider keys, and outbound
access to the providers, and nothing else. It has no Redis, no scheduler, and no publishing.
Design: docs/decisions/mvp-footage-service.md.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from typing import Literal

import httpx
from fastapi import FastAPI

from ve_orchestrator.artifacts import StorageSettings, storage_check
from ve_orchestrator.footage_providers import default_providers
from ve_orchestrator.loop import run_footage
from ve_orchestrator.vault import Vault
from ve_persistence.db import make_engine
from ve_persistence.readiness import schema_check
from ve_shared.config import (
    CredentialSettings,
    DatabaseSettings,
    Port,
    ServiceSettings,
    load_settings,
)
from ve_shared.errors import ConfigurationError
from ve_shared.health import postgres_check
from ve_shared.logging import configure_logging
from ve_shared.service import create_service_app, run_service

SERVICE_NAME = "footage"
EXIT_CONFIG_ERROR = 2


class FootageSettings(ServiceSettings, DatabaseSettings, CredentialSettings):
    http_port: Port = 8210
    # "local": this process searches and downloads. "remote": it only searches and a footage
    # worker on the Worker Gateway downloads (docs/decisions/mvp-footage-worker-on-dell.md).
    footage_mode: Literal["local", "remote"] = "local"


def create_app(settings: FootageSettings) -> FastAPI:
    timeout = settings.dependency_timeout_seconds
    storage = load_settings(StorageSettings)
    store = storage.store()
    engine = make_engine(settings.database_url.get_secret_value())
    vault = Vault(settings.credential_key) if settings.credential_key else None
    http = httpx.Client()
    providers = default_providers(http)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()
        loop = asyncio.create_task(
            run_footage(
                engine,
                vault,
                providers,
                store,
                storage,
                stop,
                remote=settings.footage_mode == "remote",
            )
        )
        try:
            yield
        finally:
            stop.set()
            await loop
            for close in (http.close, engine.dispose):
                await asyncio.to_thread(close)

    return create_service_app(
        service=SERVICE_NAME,
        version=version("ve-orchestrator"),
        checks=[
            postgres_check(settings.database_url.get_secret_value(), timeout),
            schema_check(settings.database_url.get_secret_value(), timeout),
            storage_check(store),
        ],
        dependency_timeout_seconds=timeout,
        lifespan=lifespan,
    )


def main() -> int:
    configure_logging(SERVICE_NAME)
    try:
        settings = load_settings(FootageSettings)
    except ConfigurationError as exc:
        logging.getLogger(SERVICE_NAME).error(
            exc.message, extra={"fields": {"code": exc.code, **exc.details}}
        )
        return EXIT_CONFIG_ERROR
    configure_logging(SERVICE_NAME, settings.log_level, settings.log_format)
    run_service(create_app(settings), settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
