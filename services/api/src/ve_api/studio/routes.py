"""Studio routes: the owner's (session, CSRF) and the agent's (token with scope ``request``).

Both create requests through the same function; an agent is forced to mode automatic.
"""

from __future__ import annotations

import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel
from sqlalchemy import text

from ve_api.owner_auth import CurrentOwner
from ve_api.studio import requests as studio_requests
from ve_api.studio.credentials import CurrentStudioAgent
from ve_api.studio.models import RequestOutcome, StudioRequestV1
from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit

owner_router = APIRouter(prefix="/v1/owner/studio", tags=["owner-studio"])
agent_router = APIRouter(prefix="/v1/studio", tags=["studio"])

KEY = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class RequestView(BaseModel):
    request_id: UUID
    status: str
    video_id: str | None
    replayed: bool


class PresetView(BaseModel):
    preset_key: str
    title: str
    brand_id: str
    format: str
    defaults: dict[str, object]


def _key(value: str | None) -> str:
    if not value or not KEY.match(value):
        raise UnprocessableError(
            "Idempotency-Key is required: 1 to 128 characters of A-Z a-z 0-9 . _ : -",
            code="studio.idempotency_key_invalid",
        )
    return value


def _create(
    request: Request,
    response: Response,
    body: StudioRequestV1,
    key: str | None,
    actor: audit.Actor,
    forced_mode: str | None,
) -> RequestView:
    with request.app.state.engine.begin() as conn:
        outcome = studio_requests.create_request(
            conn, actor=actor, key=_key(key), body=body, forced_mode=forced_mode
        )
    response.status_code = 200 if outcome.replayed else 201
    return _view(outcome)


def _view(outcome: RequestOutcome) -> RequestView:
    return RequestView(
        request_id=outcome.request_id,
        status=outcome.status,
        video_id=outcome.video_id,
        replayed=outcome.replayed,
    )


@owner_router.get("/presets")
def list_presets(request: Request, who: CurrentOwner) -> list[PresetView]:
    with request.app.state.engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT preset_key, title, brand_id, format, defaults FROM studio_preset "
                "WHERE active ORDER BY preset_key"
            )
        ).all()
    return [PresetView(**row._mapping) for row in rows]


@owner_router.post("/requests", status_code=201)
def owner_create_request(
    request: Request,
    response: Response,
    body: StudioRequestV1,
    who: CurrentOwner,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> RequestView:
    return _create(request, response, body, idempotency_key, who.actor, None)


@owner_router.get("/requests/{request_id}")
def owner_read_request(request: Request, request_id: UUID, who: CurrentOwner) -> RequestView:
    with request.app.state.engine.connect() as conn:
        return _view(studio_requests.read_request(conn, request_id))


@agent_router.post("/requests", status_code=201)
def agent_create_request(
    request: Request,
    response: Response,
    body: StudioRequestV1,
    caller: CurrentStudioAgent,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> RequestView:
    return _create(
        request, response, body, idempotency_key, caller.actor, studio_requests.AGENT_MODE
    )


@agent_router.get("/requests/{request_id}")
def agent_read_request(
    request: Request, request_id: UUID, caller: CurrentStudioAgent
) -> RequestView:
    with request.app.state.engine.connect() as conn:
        return _view(studio_requests.read_request(conn, request_id, caller.actor))
