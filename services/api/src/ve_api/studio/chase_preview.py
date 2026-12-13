"""One fixed, owner-only development preview. No brief, uploads or publication."""

import json
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.owner_auth import CurrentOwner
from ve_orchestrator import artifacts
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.execution.scheduling import check_eligibility, load_workers
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.instance_inputs import InstanceAsset
from ve_orchestrator.instances import create_instance

router = APIRouter(prefix="/v1/owner/studio", tags=["owner-studio"])
KEY = "studio-chase-dev"
INPUTS = (
    ("chase.zip", "render-bundle", "render.bundle", "application/zip"),
    ("narration.json", "narration-script", "narration.script", "application/json"),
)


class ChasePreview(BaseModel):
    enabled: bool
    available: bool = False
    instance_id: UUID | None = None
    state: str | None = None
    artifact_id: UUID | None = None
    reason: str | None = None


def _directory(request: Request) -> Path | None:
    settings = request.app.state.settings
    return settings.chase_preview_dir if settings.environment == "dev" else None


def _status(conn: Connection, directory: Path, settings: ExecutionSettings) -> ChasePreview:
    row = conn.execute(
        text("""
        SELECT i.id, i.state, i.state_reason_code, a.id AS artifact_id
        FROM workflow_instance i JOIN workflow_definition d ON d.id=i.workflow_id
        LEFT JOIN task_instance t ON t.workflow_instance_id=i.id AND t.node_id='render'
        LEFT JOIN task_artifact ta ON ta.task_id=t.id AND ta.role='output' AND ta.name='video'
        LEFT JOIN artifact a ON a.id=ta.artifact_id AND a.state='PROMOTED'
        WHERE d.key=:key AND i.request ? 'studio_chase_preview'
        ORDER BY i.created_at DESC LIMIT 1
    """),
        {"key": KEY},
    ).first()
    result = ChasePreview(enabled=True)
    if row:
        result.instance_id, result.state, result.reason = row.id, row.state, row.state_reason_code
        if row.state == "SUCCEEDED":
            result.artifact_id = row.artifact_id
        elif row.state not in ("FAILED", "CANCELLED"):
            return result
    if not all((directory / name).is_file() for name, *_ in INPUTS):
        return result
    # Pin the published version to the reviewed, read-only development definition.
    definition = conn.scalar(
        text("""
        SELECT v.payload FROM workflow_definition d
        JOIN workflow_definition_version v ON v.id=d.active_version_id
        WHERE d.key=:key FOR SHARE OF d
    """),
        {"key": KEY},
    )
    if (
        not definition
        or not (directory / "workflow.json").is_file()
        or definition != json.loads((directory / "workflow.json").read_text())
    ):
        return result
    workers = load_workers(conn)
    piper = set(
        conn.scalars(
            text("""
        SELECT worker_id FROM worker_capability WHERE capability='media.tts'
        AND status='validated' AND details->>'engine'='piper'
    """)
        )
    )
    now = utcnow()
    result.available = all(
        any(
            check_eligibility(task, worker, now, settings) is None
            and (task["task_type"] != "media.tts" or worker.id in piper)
            for worker in workers
        )
        for task in definition["tasks"]
    )
    return result


@router.get("/chase-preview")
def status(request: Request, who: CurrentOwner) -> ChasePreview:
    directory = _directory(request)
    if directory is None:
        return ChasePreview(enabled=False)
    with request.app.state.engine.connect() as conn:
        return _status(conn, directory, request.app.state.execution)


@router.post("/chase-preview", status_code=201)
def start(request: Request, who: CurrentOwner) -> ChasePreview:
    directory = _directory(request)
    if directory is None:
        raise NotFoundError("Development preview disabled", code="studio.preview_disabled")
    app = request.app.state
    with app.engine.begin() as conn:
        # Serialize starts across tabs and API processes for the single demo.
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": KEY})
        if not _status(conn, directory, app.execution).available:
            raise ConflictError("Preview unavailable", code="studio.preview_unavailable")
        assets = []
        for name, role, kind, mime in INPUTS:
            upload = app.store.upload(app.storage.max_artifact_bytes)
            try:
                upload.write((directory / name).read_bytes())
                asset = artifacts.register_asset(
                    app.engine,
                    app.storage,
                    upload,
                    upload.seal(),
                    artifact_type=kind,
                    media_type=mime,
                    actor=who.actor,
                )
            finally:
                upload.abort()
            assets.append(InstanceAsset(role, asset.artifact_id, asset.sha256, role))
        instance = create_instance(
            conn,
            KEY,
            actor=who.actor,
            request={"studio_chase_preview": True},
            assets=assets,
            storage_provider=app.storage.provider,
        )
    return ChasePreview(enabled=True, instance_id=instance, state="PENDING")
