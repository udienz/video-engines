"""One public route that serves an approved deliverable to a platform's fetcher by signed link.

The link is minted by the orchestrator for a short time and cannot be guessed. Nothing else in
the API is reachable without the owner session; this route serves only a promoted artifact for a
valid signature and never lists or changes anything.
"""

from __future__ import annotations

import time
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from sqlalchemy import text

from ve_artifacts import StorageError
from ve_orchestrator.errors import NotFoundError
from ve_shared import media_fetch

router = APIRouter(tags=["publishing-media"])


@router.get(
    f"{media_fetch.SOURCE_PREFIX}/{{name}}",
    response_class=FileResponse,
    responses={200: {"description": "The bytes of an approved artifact; supports Range"}},
)
def instagram_source(request: Request, name: str) -> FileResponse:
    settings = request.app.state.settings
    key = settings.credential_key
    if key is None or not name.endswith(".mp4"):
        raise NotFoundError("No readable artifact with this ID", code="artifact.not_found")
    found = media_fetch.open(key.get_secret_value(), name.removesuffix(".mp4"), int(time.time()))
    try:
        artifact_id = UUID(found) if found is not None else None
    except ValueError:
        artifact_id = None
    if artifact_id is None:
        raise NotFoundError("No readable artifact with this ID", code="artifact.not_found")
    with request.app.state.engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT object_key, media_type, storage_provider FROM artifact "
                    "WHERE id = :id AND state = 'PROMOTED'"
                ),
                {"id": artifact_id},
            )
            .mappings()
            .first()
        )
    if row is None or row["storage_provider"] != request.app.state.storage.provider:
        raise NotFoundError("No readable artifact with this ID", code="artifact.not_found")
    try:
        path = request.app.state.store.readable_path(row["object_key"])
    except StorageError as exc:
        raise NotFoundError("No readable artifact with this ID", code="artifact.not_found") from exc
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"{artifact_id}.mp4",
        content_disposition_type="inline",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )
