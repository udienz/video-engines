from __future__ import annotations

from importlib.metadata import version

from fastapi import FastAPI

from ve_orchestrator import SERVICE_NAME
from ve_orchestrator.config import OrchestratorSettings
from ve_persistence.readiness import schema_check
from ve_shared.health import postgres_check, redis_check
from ve_shared.service import create_service_app


def create_app(settings: OrchestratorSettings) -> FastAPI:
    timeout = settings.dependency_timeout_seconds
    return create_service_app(
        service=SERVICE_NAME,
        version=version("ve-orchestrator"),
        checks=[
            postgres_check(settings.database_url.get_secret_value(), timeout),
            schema_check(settings.database_url.get_secret_value(), timeout),
            redis_check(settings.redis_url.get_secret_value(), timeout),
        ],
        dependency_timeout_seconds=timeout,
    )
