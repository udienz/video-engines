"""The pictures of an outside submission: uploaded one by one, then placed in the package.

A picture arrives as raw bytes before the package that shows it and is stored under its SHA-256,
like the assets of a runner. The package names it per scene. ``place`` then writes what
``runner/scripts/scene_photos.py`` writes for a session: the scene's ``assets``, the asset manifest
and the credit in the publication text. From there the package is checked, built and rendered
like any other.
"""

from __future__ import annotations

import io
import json
import threading
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError
from sqlalchemy import Connection, Engine, text

from ve_api.asset_store import store_bytes
from ve_api.studio import ingest
from ve_api.studio.scene_owner import MAX_PIXELS, MAX_SIDE, MIN_SIDE
from ve_artifacts import ArtifactStore, Measured, StorageError, object_key
from ve_contracts.models import EditorialSubmissionPicture, StudioCompleteFile
from ve_orchestrator import artifacts
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.footage_providers import MAX_IMAGE_BYTES
from ve_persistence import audit

# What a render bundle takes for a scene picture. MPO is how phones write a JPEG with extra frames.
KINDS = {
    "JPEG": ("image/jpeg", ".jpg"),
    "MPO": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
}
# What the renderer takes for one picture. A larger upload would fail there.
MAX_BYTES = MAX_IMAGE_BYTES
# All pictures of one Video. The credits of a publication read at most 256 MiB of a bundle.
MAX_TOTAL_BYTES = 100 * 1024 * 1024
MEDIA_TYPES = ("image/jpeg", "image/png")
MANIFEST = (
    "# Manifest aset\n\n| Ref | File | Bytes | SHA-256 | Kredit | Jenis | Adegan |\n"
    "|---|---|---|---|---|---|---|\n"
)
_decoding = threading.BoundedSemaphore(2)  # a decoded picture can take 120 MB


@dataclass(frozen=True)
class Look:
    media_type: str
    suffix: str
    width: int
    height: int


@dataclass(frozen=True)
class Received:
    sha256: str
    size_bytes: int
    look: Look
    created: bool


@dataclass(frozen=True)
class Placed:
    """A stored picture with its place in the package."""

    path: str
    key: str
    expected: Measured
    media_type: str
    provenance: dict[str, str]

    def entry(self) -> StudioCompleteFile:
        return StudioCompleteFile(
            path=self.path, sha256=self.expected.sha256, media_type=self.media_type
        )


@dataclass
class Placement:
    scenes: str  # the new body of scenes.json
    manifest: str
    pictures: list[Placed] = field(default_factory=list)


def look(source: bytes | Path) -> Look | None:
    """The type and size of a picture that decodes completely; None for anything else."""
    try:
        with _decoding, warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            readable = io.BytesIO(source) if isinstance(source, bytes) else source
            with Image.open(readable, formats=["JPEG", "PNG"]) as image:
                width, height = image.size  # from the header, before any decoding
                if (
                    width * height > MAX_PIXELS
                    or min(width, height) < MIN_SIDE
                    or max(width, height) > MAX_SIDE
                ):
                    return None
                image.load()
                # Black all over shows nothing; a night photo has lights in it.
                small = image.convert("L").resize((64, 64), Image.Resampling.BOX)
                if max(small.tobytes()) < 24:
                    return None
                return Look(*KINDS[image.format or ""], width, height)
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,  # Pillow raises it for a broken PNG chunk
        ValueError,
        KeyError,
    ):
        return None


def receive(
    engine: Engine,
    store: ArtifactStore,
    settings: StorageSettings,
    data: bytes,
    actor: audit.Actor,
) -> Received:
    """Store one uploaded picture. The same bytes again give the same answer."""
    found = look(data)
    if found is None:
        raise UnprocessableError(
            f"Send a JPEG or PNG that opens and is not black all over, {MIN_SIDE} to "
            f"{MAX_SIDE} pixels on each side and at most {MAX_PIXELS} pixels in all",
            code="studio.picture_invalid",
        )
    try:
        asset = store_bytes(
            store,
            engine,
            settings,
            data,
            artifact_type=ingest.ASSET_ARTIFACT_TYPE,
            media_type=found.media_type,
            actor=actor,
        )
    except StorageError as exc:
        raise artifacts.api_error(exc) from None
    return Received(asset.sha256, asset.size_bytes, found, asset.created)


def credit(picture: EditorialSubmissionPicture) -> str:
    """The line under the Video that names where a photo comes from."""
    who = " ".join(
        part for part in (picture.credit, f"({picture.license})" if picture.license else "") if part
    )
    return "Foto: " + ", ".join(part for part in (who, picture.source_url) if part)


def place(
    conn: Connection,
    store: ArtifactStore,
    settings: StorageSettings,
    pictures: list[EditorialSubmissionPicture],
    video_id: str,
    scenes_body: str,
) -> tuple[Placement | None, list[tuple[str, str, str]]]:
    """Put the pictures into the package, or say why not as ``(code, message, field)``.

    None without a reason means ``scenes.json`` has no scenes to read; the shared check names that.
    """
    try:
        document = json.loads(scenes_body)
        scenes = {scene["id"]: scene for scene in document["scenes"]}
    except (ValueError, KeyError, TypeError, RecursionError):
        return None, []
    problems: list[tuple[str, str, str]] = []
    refs: dict[str, list[str]] = {}
    placed: dict[str, Placed] = {}
    rows: list[str] = []
    for index, picture in enumerate(pictures):
        if picture.scene_id not in scenes:
            problems.append(
                (
                    "studio.picture_scene_unknown",
                    f"scenes.json has no scene {picture.scene_id}",
                    f"pictures.{index}.scene_id",
                )
            )
        if picture.type == "photo" and not (picture.credit or picture.source_url):
            problems.append(
                (
                    "studio.picture_source_missing",
                    "A photo needs credit (who made it) or source_url (where it comes from)",
                    f"pictures.{index}",
                )
            )
        asset = artifacts.find_asset(
            conn, settings.provider, picture.sha256, ingest.ASSET_ARTIFACT_TYPE
        )
        try:
            key = object_key(asset.artifact_id) if asset else ""
            found = look(store.readable_path(key)) if asset else None
        except StorageError as exc:
            raise artifacts.api_error(exc) from None
        if asset is None or found is None:
            problems.append(
                (
                    "studio.picture_missing",
                    "No JPEG or PNG with this SHA-256 was uploaded; send its bytes to "
                    "/v1/studio/editorial/pictures first",
                    f"pictures.{index}.sha256",
                )
            )
            continue
        ref = f"AST-EXT-{picture.sha256[:16].upper()}"
        refs.setdefault(picture.scene_id, []).append(ref)
        if ref in placed:
            continue  # one file may show in several scenes
        photo = picture.type == "photo"
        name = f"{'photo' if photo else 'ai'}-{picture.sha256[:16]}{found.suffix}"
        placed[ref] = Placed(
            path=f"videos/{video_id}/assets/{name}",
            key=key,
            expected=Measured(asset.size_bytes, picture.sha256),
            media_type=found.media_type,
            provenance=picture.model_dump(
                include={"type", "credit", "license", "source_url"}, exclude_none=True
            ),
        )
        rows.append(
            f"| {ref} | `{name}` | {asset.size_bytes} | `{picture.sha256}` | "
            f"{'footage photo | observasi' if photo else 'gambar buatan AI | ilustratif'} | "
            f"{picture.scene_id} |\n"
        )
    total = sum(item.expected.size_bytes for item in placed.values())
    if total > MAX_TOTAL_BYTES:
        problems.append(
            (
                "studio.pictures_too_large",
                f"The pictures are {total} bytes together; one Video takes {MAX_TOTAL_BYTES}",
                "pictures",
            )
        )
    if problems:
        return None, problems
    for picture in pictures:
        scene: dict[str, Any] = scenes[picture.scene_id]
        visual = scene.get("visual")
        scene["assets"] = refs[picture.scene_id]
        scene["visual"] = {**(visual if isinstance(visual, dict) else {}), "type": picture.type}
    publish = document.get("publish")
    if isinstance(publish, dict):  # what is missing here is reported by the shared check
        description = str(publish.get("description") or "")
        lines = dict.fromkeys(credit(p) for p in pictures if p.type == "photo")
        new = [line for line in lines if line not in description]
        if description and new:
            publish["description"] = "\n".join([description.rstrip(), *new])
        if any(p.type == "ai_image" for p in pictures):
            publish["contains_synthetic_media"] = True
    body = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    return Placement(body, MANIFEST + "".join(rows), list(placed.values())), []


def remember(conn: Connection, video_id: str, pictures: list[Placed], client: str) -> None:
    """Keep what the sender said about each picture on the asset of the new Video."""
    for picture in pictures:
        conn.execute(
            text(
                "UPDATE studio_asset SET provenance = provenance || CAST(:p AS jsonb) "
                "WHERE scope_type = 'video' AND scope_id = :v AND path = :path "
                "AND superseded_by IS NULL"
            ),
            {
                "p": json.dumps(
                    {"source": "editorial_submission", "client": client, **picture.provenance}
                ),
                "v": video_id,
                "path": picture.path,
            },
        )
