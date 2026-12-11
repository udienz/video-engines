"""Studio routes: the owner's (session, CSRF) and the agent's (token with scope ``request``).

Both create requests through the same function; an agent is forced to mode automatic.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel
from sqlalchemy import text

from ve_api import videos
from ve_api.owner_auth import CurrentOwner
from ve_api.studio import requests as studio_requests
from ve_api.studio.credentials import CurrentStudioAgent
from ve_api.studio.models import RequestOutcome, StudioRequestV1
from ve_orchestrator.errors import NotFoundError, UnprocessableError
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


class GateRow(BaseModel):
    gate: str
    video_revision: int
    status: str
    decided_by: str | None
    reason: str | None


class TaskRow(BaseModel):
    task_id: UUID
    kind: str
    status: str
    attempts: int
    max_attempts: int
    hold_reason: str | None
    created_at: datetime
    updated_at: datetime


class DocumentRow(BaseModel):
    path: str
    kind: str
    version: int


class AssetRow(BaseModel):
    path: str
    role: str
    locked: bool
    created_at: datetime


class InputRow(BaseModel):
    request_id: UUID
    input_type: str
    input_text: str
    created_at: datetime


class StudioVideoDetail(BaseModel):
    video_id: str
    title: str
    family_slug: str
    topic_id: str
    preset_key: str
    language: str
    mode: str
    editorial_status: str
    video_revision: int
    next_package_seq: int
    input: InputRow | None
    gates: list[GateRow]
    tasks: list[TaskRow]
    documents: list[DocumentRow]
    assets: list[AssetRow]
    production: dict[str, Any] | None
    cost_usd: float
    voice: dict[str, Any] | None


@owner_router.get("/videos/{video_id}")
def owner_read_video(request: Request, video_id: str, who: CurrentOwner) -> StudioVideoDetail:
    """The Video's Studio state with its gates, tasks, latest documents, and production status."""
    with request.app.state.engine.connect() as conn:
        video = conn.execute(
            text(
                "SELECT v.*, f.title, f.family_slug, f.topic_id FROM studio_video v "
                "JOIN studio_family f USING (family_id) WHERE v.video_id = :v"
            ),
            {"v": video_id},
        ).one_or_none()
        if video is None:
            raise NotFoundError("No such Studio video", code="studio.video_not_found")
        first = conn.execute(
            text(
                "SELECT request_id, input_type, input_text, created_at FROM studio_request "
                "WHERE video_id = :v ORDER BY created_at LIMIT 1"
            ),
            {"v": video_id},
        ).one_or_none()
        gates = conn.execute(
            text(
                "SELECT gate, video_revision, status, decided_by, reason FROM studio_gate "
                "WHERE video_id = :v ORDER BY created_at"
            ),
            {"v": video_id},
        ).all()
        tasks = conn.execute(
            text(
                "SELECT task_id, kind, status, attempts, max_attempts, hold_reason, created_at, "
                "updated_at FROM studio_task WHERE video_id = :v ORDER BY created_at"
            ),
            {"v": video_id},
        ).all()
        documents = conn.execute(
            text(
                "SELECT DISTINCT ON (path) path, kind, version FROM studio_document "
                "WHERE scope_type = 'video' AND scope_id = :v ORDER BY path, version DESC"
            ),
            {"v": video_id},
        ).all()
        assets = conn.execute(
            text(
                "SELECT path, role, locked, created_at FROM studio_asset "
                "WHERE scope_type = 'video' AND scope_id = :v AND superseded_by IS NULL "
                "ORDER BY path"
            ),
            {"v": video_id},
        ).all()
        cost_usd = conn.execute(
            text("SELECT COALESCE(sum(usd), 0) FROM studio_cost WHERE video_id = :v"),
            {"v": video_id},
        ).scalar_one()
        voice = conn.execute(
            text("SELECT defaults->'voice' FROM studio_preset WHERE preset_key = :p"),
            {"p": video.preset_key},
        ).scalar_one_or_none()
        production: dict[str, Any] | None
        try:
            production = videos.read(conn, video_id).model_dump(mode="json")
        except NotFoundError:
            production = None
    return StudioVideoDetail(
        video_id=video_id,
        title=video.title,
        family_slug=video.family_slug,
        topic_id=video.topic_id,
        preset_key=video.preset_key,
        language=video.language,
        mode=video.mode,
        editorial_status=video.editorial_status,
        video_revision=video.video_revision,
        next_package_seq=video.next_package_seq,
        input=InputRow(**first._mapping) if first else None,
        gates=[GateRow(**g._mapping) for g in gates],
        tasks=[TaskRow(**t._mapping) for t in tasks],
        documents=[DocumentRow(**d._mapping) for d in documents],
        assets=[AssetRow(**a._mapping) for a in assets],
        production=production,
        cost_usd=float(cost_usd),
        voice=voice,
    )
