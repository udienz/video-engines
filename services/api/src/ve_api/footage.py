"""The submitter's footage routes: ask for stock photos, read the result, download a candidate.

Design: docs/decisions/mvp-footage-service.md.
Contract: docs/architecture/footage-service-contract.md.
A submitter sees only its own requests and candidates.
"""

from __future__ import annotations

import asyncio
import json
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Path, Request
from fastapi.responses import FileResponse, JSONResponse

from ve_api.auth import CurrentSubmitter
from ve_artifacts import ArtifactStore, StorageError
from ve_orchestrator import artifacts, footage
from ve_orchestrator.errors import NotFoundError, UnprocessableError

router = APIRouter(prefix="/v1/footage", tags=["footage"])

MAX_BODY_BYTES = 256 * 1024


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")


@router.post("/requests")
async def create_request(request: Request, who: CurrentSubmitter) -> JSONResponse:
    """Store a request. The same body returns the stored request. The reply is a
    ``footage-result`` v1 document, status 202 for a new request and 200 for a repeat."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise UnprocessableError(
                "The request is larger than the limit",
                code="footage.too_large",
                http_status=413,
            )
    engine = request.app.state.engine
    try:
        parsed, content_sha256 = footage.parse(json.loads(body, parse_constant=_refuse_constant))
    except (ValueError, RecursionError) as exc:
        raise UnprocessableError(
            str(exc)[:500] or "The body is not acceptable JSON", code=footage.CONTRACT_INVALID
        ) from None

    def store_it() -> tuple[UUID, bool]:
        with engine.begin() as conn:
            return footage.create_request(
                conn,
                parsed,
                content_sha256,
                credential_id=who.credential_id,
                actor=who.actor,
            )

    request_id, created = await asyncio.to_thread(store_it)
    return await _answer(request, who.credential_id, request_id, 202 if created else 200)


async def _answer(
    request: Request, credential_id: UUID, request_id: UUID, status: int
) -> JSONResponse:
    def read() -> Any:
        with request.app.state.engine.connect() as conn:
            return footage.result(conn, request_id, credential_id)

    current = await asyncio.to_thread(read)
    if current is None:
        raise NotFoundError("No footage request with this id", code="footage.not_found")
    return JSONResponse(
        status_code=status, content=current.model_dump(mode="json", exclude_none=True)
    )


@router.get("/requests/{request_id}")
async def get_request(request: Request, who: CurrentSubmitter, request_id: UUID) -> JSONResponse:
    """The state of one request, with its candidates or a failure code per item."""
    return await _answer(request, who.credential_id, request_id, 200)


@router.get("/candidates/{sha256}")
async def get_candidate(
    request: Request,
    who: CurrentSubmitter,
    sha256: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")],
) -> FileResponse:
    """The bytes of a stored candidate, for the submitter whose request produced it."""
    store: ArtifactStore = request.app.state.store

    def locate() -> Any:
        with request.app.state.engine.connect() as conn:
            return footage.candidate_file(conn, who.credential_id, sha256)

    stored = await asyncio.to_thread(locate)
    if stored is None:
        raise NotFoundError("No candidate with this hash", code="footage.not_found")
    try:
        path = await asyncio.to_thread(store.readable_path, stored.object_key)
    except StorageError as exc:
        raise artifacts.api_error(exc) from None
    return FileResponse(path, media_type=stored.mime_type)
