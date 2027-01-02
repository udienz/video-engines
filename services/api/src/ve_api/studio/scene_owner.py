"""The owner's scene screen: options for each scene's picture, uploads, choosing, and locking.

Only Videos Studio owns can change. A task only ever adds options (``candidate_of`` set); a picture
changes when the owner chooses an option, never by itself, and a locked picture is never replaced
until it is unlocked. Choosing writes the new file under a new name, supersedes the old one, and
updates that asset's row in the Video's ``ASSET-MANIFEST.md`` (a new document version), so the
package that follows passes its checksum checks.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import warnings
from datetime import datetime
from pathlib import Path as LocalPath
from pathlib import PurePosixPath
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from ve_api.owner_auth import CurrentOwner
from ve_api.studio import ingest, scene_models, scenes, sculta, workflow
from ve_api.studio.owner import _refuse, _require_unpublished, _studio_owned
from ve_artifacts import Measured, StorageError, object_key
from ve_contracts.model import MAX_MODEL_BYTES
from ve_contracts.model import validate as validate_model
from ve_orchestrator import artifacts
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

router = APIRouter(prefix="/v1/owner/studio", tags=["owner-studio-scenes"])

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 40_000_000
MIN_SIDE, MAX_SIDE = 64, 8192
MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
)
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
SCENE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
SHOWN_TYPES = {"image/png", "image/jpeg", "image/webp", "image/svg+xml"}


class AssetView(BaseModel):
    id: UUID
    path: str
    sha256: str
    size_bytes: int
    media_type: str | None
    locked: bool
    stale_upstream: bool
    candidate_of: UUID | None
    provenance: dict[str, Any]
    created_at: datetime


class SceneView(BaseModel):
    scene_id: str
    position: int
    narration: str | None
    visual_brief: str | None
    strategy: str | None
    current: list[AssetView]
    candidates: list[AssetView]
    task_open: bool
    visual: dict[str, Any] | None = None


class SceneList(BaseModel):
    video_id: str
    owner: str
    scenes: list[SceneView]
    templates: dict[str, Any] = Field(default_factory=dict)
    models: dict[str, Any] = Field(default_factory=dict)


class ChooseBody(BaseModel):
    asset_id: UUID


class LockBody(BaseModel):
    locked: bool


class RegenerateBody(BaseModel):
    asset_id: UUID | None = None
    notes: Annotated[str, Field(max_length=2000)] | None = None
    # ``ai``: make the picture with the image router (AI first) instead of the scene's own strategy.
    generator: Literal["ai"] | None = None


class SceneResult(BaseModel):
    video_id: str
    editorial_status: str | None = None
    repackage: bool = False
    task_id: UUID | None = None
    asset_id: UUID | None = None


_ASSET_COLUMNS = (
    "a.id, a.path, x.sha256, x.size_bytes, x.media_type, a.locked, a.stale_upstream, "
    "a.candidate_of, a.provenance, a.created_at"
)


def _assets(conn: Connection, video_id: str, scene_id: str) -> list[AssetView]:
    rows = conn.execute(
        text(
            f"SELECT {_ASSET_COLUMNS} FROM studio_asset a JOIN artifact x ON x.id = a.artifact_id "  # noqa: S608
            "WHERE a.scope_type = 'video' AND a.scope_id = :v AND a.scene_id = :s "
            "AND a.superseded_by IS NULL ORDER BY a.candidate_of NULLS FIRST, a.created_at, a.path"
        ),
        {"v": video_id, "s": scene_id},
    ).all()
    return [AssetView(**r._mapping) for r in rows]


@router.get("/videos/{video_id}/scenes")
def list_scenes(request: Request, video_id: str, _: CurrentOwner) -> SceneList:
    with request.app.state.engine.begin() as conn:
        video = conn.execute(
            text("SELECT owner, family_id FROM studio_video WHERE video_id = :v"), {"v": video_id}
        ).one_or_none()
        if video is None:
            raise NotFoundError("No such Studio video", code="studio.video_not_found")
        docs = workflow.latest_video_documents(conn, video_id)
        try:
            plan = json.loads(docs.get("scenes", "{}")).get("scenes", [])
        except (ValueError, AttributeError):
            plan = []
        narration = {str(s.get("id")): s.get("narration") for s in plan if isinstance(s, dict)}
        stored = {
            r.scene_id: r
            for r in conn.execute(
                text(
                    "SELECT scene_id, position, visual_brief, strategy FROM studio_scene "
                    "WHERE family_id = :f"
                ),
                {"f": video.family_id},
            )
        }
        open_tasks = {
            r.scene
            for r in conn.execute(
                text(
                    "SELECT input->>'scene_id' AS scene FROM studio_task WHERE video_id = :v "
                    "AND kind = 'scene_visual' AND status IN ('queued', 'claimed', 'hold')"
                ),
                {"v": video_id},
            )
        }
        out: list[SceneView] = []
        models = (
            scene_models.available(conn, video_id, request.app.state.storage.provider)
            if scene_models.enabled()
            else {}
        )
        for scene_id in narration:
            row = stored.get(scene_id)
            assets = _assets(conn, video_id, scene_id)
            out.append(
                SceneView(
                    scene_id=scene_id,
                    position=row.position if row else len(out),
                    narration=narration[scene_id],
                    visual_brief=row.visual_brief if row else None,
                    strategy=row.strategy if row else None,
                    current=[a for a in assets if a.candidate_of is None],
                    candidates=[a for a in assets if a.candidate_of is not None],
                    visual=next(
                        (
                            a.provenance["visual"]
                            for a in assets
                            if a.candidate_of is None and "visual" in a.provenance
                        ),
                        None,
                    ),
                    task_open=scene_id in open_tasks,
                )
            )
    return SceneList(
        video_id=video_id,
        owner=video.owner,
        scenes=sorted(out, key=lambda s: s.position),
        templates=scene_models.templates() if scene_models.enabled() else {},
        models=models,
    )


@router.get("/videos/{video_id}/models/{digest}", response_model=None)
def model_content(
    request: Request,
    video_id: str,
    digest: Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")],
    _: CurrentOwner,
) -> Response:
    state = request.app.state
    if not scene_models.enabled():
        raise NotFoundError("Studio 3D selection is disabled", code="model.disabled")
    with state.engine.begin() as conn:
        _studio_owned(conn, video_id)
        ref = scene_models.available(conn, video_id, state.storage.provider).get(digest)
    if not ref:
        raise NotFoundError("Choose a registered model for this video", code="model.missing")
    try:
        key = object_key(UUID(ref["id"]))
        if not 0 < ref["bytes"] <= sculta.LIMIT:
            raise StorageError("model size is outside its preview limit")
        with TemporaryDirectory() as directory:
            readable = LocalPath(directory) / "preview.glb"
            state.store.fetch(key, readable, Measured(ref["bytes"], digest))
            data = readable.read_bytes()
    except StorageError as exc:
        raise ConflictError(
            "Restore the verified model in artifact storage and retry", code="model.integrity"
        ) from exc
    return Response(
        data,
        media_type="model/gltf-binary",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
        },
    )


@router.get("/assets/{asset_id}/content", response_model=None)
def asset_content(request: Request, asset_id: UUID, _: CurrentOwner) -> Response:
    with request.app.state.engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT x.object_key, x.media_type FROM studio_asset a "
                "JOIN artifact x ON x.id = a.artifact_id WHERE a.id = :a"
            ),
            {"a": asset_id},
        ).one_or_none()
    if row is None:
        raise NotFoundError("No such asset", code="studio.asset_not_found")
    readable = request.app.state.store.readable_path(row.object_key)
    sniffed = sniff(readable)
    kind = sniffed[0] if sniffed else row.media_type
    if kind not in SHOWN_TYPES:
        kind = "application/octet-stream"
    return FileResponse(
        readable,
        media_type=kind,
        headers={
            "X-Content-Type-Options": "nosniff",
            # An image of ours is only ever shown in an <img>; nothing in it may run.
            "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": "inline",
        },
    )


FORMATS = {
    "PNG": ("image/png", ".png"),
    "JPEG": ("image/jpeg", ".jpg"),
    "WEBP": ("image/webp", ".webp"),
}


def sniff(path: Any) -> tuple[str, str] | None:
    """The media type and extension of a stored picture, from its bytes; None if it is not one."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path, formats=list(FORMATS)) as image:
                width, height = image.size
                if width * height > MAX_PIXELS or min(width, height) < MIN_SIDE:
                    return None
                image.verify()
                return FORMATS[image.format or ""]
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        ValueError,
        EOFError,
        KeyError,
    ):
        return None


def reencode(data: bytes) -> bytes:
    """A PNG made from the first frame of an uploaded image, without its metadata."""
    kind = next((name for magic, name in MAGIC if data.startswith(magic)), None)
    if kind is None and not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        raise UnprocessableError("Upload a PNG, JPEG, or WebP image", code="studio.upload_type")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            formats = ["PNG", "JPEG", "WEBP"]
            with Image.open(io.BytesIO(data), formats=formats) as probe:
                width, height = probe.size  # read from the header, before any decoding
                if (
                    width * height > MAX_PIXELS
                    or min(width, height) < MIN_SIDE
                    or max(width, height) > MAX_SIDE
                ):
                    raise UnprocessableError(
                        f"The image must be {MIN_SIDE} to {MAX_SIDE} pixels on each side "
                        f"and at most {MAX_PIXELS} pixels in all",
                        code="studio.upload_size",
                    )
                probe.verify()
            with Image.open(io.BytesIO(data), formats=formats) as image:
                image.seek(0)
                frame = image.convert("RGBA" if "A" in image.getbands() else "RGB")
                out = io.BytesIO()
                frame.save(out, format="PNG")
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        ValueError,
        EOFError,
    ) as exc:
        raise UnprocessableError(
            "The file is not a usable image", code="studio.upload_invalid"
        ) from exc
    return out.getvalue()


def _editable_scene_video(conn: Connection, video_id: str) -> Any:
    video = _studio_owned(conn, video_id)
    _require_unpublished(conn, video_id)
    return video


def _current_for(conn: Connection, video_id: str, scene_id: str, asset_id: UUID | None) -> Any:
    rows = conn.execute(
        text(
            "SELECT id, path, locked, provenance FROM studio_asset WHERE scope_type = 'video' AND "
            "scope_id = :v "
            "AND scene_id = :s AND candidate_of IS NULL AND superseded_by IS NULL ORDER BY path"
        ),
        {"v": video_id, "s": scene_id},
    ).all()
    if asset_id is not None:
        found = next((r for r in rows if r.id == asset_id), None)
    else:
        found = rows[0] if len(rows) == 1 else None
        if len(rows) > 1:
            raise UnprocessableError(
                "This scene has several pictures; say which one", code="studio.asset_ambiguous"
            )
    if found is None:
        raise UnprocessableError(
            "The scene has no such picture in use", code="studio.scene_has_no_asset"
        )
    return found


@router.post("/videos/{video_id}/scenes/{scene_id}/upload", status_code=201)
async def upload(
    request: Request,
    video_id: str,
    scene_id: Annotated[str, Path(pattern=SCENE_ID.pattern)],
    who: CurrentOwner,
    replaces: Annotated[UUID | None, Query()] = None,
) -> SceneResult:
    declared = int(request.headers.get("content-length") or 0)
    content_type = request.headers.get("content-type", "").split(";")[0]
    limit = MAX_MODEL_BYTES if content_type == "model/gltf-binary" else MAX_UPLOAD_BYTES
    if declared > limit:
        raise UnprocessableError(
            "The upload is too large", code="studio.upload_size", http_status=413
        )
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise UnprocessableError(
                "The upload is too large", code="studio.upload_size", http_status=413
            )
    if request.headers.get("content-type", "").split(";")[0] == "text/x-sculta":
        return await asyncio.to_thread(
            _sculta_option, request, video_id, scene_id, who, replaces, bytes(data)
        )
    if request.headers.get("content-type", "").split(";")[0] == "model/gltf-binary":
        return await asyncio.to_thread(
            _register_model, request, video_id, scene_id, who, replaces, bytes(data)
        )
    png = await asyncio.to_thread(reencode, bytes(data))
    return await asyncio.to_thread(_store_upload, request, video_id, scene_id, who, replaces, png)


def _register_model(
    request: Request, video_id: str, scene_id: str, who: Any, replaces: UUID | None, data: bytes
) -> SceneResult:
    if not scene_models.enabled():
        raise _refuse(
            "Enable the compatible Editorial packager before using 3D selection", "model.disabled"
        )
    state = request.app.state
    try:
        validate_model(data)
    except ValueError as exc:
        raise UnprocessableError(str(exc), code="model.invalid") from exc
    with state.engine.begin() as conn:
        _editable_scene_video(conn, video_id)
        current = _current_for(conn, video_id, scene_id, replaces)
    ref = sculta.publish(state, who.actor, "model.glb", data)
    ref["label"] = "GLB " + ref["sha256"][:12]
    with state.engine.begin() as conn:
        _editable_scene_video(conn, video_id)
        _current_for(conn, video_id, scene_id, current.id)
        if ref["sha256"] not in scene_models.available(
            conn, video_id, request.app.state.storage.provider
        ):
            conn.execute(
                text(
                    "UPDATE studio_asset SET provenance = jsonb_set("
                    "provenance, '{registered_models}', "
                    "COALESCE(provenance->'registered_models','[]'::jsonb)"
                    "||CAST(:ref AS jsonb)) WHERE id=:id"
                ),
                {"id": current.id, "ref": json.dumps([ref])},
            )
    return SceneResult(video_id=video_id, asset_id=current.id)


class VisualBody(BaseModel):
    asset_id: UUID
    template: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    models: list[str] = Field(default_factory=list, max_length=2)
    factual_use_confirmed: bool = False


@router.post("/videos/{video_id}/scenes/{scene_id}/visual")
def visual(
    request: Request, video_id: str, scene_id: str, body: VisualBody, who: CurrentOwner
) -> SceneResult:
    if not scene_models.enabled():
        raise _refuse(
            "Enable the compatible Editorial packager before using 3D selection", "model.disabled"
        )
    with request.app.state.engine.begin() as conn:
        video = _editable_scene_video(conn, video_id)
        current = _current_for(conn, video_id, scene_id, body.asset_id)
        if (
            body.template
            and conn.execute(
                text(
                    "SELECT count(*) FROM studio_asset "
                    "WHERE scope_type = 'video' AND scope_id = :v "
                    "AND scene_id = :s AND candidate_of IS NULL AND superseded_by IS NULL"
                ),
                {"v": video_id, "s": scene_id},
            ).scalar_one()
            > 1
        ):
            raise UnprocessableError(
                "3D visuals require exactly one active picture in this scene. Keep the current "
                "multi-picture scene or reduce it to one picture before selecting a 3D visual.",
                code="studio.visual_multi_image",
            )
        if current.locked:
            raise _refuse("Unlock this scene before changing its visual", "studio.asset_locked")
        if conn.execute(
            text(
                "SELECT 1 FROM studio_task WHERE video_id=:v AND kind='package' "
                "AND status IN ('queued','claimed')"
            ),
            {"v": video_id},
        ).first():
            raise _refuse(
                "Wait for this packaging attempt to finish before changing the visual",
                "studio.package_busy",
            )
        selected = (
            scene_models.selection(
                body.template,
                body.params,
                body.models,
                scene_models.available(conn, video_id, request.app.state.storage.provider),
                factual_use_confirmed=body.factual_use_confirmed,
            )
            if body.template
            else None
        )
        if selected is not None:
            conn.execute(
                text(
                    "UPDATE studio_asset SET provenance=provenance || "
                    "jsonb_build_object('visual',CAST(:s AS jsonb)) WHERE id=:i"
                ),
                {"i": current.id, "s": json.dumps(selected)},
            )
        else:
            conn.execute(
                text("UPDATE studio_asset SET provenance=provenance-'visual' WHERE id=:i"),
                {"i": current.id},
            )
        repackage = video.editorial_status in ("approved", "approved_for_handoff")
        if repackage:
            workflow.enqueue_package(conn, video_id, utcnow())
        audit.record(
            conn,
            actor=who.actor,
            action="studio.scene.visual",
            entity_type="studio_video",
            entity_id=video_id,
            after={"scene": scene_id, "template": body.template},
        )
    return SceneResult(video_id=video_id, asset_id=current.id, repackage=repackage)


def _sculta_option(
    request: Request, video_id: str, scene_id: str, who: Any, replaces: UUID | None, source: bytes
) -> SceneResult:
    state = request.app.state
    meta = sculta.identity(source, 1080)
    with state.engine.begin() as conn:
        _editable_scene_video(conn, video_id)
        current = _current_for(conn, video_id, scene_id, replaces)
    with state.engine.begin() as conn:
        # Bound generation across replicas without queuing requests on the API pool.
        if not conn.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended('studio.sculta',0))")
        ).scalar_one():
            raise sculta.failure("busy")
        cached = conn.execute(
            text(
                "SELECT provenance FROM studio_asset WHERE provenance->>'source'='sculta' "
                "AND provenance->>'cache_key'=:k ORDER BY created_at DESC LIMIT 1"
            ),
            {"k": meta["cache_key"]},
        ).scalar_one_or_none()
        result = sculta.resolve(state, who.actor, source, meta, cached)
        image = result["outputs"]["alpha.png"]
        _editable_scene_video(conn, video_id)
        _current_for(conn, video_id, scene_id, current.id)
        path = f"{scenes.candidate_prefix(video_id, scene_id)}sculta-{meta['cache_key'][:20]}.png"
        return _option(
            conn, video_id, scene_id, who, current, path, image["sha256"], UUID(image["id"]), result
        )


def _store_upload(
    request: Request, video_id: str, scene_id: str, who: Any, replaces: UUID | None, png: bytes
) -> SceneResult:
    engine, store, settings = (
        request.app.state.engine,
        request.app.state.store,
        request.app.state.storage,
    )
    with engine.begin() as conn:
        _editable_scene_video(conn, video_id)
        current = _current_for(conn, video_id, scene_id, replaces)
    sha = hashlib.sha256(png).hexdigest()
    upload = store.upload(settings.max_artifact_bytes)
    try:
        upload.write(png)
        measured = upload.seal()
        stored = artifacts.register_asset(
            engine,
            settings,
            upload,
            measured,
            artifact_type=ingest.ASSET_ARTIFACT_TYPE,
            media_type="image/png",
            actor=who.actor,
        )
    finally:
        upload.abort()
    path = f"{scenes.candidate_prefix(video_id, scene_id)}upload-{sha[:12]}.png"
    with engine.begin() as conn:
        _editable_scene_video(conn, video_id)
        return _option(
            conn,
            video_id,
            scene_id,
            who,
            current,
            path,
            sha,
            stored.artifact_id,
            {"source": "owner_upload", "by": who.actor.id},
        )


def _option(
    conn: Connection,
    video_id: str,
    scene_id: str,
    who: Any,
    current: Any,
    path: str,
    sha: str,
    artifact_id: UUID,
    provenance: dict[str, Any],
) -> SceneResult:
    new_id = conn.execute(
        text(
            "INSERT INTO studio_asset (scope_type, scope_id, asset_id, artifact_id, path, "
            "role, "
            "provenance, scene_id, candidate_of) VALUES ('video', :v, :aid, :art, :p, 'asset', "
            "CAST(:pr AS jsonb), :s, :c) ON CONFLICT (scope_type, scope_id, asset_id) DO "
            "UPDATE "
            "SET asset_id = EXCLUDED.asset_id RETURNING id"
        ),
        {
            "v": video_id,
            "aid": f"{path}@{current.id}"
            if provenance["source"] == "sculta"
            else f"{path}@{sha[:12]}",
            "art": artifact_id,
            "p": path,
            "pr": json.dumps(provenance),
            "s": scene_id,
            "c": current.id,
        },
    ).scalar_one()
    audit.record(
        conn,
        actor=who.actor,
        action="studio.scene.uploaded",
        entity_type="studio_video",
        entity_id=video_id,
        after={"scene": scene_id, "asset": str(new_id), "sha256": sha},
    )
    return SceneResult(video_id=video_id, asset_id=new_id)


def _replace_manifest_row(body: str, old_file: str, new_file: str, size: int, sha: str) -> str:
    lines, hit = body.split("\n"), False
    for index, line in enumerate(lines):
        row = scenes.MANIFEST_ROW.match(line)
        if row and row.group(2) == old_file:
            cells = line.split("|")
            cells[2], cells[3], cells[4] = f" `{new_file}` ", f" {size} ", f" `{sha}` "
            lines[index] = "|".join(cells)
            hit = True
    if not hit:
        raise ConflictError(
            f"ASSET-MANIFEST.md has no row for {old_file}", code="studio.manifest_row_missing"
        )
    return "\n".join(lines)


@router.post("/videos/{video_id}/scenes/{scene_id}/choose")
def choose(
    request: Request, video_id: str, scene_id: str, body: ChooseBody, who: CurrentOwner
) -> SceneResult:
    now = utcnow()
    with request.app.state.engine.begin() as conn:
        video = _editable_scene_video(conn, video_id)
        option = conn.execute(
            text(
                "SELECT a.id, a.artifact_id, a.path, a.candidate_of, a.provenance, x.sha256, "
                "x.size_bytes, x.object_key FROM studio_asset a "
                "JOIN artifact x ON x.id = a.artifact_id "
                "WHERE a.id = :a AND a.scope_type = 'video' AND a.scope_id = :v AND a.scene_id = "
                ":s "
                "AND a.candidate_of IS NOT NULL AND a.superseded_by IS NULL FOR UPDATE OF a"
            ),
            {"a": body.asset_id, "v": video_id, "s": scene_id},
        ).one_or_none()
        if option is None:
            raise NotFoundError("No such option for this scene", code="studio.asset_not_found")
        old = conn.execute(
            text(
                "SELECT id, path, locked, provenance FROM studio_asset "
                "WHERE id = :a AND superseded_by IS NULL "
                "AND candidate_of IS NULL FOR UPDATE"
            ),
            {"a": option.candidate_of},
        ).one_or_none()
        if old is None:
            raise _refuse("The picture this option was for has changed", "studio.asset_changed")
        if old.locked:
            raise _refuse("The picture is locked; unlock it first", "studio.asset_locked")
        folder = f"videos/{video_id}/assets/"
        old_file = old.path.removeprefix(folder)
        sniffed = sniff(request.app.state.store.readable_path(option.object_key))
        if sniffed is None:
            raise UnprocessableError(
                "This option is not a usable PNG, JPEG, or WebP image", code="studio.upload_invalid"
            )
        suffix = sniffed[1]
        new_file = f"{PurePosixPath(old_file).stem}-{option.sha256[:8]}{suffix}"
        if not SAFE_NAME.fullmatch(new_file) or not SAFE_NAME.fullmatch(old_file):
            raise _refuse("This picture cannot take a new file name", "studio.asset_name_invalid")
        manifest = conn.execute(
            text(
                "SELECT version, body FROM studio_document WHERE scope_type = 'video' "
                "AND scope_id = :v AND path = :p ORDER BY version DESC LIMIT 1"
            ),
            {"v": video_id, "p": f"{folder}ASSET-MANIFEST.md"},
        ).one_or_none()
        if manifest is None:
            raise _refuse("The Video has no ASSET-MANIFEST.md", "studio.manifest_row_missing")
        edited = _replace_manifest_row(
            manifest.body, old_file, new_file, option.size_bytes, option.sha256
        )
        new_path = f"{folder}{new_file}"
        new_id = conn.execute(
            text(
                "INSERT INTO studio_asset (scope_type, scope_id, asset_id, artifact_id, path, "
                "role, "
                "provenance, scene_id, chosen_by) VALUES ('video', :v, :aid, :art, :p, 'asset', "
                "CAST(:pr AS jsonb), :s, :by) RETURNING id"
            ),
            {
                "v": video_id,
                "aid": f"{new_path}@{option.sha256[:12]}",
                "art": option.artifact_id,
                "p": new_path,
                "s": scene_id,
                "by": who.actor.id,
                "pr": json.dumps(
                    {
                        **option.provenance,
                        "registered_models": old.provenance.get("registered_models", []),
                        "chosen_from": str(option.id),
                    }
                ),
            },
        ).scalar_one()
        conn.execute(
            text("UPDATE studio_asset SET superseded_by = :n WHERE id IN (:o, :c)"),
            {"n": new_id, "o": old.id, "c": option.id},
        )
        conn.execute(  # the other options now belong to the new picture
            text(
                "UPDATE studio_asset SET candidate_of = :n WHERE candidate_of = :o "
                "AND superseded_by IS NULL AND id <> :n"
            ),
            {"n": new_id, "o": old.id},
        )
        conn.execute(
            text(
                "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, "
                "media_type, "
                "body, body_sha256, created_by) VALUES ('video', :v, :p, :n, 'asset_manifest', "
                "'text/markdown', :b, :h, :by)"
            ),
            {
                "v": video_id,
                "p": f"{folder}ASSET-MANIFEST.md",
                "n": manifest.version + 1,
                "b": edited,
                "h": hashlib.sha256(edited.encode()).hexdigest(),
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
            action="studio.scene.chosen",
            entity_type="studio_video",
            entity_id=video_id,
            after={
                "scene": scene_id,
                "asset": str(new_id),
                "replaced": str(old.id),
                "repackage": repackage,
            },
        )
        status = conn.execute(
            text("SELECT editorial_status FROM studio_video WHERE video_id = :v"), {"v": video_id}
        ).scalar_one()
    return SceneResult(
        video_id=video_id, editorial_status=status, repackage=repackage, asset_id=new_id
    )


@router.post("/assets/{asset_id}/lock")
def lock(request: Request, asset_id: UUID, body: LockBody, who: CurrentOwner) -> SceneResult:
    with request.app.state.engine.begin() as conn:
        row = conn.execute(
            text(
                "SELECT scope_id FROM studio_asset WHERE id = :a AND scope_type = 'video' "
                "AND candidate_of IS NULL AND superseded_by IS NULL AND scene_id IS NOT NULL "
                "FOR UPDATE"
            ),
            {"a": asset_id},
        ).one_or_none()
        if row is None:
            raise NotFoundError("No picture in use with this id", code="studio.asset_not_found")
        _editable_scene_video(conn, row.scope_id)
        conn.execute(
            text(
                "UPDATE studio_asset SET locked = :l, chosen_by = :by, "
                "stale_upstream = CASE WHEN :l THEN false ELSE stale_upstream END WHERE id = :a"
            ),
            {"l": body.locked, "by": who.actor.id, "a": asset_id},
        )
        audit.record(
            conn,
            actor=who.actor,
            action="studio.scene.locked" if body.locked else "studio.scene.unlocked",
            entity_type="studio_video",
            entity_id=row.scope_id,
            after={"asset": str(asset_id)},
        )
    return SceneResult(video_id=row.scope_id, asset_id=asset_id)


@router.post("/videos/{video_id}/redraw-vectors")
def redraw_vectors(request: Request, video_id: str, who: CurrentOwner) -> dict[str, Any]:
    """Draw the Video's vector pictures again from their stored recipes and package it again."""
    from ve_api.visual_assets import redraw

    with request.app.state.engine.begin() as conn:
        _editable_scene_video(conn, video_id)
    return redraw.redraw_video(redraw.deps_of(request.app.state), video_id)


@router.post("/videos/{video_id}/scenes/{scene_id}/regenerate", status_code=201)
def regenerate(
    request: Request, video_id: str, scene_id: str, body: RegenerateBody, who: CurrentOwner
) -> SceneResult:
    with request.app.state.engine.begin() as conn:
        _editable_scene_video(conn, video_id)
        current = _current_for(conn, video_id, scene_id, body.asset_id)
        open_task = conn.execute(
            text(
                "SELECT 1 FROM studio_task WHERE video_id = :v AND kind = 'scene_visual' "
                "AND input->>'scene_id' = :s AND status IN ('queued', 'claimed', 'hold')"
            ),
            {"v": video_id, "s": scene_id},
        ).first()
        if open_task:
            raise _refuse("A task for this scene is already running", "studio.scene_task_open")
        scene = conn.execute(
            text(
                "SELECT s.visual_brief, s.strategy FROM studio_scene s JOIN studio_video v "
                "USING (family_id) WHERE v.video_id = :v AND s.scene_id = :s"
            ),
            {"v": video_id, "s": scene_id},
        ).one_or_none()
        task_id = conn.execute(
            text(
                "INSERT INTO studio_task (video_id, kind, input) VALUES (:v, 'scene_visual', "
                "CAST(:i AS jsonb)) RETURNING task_id"
            ),
            {
                "v": video_id,
                "i": json.dumps(
                    {
                        "scene_id": scene_id,
                        "asset_id": str(current.id),
                        "visual_brief": scene.visual_brief if scene else None,
                        "strategy": scene.strategy if scene else None,
                        "notes": (body.notes or "").strip() or None,
                        "generator": body.generator,
                    }
                ),
            },
        ).scalar_one()
        audit.record(
            conn,
            actor=who.actor,
            action="studio.scene.regenerate",
            entity_type="studio_video",
            entity_id=video_id,
            after={"scene": scene_id, "task_id": str(task_id)},
        )
    return SceneResult(video_id=video_id, task_id=task_id)
