"""Store one uploaded asset from a request body, for `PUT /v1/assets` and Studio."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

from fastapi import Request

from ve_artifacts import ArtifactStore, StorageError, TooLargeError
from ve_orchestrator import artifacts
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit


async def store_asset(
    request: Request,
    *,
    sha256: str,
    artifact_type: str,
    content_type: str | None,
    actor: audit.Actor,
) -> artifacts.Asset:
    """Read the raw body as the asset. Repeating it returns the same artifact."""
    engine = request.app.state.engine
    store: ArtifactStore = request.app.state.store
    settings: StorageSettings = request.app.state.storage

    def existing() -> artifacts.Asset | None:
        with engine.connect() as conn:
            return artifacts.find_asset(conn, settings.provider, sha256, artifact_type)

    asset = await asyncio.to_thread(existing)
    if asset is not None:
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
        return asset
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
            return await asyncio.to_thread(
                artifacts.register_asset,
                engine,
                settings,
                upload,
                measured,
                artifact_type=artifact_type,
                media_type=content_type,
                actor=actor,
            )
        finally:
            upload.abort()  # a no-op once registered
    except StorageError as exc:
        raise artifacts.api_error(exc) from None


def store_bytes(
    store: ArtifactStore,
    engine: Any,
    settings: StorageSettings,
    data: bytes,
    *,
    artifact_type: str,
    media_type: str | None,
    actor: audit.Actor,
) -> artifacts.Asset:
    """Publish bytes prepared by the server (for example a skill file) as an artifact."""
    digest = hashlib.sha256(data).hexdigest()
    upload = store.upload(settings.max_artifact_bytes)
    try:
        upload.write(data)
        measured = upload.seal()
        if measured.sha256 != digest:
            raise UnprocessableError(
                "The stored bytes have another SHA-256", code="artifact.integrity_mismatch"
            )
        return artifacts.register_asset(
            engine,
            settings,
            upload,
            measured,
            artifact_type=artifact_type,
            media_type=media_type,
            actor=actor,
        )
    finally:
        upload.abort()
