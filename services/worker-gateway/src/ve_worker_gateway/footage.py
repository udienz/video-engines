"""Footage calls of the Worker Gateway: a worker downloads what the control plane searched for.

Design: docs/decisions/mvp-footage-worker-on-dell.md. The worker holds only its bearer token. It
claims a searched request, downloads each hit's file itself, and sends the bytes here; the
control plane checks them (``ve_orchestrator.footage_remote``). Every call after the claim
carries the claim's generation.
"""

from __future__ import annotations

import asyncio
import time
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, text

from ve_orchestrator import footage_remote as remote
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_worker_gateway.auth import CurrentWorker, ForbiddenError, WorkerIdentity
from ve_worker_gateway.routes import EngineDep, GenerationHeader, SettingsDep

router = APIRouter(prefix="/v1/footage")

ItemId = Annotated[str, Path(pattern=r"^[A-Za-z0-9._-]{1,64}$")]


class ItemReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str | None = None
    message: str | None = Field(default=None, max_length=500)


class FileReceived(BaseModel):
    sha256: str
    rank: int
    size_bytes: int
    duplicate: bool


class Closed(BaseModel):
    state: str


def _require_capable(engine: Engine, who: WorkerIdentity) -> None:
    with engine.connect() as conn:
        validated = conn.execute(
            text(
                "SELECT 1 FROM worker_capability WHERE worker_id = :w AND capability = :c "
                "AND status = 'validated'"
            ),
            {"w": who.worker_id, "c": remote.CAPABILITY},
        ).first()
    if validated is None:
        raise ForbiddenError(
            "This worker has not validated the footage capability", code="footage.not_capable"
        )


def _claim(engine: Engine, who: WorkerIdentity) -> dict[str, Any] | None:
    with engine.begin() as conn:
        return remote.claim(conn, utcnow())


@router.get("/next", response_model=None)
async def next_request(
    who: CurrentWorker,
    engine: EngineDep,
    cfg: SettingsDep,
    wait: Annotated[float, Query(ge=0)] = 25,
) -> Any:
    """Long-poll for a searched request. 204 when none came in time."""
    await asyncio.to_thread(_require_capable, engine, who)
    deadline = time.monotonic() + min(wait, cfg.assignment_wait_max_seconds)
    while True:
        claimed = await asyncio.to_thread(_claim, engine, who)
        if claimed is not None:
            return claimed
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return Response(status_code=204)
        await asyncio.sleep(min(cfg.assignment_poll_seconds, remaining))


@router.post("/{request_id}/heartbeat", status_code=204)
def heartbeat(
    request_id: UUID, generation: GenerationHeader, who: CurrentWorker, engine: EngineDep
) -> None:
    _require_capable(engine, who)
    with engine.begin() as conn:
        remote.heartbeat(conn, request_id, generation, utcnow())


def _check(engine: Engine, request_id: UUID, generation: int, item_id: str, hit: int) -> str:
    with engine.connect() as conn:
        return remote.check(conn, request_id, generation, item_id, hit)


@router.put("/{request_id}/files/{item_id}/{hit_index}")
async def upload_file(
    request_id: UUID,
    item_id: ItemId,
    hit_index: Annotated[int, Path(ge=0, le=99)],
    generation: GenerationHeader,
    who: CurrentWorker,
    request: Request,
    engine: EngineDep,
) -> FileReceived:
    """Receive one downloaded file. It is kept only when the control plane accepts the bytes."""
    await asyncio.to_thread(_require_capable, engine, who)
    media_type = await asyncio.to_thread(_check, engine, request_id, generation, item_id, hit_index)
    limit = remote.limit_for(media_type)
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise UnprocessableError("The file is above the limit", code="footage.file_too_large")
    received = await asyncio.to_thread(
        remote.receive,
        request.app.state.engine,
        request.app.state.store,
        request.app.state.storage,
        request_id,
        generation,
        item_id,
        hit_index,
        bytes(body),
    )
    return FileReceived(
        sha256=received.sha256,
        rank=received.rank,
        size_bytes=received.size_bytes,
        duplicate=received.duplicate,
    )


@router.post("/{request_id}/items/{item_id}", status_code=204)
def report_item(
    request_id: UUID,
    item_id: ItemId,
    body: ItemReport,
    generation: GenerationHeader,
    who: CurrentWorker,
    engine: EngineDep,
) -> None:
    _require_capable(engine, who)
    with engine.begin() as conn:
        remote.report_item(conn, request_id, generation, item_id, body.code, body.message)


@router.post("/{request_id}/complete")
def complete(
    request_id: UUID, generation: GenerationHeader, who: CurrentWorker, engine: EngineDep
) -> Closed:
    _require_capable(engine, who)
    with engine.begin() as conn:
        return Closed(state=remote.complete(conn, request_id, generation, utcnow()))
