"""The bytes of a visual asset: the upload, the readable file, and the checksum.

The registry never writes bytes itself. A caller uploads them as the raw request body of
``PUT /v1/owner/visual-assets/objects/{sha256}``; this module turns that request into a promoted
artifact through the same ``ArtifactStore`` the rest of the platform uses, and later reads the
object back to verify that what the registry recorded is what is still on disk.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from fastapi import Request

from ve_artifacts import ArtifactStore, StorageError, TooLargeError
from ve_orchestrator import artifacts
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit

# One artifact type for every asset file. What the file *is* lives in its role, not in the type,
# because a version's files share the type the version was registered with.
ARTIFACT_TYPE = "visual.asset"

# The content types a browser may render from us. Anything else is served as an opaque download.
SHOWN_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "image/avif",
        "audio/mpeg",
        "audio/wav",
        "audio/ogg",
        "video/mp4",
        "text/plain",
    }
)
DEFAULT_TYPE = "application/octet-stream"


@dataclass(frozen=True)
class Uploaded:
    artifact_id: UUID
    sha256: str
    bytes: int
    created: bool


async def upload_object(
    request: Request,
    *,
    sha256: str,
    content_type: str | None,
    actor: audit.Actor,
) -> Uploaded:
    """Read the raw body as one asset file. Repeating a content returns the same artifact."""
    engine = request.app.state.engine
    store: ArtifactStore = request.app.state.store
    settings: StorageSettings = request.app.state.storage

    def existing() -> artifacts.Asset | None:
        with engine.connect() as conn:
            return artifacts.find_asset(conn, settings.provider, sha256, ARTIFACT_TYPE)

    found = await asyncio.to_thread(existing)
    if found is not None:
        digest = hashlib.sha256()
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > settings.max_artifact_bytes:
                raise artifacts.api_error(
                    TooLargeError(f"the object is larger than {settings.max_artifact_bytes} bytes")
                )
            digest.update(chunk)
        if digest.hexdigest() != sha256:
            raise UnprocessableError(
                "The uploaded bytes have another SHA-256",
                code="artifact.integrity_mismatch",
            )
        return Uploaded(found.artifact_id, found.sha256, found.size_bytes, created=False)
    try:
        upload = await asyncio.to_thread(store.upload, settings.max_artifact_bytes)
        try:
            async for chunk in request.stream():
                await asyncio.to_thread(upload.write, chunk)
            measured = await asyncio.to_thread(upload.seal)
            if measured.sha256 != sha256:
                raise UnprocessableError(
                    "The uploaded bytes have another SHA-256",
                    code="artifact.integrity_mismatch",
                )
            asset = await asyncio.to_thread(
                artifacts.register_asset,
                engine,
                settings,
                upload,
                measured,
                artifact_type=ARTIFACT_TYPE,
                media_type=content_type,
                actor=actor,
            )
        finally:
            upload.abort()  # a no-op once registered
    except StorageError as exc:
        raise artifacts.api_error(exc) from None
    return Uploaded(asset.artifact_id, asset.sha256, asset.size_bytes, created=asset.created)


def readable_path(store: ArtifactStore, object_key: str) -> Path:
    """Where the store keeps the object. Never a path the caller supplied."""
    return store.readable_path(object_key)


def measure(path: Path) -> tuple[str, int]:
    """The SHA-256 and the size of a file on disk, read in one pass."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def shown_type(media_type: str | None) -> str:
    """The content type we serve; anything we do not know is an opaque download."""
    if media_type is None:
        return DEFAULT_TYPE
    base = media_type.split(";", 1)[0].strip().lower()
    return base if base in SHOWN_TYPES else DEFAULT_TYPE
