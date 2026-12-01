"""The submitter's HTTP surface: register assets, then submit the package that uses them."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Annotated, Any

from fastapi import APIRouter, Header, Path, Query, Request, Response
from fastapi.responses import JSONResponse

from ve_api import intake
from ve_api.auth import CurrentSubmitter
from ve_api.config import ApiSettings
from ve_artifacts import ArtifactStore, StorageError, TooLargeError
from ve_orchestrator import artifacts
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import UnprocessableError

router = APIRouter(prefix="/v1")

ARTIFACT_TYPE = r"^[a-z][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)+$"


@router.put("/assets/{sha256}")
async def register_asset(
    request: Request,
    response: Response,
    who: CurrentSubmitter,
    sha256: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")],
    artifact_type: Annotated[str, Query(max_length=128, pattern=ARTIFACT_TYPE)],
    content_type: Annotated[str | None, Header(max_length=128)] = None,
) -> dict[str, Any]:
    """Upload one asset as the raw request body. Repeating it returns the same artifact."""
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
    else:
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
                    artifact_type=artifact_type,
                    media_type=content_type,
                    actor=who.actor,
                )
            finally:
                upload.abort()  # a no-op once registered
        except StorageError as exc:
            raise artifacts.api_error(exc) from None
    response.status_code = 201 if asset.created else 200
    return {
        "artifact_id": str(asset.artifact_id),
        "artifact_type": asset.artifact_type,
        "sha256": asset.sha256,
        "size_bytes": asset.size_bytes,
        "artifact_ref": f"artifact:{asset.artifact_id}@sha256:{asset.sha256}",
    }


@router.post("/intake")
async def submit_package(request: Request, who: CurrentSubmitter) -> JSONResponse:
    """Accept one package revision. The reply is an ``intake-result`` v1 document."""
    settings: ApiSettings = request.app.state.settings
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > settings.intake_max_body_bytes:
            raise UnprocessableError(
                "The request is larger than the configured limit",
                code="intake.too_large",
                http_status=413,
            )
    outcome = await asyncio.to_thread(
        intake.submit,
        intake.Intake(
            engine=request.app.state.engine,
            store=request.app.state.store,
            provider=request.app.state.storage.provider,
            workflow_key=settings.intake_workflow_key,
        ),
        bytes(body),
        actor=who.actor,
        credential_id=who.credential_id,
    )
    return JSONResponse(
        status_code=outcome.http_status,
        content=outcome.result.model_dump(mode="json", exclude_none=True),
    )
