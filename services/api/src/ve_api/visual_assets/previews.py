"""A preview of one asset version through the render workers that make the real videos.

The preview is a workflow instance of a definition this module publishes, with one ``media.render``
task. The definition takes two instance inputs: the render bundle built here from the registered
version, and a narration archive holding a silent WAV of the requested length. The voice is not
involved: a preview never synthesizes speech, it only needs the slot the renderer reads to learn
how long a scene lasts.

Two definitions exist because the requirement that selects a worker differs: ``media.render`` for a
still composition of a 2D asset, ``media.render.3d`` for a registered model. The bundle is built
from the stored bytes every time, so the same version and the same parameters give the same
bundle, and the job's fingerprint reuses a finished preview instead of rendering it again.
"""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import wave
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text

from ve_api.config import ApiSettings
from ve_api.visual_assets import frames, registry, storage, validation
from ve_api.visual_assets.imports import Deps
from ve_api.visual_assets.settings import effective
from ve_api.workflows import publish
from ve_contracts import humanoid
from ve_contracts.canonical import sha256_hex
from ve_contracts.narration import AUDIO_SCHEMA_VERSION, MANIFEST_NAME, text_sha256
from ve_orchestrator import artifacts
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.instance_inputs import InstanceAsset
from ve_orchestrator.instances import create_instance
from ve_persistence import audit

KEY_2D = "visual-asset-preview"
KEY_3D = "visual-asset-preview-3d"
BUNDLE_ROLE = "render-bundle"
NARRATION_ROLE = "narration-archive"
NARRATION_TEXT = "Visual asset preview."
SCREEN_TEXT_MAX = 120
FINGERPRINT_VERSION = 1
PREVIEW_ARTIFACT = "visual.preview"
# LOW in the execution defaults. A preview the system queued (the shipped library adds one per
# model) never overtakes a waiting video: ageing adds at most 30, which stays below NORMAL.
BACKGROUND_PRIORITY = 10
OWNER_PRIORITY = 50
# Sentinel owner used only when the API itself has no owner identity (a development stack).
SYSTEM_OWNER = "visual-asset-studio"


def _definition(name: str, capability: str) -> dict[str, Any]:
    return {
        "schema_version": 2,
        "name": name,
        "description": "One registered visual asset rendered by the production renderer.",
        "instance_inputs": [
            {
                "id": "render-bundle",
                "artifact_type": "render.bundle",
                "contract_version": 1,
                "asset": {"role": BUNDLE_ROLE},
            },
            {
                "id": "narration-script",
                "artifact_type": "audio.narration",
                "contract_version": 1,
                "asset": {"role": NARRATION_ROLE},
            },
        ],
        "tasks": [
            {
                "id": "render",
                "task_type": "media.render",
                "task_class": "render",
                "requires": {"capabilities": [capability]},
                "parameters": {"max_seconds": 30},
                "inputs": [
                    {
                        "name": "bundle",
                        "instance_input": "render-bundle",
                        "artifact_type": "render.bundle",
                        "contract_version": 1,
                    },
                    {
                        "name": "narration",
                        "instance_input": "narration-script",
                        "artifact_type": "audio.narration",
                        "contract_version": 1,
                    },
                ],
                "outputs": [
                    {"name": "video", "artifact_type": "media.video", "contract_version": 1}
                ],
            }
        ],
        "edges": [],
    }


DEFINITIONS: dict[str, dict[str, Any]] = {
    KEY_2D: _definition(KEY_2D, "media.render"),
    KEY_3D: _definition(KEY_3D, "media.render.3d"),
}

_published: set[str] = set()


def publish_definitions(engine: Engine, owner: str) -> None:
    """Make both definitions active. Publishing the same payload again changes nothing."""
    for key, definition in DEFINITIONS.items():
        if key in _published:
            continue
        try:
            publish(engine, key, definition, owner)
        except ConflictError as exc:  # the key belongs to another identity
            raise UnprocessableError(
                "The preview workflow key belongs to another owner",
                code="visual.preview_definition_conflict",
                details={"key": key},
            ) from exc
        _published.add(key)


def owner_of(settings: ApiSettings) -> str:
    return settings.owner_subject or SYSTEM_OWNER


# --- the bundle ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    """The bytes of one version, as the preview reads them."""

    data: bytes
    format: str
    media_type: str | None
    role: str


def source_of(conn: Connection, store: Any, version_id: UUID) -> Source:
    """The primary file of a version: its image or model, read from the store."""
    row = conn.execute(
        text(
            "SELECT f.role, f.artifact_id, x.object_key, x.media_type, v.format "
            "FROM visual_asset_version v "
            # A poster written by an earlier preview is a derived picture, never the version's
            # own bytes; only the version's own files and artifact are read here.
            "LEFT JOIN visual_asset_file f ON f.version_id = v.id AND f.role <> 'preview' "
            "LEFT JOIN artifact x ON x.id = COALESCE(f.artifact_id, v.artifact_id) "
            "WHERE v.id = :v ORDER BY (f.role IN ('image', 'model')) DESC, f.created_at NULLS LAST "
            "LIMIT 1"
        ),
        {"v": version_id},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such version", code="visual.version_not_found")
    if row.object_key is None:
        raise UnprocessableError(
            "The version has no stored file", code="visual.version_file_missing"
        )
    path = storage.readable_path(store, row.object_key)
    fmt = str(row.format or "").lower()
    if fmt == "style":
        # A style preset has no picture of its own; its swatch is drawn from its own parameters,
        # so the same preset always gives the same still and the queue and renderer are unchanged.
        from ve_api.visual_assets import adaptation

        document = json.loads(path.read_text(encoding="utf-8"))
        return Source(
            data=adaptation.swatch(document), format="png", media_type="image/png", role="image"
        )
    return Source(
        data=path.read_bytes(),
        format=fmt,
        media_type=row.media_type,
        role=str(row.role or ""),
    )


def kind_of(source: Source) -> str:
    """``3d`` for a model, ``2d`` for a picture. Anything else cannot be previewed here."""
    family = validation.FORMATS.get(source.format, ("", ""))[1]
    if family in ("glb", "gltf"):
        return "3d"
    if family in ("raster", "svg"):
        return "2d"
    raise UnprocessableError(
        "This asset has no picture or model to preview",
        code="visual.preview_unsupported_format",
        details={"format": source.format},
    )


def _png_of(source: Source) -> bytes:
    """PNG bytes for a picture the bundle can hold. WebP and GIF are converted, not refused."""
    if source.format in ("png", "svg", "jpeg"):
        return source.data
    from PIL import Image

    with Image.open(io.BytesIO(source.data)) as image:
        picture = image.convert("RGBA" if image.mode in ("P", "RGBA", "LA") else "RGB")
        out = io.BytesIO()
        picture.save(out, format="PNG", optimize=True)
        return out.getvalue()


PORTRAIT = (1080, 1920)


def bundle_2d(
    source: Source,
    *,
    screen_text: str,
    name: str,
    renderer: str = "remotion",
    size: tuple[int, int] = PORTRAIT,
) -> tuple[bytes, str]:
    """A version 1 bundle: one still composition of the picture. Returns (bytes, image name)."""
    picture = _png_of(source)
    suffix = ".svg" if source.format == "svg" else ".png"
    image = f"image{suffix}"
    document = {
        "schema_version": 1,
        "title": name[:SCREEN_TEXT_MAX],
        "renderer": renderer,
        "fps": 30,
        "width": size[0],
        "height": size[1],
        "scenes": [
            {
                "narration": NARRATION_TEXT,
                "screen_text": screen_text[:SCREEN_TEXT_MAX] or name[:SCREEN_TEXT_MAX],
                "images": [image],
            }
        ],
    }
    return _zip({image: picture, "bundle.json": _json_bytes(document)}), image


def bundle_3d(
    source: Source,
    *,
    digest: str,
    params: dict[str, Any],
    screen_text: str,
    name: str,
    size: tuple[int, int] = PORTRAIT,
) -> bytes:
    """A version 6 bundle: one ``model_showcase@1`` shot of the registered model."""
    words = len(NARRATION_TEXT.split())
    shot: dict[str, Any] = {
        "id": "preview",
        "words": [0, words],
        "transition_in": {"type": "cut", "duration_ms": 0},
        "template": "model_showcase@1",
        "models": [digest],
        "params": _camera_params(params),
    }
    if params.get("seed") is not None:
        shot["seed"] = int(params["seed"])
    if isinstance(params.get("camera"), dict):
        shot["camera"] = params["camera"]
    document = {
        "schema_version": 6,
        "title": name[:SCREEN_TEXT_MAX],
        "renderer": "remotion",
        "fps": 30,
        "width": size[0],
        "height": size[1],
        "scenes": [
            {
                "narration": NARRATION_TEXT,
                "screen_text": screen_text[:SCREEN_TEXT_MAX] or name[:SCREEN_TEXT_MAX],
                "shots": [shot],
            }
        ],
    }
    return _zip(
        {
            f"models/{digest}.glb": source.data,
            "bundle.json": _json_bytes(document),
        }
    )


# One turn of the model, only long enough for the frames of a contact sheet.
CHECK_SECONDS = 2.0


def bundle_check(source: Source, *, digest: str, name: str) -> bytes:
    """A version 6 bundle of the model turning once in the light a Video shows it in.

    The picture is for the visual check (``looks``), so the background is plain and light: a dark
    instrument has to stay readable, and nothing else may be in the frame.
    """
    scene = {
        "projection": "perspective",
        "background": "#8d9299",
        "stage": {},
        "camera": {
            "move": "orbit",
            "ease": "linear",
            "from": {"angle": 0, "dist": 12, "height": 3.2, "target": [0, 0, 0], "fov": 45},
            "to": {"angle": 6.2832, "dist": 12},
        },
        "objects": [{"id": "model", "kind": "model", "model": digest, "size": 4.6}],
        "motions": [],
    }
    shot = {
        "id": "preview",
        "words": [0, len(NARRATION_TEXT.split())],
        "transition_in": {"type": "cut", "duration_ms": 0},
        "template": "compose@2",
        "assets": [],
        "models": [digest],
        "params": scene,
    }
    document = {
        "schema_version": 6,
        "title": name[:SCREEN_TEXT_MAX],
        "renderer": "remotion",
        "fps": 30,
        "width": 1080,
        "height": 1920,
        "scenes": [{"narration": NARRATION_TEXT, "shots": [shot]}],
    }
    return _zip({f"models/{digest}.glb": source.data, "bundle.json": _json_bytes(document)})


# Seconds a preview gives each clip of a person, long enough to see one full step or jump.
CLIP_SECONDS = 1.6


def rig_clips(source: Source) -> list[str]:
    """The clips of a model with a usable skeleton; empty for any other model."""
    if source.format != "glb":
        return []
    try:
        return list(humanoid.inspect(source.data).clips)
    except ValueError:
        return []


def bundle_rig(
    source: Source,
    *,
    digest: str,
    clips: list[str],
    screen_text: str,
    name: str,
    size: tuple[int, int] = PORTRAIT,
) -> bytes:
    """A version 6 bundle of one person playing every clip of the model in turn."""
    share = 1 / len(clips)
    scene = {
        "projection": "perspective",
        "background": "#e9e4da",
        "ground": {"color": "#d8d0c2"},
        "camera": {"from": {"pos": [0, 2.2, 9.5], "target": [0, 1.7, 0], "fov": 32}},
        "objects": [
            {
                "id": "person",
                "kind": "figure",
                "body": "biped",
                "height": 3.4,
                "palette": dict.fromkeys(("primary", "secondary", "skin"), "#c08050"),
                "rig": digest,
            }
        ],
        "motions": [
            {
                "type": "action",
                "target": "person",
                "action": clip,
                "t": [index * share, min(1, (index + 1) * share)],
            }
            for index, clip in enumerate(clips)
        ],
    }
    document = {
        "schema_version": 6,
        "title": name[:SCREEN_TEXT_MAX],
        "renderer": "remotion",
        "fps": 30,
        "width": size[0],
        "height": size[1],
        "scenes": [
            {
                "narration": NARRATION_TEXT,
                "screen_text": screen_text[:SCREEN_TEXT_MAX] or name[:SCREEN_TEXT_MAX],
                "shots": [
                    {
                        "id": "preview",
                        "words": [0, len(NARRATION_TEXT.split())],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "template": "compose@1",
                        "models": [digest],
                        "params": scene,
                    }
                ],
            }
        ],
    }
    return _zip({f"models/{digest}.glb": source.data, "bundle.json": _json_bytes(document)})


SHOWCASE_PARAMS = ("turns", "background", "scale", "x", "y", "highlight")


def _camera_params(params: dict[str, Any]) -> dict[str, Any]:
    """Only the parameters the template declares; the renderer refuses anything else."""
    chosen = params.get("template_params")
    if not isinstance(chosen, dict):
        return {}
    return {key: chosen[key] for key in SHOWCASE_PARAMS if key in chosen}


def _json_bytes(document: dict[str, Any]) -> bytes:
    return json.dumps(document, ensure_ascii=False, sort_keys=True).encode()


def _zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return buffer.getvalue()


def narration(*, seconds: float) -> bytes:
    """A silent WAV archive of one scene. The same seconds give the same bytes."""
    spoken = max(0.5, round(seconds, 3))
    with tempfile.TemporaryDirectory(prefix="visual-narration-") as scratch:
        wav = Path(scratch) / "scene0.wav"
        rate = 24000
        with wave.open(str(wav), "wb") as clip:
            clip.setnchannels(1)
            clip.setsampwidth(2)
            clip.setframerate(rate)
            clip.writeframes(b"\x00\x00" * round(rate * spoken))
        manifest = {
            "schema_version": AUDIO_SCHEMA_VERSION,
            "engine": "none",
            "voice": "silent",
            "scenes": [
                {
                    "id": "scene0",
                    "file": "scene0.wav",
                    "text_sha256": text_sha256(NARRATION_TEXT),
                    "seconds": spoken,
                    "sentence_seconds": [spoken],
                }
            ],
        }
        return _zip(
            {
                "scene0.wav": wav.read_bytes(),
                MANIFEST_NAME: json.dumps(manifest, ensure_ascii=False).encode(),
            }
        )


def fingerprint(version_id: UUID, params: dict[str, Any], settings: Any) -> str:
    """The identity of this preview: a change of version, parameters or bounds gives a new one."""
    return sha256_hex(
        {
            "kind": "preview",
            "version": str(version_id),
            "params": params,
            "seconds": settings.preview_seconds,
            "fps": settings.preview_fps,
            "size": [settings.preview_width, settings.preview_height],
            "renderer": "remotion",
            "contract": FINGERPRINT_VERSION,
        }
    )


# --- jobs ---------------------------------------------------------------------------------------


def queue(
    conn: Connection,
    *,
    version_id: UUID,
    params: dict[str, Any],
    actor: audit.Actor,
    now: Any,
    settings: Any,
    force: bool = False,
) -> tuple[UUID, bool]:
    """Queue one preview job. Returns (job id, reused) where reused means a finished one exists."""
    mark = fingerprint(version_id, params, effective(conn, settings))
    if not force:
        done = conn.execute(
            text(
                "SELECT id FROM visual_asset_job WHERE kind = 'preview' AND fingerprint = :mark "
                "AND status = 'succeeded' ORDER BY finished_at DESC NULLS LAST LIMIT 1"
            ),
            {"mark": mark},
        ).one_or_none()
        if done is not None:
            _keep_reused_poster(conn, job_id=done.id)
            return done.id, True
        open_job = conn.execute(
            text(
                "SELECT id FROM visual_asset_job WHERE kind = 'preview' AND fingerprint = :mark "
                "AND status IN ('queued', 'running', 'retry_wait', 'paused') "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"mark": mark},
        ).one_or_none()
        if open_job is not None:
            return open_job.id, True
    job_id = uuid4()
    conn.execute(
        text(
            "INSERT INTO visual_asset_job (id, kind, status, version_id, asset_id, fingerprint, "
            "params, attempts, next_attempt_at, generation, created_by, created_at, updated_at) "
            "SELECT :id, 'preview', 'queued', :v, version.asset_id, :mark, "
            "CAST(:params AS jsonb), 0, :now, 0, :by, :now, :now "
            "FROM visual_asset_version version WHERE version.id = :v"
        ),
        {
            "id": job_id,
            "v": version_id,
            "mark": mark,
            "params": json.dumps(params),
            "now": now,
            "by": f"{actor.type}:{actor.id}",
        },
    )
    if (
        conn.execute(text("SELECT 1 FROM visual_asset_job WHERE id = :id"), {"id": job_id}).first()
        is None
    ):
        raise NotFoundError("No such version", code="visual.version_not_found")
    audit.record(
        conn,
        actor=actor,
        action="visual_asset.preview.queued",
        entity_type="visual_asset_job",
        entity_id=job_id,
        after={"version_id": str(version_id), "fingerprint": mark},
    )
    return job_id, False


@dataclass(frozen=True)
class Started:
    instance_id: UUID
    job_id: UUID


def start(deps: Deps, *, job_id: UUID, actor: audit.Actor, now: Any) -> Started:
    """Build the bundle and the narration, store them, and start the instance."""
    with deps.engine.begin() as conn:
        job = conn.execute(
            text(
                "SELECT version_id, params, created_by FROM visual_asset_job "
                "WHERE id = :id AND kind = 'preview' FOR UPDATE"
            ),
            {"id": job_id},
        ).one_or_none()
        if job is None:
            raise NotFoundError("No such job", code="visual.job_not_found")
        version_id = job.version_id
        params = dict(job.params or {})
        queued_by_system = str(job.created_by).startswith("system:")
    with deps.engine.connect() as conn:
        settings = effective(conn, deps.settings)
        source = source_of(conn, deps.store, version_id)
        asset = conn.execute(
            text(
                "SELECT a.name, a.category, v.format FROM visual_asset_version v "
                "JOIN visual_asset a ON a.id = v.asset_id WHERE v.id = :v"
            ),
            {"v": version_id},
        ).one()
    kind = kind_of(source)
    name = str(asset.name)
    check = params.get("check") is True
    seconds = CHECK_SECONDS if check else float(settings.preview_seconds)
    size = (settings.preview_width, settings.preview_height)
    screen_text = str(params.get("screen_text") or f"{name} · {asset.category}")
    if kind == "2d":
        # A preset names the features it needs and lets the worker choose the backend; a plain
        # picture keeps the Remotion bundle the preview contract has always published.
        renderer = "auto" if str(asset.format or "") == "style" else "remotion"
        bundle, _ = bundle_2d(
            source, screen_text=screen_text, name=name, renderer=renderer, size=size
        )
        key = KEY_2D
    else:
        digest = sha256_hex_bytes(source.data)
        if check:
            bundle = bundle_check(source, digest=digest, name=name)
        elif clips := rig_clips(source):
            bundle = bundle_rig(
                source, digest=digest, clips=clips, screen_text=screen_text, name=name, size=size
            )
            seconds = max(seconds, CLIP_SECONDS * len(clips))
        else:
            bundle = bundle_3d(
                source,
                digest=digest,
                params=params,
                screen_text=screen_text,
                name=name,
                size=size,
            )
        key = KEY_3D
    narration_bytes = narration(seconds=max(1.0, seconds - 0.6))
    bundle_asset = _store(
        deps, bundle, artifact_type="render.bundle", media_type="application/zip", actor=actor
    )
    narration_asset = _store(
        deps,
        narration_bytes,
        artifact_type="audio.narration",
        media_type="application/zip",
        actor=actor,
    )
    publish_definitions(deps.engine, deps.owner)
    with deps.engine.begin() as conn:
        instance_id = create_instance(
            conn,
            key,
            actor=actor,
            request={
                "visual_asset_preview": {
                    "job_id": str(job_id),
                    "version_id": str(version_id),
                    "kind": kind,
                }
            },
            assets=[
                InstanceAsset(
                    asset_id=str(version_id),
                    artifact_id=bundle_asset.artifact_id,
                    sha256=bundle_asset.sha256,
                    role=BUNDLE_ROLE,
                ),
                InstanceAsset(
                    asset_id=str(version_id),
                    artifact_id=narration_asset.artifact_id,
                    sha256=narration_asset.sha256,
                    role=NARRATION_ROLE,
                ),
            ],
            storage_provider=deps.storage.provider,
            priority=BACKGROUND_PRIORITY
            if queued_by_system and params.get("urgent") is not True
            else OWNER_PRIORITY,
        )
        conn.execute(
            text(
                "UPDATE visual_asset_job SET status = 'running', started_at = COALESCE(started_at, "
                ":now), result = CAST(:result AS jsonb), reason = NULL, updated_at = :now "
                "WHERE id = :id"
            ),
            {
                "id": job_id,
                "now": now,
                "result": json.dumps(
                    {
                        "instance_id": str(instance_id),
                        "kind": kind,
                        "workflow": key,
                        "bundle_sha256": bundle_asset.sha256,
                    }
                ),
            },
        )
    return Started(instance_id=instance_id, job_id=job_id)


def sha256_hex_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _store(
    deps: Deps, data: bytes, *, artifact_type: str, media_type: str, actor: audit.Actor
) -> artifacts.Asset:
    upload = deps.store.upload(deps.storage.max_artifact_bytes)
    try:
        upload.write(data)
        measured = upload.seal()
        return artifacts.register_asset(
            deps.engine,
            deps.storage,
            upload,
            measured,
            artifact_type=artifact_type,
            media_type=media_type,
            actor=actor,
        )
    finally:
        upload.abort()


@dataclass(frozen=True)
class Progress:
    """What polling found: still running, finished, or refused with a stable code."""

    state: str  # pending | succeeded | failed
    code: str | None = None
    detail: dict[str, Any] | None = None


def advance(deps: Deps, *, job_id: UUID, now: Any) -> Progress:
    """Poll the instance a preview started and finish the job when it is terminal."""
    with deps.engine.connect() as conn:
        job = conn.execute(
            text(
                "SELECT result, started_at FROM visual_asset_job "
                "WHERE id = :id AND kind = 'preview'"
            ),
            {"id": job_id},
        ).one_or_none()
    if job is None:
        return Progress("failed", "visual.job_not_found", {})
    instance_id = (job.result or {}).get("instance_id")
    if instance_id is None:
        return Progress("failed", "visual.preview_not_started", {})
    with deps.engine.connect() as conn:
        state = conn.execute(
            text("SELECT state, state_reason_code FROM workflow_instance WHERE id = :id"),
            {"id": instance_id},
        ).one_or_none()
    if state is None:
        return Progress("failed", "visual.preview_instance_missing", {})
    if state.state == "SUCCEEDED":
        return _finish(deps, job_id=job_id, instance_id=instance_id, now=now)
    if state.state in ("FAILED", "CANCELLED"):
        return Progress(
            "failed",
            f"visual.preview_{str(state.state).lower()}",
            {"instance_id": instance_id, "reason": state.state_reason_code},
        )
    return Progress("pending")


def _finish(deps: Deps, *, job_id: UUID, instance_id: UUID, now: Any) -> Progress:
    with deps.engine.connect() as conn:
        video = conn.execute(
            text(
                "SELECT x.id, x.object_key FROM task_instance t "
                "JOIN task_artifact ta ON ta.task_id = t.id AND ta.role = 'output' "
                "AND ta.name = 'video' JOIN artifact x ON x.id = ta.artifact_id "
                "WHERE t.workflow_instance_id = :i AND x.state = 'PROMOTED' "
                "ORDER BY t.created_at LIMIT 1"
            ),
            {"i": instance_id},
        ).one_or_none()
    if video is None:
        return Progress("failed", "visual.preview_no_video", {"instance_id": str(instance_id)})
    result: dict[str, Any] = {
        "instance_id": str(instance_id),
        "video_artifact_id": str(video.id),
        "stills": [],
    }
    stored: dict[str, tuple[Any, bytes]] = {}
    with tempfile.TemporaryDirectory(prefix="visual-preview-") as scratch:
        directory = Path(scratch)
        video_path = storage.readable_path(deps.store, video.object_key)
        made = frames.stills(
            video_path,
            directory,
            count=deps.settings.preview_contact_frames,
            columns=deps.settings.preview_contact_columns,
        )
        for key, path in made.items():
            data = path.read_bytes()
            asset = _store(
                deps,
                data,
                artifact_type=PREVIEW_ARTIFACT,
                media_type="image/png",
                actor=audit.Actor("system", "visual-asset-studio"),
            )
            stored[key] = (asset, data)
            result[f"{key}_artifact_id"] = str(asset.artifact_id)
            result["stills"].append(key)
        result["seconds"] = frames.duration(video_path)
    actor = audit.Actor("system", "visual-asset-studio")
    with deps.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE visual_asset_job SET status = 'succeeded', finished_at = :now, "
                "result = CAST(:result AS jsonb), reason = NULL, lease_owner = NULL, "
                "lease_expires_at = NULL, updated_at = :now WHERE id = :id"
            ),
            {"id": job_id, "now": now, "result": json.dumps(result)},
        )
        _keep_poster(conn, job_id=job_id, stored=stored)
        audit.record(
            conn,
            actor=actor,
            action="visual_asset.preview.succeeded",
            entity_type="visual_asset_job",
            entity_id=job_id,
            after=result,
        )
    detail = dict(result)
    if "poster_artifact_id" not in result:
        detail["stills_unavailable"] = "ffmpeg is not installed in this API image"
    return Progress("succeeded", None, detail)


def _keep_poster(conn: Connection, *, job_id: UUID, stored: dict[str, tuple[Any, bytes]]) -> None:
    """Point the version's thumbnail at this preview's poster.

    The poster is a derived picture, not one of the version's own bytes; it is written under the
    one role the library reads for a card, and the earlier preview's poster is replaced rather than
    left to compete with it.
    """
    poster = stored.get("poster")
    if poster is None:
        return
    asset, data = poster
    _link_poster(
        conn,
        job_id=job_id,
        artifact_id=asset.artifact_id,
        sha256=hashlib.sha256(data).hexdigest(),
        bytes=len(data),
    )


def _link_poster(
    conn: Connection, *, job_id: UUID, artifact_id: Any, sha256: str, bytes: int
) -> None:
    row = conn.execute(
        text("SELECT version_id FROM visual_asset_job WHERE id = :id"), {"id": job_id}
    ).one_or_none()
    if row is None or row.version_id is None:
        return
    conn.execute(
        text("DELETE FROM visual_asset_file WHERE version_id = :v AND role = 'preview'"),
        {"v": row.version_id},
    )
    registry.add_file(
        conn,
        version_id=row.version_id,
        role="preview",
        relative_path=f"preview/{job_id}.png",
        artifact_id=artifact_id,
        sha256=sha256,
        bytes=bytes,
    )


def _keep_reused_poster(conn: Connection, *, job_id: UUID) -> None:
    """A finished preview reused by its fingerprint may predate the thumbnail link; add it."""
    row = conn.execute(
        text(
            "SELECT j.result->>'poster_artifact_id' AS poster, x.sha256, x.size_bytes "
            "FROM visual_asset_job j JOIN artifact x "
            "  ON x.id = CAST(j.result->>'poster_artifact_id' AS uuid) "
            "WHERE j.id = :id"
        ),
        {"id": job_id},
    ).one_or_none()
    if row is None:
        return
    _link_poster(
        conn, job_id=job_id, artifact_id=row.poster, sha256=row.sha256, bytes=row.size_bytes or 0
    )


def latest(conn: Connection, version_id: UUID) -> dict[str, Any] | None:
    """The newest finished preview of a version, as the API shows it."""
    row = conn.execute(
        text(
            "SELECT id, status, result, created_at, finished_at, reason FROM visual_asset_job "
            "WHERE kind = 'preview' AND version_id = :v "
            "ORDER BY (status = 'succeeded') DESC, created_at DESC LIMIT 1"
        ),
        {"v": version_id},
    ).one_or_none()
    if row is None:
        return None
    return {
        "job_id": row.id,
        "status": row.status,
        "result": dict(row.result or {}),
        "created_at": row.created_at,
        "finished_at": row.finished_at,
        "reason": row.reason,
    }
