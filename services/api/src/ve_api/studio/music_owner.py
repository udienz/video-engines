"""The owner's background music for one Video (decision ST14).

One track per Video, with its license, mixed under the narration by the render worker (bundle
version 4, docs/architecture/render-bundle.md). The platform ships no music: the owner uploads the
track and says under which license it may be used. The audio is a Studio asset of the Video
(``assets/music/<name>``) and ``music.json`` is a versioned Studio document that names it by
SHA-256, the shape ``video-editorial`` ``scripts/music.py`` reads. An approved Video gets a new
package at once. The file is checked only by its first bytes here; the render worker probes it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import text

from ve_api.owner_auth import CurrentOwner
from ve_api.studio import ingest, workflow
from ve_api.studio.scene_owner import _studio_owned
from ve_orchestrator import artifacts
from ve_orchestrator.errors import NotFoundError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

router = APIRouter(prefix="/v1/owner/studio", tags=["owner-studio-music"])

# Mirrors the render worker and the editorial producer (the same numbers, tested on each side).
MAX_BYTES = 20 * 1024 * 1024
SUFFIXES = (".mp3", ".wav", ".ogg", ".m4a")
GAIN_MIN, GAIN_MAX, GAIN_DEFAULT = -40.0, -6.0, -20.0
MAX_FIELD = 300
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
Field300 = Annotated[str, Query(min_length=1, max_length=MAX_FIELD)]


def _magic_ok(suffix: str, head: bytes) -> bool:
    """The first bytes of a file of that type. A cheap check; the worker probes the audio."""
    if suffix == ".mp3":
        return head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)
    if suffix == ".wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    if suffix == ".ogg":
        return head[:4] == b"OggS"
    return head[4:8] == b"ftyp"  # .m4a


class MusicView(BaseModel):
    version: int
    music: dict[str, Any] | None


class MusicSaved(BaseModel):
    version: int
    repackage: bool


def _doc_path(video_id: str) -> str:
    return f"videos/{video_id}/music.json"


def _latest(conn: Any, video_id: str) -> Any:
    return conn.execute(
        text(
            "SELECT version, body FROM studio_document WHERE scope_type = 'video' "
            "AND scope_id = :v AND path = :p ORDER BY version DESC LIMIT 1"
        ),
        {"v": video_id, "p": _doc_path(video_id)},
    ).one_or_none()


@router.get("/videos/{video_id}/music")
def read_music(request: Request, video_id: str, who: CurrentOwner) -> MusicView:
    with request.app.state.engine.connect() as conn:
        if (
            conn.execute(
                text("SELECT 1 FROM studio_video WHERE video_id = :v"), {"v": video_id}
            ).first()
            is None
        ):
            raise NotFoundError("No such Studio video", code="studio.video_not_found")
        row = _latest(conn, video_id)
    if row is None:
        return MusicView(version=0, music=None)
    body = json.loads(row.body)
    return MusicView(version=row.version, music=body or None)


async def _read_body(request: Request) -> bytes:
    if int(request.headers.get("content-length") or 0) > MAX_BYTES:
        raise UnprocessableError(
            "The track is too large", code="studio.upload_size", http_status=413
        )
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            raise UnprocessableError(
                "The track is too large", code="studio.upload_size", http_status=413
            )
    return bytes(data)


@router.put("/videos/{video_id}/music")
async def save_music(
    request: Request,
    video_id: str,
    who: CurrentOwner,
    name: Field300,
    license_id: Field300,
    holder: Annotated[str | None, Query(min_length=1, max_length=MAX_FIELD)] = None,
    attribution: Annotated[str | None, Query(min_length=1, max_length=MAX_FIELD)] = None,
    source_url: Annotated[str | None, Query(min_length=1, max_length=MAX_FIELD)] = None,
    gain_db: Annotated[float, Query(ge=GAIN_MIN, le=GAIN_MAX)] = GAIN_DEFAULT,
    duck: bool = True,
) -> MusicSaved:
    """The raw audio is the request body; the license and levels are query parameters."""
    suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if not NAME.fullmatch(name) or suffix not in SUFFIXES:
        raise UnprocessableError(
            f"The file name must be a plain name ending {', '.join(SUFFIXES)}",
            code="studio.music_invalid",
        )
    if source_url is not None and not source_url.startswith("https://"):
        raise UnprocessableError(
            "The license source must be an https address", code="studio.music_invalid"
        )
    data = await _read_body(request)
    if not data or not _magic_ok(suffix, data[:16]):
        raise UnprocessableError(
            "The file is not a track of that type", code="studio.music_invalid"
        )
    license_ = {
        k: v
        for k, v in {
            "id": license_id,
            "holder": holder,
            "attribution": attribution,
            "source_url": source_url,
        }.items()
        if v is not None
    }
    return await asyncio.to_thread(
        _store, request, video_id, who, name, data, license_, gain_db, duck
    )


def _store(
    request: Request,
    video_id: str,
    who: Any,
    name: str,
    data: bytes,
    license_: dict[str, str],
    gain_db: float,
    duck: bool,
) -> MusicSaved:
    engine, store, settings = (
        request.app.state.engine,
        request.app.state.store,
        request.app.state.storage,
    )
    with engine.begin() as conn:
        _studio_owned(conn, video_id)
    sha = hashlib.sha256(data).hexdigest()
    upload = store.upload(settings.max_artifact_bytes)
    try:
        upload.write(data)
        stored = artifacts.register_asset(
            engine,
            settings,
            upload,
            upload.seal(),
            artifact_type=ingest.ASSET_ARTIFACT_TYPE,
            media_type="application/octet-stream",
            actor=who.actor,
        )
    finally:
        upload.abort()
    path = f"videos/{video_id}/assets/music/{name}"
    document = json.dumps(
        {"file": name, "sha256": sha, "license": license_, "gain_db": gain_db, "duck": duck},
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    )
    return _write(request, video_id, who, path, stored.artifact_id, sha, document, "saved")


def _write(
    request: Request,
    video_id: str,
    who: Any,
    path: str | None,
    artifact_id: Any,
    sha: str | None,
    document: str,
    action: Literal["saved", "removed"],
) -> MusicSaved:
    now = utcnow()
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        last = _latest(conn, video_id)
        if last is not None and last.body == document:
            return MusicSaved(version=last.version, repackage=False)
        version = (last.version if last else 0) + 1
        if path is not None:
            new_id = conn.execute(
                text(
                    "INSERT INTO studio_asset (scope_type, scope_id, asset_id, artifact_id, path, "
                    "role, provenance) VALUES ('video', :v, :aid, :art, :p, 'asset', "
                    "CAST(:pr AS jsonb)) ON CONFLICT (scope_type, scope_id, asset_id) DO UPDATE "
                    "SET asset_id = EXCLUDED.asset_id RETURNING id"
                ),
                {
                    "v": video_id,
                    "aid": f"{path}@{(sha or '')[:12]}",
                    "art": artifact_id,
                    "p": path,
                    "pr": json.dumps({"source": "owner_upload", "by": who.actor.id}),
                },
            ).scalar_one()
        else:
            new_id = None
        # An earlier track no longer ships: the new one, if any, is the only live one.
        conn.execute(
            text(
                "UPDATE studio_asset SET superseded_by = COALESCE(CAST(:n AS uuid), id) "
                "WHERE scope_type = 'video' AND scope_id = :v AND path LIKE :like "
                "AND superseded_by IS NULL AND id IS DISTINCT FROM CAST(:n AS uuid)"
            ),
            {
                "v": video_id,
                "n": str(new_id) if new_id else None,
                "like": f"videos/{video_id}/assets/music/%",
            },
        )
        conn.execute(
            text(
                "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, "
                "media_type, body, body_sha256, created_by) VALUES ('video', :v, :p, :n, "
                "'music', 'application/json', :b, :h, :by)"
            ),
            {
                "v": video_id,
                "p": _doc_path(video_id),
                "n": version,
                "b": document,
                "h": hashlib.sha256(document.encode()).hexdigest(),
                "by": f"{who.actor.type}:{who.actor.id}",
            },
        )
        repackage = False
        if video.editorial_status in ("approved", "approved_for_handoff"):
            busy = conn.execute(
                text(
                    "SELECT 1 FROM studio_task WHERE video_id = :v AND kind = 'package' "
                    "AND status IN ('queued', 'claimed')"
                ),
                {"v": video_id},
            ).first()
            if busy is None:
                workflow.enqueue_package(conn, video_id, now)
                repackage = True
        audit.record(
            conn,
            actor=who.actor,
            action=f"studio.music.{action}",
            entity_type="studio_video",
            entity_id=video_id,
            after={"version": version, "sha256": sha, "repackage": repackage},
        )
    return MusicSaved(version=version, repackage=repackage)


@router.delete("/videos/{video_id}/music")
def remove_music(request: Request, video_id: str, who: CurrentOwner) -> MusicSaved:
    """No music: ``music.json`` becomes ``{}``, which the producer reads as "none"."""
    return _write(request, video_id, who, None, None, None, "{}", "removed")
