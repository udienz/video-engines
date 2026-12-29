"""TikTok owner export routes and the short-lived public media route.

Design: docs/architecture/publishing-adapters.md. Manual exports are authenticated downloads and
evidence rows separate from API publications; they never create a PUBLISHED result. The media
route serves only an immutable artifact named by a hashed, expiring, revocable grant. The token is
never written to the database, logged, or echoed in an error.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from ve_api.operations import _owned_artifact
from ve_api.owner_auth import CurrentOwner
from ve_orchestrator import tiktok_export
from ve_orchestrator.errors import ConflictError, NotFoundError

router = APIRouter(prefix="/v1/owner", tags=["owner-publishing"])
media_router = APIRouter(tags=["tiktok-media"])

_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,128}$")
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
CHUNK = 1024 * 256


class ManualExportStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: UUID
    destination_id: Annotated[str, Field(min_length=1, max_length=100)]
    video_id: str | None = Field(default=None, max_length=200)


class ManualExportConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=20000)


class ManualExportOut(BaseModel):
    id: str
    artifact_id: str
    destination_id: str
    video_id: str | None
    sha256: str
    state: str
    document: dict[str, Any]
    note: str | None
    created_by: str
    created_at: str | None
    confirmed_by: str | None
    confirmed_at: str | None


class ManualExportPreview(BaseModel):
    document: dict[str, Any]


@router.get("/tiktok/manual-export-preview")
def manual_export_preview(
    request: Request,
    who: CurrentOwner,
    artifact_id: Annotated[UUID, Query()],
    destination_id: Annotated[str, Query(min_length=1, max_length=100)],
) -> ManualExportPreview:
    with request.app.state.engine.connect() as conn:
        _owned_artifact(conn, artifact_id, who.subject)
        document = tiktok_export.manual_document(
            conn, request.app.state.store, artifact_id, destination_id
        )
    return ManualExportPreview(document=document)


@router.get("/tiktok/manual-exports")
def list_manual_exports(
    request: Request,
    who: CurrentOwner,
    artifact_id: Annotated[UUID | None, Query()] = None,
    destination_id: Annotated[str | None, Query(max_length=100)] = None,
) -> list[ManualExportOut]:
    with request.app.state.engine.connect() as conn:
        rows = tiktok_export.list_manual_exports(
            conn, artifact_id=artifact_id, destination_id=destination_id
        )
        owned: list[ManualExportOut] = []
        for row in rows:
            try:
                _owned_artifact(conn, UUID(row["artifact_id"]), who.subject)
            except NotFoundError:
                continue
            owned.append(ManualExportOut(**row))
    return owned


@router.post("/tiktok/manual-exports", status_code=201)
def start_manual_export(
    request: Request, body: ManualExportStart, who: CurrentOwner
) -> ManualExportOut:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        _owned_artifact(conn, body.artifact_id, who.subject)
        document = tiktok_export.manual_document(
            conn, request.app.state.store, body.artifact_id, body.destination_id
        )
        row = tiktok_export.start_manual_export(
            conn,
            artifact_id=body.artifact_id,
            destination_id=body.destination_id,
            video_id=body.video_id,
            document=document,
            actor=who.actor,
        )
    return ManualExportOut(**row)


@router.post("/tiktok/manual-exports/{export_id}/confirm")
def confirm_manual_export(
    request: Request, export_id: UUID, body: ManualExportConfirm, who: CurrentOwner
) -> ManualExportOut:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        row = tiktok_export.get_manual_export(conn, export_id)
        _owned_artifact(conn, row.artifact_id, who.subject)
        updated = tiktok_export.confirm_manual_export(
            conn, export_id, note=body.note, actor=who.actor
        )
    return ManualExportOut(**updated)


@router.post("/tiktok/manual-exports/{export_id}/cancel")
def cancel_manual_export(request: Request, export_id: UUID, who: CurrentOwner) -> ManualExportOut:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        row = tiktok_export.get_manual_export(conn, export_id)
        _owned_artifact(conn, row.artifact_id, who.subject)
        updated = tiktok_export.cancel_manual_export(conn, export_id, actor=who.actor)
    return ManualExportOut(**updated)


@router.get("/tiktok/manual-exports/{export_id}/download")
def download_manual_export(request: Request, export_id: UUID, who: CurrentOwner) -> FileResponse:
    with request.app.state.engine.connect() as conn:
        row = tiktok_export.get_manual_export(conn, export_id)
        _owned_artifact(conn, row.artifact_id, who.subject)
        if row.state == "CANCELLED":
            raise ConflictError(
                "This manual export was cancelled", code="tiktok.manual_export_cancelled"
            )
        artifact = conn.execute(
            text("SELECT object_key, storage_provider, sha256 FROM artifact WHERE id = :a"),
            {"a": row.artifact_id},
        ).one_or_none()
    if artifact is None or artifact.sha256 != row.sha256:
        raise ConflictError(
            "The artifact no longer matches this manual export",
            code="tiktok.file_changed",
        )
    if artifact.storage_provider != request.app.state.storage.provider:
        raise NotFoundError("No readable artifact with this ID", code="artifact.not_found")
    try:
        path = request.app.state.store.readable_path(artifact.object_key)
    except Exception:
        raise NotFoundError(
            "No readable artifact with this ID", code="artifact.not_found"
        ) from None
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"tiktok-{row.artifact_id}.mp4",
        content_disposition_type="attachment",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


def _media_404() -> NotFoundError:
    return NotFoundError("No media with this token", code="tiktok.media_not_found")


def _parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """Return an inclusive byte range, or ``None`` when a supplied Range is not satisfiable."""
    if header is None:
        return (0, size - 1) if size > 0 else None
    match = _RANGE.fullmatch(header.strip())
    if not match:
        return None
    first, last = match.groups()
    if not first and not last:
        return None
    if first:
        start = int(first)
        end = int(last) if last else size - 1
        if start >= size or start > end:
            return None
        return start, min(end, size - 1)
    suffix = int(last)
    if suffix <= 0 or size <= 0:
        return None
    return max(size - suffix, 0), size - 1


@media_router.get("/tiktok-media/{token}.mp4")
def tiktok_media(request: Request, token: Annotated[str, Path(max_length=200)]) -> Response:
    if not _TOKEN.fullmatch(token):
        raise _media_404()
    digest = hashlib.sha256(token.encode()).hexdigest()
    state = request.app.state
    with state.engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT g.expires_at, g.revoked_at, g.sha256, g.artifact_id, g.publication_id,
                       g.generation, x.object_key, x.sha256 AS artifact_sha,
                       x.storage_provider, x.state AS artifact_state
                FROM tiktok_grant g
                JOIN artifact x ON x.id = g.artifact_id
                WHERE g.token_sha256 = :h
                """
            ),
            {"h": digest},
        ).one_or_none()
    now = datetime.now(UTC)
    if (
        row is None
        or row.revoked_at is not None
        or row.expires_at <= now
        or row.artifact_sha != row.sha256
        or row.artifact_state != "PROMOTED"
        or row.storage_provider != state.storage.provider
    ):
        raise _media_404()
    try:
        path = state.store.readable_path(row.object_key)
        size = path.stat().st_size
    except Exception:
        raise _media_404() from None
    range_header = request.headers.get("range")
    parsed = _parse_range(range_header, size)
    if parsed is None:
        return Response(
            status_code=416,
            headers={
                "Content-Range": f"bytes */{size}",
                "Accept-Ranges": "bytes",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    start, end = parsed
    length = end - start + 1 if size > 0 else 0
    status = 206 if range_header is not None else 200
    headers = {
        "Content-Type": "video/mp4",
        "Content-Length": str(length),
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    if request.method == "HEAD":
        return Response(status_code=status, headers=headers)
    if length == 0:
        return Response(status_code=status, headers=headers)

    def chunks() -> Any:
        remaining = length
        with path.open("rb") as handle:
            handle.seek(start)
            while remaining > 0:
                piece = handle.read(min(CHUNK, remaining))
                if not piece:
                    break
                remaining -= len(piece)
                yield piece

    return StreamingResponse(chunks(), status_code=status, headers=headers)


@media_router.head("/tiktok-media/{token}.mp4")
def tiktok_media_head(request: Request, token: Annotated[str, Path(max_length=200)]) -> Response:
    return tiktok_media(request, token)
