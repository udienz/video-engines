"""The owner's work queue: imports, previews, jobs and schedules.

The registry (``routes.py``) says what an asset is. This module is the work done to it: an import
batch and its items, a preview of one version through the real renderer, the coordinator's jobs,
and the cron schedules that create them. Every action here is a row an operator can read back, and
the two long-running kinds (import, preview) are rows a restarted API resumes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from ve_api import sorting
from ve_api.owner_auth import CurrentOwner
from ve_api.visual_assets import imports, jobs, previews, storage
from ve_api.visual_assets.imports import (
    BatchView,
    Deps,
    ImportManifest,
    PreflightResult,
)
from ve_api.visual_assets.settings import effective
from ve_orchestrator.errors import NotFoundError, UnprocessableError
from ve_persistence import audit

router = APIRouter(prefix="/v1/owner/visual-assets/work", tags=["visual-assets-work"])

MAX_PAGE = 100
DEFAULT_PAGE = 25


# --- views --------------------------------------------------------------------------------------


class JobView(BaseModel):
    id: UUID
    kind: str
    status: str
    version_id: UUID | None = None
    batch_id: UUID | None = None
    batch_item_id: UUID | None = None
    fingerprint: str | None = None
    reason: str | None = None
    attempts: int
    generation: int
    params: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    next_attempt_at: datetime
    lease_expires_at: datetime | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    # What the server allows now: "pause", "resume", "retry", "cancel". A finished job has none but
    # "retry", so the page never offers an action the API would refuse.
    allowed_actions: list[str] = Field(default_factory=list)


class CancelBody(BaseModel):
    """Why a job is cancelled. The UI asks for it; the audit keeps it with the change."""

    reason: Annotated[str, Field(min_length=1, max_length=20000, pattern=r"\S")]


class JobPage(BaseModel):
    items: list[JobView]
    next_before: datetime | None = None
    next_after: UUID | None = None  # the cursor of a sorted list


class JobEvent(BaseModel):
    action: str
    reason: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    at: datetime
    actor: str


class BatchPage(BaseModel):
    items: list[BatchView]


class PreviewRequest(BaseModel):
    """Camera and template controls the renderer actually supports for this asset."""

    params: dict[str, Any] = Field(default_factory=dict)
    force: bool = Field(default=False, description="Render again even if a preview exists")


class PreviewView(BaseModel):
    job_id: UUID
    status: str
    version_id: UUID | None = None
    kind: str | None = None
    seconds: float | None = None
    video_artifact_id: UUID | None = None
    poster_artifact_id: UUID | None = None
    contact_artifact_id: UUID | None = None
    instance_id: UUID | None = None
    stills_unavailable: str | None = None
    reason: str | None = None
    finished_at: datetime | None = None
    result: dict[str, Any] = Field(default_factory=dict)


class ScheduleView(BaseModel):
    id: UUID
    name: str
    cron: str
    kind: str
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool
    last_fire_key: str | None = None
    last_fired_at: datetime | None = None
    next_fire_at: datetime | None = None
    created_at: datetime


class ScheduleCreate(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    cron: Annotated[str, Field(min_length=1, max_length=120)]
    # Only validate can run from a schedule; import and preview need an item the owner picks.
    kind: Annotated[str, Field(pattern="^validate$")] = "validate"
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class ScheduleUpdate(BaseModel):
    enabled: bool | None = None
    cron: Annotated[str | None, Field(default=None, max_length=120)] = None
    params: dict[str, Any] | None = None


class WorkStatus(BaseModel):
    gate: dict[str, Any]
    limits: dict[str, Any]
    counts: dict[str, int]
    queue: dict[str, int]
    schedules: int
    enabled: bool


class ValidateRequest(BaseModel):
    """A version to check, or nothing: then the newest drafts are checked."""

    version_id: UUID | None = None


def _deps(request: Request) -> Deps:
    state = request.app.state
    return Deps(
        engine=state.engine,
        store=state.store,
        storage=state.storage,
        settings=state.visual,
        owner=previews.owner_of(state.settings),
    )


def _job_row(conn: Connection, job_id: UUID) -> Any:
    row = conn.execute(
        text(
            "SELECT id, kind, status, version_id, batch_id, batch_item_id, fingerprint, reason, "
            "attempts, generation, params, result, next_attempt_at, lease_expires_at, created_at, "
            "started_at, finished_at FROM visual_asset_job WHERE id = :id"
        ),
        {"id": job_id},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such job", code="visual.job_not_found")
    return row


def _job_view(row: Any) -> JobView:
    return JobView(**jobs.job_view(None, row))  # type: ignore[arg-type]


def _preview_view(row: Any) -> PreviewView:
    result = dict(row.result or {})
    return PreviewView(
        job_id=row.id,
        status=row.status,
        version_id=row.version_id,
        kind=result.get("kind"),
        seconds=result.get("seconds"),
        video_artifact_id=result.get("video_artifact_id"),
        poster_artifact_id=result.get("poster_artifact_id"),
        contact_artifact_id=result.get("contact_artifact_id"),
        instance_id=result.get("instance_id"),
        stills_unavailable=result.get("stills_unavailable"),
        reason=row.reason,
        finished_at=row.finished_at,
        result=result,
    )


# --- imports ------------------------------------------------------------------------------------


@router.post("/imports/preflight", response_model=PreflightResult)
def import_preflight(request: Request, who: CurrentOwner, body: ImportManifest) -> PreflightResult:
    """Answer what can be known before the bytes are read: keys, sources, duplicates, bounds."""
    with request.app.state.engine.connect() as conn:
        return imports.preflight(conn, body, request.app.state.visual)


@router.post("/imports", response_model=BatchView, status_code=202)
def start_import(
    request: Request,
    who: CurrentOwner,
    body: ImportManifest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=128)] = None,
) -> BatchView:
    """Queue an import batch. The same key returns the same batch; a changed manifest conflicts."""
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        batch_id, created = imports.create_batch(
            conn, manifest=body, client_key=idempotency_key, actor=who.actor, now=now
        )
        if not created:
            existing = conn.execute(
                text("SELECT total FROM visual_asset_batch WHERE id = :id"), {"id": batch_id}
            ).one()
            if existing.total != len(body.items):
                raise UnprocessableError(
                    "This Idempotency-Key already names a batch with another manifest",
                    code="visual.idempotency_conflict",
                )
    with request.app.state.engine.connect() as conn:
        return imports.batch(conn, batch_id)


@router.get("/imports", response_model=BatchPage)
def list_imports(
    request: Request,
    _: CurrentOwner,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = DEFAULT_PAGE,
) -> BatchPage:
    with request.app.state.engine.connect() as conn:
        rows = list(
            conn.execute(
                text(
                    "SELECT id FROM visual_asset_batch "
                    "WHERE (CAST(:before AS timestamptz) IS NULL "
                    "OR created_at < :before) "
                    "ORDER BY created_at DESC LIMIT :limit"
                ),
                {"before": before, "limit": limit},
            )
        )
        return BatchPage(items=[imports.batch(conn, row.id) for row in rows])


@router.get("/imports/{batch_id}", response_model=BatchView)
def import_batch(request: Request, batch_id: UUID, _: CurrentOwner) -> BatchView:
    with request.app.state.engine.connect() as conn:
        return imports.batch(conn, batch_id)


@router.post("/imports/{batch_id}/retry", response_model=BatchView)
def retry_import(request: Request, batch_id: UUID, who: CurrentOwner) -> BatchView:
    """Queue the failed items again. The items that succeeded keep their assets."""
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        imports.retry_failed(conn, batch_id, who.actor, now)
    with request.app.state.engine.connect() as conn:
        return imports.batch(conn, batch_id)


@router.post("/imports/{batch_id}/cancel", response_model=BatchView)
def cancel_import(request: Request, batch_id: UUID, who: CurrentOwner) -> BatchView:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        imports.cancel_batch(conn, batch_id, who.actor, now)
    with request.app.state.engine.connect() as conn:
        return imports.batch(conn, batch_id)


# --- previews -----------------------------------------------------------------------------------


@router.post("/versions/{version_id}/preview", response_model=PreviewView, status_code=202)
def start_preview(
    request: Request, version_id: UUID, who: CurrentOwner, body: PreviewRequest
) -> PreviewView:
    """Queue a preview of one version. A finished one with the same controls is reused."""
    now = datetime.now(UTC)
    deps = _deps(request)
    with request.app.state.engine.begin() as conn:
        job_id, _ = previews.queue(
            conn,
            version_id=version_id,
            params=body.params,
            actor=who.actor,
            now=now,
            settings=deps.settings,
            force=body.force,
        )
    with request.app.state.engine.connect() as conn:
        return _preview_view(_job_row(conn, job_id))


@router.get("/versions/{version_id}/preview", response_model=PreviewView)
def latest_preview(request: Request, version_id: UUID, _: CurrentOwner) -> PreviewView:
    with request.app.state.engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT id, status, version_id, result, reason, finished_at FROM visual_asset_job "
                "WHERE kind = 'preview' AND version_id = :v "
                "ORDER BY (status = 'succeeded') DESC, created_at DESC LIMIT 1"
            ),
            {"v": version_id},
        ).one_or_none()
    if row is None:
        raise NotFoundError("No preview of this version yet", code="visual.preview_not_found")
    return _preview_view(row)


@router.post("/versions/{version_id}/validate", response_model=JobView, status_code=202)
def queue_validation(request: Request, version_id: UUID, who: CurrentOwner) -> JobView:
    """Queue the technical checks of one version again."""
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        job_id = jobs.registry_uuid()
        conn.execute(
            text(
                "INSERT INTO visual_asset_job (id, kind, status, version_id, asset_id, attempts, "
                "next_attempt_at, generation, created_by, created_at, updated_at) "
                "SELECT :id, 'validate', 'queued', :v, version.asset_id, 0, :now, 0, :by, "
                ":now, :now "
                "FROM visual_asset_version version WHERE version.id = :v"
            ),
            {"id": job_id, "v": version_id, "now": now, "by": f"{who.actor.type}:{who.actor.id}"},
        )
        if (
            conn.execute(
                text("SELECT 1 FROM visual_asset_job WHERE id = :id"), {"id": job_id}
            ).first()
            is None
        ):
            raise NotFoundError("No such version", code="visual.version_not_found")
        audit.record(
            conn,
            actor=who.actor,
            action="visual_asset.validate.queued",
            entity_type="visual_asset_job",
            entity_id=job_id,
            after={"version_id": str(version_id)},
        )
    with request.app.state.engine.connect() as conn:
        return _job_view(_job_row(conn, job_id))


@router.get("/previews/{job_id}/content/{kind}", response_model=None)
def preview_content(request: Request, job_id: UUID, kind: str, _: CurrentOwner) -> Response:
    """Serve the rendered clip or one of its stills. The path comes from the artifact row."""
    if kind not in ("video", "poster", "contact"):
        raise NotFoundError("No such preview file", code="visual.preview_kind_unknown")
    with request.app.state.engine.connect() as conn:
        job = conn.execute(
            text("SELECT status, result FROM visual_asset_job WHERE id = :id AND kind = 'preview'"),
            {"id": job_id},
        ).one_or_none()
        if job is None:
            raise NotFoundError("No such preview", code="visual.preview_not_found")
        key = "video_artifact_id" if kind == "video" else f"{kind}_artifact_id"
        artifact_id = (job.result or {}).get(key)
        if artifact_id is None:
            raise NotFoundError("This preview has no such file", code="visual.preview_file_missing")
        artifact = conn.execute(
            text("SELECT object_key, media_type FROM artifact WHERE id = :id"),
            {"id": artifact_id},
        ).one()
    path = storage.readable_path(request.app.state.store, artifact.object_key)
    return FileResponse(
        path,
        media_type=storage.shown_type(artifact.media_type),
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, max-age=300",
        },
    )


# --- jobs ---------------------------------------------------------------------------------------


_JOB_SORT = {
    "created": "x.created_at",
    "kind": "x.kind",
    "status": "x.status",
    "attempts": "x.attempts",
}
_JOB_KEYS = "SELECT id, created_at, kind, status, attempts FROM visual_asset_job "


@router.get("/jobs", response_model=JobPage)
def list_jobs(
    request: Request,
    _: CurrentOwner,
    kind: Annotated[str | None, Query(pattern="^(import|preview|validate|acquire)$")] = None,
    status: Annotated[
        str | None,
        Query(
            pattern="^(queued|running|retry_wait|paused|needs_action|succeeded|failed|cancelled)$"
        ),
    ] = None,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 50,
    sort: Literal["created", "kind", "status", "attempts"] | None = None,
    order: sorting.SortOrder = "desc",
    after: UUID | None = None,
) -> JobPage:
    """Newest first pages with ``before``; a ``sort`` pages with ``after`` (a job id)."""
    filtered = (
        "WHERE (CAST(:kind AS text) IS NULL OR kind = :kind) "
        "AND (CAST(:status AS text) IS NULL OR status = :status) "
    )
    if sort is None:
        query = (
            "SELECT id FROM visual_asset_job "  # noqa: S608  fixed fragments
            + filtered
            + "AND (CAST(:before AS timestamptz) IS NULL OR created_at < :before) "
            "ORDER BY created_at DESC LIMIT :limit"
        )
    else:
        query = sorting.keyset(
            _JOB_KEYS + filtered,
            _JOB_KEYS + "WHERE id = :after",
            _JOB_SORT[sort],
            descending=order == "desc",
            before=after is not None,
        ).replace(":before", ":after")
    with request.app.state.engine.connect() as conn:
        values = {"kind": kind, "status": status, "before": before, "after": after}
        rows = list(conn.execute(text(query), {**values, "limit": limit + 1}))
        more = len(rows) > limit
        items = [_job_view(_job_row(conn, row.id)) for row in rows[:limit]]
    return JobPage(
        items=items,
        next_before=items[-1].created_at if more and items and sort is None else None,
        next_after=items[-1].id if more and items and sort is not None else None,
    )


@router.get("/jobs/{job_id}", response_model=JobView)
def job_detail(request: Request, job_id: UUID, _: CurrentOwner) -> JobView:
    with request.app.state.engine.connect() as conn:
        return _job_view(_job_row(conn, job_id))


@router.get("/jobs/{job_id}/events", response_model=list[JobEvent])
def job_log(request: Request, job_id: UUID, _: CurrentOwner) -> list[JobEvent]:
    with request.app.state.engine.connect() as conn:
        _job_row(conn, job_id)
        return [JobEvent(**row) for row in jobs.job_events(conn, job_id)]


def _act(request: Request, job_id: UUID, who: CurrentOwner, action: str) -> JobView:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        getattr(jobs, action)(conn, job_id=job_id, actor=who.actor, now=now)
    with request.app.state.engine.connect() as conn:
        return _job_view(_job_row(conn, job_id))


@router.post("/jobs/{job_id}/pause", response_model=JobView)
def pause_job(request: Request, job_id: UUID, who: CurrentOwner) -> JobView:
    return _act(request, job_id, who, "pause")


@router.post("/jobs/{job_id}/resume", response_model=JobView)
def resume_job(request: Request, job_id: UUID, who: CurrentOwner) -> JobView:
    return _act(request, job_id, who, "resume")


@router.post("/jobs/{job_id}/retry", response_model=JobView)
def retry_job(request: Request, job_id: UUID, who: CurrentOwner) -> JobView:
    return _act(request, job_id, who, "retry")


@router.post("/jobs/{job_id}/cancel", response_model=JobView)
def cancel_job(request: Request, job_id: UUID, who: CurrentOwner, body: CancelBody) -> JobView:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        jobs.cancel(
            conn,
            job_id=job_id,
            actor=who.actor,
            now=now,
            reason=body.reason.strip(),
        )
    with request.app.state.engine.connect() as conn:
        return _job_view(_job_row(conn, job_id))


# --- schedules ----------------------------------------------------------------------------------


def _schedule(row: Any) -> ScheduleView:
    return ScheduleView(
        id=row.id,
        name=row.name,
        cron=row.cron,
        kind=row.kind,
        params=dict(row.params or {}),
        enabled=row.enabled,
        last_fire_key=row.last_fire_key,
        last_fired_at=row.last_fired_at,
        next_fire_at=row.next_fire_at,
        created_at=row.created_at,
    )


@router.get("/schedules", response_model=list[ScheduleView])
def list_schedules(request: Request, _: CurrentOwner) -> list[ScheduleView]:
    with request.app.state.engine.connect() as conn:
        rows = list(
            conn.execute(
                text(
                    "SELECT id, name, cron, kind, params, enabled, last_fire_key, last_fired_at, "
                    "next_fire_at, created_at FROM visual_asset_schedule ORDER BY created_at"
                )
            )
        )
    return [_schedule(row) for row in rows]


@router.post("/schedules", response_model=ScheduleView, status_code=201)
def create_schedule(request: Request, who: CurrentOwner, body: ScheduleCreate) -> ScheduleView:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        schedule_id = jobs.create_schedule(
            conn,
            name=body.name,
            cron_text=body.cron,
            kind=body.kind,
            params=body.params,
            enabled=body.enabled,
            actor=who.actor,
            now=now,
        )
        row = conn.execute(
            text(
                "SELECT id, name, cron, kind, params, enabled, last_fire_key, last_fired_at, "
                "next_fire_at, created_at FROM visual_asset_schedule WHERE id = :id"
            ),
            {"id": schedule_id},
        ).one()
    return _schedule(row)


@router.patch("/schedules/{schedule_id}", response_model=ScheduleView)
def update_schedule(
    request: Request, schedule_id: UUID, who: CurrentOwner, body: ScheduleUpdate
) -> ScheduleView:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        jobs.update_schedule(
            conn,
            schedule_id=schedule_id,
            enabled=body.enabled,
            cron_text=body.cron,
            params=body.params,
            actor=who.actor,
            now=now,
        )
    with request.app.state.engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT id, name, cron, kind, params, enabled, last_fire_key, last_fired_at, "
                "next_fire_at, created_at FROM visual_asset_schedule WHERE id = :id"
            ),
            {"id": schedule_id},
        ).one()
    return _schedule(row)


@router.delete("/schedules/{schedule_id}", status_code=204)
def delete_schedule(request: Request, schedule_id: UUID, who: CurrentOwner) -> Response:
    with request.app.state.engine.begin() as conn:
        jobs.delete_schedule(conn, schedule_id=schedule_id, actor=who.actor)
    return Response(status_code=204)


# --- status -------------------------------------------------------------------------------------


@router.get("/status", response_model=WorkStatus)
def work_status(request: Request, _: CurrentOwner) -> WorkStatus:
    """What the queue is doing, and whether heavy work may run at all."""
    state = request.app.state
    settings = state.visual
    gate = jobs.check_gate(settings, jobs.storage_dir_of())
    with state.engine.connect() as conn:
        settings = effective(conn, settings)
        counts = conn.execute(
            text(
                "SELECT count(*) FILTER (WHERE kind = 'preview' "
                "AND status = 'succeeded') AS previews, "
                "count(*) AS jobs, "
                "count(*) FILTER (WHERE status IN ('queued', 'retry_wait')) AS waiting, "
                "count(*) FILTER (WHERE status = 'running') AS running, "
                "count(*) FILTER (WHERE status = 'failed') AS failed "
                "FROM visual_asset_job"
            )
        ).one()
        assets = conn.execute(
            text(
                "SELECT count(*) AS assets, "
                "count(*) FILTER (WHERE v.status = 'draft') AS draft, "
                "count(*) FILTER (WHERE v.status = 'approved') AS approved, "
                "count(*) FILTER (WHERE v.status = 'quarantined') AS quarantined "
                "FROM visual_asset a LEFT JOIN visual_asset_version v "
                "ON v.id = (SELECT x.id FROM visual_asset_version x WHERE x.asset_id = a.id "
                "ORDER BY x.version DESC LIMIT 1)"
            )
        ).one()
        batches = conn.execute(
            text(
                "SELECT count(*) AS total, count(*) FILTER (WHERE state = 'failed') AS failed "
                "FROM visual_asset_batch_item"
            )
        ).one()
        schedules = conn.scalar(text("SELECT count(*) FROM visual_asset_schedule"))
    return WorkStatus(
        gate=gate.as_view(),
        limits={
            "max_batch_items": settings.max_batch_items,
            "max_item_bytes": settings.max_item_bytes,
            "max_texture_dimension": settings.max_texture_dimension,
            "preview_seconds": settings.preview_seconds,
            "preview_fps": settings.preview_fps,
            "preview_width": settings.preview_width,
            "preview_height": settings.preview_height,
            "jobs_enabled": settings.jobs_enabled,
            "jobs_interval_seconds": settings.jobs_interval_seconds,
            "job_max_attempts": settings.job_max_attempts,
            "preview_concurrency": settings.preview_concurrency,
            "resource_gate": settings.resource_gate,
        },
        counts={
            "assets": int(assets.assets),
            "draft": int(assets.draft or 0),
            "approved": int(assets.approved or 0),
            "quarantined": int(assets.quarantined or 0),
            "previews": int(counts.previews or 0),
            "batch_items": int(batches.total),
            "batch_items_failed": int(batches.failed or 0),
        },
        queue={
            "waiting": int(counts.waiting or 0),
            "running": int(counts.running or 0),
            "failed": int(counts.failed or 0),
            "jobs": int(counts.jobs),
        },
        schedules=int(schedules or 0),
        enabled=settings.jobs_enabled,
    )
