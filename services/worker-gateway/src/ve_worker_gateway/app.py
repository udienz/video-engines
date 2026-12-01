from __future__ import annotations

from importlib.metadata import version

from fastapi import FastAPI

from ve_persistence.readiness import schema_check
from ve_shared.health import postgres_check
from ve_shared.service import create_service_app
from ve_worker_gateway import SERVICE_NAME
from ve_worker_gateway.config import WorkerGatewaySettings


def create_app(settings: WorkerGatewaySettings) -> FastAPI:
    timeout = settings.dependency_timeout_seconds
    return create_service_app(
        service=SERVICE_NAME,
        version=version("ve-worker-gateway"),
        checks=[
            postgres_check(settings.database_url.get_secret_value(), timeout),
            schema_check(settings.database_url.get_secret_value(), timeout),
        ],
        dependency_timeout_seconds=timeout,
    )
