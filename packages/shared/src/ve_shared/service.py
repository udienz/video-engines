"""FastAPI application factory shared by all HTTP services.

Gives every service the same health endpoints, request IDs, and error shape:

    {"error": {"code": "...", "message": "...", "details": {...}}, "request_id": "..."}
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ve_shared.config import ServiceSettings
from ve_shared.errors import VideoEnginesError
from ve_shared.health import DependencyCheck, run_checks
from ve_shared.logging import bind_correlation, current_correlation

REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{8,128}$")

logger = logging.getLogger("ve_shared.service")


def _request_id() -> str | None:
    return current_correlation().get("request_id")


def error_response(
    status: int, code: str, message: str, details: dict[str, Any] | None = None
) -> JSONResponse:
    body = {
        "error": {"code": code, "message": message, "details": details or {}},
        "request_id": _request_id(),
    }
    return JSONResponse(status_code=status, content=body)


def create_service_app(
    *,
    service: str,
    version: str,
    checks: Sequence[DependencyCheck],
    dependency_timeout_seconds: float,
) -> FastAPI:
    app = FastAPI(title=f"Video Engines {service}", version=version)

    @app.middleware("http")
    async def request_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        request_id = incoming if _REQUEST_ID_PATTERN.match(incoming) else uuid.uuid4().hex
        with bind_correlation(request_id=request_id):
            try:
                response = await call_next(request)
            except Exception:
                # Unhandled errors end here so the 500 body still carries the request ID.
                logger.exception("unhandled error")
                response = error_response(500, "internal.error", "Internal error")
        response.headers[REQUEST_ID_HEADER] = request_id
        return response

    @app.exception_handler(VideoEnginesError)
    async def handle_domain_error(_: Request, exc: VideoEnginesError) -> JSONResponse:
        return error_response(exc.http_status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        problems = [
            {"loc": list(err.get("loc", ())), "type": err.get("type"), "message": err.get("msg")}
            for err in exc.errors()
        ]
        return error_response(
            422, "request.invalid", "Request validation failed", {"problems": problems}
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return error_response(exc.status_code, f"http.{exc.status_code}", str(exc.detail))

    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": service, "version": version}

    @app.get("/readyz", tags=["health"])
    async def readyz() -> JSONResponse:
        results = await run_checks(checks, dependency_timeout_seconds)
        ready = all(r.ok for r in results)
        if not ready:
            failed = [r.name for r in results if not r.ok]
            logger.warning("not ready", extra={"fields": {"failed_checks": failed}})
        return JSONResponse(
            status_code=200 if ready else 503,
            content={
                "status": "ready" if ready else "not_ready",
                "service": service,
                "checks": [asdict(r) for r in results],
            },
        )

    return app


def run_service(app: FastAPI, settings: ServiceSettings) -> None:
    """Serve ``app`` with uvicorn, using the logging already configured."""
    uvicorn.run(app, host=settings.http_host, port=settings.http_port, log_config=None)
