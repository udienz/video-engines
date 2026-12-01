from __future__ import annotations

import asyncio
import hmac
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Query, Request, Response

from ve_dispatch_agent import SERVICE_NAME
from ve_dispatch_agent.config import DispatchAgentSettings
from ve_dispatch_agent.consumer import consume
from ve_dispatch_agent.metrics import REGISTRY, WAITING_WORKERS
from ve_dispatch_agent.rendezvous import Rendezvous
from ve_shared.errors import VideoEnginesError
from ve_shared.health import redis_check
from ve_shared.service import create_service_app

UUID_TEXT = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class UnauthorizedError(VideoEnginesError):
    code = "auth.unauthorized"
    http_status = 401


def create_app(settings: DispatchAgentSettings, rendezvous: Rendezvous | None = None) -> FastAPI:
    expected = settings.node_token.get_secret_value().encode()
    meeting = rendezvous or Rendezvous()
    redis_url = settings.redis_url.get_secret_value()
    WAITING_WORKERS.set_function(lambda: meeting.waiting)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()
        task = asyncio.create_task(
            consume(redis_url, settings.queue, meeting, settings.handoff_wait_seconds, stop)
        )
        try:
            yield
        finally:
            stop.set()
            await task

    app = create_service_app(
        service=SERVICE_NAME,
        version=version("ve-dispatch-agent"),
        checks=[redis_check(redis_url, settings.dependency_timeout_seconds)],
        dependency_timeout_seconds=settings.dependency_timeout_seconds,
        registries=[REGISTRY],
        lifespan=lifespan,
    )

    def node_token(authorization: Annotated[str | None, Header()] = None) -> None:
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip().encode(), expected):
            raise UnauthorizedError("A valid node token is required")

    @app.get("/v1/wake", dependencies=[Depends(node_token)], response_model=None)
    async def wake(
        request: Request,
        worker_id: Annotated[str, Query(pattern=UUID_TEXT.pattern)],
        wait: Annotated[float, Query(gt=0)] = 25,
    ) -> Any:
        """Long-poll: the next wake-up for this worker, or 204 when none came in time."""
        message = await meeting.wait_for_message(
            worker_id, min(wait, settings.wake_max_wait_seconds)
        )
        if message is None:
            return Response(status_code=204)
        return message

    return app
