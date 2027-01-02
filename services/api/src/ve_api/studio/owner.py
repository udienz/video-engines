"""What the owner does to a Video: browse, read versions, decide the gates, and manage tasks.

Every change is one transaction with an audit event. A gate decision only applies to a gate that
is still ``pending``, so a second click or a second tab cannot decide it twice.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from ve_api.owner_auth import CurrentOwner
from ve_api.studio import (
    autofix,
    calendar_view,
    costs,
    cron,
    editorial,
    handoff,
    hold_reasons,
    ingest,
    inventory,
    production,
    production_view,
    profiles,
    schedule,
    suggest,
    targets,
    workflow,
)
from ve_api.studio import progress as studio_progress
from ve_api.studio import readiness as studio_readiness
from ve_api.studio import setup as studio_setup
from ve_api.studio import skills as studio_skills
from ve_api.studio.animation import visual_style
from ve_api.studio.models import StudioRequestV1
from ve_api.studio.preflight import (
    STYLES,
    inspect_request,
    preset_defaults,
    studio_availability,
    visual_styles,
)
from ve_api.studio.queue import LAST_CODE_SQL, SUPERSEDED_SQL
from ve_contracts.models import StudioLanguage, StudioMode
from ve_orchestrator import app_settings, destinations
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution import control
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/owner/studio", tags=["owner-studio"])

REVIEW_NOTES = "metadata/review-notes.md"
PAGE_SIZE = 25
_SORT = {
    "title": "lower(f.title)",
    "mode": "v.mode",
    "status": "v.editorial_status",
    "updated": "v.updated_at",
}
ACTIVE = ("queued", "claimed")


class StudioVideoRow(BaseModel):
    video_id: str
    title: str
    preset_key: str
    language: str
    mode: str
    editorial_status: str
    active_task: str | None
    gate_pending: str | None
    updated_at: datetime
    progress: studio_progress.Progress | None = None


class StudioVideoList(BaseModel):
    items: list[StudioVideoRow]
    total: int
    page: int


class StudioHeldTaskRow(BaseModel):
    task_id: UUID
    kind: str
    hold_reason: str | None
    hold_help: hold_reasons.HoldHelp
    attempts: int
    max_attempts: int
    created_at: datetime
    video_id: str | None
    request_id: UUID | None


class StudioHeldTaskList(BaseModel):
    items: list[StudioHeldTaskRow]
    total: int
    page: int


class DocumentVersion(BaseModel):
    version: int
    created_by: str
    created_at: datetime


class DocumentView(BaseModel):
    path: str
    kind: str
    version: int
    body: str
    versions: list[DocumentVersion]


class ScriptDecision(BaseModel):
    decision: Literal["approve", "request_changes", "reject"]
    notes: Annotated[str, Field(max_length=20000)] | None = None


class HandoffDecision(BaseModel):
    decision: Literal["approve", "reject"]
    reason: Annotated[str, Field(max_length=20000)] | None = None


class RetryBody(BaseModel):
    """Why the task runs again; optional, so putting it back in the queue is one click."""

    reason: Annotated[str | None, Field(default=None, max_length=20000)] = None


class CancelBody(BaseModel):
    """Why a task is cancelled. The audit keeps it with the change, when the owner gives one."""

    reason: Annotated[str | None, Field(default=None, max_length=20000)] = None


def _reason(value: str | None) -> str:
    """A required reason: the note itself, or a rejection the audit must carry."""
    if not value or not value.strip():
        raise UnprocessableError("Provide a reason", code="studio.reason_required")
    return value.strip()


def _audit_reason(value: str | None, fallback: str) -> str:
    """The owner's words for the audit, or what the action itself says when there are none."""
    return (value or "").strip() or fallback


class TaskTrigger(BaseModel):
    # ``render`` builds and sends the package again even after a send, with the Video's voice.
    kind: Literal["package", "render"]


class Result(BaseModel):
    video_id: str
    editorial_status: str


def _studio_owned(conn: Connection, video_id: str) -> Any:
    found = conn.execute(
        text("SELECT * FROM studio_video WHERE video_id = :v FOR UPDATE"), {"v": video_id}
    ).one_or_none()
    if found is None:
        raise NotFoundError("No such Studio video", code="studio.video_not_found")
    if found.owner != "studio":
        raise _refuse("This Video is edited in Git; adopt it in Studio first", "studio.git_owned")
    return found


def _refuse(message: str, code: str) -> ConflictError:
    log.warning("Studio action refused: %s", code)
    return ConflictError(message, code=code)


def _handed_off(conn: Connection, video_id: str) -> bool:
    found = conn.execute(
        text(
            "SELECT EXISTS ("
            "SELECT 1 FROM publication p "
            "LEFT JOIN publication_attempt pa ON pa.publication_id = p.id "
            "JOIN artifact a ON a.id = p.artifact_id "
            "JOIN task_attempt ta ON ta.id = a.produced_by_attempt_id "
            "JOIN task_instance ti ON ti.id = ta.task_id "
            "JOIN intake_record ir ON ir.workflow_instance_id = ti.workflow_instance_id "
            "WHERE ir.package_id = :v AND (pa.state IS NULL OR pa.state <> 'FAILED') "
            "UNION ALL "
            "SELECT 1 FROM publication p "
            "LEFT JOIN publication_attempt pa ON pa.publication_id = p.id "
            "JOIN media_protection mp ON mp.protected_artifact_id = p.artifact_id "
            "JOIN artifact a ON a.id = mp.source_artifact_id "
            "JOIN task_attempt ta ON ta.id = a.produced_by_attempt_id "
            "JOIN task_instance ti ON ti.id = ta.task_id "
            "JOIN intake_record ir ON ir.workflow_instance_id = ti.workflow_instance_id "
            "WHERE ir.package_id = :v AND (pa.state IS NULL OR pa.state <> 'FAILED')"
            ")"
        ),
        {"v": video_id},
    ).scalar_one()
    return bool(found)


def _decide_gate(
    conn: Connection, video: Any, gate: str, status: str, who: audit.Actor, reason: str | None
) -> None:
    moved = conn.execute(
        text(
            "UPDATE studio_gate SET status = :s, decided_by = :by, reason = :r WHERE video_id = :v "
            "AND video_revision = :rev AND gate = :g AND status = 'pending' RETURNING 1"
        ),
        {
            "s": status,
            "by": f"{who.type}:{who.id}",
            "r": reason,
            "v": video.video_id,
            "rev": video.video_revision,
            "g": gate,
        },
    ).first()
    if moved is None:
        raise _refuse(f"The {gate} gate is not waiting for a decision", "studio.gate_not_pending")


def _stop(conn: Connection, video_id: str, now: datetime) -> None:
    conn.execute(
        text(
            "UPDATE studio_task SET status = 'cancelled', updated_at = :n "
            "WHERE video_id = :v AND status IN ('queued', 'claimed', 'hold')"
        ),
        {"v": video_id, "n": now},
    )
    # An attempt that was running stays closed: a late lease expiry must not queue the task again.
    conn.execute(
        text(
            "UPDATE studio_task_attempt SET outcome = 'cancelled', reason_code = 'task.cancelled' "
            "WHERE outcome IS NULL AND task_id IN (SELECT task_id FROM studio_task "
            "WHERE video_id = :v AND status = 'cancelled')"
        ),
        {"v": video_id},
    )
    # A gate still waiting for the owner closes with the Video.
    conn.execute(
        text(
            "UPDATE studio_gate SET status = 'rejected', decided_by = 'studio-policy', "
            "reason = 'video_closed' WHERE video_id = :v AND status = 'pending'"
        ),
        {"v": video_id},
    )


def _set_status(conn: Connection, video_id: str, status: str, now: datetime) -> None:
    conn.execute(
        text("UPDATE studio_video SET editorial_status = :s, updated_at = :n WHERE video_id = :v"),
        {"s": status, "n": now, "v": video_id},
    )
    inventory.report_status(conn, video_id, status, now)


class CostDay(BaseModel):
    day: str
    usd: float
    estimated_idr: float | None


class CostPreset(BaseModel):
    preset_key: str
    usd: float
    estimated_idr: float | None


class CostLimits(BaseModel):
    daily_usd: float | None
    preset_daily_usd: float | None
    video_usd: float | None
    daily_tokens_million: float | None
    video_tokens_million: float | None


class CostReached(BaseModel):
    """A limit that is used up; ``scope`` is daily, preset:<key>, or video:<id>."""

    scope: str
    spent: float
    limit: float
    unit: Literal["usd", "tokens"]


class UsualUse(BaseModel):
    """What one finished AI task usually takes; a value nobody reported is null."""

    kind: str
    format: str | None
    samples: int
    # Tasks that needed more than one attempt.
    retried: int
    tokens: float
    # Nine in ten tasks stay below this.
    tokens_high: float
    steps: float | None
    seconds: float | None
    estimated_idr: float | None


class CostSummary(BaseModel):
    today_usd: float
    today_tokens: float
    reached: list[CostReached]
    days: list[CostDay]
    presets: list[CostPreset]
    limits: CostLimits
    usual: list[UsualUse]


@router.get("/costs")
def cost_summary(request: Request, who: CurrentOwner) -> CostSummary:
    """What AI tasks cost today and in the last seven days, with the limits that stop them."""
    with request.app.state.engine.connect() as conn:
        return CostSummary(**costs.summary(conn, utcnow()))


@router.get("/production")
def list_production(
    request: Request,
    who: CurrentOwner,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    video: Annotated[str | None, Query(max_length=100)] = None,
    schedule_key: Annotated[str | None, Query(max_length=100)] = None,
    model: Annotated[str | None, Query(max_length=200)] = None,
    from_date: date | None = None,
    to_date: date | None = None,
    page_size: Annotated[int, Query(ge=1, le=100)] = PAGE_SIZE,
    sort: Literal["title", "started"] = "started",
    order: Literal["asc", "desc"] = "desc",
) -> production_view.ProductionList:
    """Duration, attempts, models, tokens and cost per Video, from the recorded rows."""
    if from_date and to_date and from_date > to_date:
        raise UnprocessableError(
            "The period starts after it ends; choose an earlier start date",
            code="studio.production_period",
        )
    with request.app.state.engine.connect() as conn:
        return production_view.list_production(
            conn,
            page=page,
            video=video,
            schedule_key=schedule_key,
            model=model,
            from_date=from_date,
            to_date=to_date,
            page_size=page_size,
            sort=sort,
            order=order,
        )


@router.get("/production/{video_id}")
def read_production(
    request: Request, video_id: str, who: CurrentOwner
) -> production_view.ProductionDetail:
    """Stages, attempt history, recovery events and outputs of one Video."""
    with request.app.state.engine.connect() as conn:
        found = production_view.detail(conn, video_id)
    if found is None:
        raise NotFoundError("No such Video", code="studio.video_not_found")
    return found


@router.get("/videos")
def list_videos(
    request: Request,
    who: CurrentOwner,
    status: str | None = None,
    mode: str | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = PAGE_SIZE,
    sort: Literal["title", "mode", "status", "updated"] = "updated",
    order: Literal["asc", "desc"] = "desc",
) -> StudioVideoList:
    where = ["TRUE"]
    params: dict[str, Any] = {"limit": page_size, "offset": (page - 1) * page_size}
    if status:
        where.append("v.editorial_status = :status")
        params["status"] = status
    if mode:
        where.append("v.mode = :mode")
        params["mode"] = mode
    if q:
        where.append("(v.video_id ILIKE :q OR f.title ILIKE :q)")
        params["q"] = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    clause = " AND ".join(where)
    with request.app.state.engine.connect() as conn:
        total = conn.execute(
            text(
                "SELECT count(*) FROM studio_video v JOIN studio_family f USING (family_id) "  # noqa: S608
                f"WHERE {clause}"
            ),
            params,
        ).scalar_one()
        rows = conn.execute(
            text(
                "SELECT v.video_id, f.title, v.preset_key, v.language, v.mode, "  # noqa: S608
                "v.editorial_status, "
                "v.updated_at, (SELECT t.kind FROM studio_task t WHERE t.video_id = v.video_id "
                "AND t.status IN ('queued', 'claimed') ORDER BY t.created_at DESC LIMIT 1) "
                "AS active_task, (SELECT g.gate FROM studio_gate g WHERE g.video_id = v.video_id "
                "AND g.video_revision = v.video_revision AND g.status = 'pending' "
                "ORDER BY g.created_at LIMIT 1) AS gate_pending "
                f"FROM studio_video v JOIN studio_family f USING (family_id) WHERE {clause} "
                # Both parts come from fixed sets; the id keeps the pages stable.
                f"ORDER BY {_SORT[sort]} {order.upper()}, v.video_id LIMIT :limit OFFSET :offset"
            ),
            params,
        ).all()
        progress = studio_progress.read(conn, [r.video_id for r in rows])
    return StudioVideoList(
        items=[StudioVideoRow(**r._mapping, progress=progress.get(r.video_id)) for r in rows],
        total=total,
        page=page,
    )


class InProgressList(BaseModel):
    items: list[studio_progress.InProgressRow]
    runner: studio_progress.RunnerStatus


@router.get("/in-progress")
def list_in_progress(request: Request, who: CurrentOwner) -> InProgressList:
    """Studio work that is not an engine job yet, requests without a Video included."""
    with request.app.state.engine.connect() as conn:
        return InProgressList(
            items=studio_progress.overview(conn), runner=studio_progress.runner_status(conn)
        )


@router.get("/setup")
def get_setup(request: Request, who: CurrentOwner) -> studio_setup.Setup:
    """Which parts this installation has, so the create form can say what is still missing."""
    with request.app.state.engine.connect() as conn:
        return studio_setup.setup(conn, request.app.state.execution.lease_seconds)


@router.get("/readiness")
def get_readiness(request: Request, who: CurrentOwner) -> studio_readiness.Readiness:
    """How many recent Videos got ready to publish, and how many of them without help."""
    with request.app.state.engine.connect() as conn:
        return studio_readiness.readiness(conn)


@router.get("/held-tasks")
def list_held_tasks(
    request: Request,
    who: CurrentOwner,
    without_video: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = PAGE_SIZE,
) -> StudioHeldTaskList:
    params = {
        "without_video": without_video,
        "limit": page_size,
        "offset": (page - 1) * page_size,
    }
    with request.app.state.engine.connect() as conn:
        total = conn.execute(
            text(
                "SELECT count(*) FROM studio_task t WHERE status = 'hold' "  # noqa: S608
                f"AND (NOT :without_video OR video_id IS NULL) AND NOT {SUPERSEDED_SQL}"
            ),
            params,
        ).scalar_one()
        rows = conn.execute(
            text(
                "SELECT task_id, kind, hold_reason, attempts, max_attempts, created_at, "  # noqa: S608
                f"video_id, request_id, {LAST_CODE_SQL} AS hold_code "
                "FROM studio_task t WHERE status = 'hold' "
                f"AND (NOT :without_video OR video_id IS NULL) AND NOT {SUPERSEDED_SQL} "
                "ORDER BY created_at DESC, task_id DESC LIMIT :limit OFFSET :offset"
            ),
            params,
        ).all()
    return StudioHeldTaskList(
        items=[
            StudioHeldTaskRow(**row._mapping, hold_help=hold_reasons.help_for(row.hold_code))
            for row in rows
        ],
        total=total,
        page=page,
    )


@router.get("/videos/{video_id}/document")
def read_document(
    request: Request,
    video_id: str,
    who: CurrentOwner,
    path: Annotated[str, Query(max_length=300)],
    version: Annotated[int | None, Query(ge=1)] = None,
) -> DocumentView:
    """One document of the Video, a given version or the latest, with its version list."""
    if ".." in path.split("/") or path.startswith("/"):
        raise UnprocessableError("Invalid path", code="studio.path_invalid")
    full = path if path.startswith("videos/") else f"videos/{video_id}/{path}"
    with request.app.state.engine.connect() as conn:
        versions = conn.execute(
            text(
                "SELECT version, created_by, created_at FROM studio_document WHERE "
                "scope_type = 'video' AND scope_id = :v AND path = :p ORDER BY version DESC"
            ),
            {"v": video_id, "p": full},
        ).all()
        if not versions:
            raise NotFoundError("No such document", code="studio.document_not_found")
        want = version or versions[0].version
        doc = conn.execute(
            text(
                "SELECT path, kind, version, body FROM studio_document WHERE scope_type = 'video' "
                "AND scope_id = :v AND path = :p AND version = :n"
            ),
            {"v": video_id, "p": full, "n": want},
        ).one_or_none()
    if doc is None:
        raise NotFoundError("No such version", code="studio.document_not_found")
    return DocumentView(**doc._mapping, versions=[DocumentVersion(**v._mapping) for v in versions])


class DocumentStatus(BaseModel):
    path: str
    kind: str
    label: str
    recovery: Literal["auto", "owner"]
    hint: str
    present: bool
    version: int | None
    problem: str | None


class DocumentInventory(BaseModel):
    """What the lifecycle of this Video still needs, and who can supply it."""

    video_id: str
    complete: bool
    items: list[DocumentStatus]
    derived: list[str]


def _inventory(conn: Connection, video_id: str) -> DocumentInventory:
    items = editorial.requirements(conn, video_id)
    return DocumentInventory(
        video_id=video_id,
        complete=not any(item.problem for item in items),
        items=[DocumentStatus(**item.as_dict(video_id)) for item in items],
        derived=[
            f"videos/{video_id}/{item.path}"
            for item in items
            if item.problem and item.recovery == "auto"
        ],
    )


@router.get("/videos/{video_id}/documents")
def read_documents(request: Request, video_id: str, who: CurrentOwner) -> DocumentInventory:
    """The editorial documents this Video needs before its package can pass the gate."""
    with request.app.state.engine.connect() as conn:
        video = conn.execute(
            text("SELECT owner FROM studio_video WHERE video_id = :v"), {"v": video_id}
        ).one_or_none()
        if video is None:
            raise NotFoundError("No such Studio video", code="studio.video_not_found")
        return _inventory(conn, video_id)


class DocumentWrite(BaseModel):
    """One document as the owner writes it: the text, and why it changed."""

    path: Annotated[str, Field(min_length=1, max_length=300)]
    body: Annotated[str, Field(min_length=1, max_length=2_000_000)]
    expected_version: Annotated[int, Field(ge=1)] | None
    reason: Annotated[str, Field(default="", max_length=20000)] = ""


class DocumentWriteResult(BaseModel):
    path: str
    version: int | None
    requeued: bool
    documents: DocumentInventory


def _requeue_after_documents(
    conn: Connection, video: Any, documents: DocumentInventory, who: audit.Actor, now: datetime
) -> bool:
    """Package a held Video again once its documents are complete.

    Only a hold that the missing documents caused is recovered here: another cause keeps its own
    recovery, and a package task that is still open is not duplicated.
    """
    if not documents.complete or video.editorial_status != "on_hold":
        return False
    blocked = conn.execute(
        text(
            "SELECT jsonb_array_length(COALESCE(report -> 'documents', '[]'::jsonb)) AS documents "
            "FROM studio_gate WHERE video_id = :v AND video_revision = :r "
            "AND gate = 'pre_handoff' AND status = 'rejected'"
        ),
        {"v": video.video_id, "r": video.video_revision},
    ).one_or_none()
    if blocked is None or not blocked.documents:
        return False
    busy = conn.execute(
        text(
            "SELECT 1 FROM studio_task WHERE video_id = :v AND kind = 'package' "
            "AND status IN ('queued', 'claimed', 'hold')"
        ),
        {"v": video.video_id},
    ).first()
    if busy is not None:
        return False
    conn.execute(
        text(
            "DELETE FROM studio_gate WHERE video_id = :v AND video_revision = :r "
            "AND gate = 'pre_handoff' AND status IN ('rejected', 'pending')"
        ),
        {"v": video.video_id, "r": video.video_revision},
    )
    requeued = workflow.enqueue_package(conn, video.video_id, now) is not None
    audit.record(
        conn,
        actor=who,
        action="studio.documents.recovered",
        entity_type="studio_video",
        entity_id=video.video_id,
        after={"requeued": requeued},
        reason="the missing editorial documents are complete",
    )
    return requeued


@router.put("/videos/{video_id}/document")
def write_document(
    request: Request, video_id: str, body: DocumentWrite, who: CurrentOwner
) -> DocumentWriteResult:
    """Write one editorial document of the Video, then recover the hold it was blocking.

    An incomplete storyboard follows from the scenes, so Studio writes that one itself; every
    other lifecycle document carries a decision and is the owner's. Nothing is published here.
    """
    now = utcnow()
    media_type = "application/json" if body.path.endswith(".json") else "text/markdown"
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        if video.editorial_status in ("approved_for_handoff", "rejected", "superseded"):
            raise _refuse("The Video is already sent or closed", "studio.documents_locked")
        prefix = f"videos/{video_id}/"
        rel = body.path.removeprefix(prefix)
        requirements = editorial.requirements(conn, video_id)
        item = next((doc for doc in requirements if doc.path == rel), None)
        if item is None or item.recovery != "owner":
            raise ingest.bad_path(body.path, "is not an editable editorial document of this Video")
        if body.expected_version != item.version:
            raise _refuse(
                "This document changed. Reload the Video before saving your edit.",
                "studio.document_stale",
            )
        version = ingest.write_document(
            conn, video_id, rel, body.body, who.actor, media_type=media_type
        )
        documents = _inventory(conn, video_id)
        saved = next(doc for doc in documents.items if doc.path == prefix + rel)
        if saved.problem:
            raise UnprocessableError(
                saved.problem,
                code="studio.document_invalid",
                details={"path": saved.path},
            )
        audit.record(
            conn,
            actor=who.actor,
            action="studio.document.written"
            if version is not None
            else "studio.document.unchanged",
            entity_type="studio_video",
            entity_id=video_id,
            after={"path": body.path, "version": version},
            reason=body.reason.strip() or None,
        )
        editorial.derive(conn, video_id, who.actor)
        documents = _inventory(conn, video_id)
        requeued = _requeue_after_documents(conn, video, documents, who.actor, now)
    return DocumentWriteResult(
        path=body.path, version=version, requeued=requeued, documents=documents
    )


@router.post("/videos/{video_id}/gates/script_review")
def decide_script(
    request: Request, video_id: str, body: ScriptDecision, who: CurrentOwner
) -> Result:
    now = utcnow()
    notes = (body.notes or "").strip()
    if body.decision == "reject":
        _reason(notes)
    if body.decision == "request_changes" and not notes:
        raise UnprocessableError("Say what to change", code="studio.notes_required")
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        if body.decision == "request_changes" and video.editorial_status == "rejected":
            rejected = conn.execute(
                text(
                    "SELECT 1 FROM studio_gate WHERE video_id = :v AND video_revision = :r "
                    "AND gate IN ('script_review', 'pre_handoff') AND status = 'rejected' "
                    "AND decided_by <> 'studio-policy'"
                ),
                {"v": video_id, "r": video.video_revision},
            ).first()
            if not rejected:
                raise _refuse("No owner rejection to revise", "studio.gate_not_pending")
            conn.execute(
                text(
                    "UPDATE studio_video SET video_revision = video_revision + 1 "
                    "WHERE video_id = :v"
                ),
                {"v": video_id},
            )
            workflow.open_script_review(conn, video_id, "manual", now)
            _request_revision(conn, video, notes, who.actor, now)
            return Result(video_id=video_id, editorial_status="revision_required")
        if body.decision == "request_changes" and video.editorial_status == "revision_required":
            # Preserve terminal revisions and queue fresh corrections.
            last = conn.execute(
                text(
                    "SELECT status FROM studio_task WHERE video_id = :v AND kind = 'revise' "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"v": video_id},
            ).scalar_one_or_none()
            if last not in ("failed", "cancelled"):
                raise _refuse(
                    "Only a failed or cancelled revision can receive new notes here",
                    "studio.gate_not_pending",
                )
            _request_revision(conn, video, notes, who.actor, now)
            return Result(video_id=video_id, editorial_status="revision_required")
        if body.decision == "request_changes" and _passed_by_itself(conn, video):
            _request_revision(conn, video, notes, who.actor, now)
            return Result(video_id=video_id, editorial_status="revision_required")
        if video.editorial_status != "in_review":
            raise _refuse("The script is not waiting for review", "studio.gate_not_pending")
        if body.decision == "approve":
            if (video.gate_policy or {}).get("shadow"):
                raise _refuse(
                    "This Video came from a shadow schedule and is never sent",
                    "studio.shadow_video",
                )
            _decide_gate(conn, video, "script_review", "approved", who.actor, None)
            workflow.enqueue_package(conn, video_id, now)
            status = "approved"
        elif body.decision == "reject":
            _decide_gate(conn, video, "script_review", "rejected", who.actor, notes or None)
            _stop(conn, video_id, now)
            _set_status(conn, video_id, "rejected", now)
            status = "rejected"
        else:
            _store_notes(conn, video_id, notes, who.actor, now)
            conn.execute(
                text(
                    "INSERT INTO studio_task (video_id, kind, max_attempts, input) VALUES "
                    "(:v, 'revise', 3, CAST(:i AS jsonb))"
                ),
                {"v": video_id, "i": json.dumps({"video_id": video_id})},
            )
            _set_status(conn, video_id, "revision_required", now)
            status = "revision_required"
        audit.record(
            conn,
            actor=who.actor,
            action=f"studio.script_review.{body.decision}",
            entity_type="studio_video",
            entity_id=video_id,
            after={"status": status},
            reason=notes if body.decision == "reject" else None,
        )
    return Result(video_id=video_id, editorial_status=status)


AFTER_AUTO = ("approved", "approved_for_handoff", "on_hold")


def _passed_by_itself(conn: Connection, video: Any) -> bool:
    """The script of this revision passed by itself and the Video has moved on from review."""
    if video.editorial_status not in AFTER_AUTO:
        return False
    gate = conn.execute(
        text(
            "SELECT status FROM studio_gate WHERE video_id = :v AND video_revision = :r "
            "AND gate = 'script_review'"
        ),
        {"v": video.video_id, "r": video.video_revision},
    ).scalar_one_or_none()
    return gate == "auto"


def _require_unpublished(conn: Connection, video_id: str) -> None:
    final = conn.execute(
        text("SELECT finalized_at FROM video WHERE video_id = :v FOR SHARE"), {"v": video_id}
    ).scalar_one_or_none()
    if final is not None:
        raise _refuse(
            "This Video is already published. Create a new Video for changes.", "studio.video_final"
        )


def _request_revision(
    conn: Connection, video: Any, notes: str, who: audit.Actor, now: datetime
) -> None:
    """Queue a correction after automatic approval or explicit rejection."""
    _require_unpublished(conn, video.video_id)
    revising = conn.execute(
        text(
            "SELECT 1 FROM studio_task WHERE video_id = :v AND kind = 'revise' "
            "AND status IN ('queued', 'claimed', 'hold')"
        ),
        {"v": video.video_id},
    ).first()
    if revising is not None:
        raise _refuse("A revision is already open", "studio.gate_not_pending")
    # Every open package task is cancelled, a running one too: its attempt is closed, so a late
    # complete is refused as attempt.stale and the old bundle can never be sent after the revision.
    conn.execute(
        text(
            "UPDATE studio_task SET status = 'cancelled', updated_at = :n "
            "WHERE video_id = :v AND kind = 'package' AND status IN ('queued', 'claimed', 'hold')"
        ),
        {"v": video.video_id, "n": now},
    )
    conn.execute(
        text(
            "UPDATE studio_task_attempt SET outcome = 'cancelled', reason_code = 'task.cancelled' "
            "WHERE outcome IS NULL AND task_id IN (SELECT task_id FROM studio_task "
            "WHERE video_id = :v AND kind = 'package' AND status = 'cancelled')"
        ),
        {"v": video.video_id},
    )
    _store_notes(conn, video.video_id, notes, who, now)
    conn.execute(
        text(
            "INSERT INTO studio_task (video_id, kind, max_attempts, input) VALUES "
            "(:v, 'revise', 3, CAST(:i AS jsonb))"
        ),
        {"v": video.video_id, "i": json.dumps({"video_id": video.video_id})},
    )
    _set_status(conn, video.video_id, "revision_required", now)
    audit.record(
        conn,
        actor=who,
        action="studio.script_review.request_changes",
        entity_type="studio_video",
        entity_id=video.video_id,
        before={"status": video.editorial_status},
        after={"status": "revision_required", "after_auto": video.editorial_status in AFTER_AUTO},
        reason=notes,
    )


@router.post("/videos/{video_id}/promote")
def promote(request: Request, video_id: str, who: CurrentOwner) -> Result:
    """Turn a shadow Video into a real one: its script can then be approved and sent.

    Only the shadow flag changes; the script gate stays pending, so the owner still approves
    the script, and the cost limits and every later gate apply as for any other Video.
    """
    now = utcnow()
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        if not (video.gate_policy or {}).get("shadow"):
            raise _refuse("This Video is not a shadow Video", "studio.not_shadow")
        if video.editorial_status != "in_review":
            raise _refuse("Only a shadow Video in review can be promoted", "studio.not_promotable")
        conn.execute(
            text(
                "UPDATE studio_video SET gate_policy = gate_policy - 'shadow', updated_at = :n "
                "WHERE video_id = :v"
            ),
            {"v": video_id, "n": now},
        )
        audit.record(
            conn,
            actor=who.actor,
            action="studio.video.promoted",
            entity_type="studio_video",
            entity_id=video_id,
            before={"shadow": True},
            after={"shadow": False},
        )
    return Result(video_id=video_id, editorial_status=video.editorial_status)


def _store_notes(
    conn: Connection, video_id: str, notes: str, who: audit.Actor, now: datetime
) -> None:
    path = f"videos/{video_id}/{REVIEW_NOTES}"
    latest = conn.execute(
        text(
            "SELECT max(version) FROM studio_document WHERE scope_type = 'video' "
            "AND scope_id = :v AND path = :p"
        ),
        {"v": video_id, "p": path},
    ).scalar_one()
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES ('video', :v, :p, :n, 'review_notes', "
            "'text/markdown', :b, :h, :by)"
        ),
        {
            "v": video_id,
            "p": path,
            "n": (latest or 0) + 1,
            "b": notes,
            "h": hashlib.sha256(notes.encode()).hexdigest(),
            "by": f"{who.type}:{who.id}",
        },
    )


@router.post("/videos/{video_id}/gates/pre_handoff")
def decide_handoff(
    request: Request, video_id: str, body: HandoffDecision, who: CurrentOwner
) -> Result:
    now = utcnow()
    plan = None
    reason = _reason(body.reason) if body.decision == "reject" else None
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        if video.editorial_status != "approved":
            raise _refuse("The Video is not waiting to be sent", "studio.gate_not_pending")
        gate = conn.execute(
            text(
                "SELECT report FROM studio_gate WHERE video_id = :v AND video_revision = :r "
                "AND gate = 'pre_handoff' AND status = 'pending'"
            ),
            {"v": video_id, "r": video.video_revision},
        ).one_or_none()
        if gate is None:
            raise _refuse("The handoff is not waiting for a decision", "studio.gate_not_pending")
        if body.decision == "approve":
            report = gate.report or {}
            if not isinstance(report.get("package"), dict) or not isinstance(
                report.get("decision"), dict
            ):
                raise _refuse(
                    "The package report is gone; build the package again",
                    "studio.package_report_missing",
                )
            _decide_gate(conn, video, "pre_handoff", "approved", who.actor, None)
            plan = workflow.SendPlan(video_id, report["package"], report["decision"], report)
        else:
            _decide_gate(conn, video, "pre_handoff", "rejected", who.actor, reason)
            _set_status(conn, video_id, "rejected", now)
        audit.record(
            conn,
            actor=who.actor,
            action=f"studio.pre_handoff.{body.decision}",
            entity_type="studio_video",
            entity_id=video_id,
            reason=reason,
        )
    if plan is None:
        return Result(video_id=video_id, editorial_status="rejected")
    status = handoff.send(
        request.app.state.engine,
        request.app.state.store,
        request.app.state.storage.provider,
        plan,
        request.app.state.settings,
        lease_seconds=request.app.state.execution.lease_seconds,
    )
    return Result(video_id=video_id, editorial_status=status)


@router.post("/videos/{video_id}/tasks")
def trigger_task(request: Request, video_id: str, body: TaskTrigger, who: CurrentOwner) -> Result:
    """Build the package again (after a hold, or after a rejected send); ``render`` also after a
    send, which re-runs the voice and render tasks with the Video's voice choice."""
    now = utcnow()
    # "in_review" with an approved script is a Video whose package was never built (an approval
    # recorded before the approval queued a package, or a package cancelled with the revision it
    # belonged to). The script gate check below still refuses a script that is not approved.
    statuses = ["approved", "in_review", "on_hold"]
    if body.kind == "render":
        statuses.append("approved_for_handoff")
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        if video.editorial_status not in statuses:
            raise _refuse("The Video is not ready to package", "studio.not_packageable")
        approved = conn.execute(
            text(
                "SELECT 1 FROM studio_gate WHERE video_id = :v AND video_revision = :r "
                "AND gate = 'script_review' AND status IN ('approved', 'auto')"
            ),
            {"v": video_id, "r": video.video_revision},
        ).first()
        busy = conn.execute(
            text(
                "SELECT 1 FROM studio_task WHERE video_id = :v AND kind = 'package' "
                "AND status IN ('queued', 'claimed', 'hold')"
            ),
            {"v": video_id},
        ).first()
        if approved is None or busy is not None:
            raise _refuse(
                "The script is not approved, or a package task is already open",
                "studio.not_packageable",
            )
        previous = conn.execute(
            text(
                "DELETE FROM studio_gate WHERE video_id = :v AND video_revision = :r "
                "AND gate = 'pre_handoff' AND status = ANY(:s) RETURNING status, reason, report"
            ),
            {
                "v": video_id,
                "r": video.video_revision,
                "s": ["rejected", "pending"] + (["approved"] if body.kind == "render" else []),
            },
        ).first()
        workflow.enqueue_package(conn, video_id, now)
        audit.record(
            conn,
            actor=who.actor,
            action="studio.task.triggered",
            entity_type="studio_video",
            entity_id=video_id,
            before=dict(previous._mapping) if previous and previous.status == "rejected" else None,
            after={"kind": body.kind},
        )
    return Result(video_id=video_id, editorial_status="approved")


class TtsOverride(BaseModel):
    """The voice for one Video; send ``null`` for ``engine`` to go back to the global setting."""

    engine: Literal["libra"] | None
    model: Annotated[str, Field(max_length=100)] | None = None
    voice: Annotated[str, Field(max_length=40)] | None = None
    nfe: Annotated[int, Field(ge=8, le=64)] | None = None


@router.put("/videos/{video_id}/tts-override")
def set_tts_override(
    request: Request, video_id: str, body: TtsOverride, who: CurrentOwner
) -> Result:
    """Choose the voice engine, model and voice of this Video; used by its next package."""
    profile: dict[str, Any] | None = None
    if body.engine is not None:
        try:
            profile = production.override_profile(body.model_dump())
        except ValueError as exc:
            raise UnprocessableError(
                "No worker offers this voice", code=f"studio.tts_invalid_{exc}"
            ) from None
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        conn.execute(
            text("UPDATE studio_video SET tts_override = CAST(:o AS jsonb) WHERE video_id = :v"),
            {"o": json.dumps(profile) if profile else None, "v": video_id},
        )
        audit.record(
            conn,
            actor=who.actor,
            action="studio.tts_override.set" if profile else "studio.tts_override.cleared",
            entity_type="studio_video",
            entity_id=video_id,
            after={"tts": profile},
        )
    return Result(video_id=video_id, editorial_status=video.editorial_status)


class PresetChoice(BaseModel):
    preset_key: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]


@router.put("/videos/{video_id}/preset")
def set_preset(request: Request, video_id: str, body: PresetChoice, who: CurrentOwner) -> Result:
    """Change the preset (so its brand and channel) of a Video that was not handed off yet.

    A Video held with ``studio.brand_mismatch`` is fixed here, then its package is built again.
    """
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        if video.editorial_status in ("approved_for_handoff", "rejected", "superseded"):
            raise UnprocessableError(
                "A Video that was handed off or closed keeps its preset",
                code="studio.preset_locked",
            )
        found = conn.execute(
            text("SELECT 1 FROM studio_preset WHERE preset_key = :p AND active"),
            {"p": body.preset_key},
        ).one_or_none()
        if found is None:
            raise NotFoundError("No such active preset", code="studio.preset_not_found")
        conn.execute(
            text("UPDATE studio_video SET preset_key = :p WHERE video_id = :v"),
            {"p": body.preset_key, "v": video_id},
        )
        audit.record(
            conn,
            actor=who.actor,
            action="studio.preset.changed",
            entity_type="studio_video",
            entity_id=video_id,
            before={"preset_key": video.preset_key},
            after={"preset_key": body.preset_key},
        )
    return Result(video_id=video_id, editorial_status=video.editorial_status)


# The styles a Video can be corrected to, and the availability flag that makes each one drawable.
# ``auto`` is not one of them: it is the absence of a choice, which clearing the correction is.
CORRECTABLE_STYLES = tuple(style for style in STYLES if style != "auto")
STYLE_AVAILABILITY = {
    "cartoon-2d": "animation_2d_available",
    "cartoon-2.5d": "animation_2_5d_available",
    "full-3d": "three_d_available",
}


class StyleChoice(BaseModel):
    """The visual style this Video should use; ``null`` goes back to the style its request chose."""

    visual_style: str | None = Field(default=None, max_length=40)


class TargetChoice(BaseModel):
    """Video targets. [] clears targets and null restores inheritance."""

    target_platforms: list[Annotated[str, Field(min_length=1, max_length=40)]] | None


class StyleOption(BaseModel):
    value: str
    label: str
    available: bool


class TargetOption(BaseModel):
    platform: str
    label: str
    destination: str
    # ``ready`` or the readiness of that destination for this Video's brand (credentials, enabled).
    readiness: str
    available: bool


class Corrections(BaseModel):
    """What the owner may correct on this Video, from the server's own values, and why not."""

    editable: bool
    locked_because: str | None = None
    visual_style: str
    visual_style_corrected: bool
    visual_styles: list[StyleOption]
    target_platforms: list[str]
    target_platforms_corrected: bool
    target_platforms_options: list[TargetOption]


def _corrections_open(video: Any) -> str | None:
    """Why the corrections are closed, or ``None`` when the owner may still change them."""
    if video.editorial_status in ("approved_for_handoff", "rejected", "superseded"):
        return "Video sudah diserahkan atau ditutup."
    return None


@router.get("/videos/{video_id}/corrections")
def read_corrections(request: Request, video_id: str, who: CurrentOwner) -> Corrections:
    """The style and target choices of this Video, with the availability of each one right now."""
    with request.app.state.engine.connect() as conn:
        video = conn.execute(
            text("SELECT * FROM studio_video WHERE video_id = :v"), {"v": video_id}
        ).one_or_none()
        if video is None:
            raise NotFoundError("No such Studio video", code="studio.video_not_found")
        if video.owner != "studio":
            raise _refuse(
                "This Video is edited in Git; adopt it in Studio first", "studio.git_owned"
            )
        availability = studio_availability(
            conn,
            animation_2d_enabled=app_settings.animation_2d_enabled(
                conn, request.app.state.settings.studio_animation_2d_enabled
            ),
            lease_seconds=request.app.state.execution.lease_seconds,
        )
        labels = visual_styles(
            availability["animation_2d_available"],
            availability["animation_2_5d_available"],
            availability["three_d_available"],
        )
        options = [
            StyleOption(
                value=value,
                label=labels[value],
                available=availability[STYLE_AVAILABILITY[value]],
            )
            for value in CORRECTABLE_STYLES
        ]
        brand = conn.scalar(
            text(
                "SELECT p.brand_id FROM studio_video v JOIN studio_preset p USING (preset_key) "
                "WHERE v.video_id = :v"
            ),
            {"v": video_id},
        )
        reachable = list(destinations.for_brand(destinations.list_all(conn), brand).values())
        style = visual_style(conn, video_id)
    locked = _corrections_open(video)
    return Corrections(
        editable=locked is None,
        locked_because=locked,
        visual_style=style,
        visual_style_corrected=bool(video.visual_style),
        visual_styles=options,
        target_platforms=list(video.target_platforms or []),
        target_platforms_corrected=video.target_platforms is not None,
        target_platforms_options=[
            TargetOption(
                platform=d.platform,
                label=d.label,
                destination=d.id,
                readiness=d.readiness,
                available=d.readiness != "disabled",
            )
            for d in reachable
        ],
    )


@router.put("/videos/{video_id}/visual-style")
def set_visual_style(
    request: Request, video_id: str, body: StyleChoice, who: CurrentOwner
) -> Result:
    """Correct the style of a Video that is held for a style it cannot draw.

    The next package uses it and reuses the script, narration and assets the Video already has.
    """
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        locked = _corrections_open(video)
        if locked is not None:
            raise _refuse(locked, "studio.corrections_locked")
        if body.visual_style is not None:
            if body.visual_style not in STYLE_AVAILABILITY:
                raise UnprocessableError(
                    "That is not a style this system draws",
                    code="studio.style_unknown",
                    details={"invalid": body.visual_style, "valid": list(CORRECTABLE_STYLES)},
                )
            availability = studio_availability(
                conn,
                animation_2d_enabled=app_settings.animation_2d_enabled(
                    conn, request.app.state.settings.studio_animation_2d_enabled
                ),
                lease_seconds=request.app.state.execution.lease_seconds,
            )
            if not availability[STYLE_AVAILABILITY[body.visual_style]]:
                raise ConflictError(
                    "No online worker draws this style right now",
                    code="studio.style_unavailable",
                    details={
                        "visual_style": body.visual_style,
                        "available": [
                            style
                            for style in CORRECTABLE_STYLES
                            if availability[STYLE_AVAILABILITY[style]]
                        ],
                    },
                )
        before = visual_style(conn, video_id)
        conn.execute(
            text("UPDATE studio_video SET visual_style = :s WHERE video_id = :v"),
            {"s": body.visual_style, "v": video_id},
        )
        audit.record(
            conn,
            actor=who.actor,
            action=(
                "studio.visual_style.corrected"
                if body.visual_style
                else "studio.visual_style.cleared"
            ),
            entity_type="studio_video",
            entity_id=video_id,
            before={"visual_style": before},
            after={"visual_style": body.visual_style or before},
        )
    return Result(video_id=video_id, editorial_status=video.editorial_status)


@router.put("/videos/{video_id}/target-platforms")
def set_target_platforms(
    request: Request, video_id: str, body: TargetChoice, who: CurrentOwner
) -> Result:
    """Correct the platforms a Video asks for, so a package with an unusable target can go out.

    Only platforms that have a destination for the Video's brand are accepted: the same registry
    the publication check reads, so the owner cannot pick a channel nothing can reach.
    """
    chosen = body.target_platforms
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        locked = _corrections_open(video)
        if locked is not None:
            raise _refuse(locked, "studio.corrections_locked")
        brand = conn.scalar(
            text(
                "SELECT p.brand_id FROM studio_video v JOIN studio_preset p USING (preset_key) "
                "WHERE v.video_id = :v"
            ),
            {"v": video_id},
        )
        allowed = set(destinations.for_brand(destinations.list_all(conn), brand))
        unknown = [p for p in chosen or [] if p not in allowed]
        if unknown or (chosen and len(set(chosen)) != len(chosen)):
            raise ConflictError(
                "Choose each platform once for this brand, or save an empty list",
                code="studio.target_platform_invalid",
                details={"invalid": unknown, "valid": sorted(allowed)},
            )
        before = conn.scalar(
            text("SELECT target_platforms FROM studio_video WHERE video_id = :v"),
            {"v": video_id},
        )
        conn.execute(
            text(
                "UPDATE studio_video SET target_platforms = CAST(:t AS jsonb) WHERE video_id = :v"
            ),
            {"t": json.dumps(chosen) if chosen is not None else None, "v": video_id},
        )
        audit.record(
            conn,
            actor=who.actor,
            action=(
                "studio.target_platforms.corrected"
                if chosen is not None
                else "studio.target_platforms.cleared"
            ),
            entity_type="studio_video",
            entity_id=video_id,
            before={"target_platforms": before},
            after={"target_platforms": chosen},
        )
    return Result(video_id=video_id, editorial_status=video.editorial_status)


def retry_studio_task(conn: Connection, task_id: UUID, *, reason: str, actor: audit.Actor) -> None:
    """Queue a held Studio task again; the web route and Telegram use the same transition."""
    now = utcnow()
    reason = _reason(reason)
    task = conn.execute(
        text(
            "SELECT hold_reason, attempts FROM studio_task t WHERE task_id = :t "  # noqa: S608 - static SQL only
            f"AND NOT {SUPERSEDED_SQL} "
            "AND status = 'hold' FOR UPDATE"
        ),
        {"t": task_id},
    ).first()
    if task is None:
        raise _refuse("Only a task on hold can be retried", "studio.task_not_retryable")
    conn.execute(
        text(
            "UPDATE studio_task SET status = 'queued', hold_reason = NULL, not_before = NULL, "
            "max_attempts = GREATEST(max_attempts, attempts + 1), updated_at = :n "
            "WHERE task_id = :t"
        ),
        {"t": task_id, "n": now},
    )
    workflow.refresh_package(conn, task_id, now)
    audit.record(
        conn,
        actor=actor,
        action="studio.task.retried",
        entity_type="studio_task",
        entity_id=task_id,
        before={"status": "hold", "hold_reason": task.hold_reason, "attempts": task.attempts},
        after={"status": "queued"},
        reason=reason,
    )


@router.post("/tasks/{task_id}/retry")
def retry_task(
    request: Request, task_id: UUID, body: RetryBody, who: CurrentOwner
) -> dict[str, str]:
    with request.app.state.engine.begin() as conn:
        # The reason is optional here: a deterministic retry needs no prose (VIDEO-02).
        retry_studio_task(
            conn,
            task_id,
            reason=_audit_reason(body.reason, "Owner retried the task"),
            actor=who.actor,
        )
    return {"task_id": str(task_id), "status": "queued"}


@router.post("/videos/{video_id}/autofix")
def autofix_video(request: Request, video_id: str, who: CurrentOwner) -> autofix.Outcome:
    """Apply every repair Studio can make by itself, then queue the held work again."""
    now = utcnow()
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        if video.editorial_status in ("approved_for_handoff", "rejected", "superseded"):
            raise _refuse("The Video is already sent or closed", "studio.documents_locked")
        return autofix.apply(conn, video, who.actor, now)


@router.post("/tasks/{task_id}/suggest")
def suggest_for_task(request: Request, task_id: UUID, who: CurrentOwner) -> suggest.Suggestion:
    """A suggested way forward for a held task: from the AI router, else a fixed default.

    Nothing changes until the owner retries the task with the suggested note, so this only reads.
    """
    with request.app.state.engine.begin() as conn:
        task = conn.execute(
            text(
                "SELECT kind, hold_reason FROM studio_task WHERE task_id = :t AND status = 'hold'"
            ),
            {"t": task_id},
        ).first()
        if task is None:
            raise _refuse("Only a task on hold can get a suggestion", "studio.task_not_retryable")
        result = suggest.suggest(
            conn,
            vault=request.app.state.vault,
            settings=request.app.state.settings,
            kind=task.kind,
            hold_reason=task.hold_reason,
        )
        audit.record(
            conn,
            actor=who.actor,
            action="studio.task.suggested",
            entity_type="studio_task",
            entity_id=task_id,
            after={
                "source": result.source,
                "model": result.model,
                "fallback_code": result.fallback_code,
            },
        )
    return result


@router.post("/tasks/{task_id}/cancel")
def cancel_task(
    request: Request, task_id: UUID, who: CurrentOwner, body: CancelBody
) -> dict[str, str]:
    now = utcnow()
    reason = _audit_reason(body.reason, "Owner cancelled the task")
    with request.app.state.engine.begin() as conn:
        moved = conn.execute(
            text(
                "UPDATE studio_task t SET status = 'cancelled', updated_at = :n "  # noqa: S608 - static SQL only
                # A claimed request without a Video can be dropped: the runner's result is refused.
                "WHERE task_id = :t AND (status IN ('queued', 'hold') "
                "OR (status = 'claimed' AND video_id IS NULL)) "
                f"AND NOT {SUPERSEDED_SQL} RETURNING 1"
            ),
            {"t": task_id, "n": now},
        ).first()
        if moved is None:
            raise _refuse(
                "Only a queued task or one on hold can be cancelled", "studio.task_not_cancellable"
            )
        audit.record(
            conn,
            actor=who.actor,
            action="studio.task.cancelled",
            entity_type="studio_task",
            entity_id=task_id,
            after={"status": "cancelled"},
            reason=reason,
        )
    return {"task_id": str(task_id), "status": "cancelled"}


class LanguageBody(BaseModel):
    language: Annotated[str, Field(max_length=35, pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")]


class FamilyVideo(BaseModel):
    video_id: str
    language: str
    editorial_status: str
    translating: bool


class LanguageList(BaseModel):
    videos: list[FamilyVideo]


class LanguageResult(BaseModel):
    video_id: str
    task_id: UUID


@router.get("/videos/{video_id}/languages")
def languages(request: Request, video_id: str, who: CurrentOwner) -> LanguageList:
    """The Videos of this Video's Family, one per language, and the languages being made."""
    with request.app.state.engine.connect() as conn:
        family = conn.execute(
            text("SELECT family_id FROM studio_video WHERE video_id = :v"), {"v": video_id}
        ).scalar_one_or_none()
        if family is None:
            raise NotFoundError("No such Studio video", code="studio.video_not_found")
        rows = conn.execute(
            text(
                "SELECT v.video_id, v.language, v.editorial_status, FALSE AS translating "
                "FROM studio_video v WHERE v.family_id = :f UNION ALL "
                "SELECT NULL, t.input->>'language', 'draft', TRUE FROM studio_task t "
                "JOIN studio_video s USING (video_id) WHERE s.family_id = :f "
                "AND t.kind = 'translate' AND t.status IN ('queued', 'claimed', 'hold') "
                "ORDER BY 2"
            ),
            {"f": family},
        ).all()
    return LanguageList(
        videos=[
            FamilyVideo(
                video_id=r.video_id or f"({r.language})",
                language=r.language,
                editorial_status=r.editorial_status,
                translating=r.translating,
            )
            for r in rows
        ]
    )


@router.post("/videos/{video_id}/languages", status_code=201)
def add_language(
    request: Request, video_id: str, body: LanguageBody, who: CurrentOwner
) -> LanguageResult:
    """Queue a translation of a finished Video into another language, as a new Video."""
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        if video.editorial_status not in ("approved", "approved_for_handoff"):
            raise _refuse("Only an approved Video can be translated", "studio.not_translatable")
        taken = conn.execute(
            text(
                "SELECT 1 FROM studio_video WHERE family_id = :f AND language = :l UNION ALL "
                "SELECT 1 FROM studio_task t JOIN studio_video s USING (video_id) "
                "WHERE s.family_id = :f AND t.kind = 'translate' AND t.input->>'language' = :l "
                "AND t.status IN ('queued', 'claimed', 'hold')"
            ),
            {"f": video.family_id, "l": body.language},
        ).first()
        if taken or body.language.split("-")[0] == video.language.split("-")[0]:
            raise _refuse("The Family already has this language", "studio.language_exists")
        task_id = conn.execute(
            text(
                "INSERT INTO studio_task (video_id, kind, input) VALUES (:v, 'translate', "
                "CAST(:i AS jsonb)) RETURNING task_id"
            ),
            {
                "v": video_id,
                "i": json.dumps({"language": body.language, "source_video_id": video_id}),
            },
        ).scalar_one()
        audit.record(
            conn,
            actor=who.actor,
            action="studio.video.translate_requested",
            entity_type="studio_video",
            entity_id=video_id,
            after={"language": body.language, "task_id": str(task_id)},
        )
    return LanguageResult(video_id=video_id, task_id=task_id)


@router.post("/videos/{video_id}/abandon")
def abandon(request: Request, video_id: str, who: CurrentOwner) -> Result:
    now = utcnow()
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        if video.editorial_status in ("rejected", "superseded"):
            raise _refuse("The Video is already sent or closed", "studio.not_abandonable")
        if video.editorial_status == "approved_for_handoff" and _handed_off(conn, video_id):
            raise _refuse(
                "The Video was already handed to a destination", "studio.already_handed_off"
            )
        _stop(conn, video_id, now)
        _set_status(conn, video_id, "rejected", now)
        cancelled = _cancel_productions(conn, video_id, who.actor)
        audit.record(
            conn,
            actor=who.actor,
            action="studio.video.abandoned",
            entity_type="studio_video",
            entity_id=video_id,
            after={"cancelled_productions": cancelled},
        )
    return Result(video_id=video_id, editorial_status="rejected")


def _cancel_productions(conn: Connection, video_id: str, who: audit.Actor) -> list[str]:
    """Cancel the engine productions of the Video's packages that are still running (a Video asked
    for changes after its send can be abandoned). A finished production is not touched; the
    automatic upload refuses it anyway, because the Video is no longer approved_for_handoff."""
    running = conn.execute(
        text(
            "SELECT i.id FROM intake_record r JOIN workflow_instance i "
            "ON i.id = r.workflow_instance_id WHERE r.package_id = :v "
            "AND i.state NOT IN ('SUCCEEDED', 'FAILED', 'CANCELLED', 'CANCEL_REQUESTED')"
        ),
        {"v": video_id},
    ).scalars()
    done = []
    for instance_id in list(running):
        control.cancel_workflow(conn, instance_id, actor=who, reason="studio.video.abandoned")
        done.append(str(instance_id))
    return done


class ScheduleConfiguration(BaseModel, extra="forbid"):
    display_name: Annotated[str, Field(min_length=1, max_length=150)] | None = None
    category: Annotated[str, Field(min_length=1, max_length=150)] | None = None
    editorial_instructions: Annotated[str, Field(min_length=1, max_length=5000)] | None = None
    destination_ids: targets.DestinationIds | None = None
    # The same with one target, as older rows and callers name it.
    destination_id: str | None = None
    visual_style: str | None = None
    specific_topic: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    timezone: str = cron.ZONE.key
    language: StudioLanguage | None = None
    target_duration_seconds: Annotated[int, Field(strict=True)] | None = None


class StudioScheduleView(BaseModel):
    configuration: ScheduleConfiguration = Field(default_factory=ScheduleConfiguration)
    archived_at: datetime | None = None
    last_result: str | None = None
    schedule_key: str
    cron: str
    preset_key: str
    mode: str
    shadow: bool
    active: bool
    next_fire_at: datetime | None
    last_fired_at: datetime | None
    # Where the schedule's next Videos stop: "publish" (automatic private upload, no approval)
    # or "ready" (the owner approves the publication). A shadow schedule never sends a Video.
    stop_at: Literal["ready", "publish"] | None
    # The verified production skill the schedule's next Videos request; null means Automatic.
    production_skill: str | None = None
    # The profile the schedule was saved from; its resolved settings are the configuration here.
    profile_key: str | None = None


class StudioScheduleList(BaseModel):
    items: list[StudioScheduleView]


def _schedule_view(row: dict[str, Any]) -> StudioScheduleView:
    stop = None if row["shadow"] else workflow.stop_at_for(mode=str(row["mode"]), shadow=False)
    shown = {**row, "configuration": targets.merged({}, row["configuration"] or {})}
    return StudioScheduleView(**shown, stop_at=stop)


@router.get("/schedules")
def list_schedules(request: Request, who: CurrentOwner) -> StudioScheduleList:
    with request.app.state.engine.connect() as conn:
        return StudioScheduleList(items=[_schedule_view(r) for r in schedule.list_schedules(conn)])


@router.post("/schedules/{key}/activate")
def activate_schedule(request: Request, key: str, who: CurrentOwner) -> StudioScheduleView:
    """Clear the shadow flag: the schedule's next automatic Video runs to the private upload."""
    with request.app.state.engine.begin() as conn:
        return _schedule_view(schedule.set_shadow(conn, key, shadow=False, actor=who.actor))


@router.post("/schedules/{key}/shadow")
def shadow_schedule(request: Request, key: str, who: CurrentOwner) -> StudioScheduleView:
    """Back to shadow: the schedule's next Videos stop at the script gate and are never sent."""
    with request.app.state.engine.begin() as conn:
        return _schedule_view(schedule.set_shadow(conn, key, shadow=True, actor=who.actor))


class ProductionSkillChoice(BaseModel):
    production_skill: str | None = None


@router.post("/schedules/{key}/production-skill")
def set_schedule_production_skill(
    request: Request, key: str, body: ProductionSkillChoice, who: CurrentOwner
) -> StudioScheduleView:
    """Choose the verified production skill the schedule's next Videos request.

    ``null`` (or "auto") goes back to Automatic. An unknown or unverified skill is refused here,
    so a fired schedule never asks for a skill the runner cannot prove it has.
    """
    with request.app.state.engine.begin() as conn:
        configuration = conn.scalar(
            text("SELECT configuration FROM studio_schedule WHERE schedule_key=:key FOR UPDATE"),
            {"key": key},
        )
        name = _schedule_skill(
            request, conn, body.production_skill, (configuration or {}).get("visual_style")
        )
        return _schedule_view(
            schedule.set_production_skill(conn, key, production_skill=name, actor=who.actor)
        )


class StudioScheduleIn(BaseModel):
    """What a schedule needs to fire: when, which preset, and how its gates behave."""

    create_only: bool = False
    configuration: ScheduleConfiguration | None = None
    cron: Annotated[str, Field(min_length=1, max_length=120)]
    preset_key: Annotated[str, Field(min_length=1, max_length=100)]
    mode: Literal["automatic", "assisted", "manual"] | None = None
    shadow: bool = True
    active: bool = True
    production_skill: str | None = None
    # The profile whose settings fill this schedule; explicit fields in this body win over it.
    profile_key: str | None = None


ScheduleKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]


def _schedule_skill(
    request: Request, conn: Connection, production_skill: str | None, style: str | None = None
) -> str | None:
    """The verified production skill a schedule may ask for, or ``None`` for Automatic."""
    name = studio_skills.selected(production_skill)
    if name is None:
        return None
    catalogue = studio_skills.catalogue(request.app.state.settings, conn)
    meta = next((item for item in catalogue if item.name == name), None)
    if meta is None or not meta.user_invocable:
        raise UnprocessableError(
            f"{name} is not an installed production skill",
            code="studio.production_skill_unknown",
        )
    if not studio_skills.selectable(meta):
        raise UnprocessableError(
            f"{name} is not verified in the runner bundle",
            code="studio.production_skill_unverified",
        )
    if conflict := studio_skills.style_conflict(meta, style):
        raise UnprocessableError(conflict, code="studio.visual_conflict")
    return name


def _validated_schedule(
    request: Request,
    conn: Connection,
    *,
    preset_key: str,
    mode: StudioMode,
    configuration: dict[str, Any],
    skill: str | None,
) -> None:
    """Refuse a schedule whose stored settings the same preflight would refuse at request time."""
    validation = StudioRequestV1(
        input_type="brief",
        input_text=configuration.get("specific_topic")
        or configuration.get("category")
        or preset_key,
        preset_key=preset_key,
        mode=mode,
        **({"language": configuration["language"]} if configuration.get("language") else {}),
        overrides=schedule.request_overrides(configuration, skill),
    )
    available = studio_availability(
        conn,
        animation_2d_enabled=app_settings.animation_2d_enabled(
            conn, request.app.state.settings.studio_animation_2d_enabled
        ),
        lease_seconds=request.app.state.execution.lease_seconds,
    )
    plan = inspect_request(
        preset_defaults(conn, validation),
        validation,
        animation_2d_available=available["animation_2d_available"],
        animation_2_5d_available=available["animation_2_5d_available"],
        three_d_available=available["three_d_available"],
        skills=studio_skills.catalogue(request.app.state.settings, conn),
    )
    if plan.blockers:
        raise UnprocessableError(" ".join(plan.blockers), code="studio.visual_conflict")


@router.put("/schedules/{key}")
def put_schedule(
    request: Request, key: ScheduleKey, body: StudioScheduleIn, who: CurrentOwner
) -> StudioScheduleView:
    """Create or replace a schedule. The same form edits one, so a change is one save.

    A ``profile_key`` fills the settings the body leaves out; the effective values are stored in
    the schedule's configuration, so a later profile edit does not change this schedule until the
    owner reapplies it.
    """
    with request.app.state.engine.begin() as conn:
        try:
            config = body.configuration
            zone = ZoneInfo(config.timezone) if config else cron.ZONE
            cron.next_after(cron.parse(body.cron), utcnow(), zone)
        except ZoneInfoNotFoundError:
            raise UnprocessableError(
                "Select an IANA timezone", code="studio.timezone_invalid"
            ) from None
        except ValueError as exc:
            raise UnprocessableError(str(exc), code="studio.cron_invalid") from None
        preset = conn.execute(
            text("SELECT 1 FROM studio_preset WHERE preset_key = :p AND active"),
            {"p": body.preset_key},
        ).first()
        if preset is None:
            raise UnprocessableError(
                "No active preset with this key", code="studio.preset_not_found"
            )
        profile = profiles.load(conn, body.profile_key) if body.profile_key else None
        if profile is not None and profile["preset_key"] != body.preset_key:
            raise UnprocessableError(
                f"Profile {profile['title']} belongs to preset {profile['preset_key']}, "
                f"not {body.preset_key}",
                code="studio.profile_preset_mismatch",
            )
        profile_config = dict(profile["configuration"] or {}) if profile else {}
        wanted_skill = (
            body.production_skill
            if body.production_skill is not None
            else profile_config.get("production_skill")
        )
        skill = _schedule_skill(request, conn, wanted_skill)
        mode = body.mode or profile_config.get("mode") or "automatic"
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:name,0))"),
            {"name": f"studio.schedule:{key}"},
        )
        existing = conn.execute(
            text(
                "SELECT configuration, archived_at FROM studio_schedule "
                "WHERE schedule_key=:k FOR UPDATE"
            ),
            {"k": key},
        ).one_or_none()
        if existing and body.create_only:
            raise ConflictError("Schedule key already exists", code="studio.schedule_exists")
        if existing and existing.archived_at is not None:
            raise ConflictError("Archived schedule", code="studio.schedule_archived")
        configuration = (
            config or ScheduleConfiguration(**(existing.configuration if existing else {}))
        ).model_dump(exclude_none=True)
        if profile:
            # Explicit fields in the body win over the profile, the profile over the old values.
            configuration = targets.merged(
                profiles.schedule_configuration(profile_config), configuration
            )
        else:
            configuration = targets.merged({}, configuration)
        _validated_schedule(
            request,
            conn,
            preset_key=body.preset_key,
            mode=mode,
            configuration=configuration,
            skill=skill,
        )
        schedule.set_schedule(
            conn,
            key=key,
            expression=body.cron,
            preset_key=body.preset_key,
            mode=mode,
            shadow=body.shadow,
            active=body.active,
            now=utcnow(),
            production_skill=skill,
            profile_key=body.profile_key,
            configuration=configuration,
            actor=who.actor,
        )
        row = next(r for r in schedule.list_schedules(conn) if r["schedule_key"] == key)
        return _schedule_view(row)


@router.post("/schedules/{key}/profile")
def reapply_schedule_profile(
    request: Request, key: ScheduleKey, who: CurrentOwner
) -> StudioScheduleView:
    """Re-read the schedule's profile: its current settings go into the configuration.

    Only an explicit click does this. Earlier Videos keep their own snapshot; the next occurrence
    fires with the new one. Timezone, display name and specific topic belong to the schedule and
    are kept.
    """
    with request.app.state.engine.begin() as conn:
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:name,0))"),
            {"name": f"studio.schedule:{key}"},
        )
        row = (
            conn.execute(
                text("SELECT * FROM studio_schedule WHERE schedule_key=:k FOR UPDATE"),
                {"k": key},
            )
            .mappings()
            .one_or_none()
        )
        if row is None or row["archived_at"] is not None:
            raise NotFoundError(
                "No current schedule with this key", code="studio.schedule_not_found"
            )
        if not row["profile_key"]:
            raise ConflictError(
                "This schedule was not saved from a profile", code="studio.schedule_no_profile"
            )
        profile = profiles.load(conn, row["profile_key"])
        if profile["preset_key"] != row["preset_key"]:
            raise UnprocessableError(
                f"Profile {profile['title']} now belongs to preset {profile['preset_key']}. "
                "Save the schedule again to change its preset.",
                code="studio.profile_preset_mismatch",
            )
        profile_config = dict(profile["configuration"] or {})
        kept = {
            name: value
            for name, value in row["configuration"].items()
            if name in ("display_name", "specific_topic", "timezone")
        }
        configuration = {**kept, **profiles.schedule_configuration(profile_config)}
        skill = _schedule_skill(request, conn, profile_config.get("production_skill"))
        mode = profile_config.get("mode") or row["mode"]
        _validated_schedule(
            request,
            conn,
            preset_key=row["preset_key"],
            mode=mode,
            configuration=configuration,
            skill=skill,
        )
        conn.execute(
            text(
                "UPDATE studio_schedule SET configuration=CAST(:c AS jsonb), "
                "production_skill=:sk, mode=:m WHERE schedule_key=:k"
            ),
            {"k": key, "c": json.dumps(configuration), "sk": skill, "m": mode},
        )
        audit.record(
            conn,
            actor=who.actor,
            action="studio.schedule.profile_applied",
            entity_type="studio_schedule",
            entity_id=key,
            before={
                "configuration": row["configuration"],
                "production_skill": row["production_skill"],
                "mode": row["mode"],
            },
            after={
                "profile_key": row["profile_key"],
                "configuration": configuration,
                "production_skill": skill,
                "mode": mode,
            },
        )
        found = next(r for r in schedule.list_schedules(conn) if r["schedule_key"] == key)
        return _schedule_view(found)


class ScheduleRun(BaseModel):
    operation_id: UUID


@router.post("/schedules/{key}/run")
def run_schedule(request: Request, key: ScheduleKey, body: ScheduleRun, who: CurrentOwner) -> UUID:
    with request.app.state.engine.begin() as conn:
        return schedule.run_now(conn, key, body.operation_id, utcnow())


@router.post("/schedules/{key}/archive")
def archive_schedule(request: Request, key: ScheduleKey, who: CurrentOwner) -> StudioScheduleView:
    with request.app.state.engine.begin() as conn:
        row = (
            conn.execute(
                text(
                    "UPDATE studio_schedule SET archived_at=coalesce(archived_at, now()), "
                    "active=false, next_fire_at=NULL WHERE schedule_key=:k RETURNING *"
                ),
                {"k": key},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise NotFoundError("No such schedule", code="studio.schedule_not_found")
        audit.record(
            conn,
            actor=who.actor,
            action="studio.schedule.archived",
            entity_type="studio_schedule",
            entity_id=key,
        )
        return _schedule_view(dict(row))


class ScheduleOccurrence(BaseModel):
    task_id: UUID
    status: str
    created_at: datetime
    request_id: UUID | None
    video_id: str | None


@router.get("/schedules/{key}/history")
def schedule_history(
    request: Request, key: ScheduleKey, who: CurrentOwner
) -> list[ScheduleOccurrence]:
    with request.app.state.engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT t.task_id, t.status, t.created_at, r.request_id, r.video_id "
                "FROM studio_task t LEFT JOIN studio_request r ON r.schedule_key=:k "
                "AND r.idempotency_key=concat('schedule:', :k, ':', t.input->>'slot') "
                "WHERE t.kind='discover' AND t.input->>'schedule_key'=:k "
                "ORDER BY t.created_at DESC, t.task_id DESC"
            ),
            {"k": key},
        )
        return [ScheduleOccurrence(**row) for row in rows.mappings()]


class ScheduleState(BaseModel):
    active: bool


@router.get("/calendar")
def studio_calendar(
    request: Request,
    who: CurrentOwner,
    upcoming_days: Annotated[int, Query(ge=1, le=90)] = 7,
    history_days: Annotated[int, Query(ge=1, le=365)] = 30,
    schedule_key: str | None = None,
    category: str | None = None,
    language: str | None = None,
    video_format: str | None = None,
    status: str | None = None,
    profile_key: str | None = None,
    from_time: Annotated[datetime | None, Query()] = None,
    to_time: Annotated[datetime | None, Query()] = None,
) -> calendar_view.StudioCalendarView:
    """Read-only calendar of schedule occurrences, actual requests and publications.

    Future occurrences come only from active schedule cron definitions. Independent
    manual requests appear at their actual creation time, never as planned work.
    """
    if (from_time is None) != (to_time is None):
        raise HTTPException(
            status_code=422, detail="from_time and to_time must be supplied together"
        )
    if from_time is not None and to_time is not None and to_time <= from_time:
        raise HTTPException(status_code=422, detail="to_time must be after from_time")
    if from_time is not None and to_time is not None and to_time - from_time > timedelta(days=365):
        raise HTTPException(status_code=422, detail="Calendar range cannot exceed 365 days")
    with request.app.state.engine.connect() as conn:
        return calendar_view.build_calendar(
            conn,
            now=utcnow(),
            upcoming_days=upcoming_days,
            history_days=history_days,
            schedule_key=schedule_key,
            category=category,
            language=language,
            video_format=video_format,
            status=status,
            profile_key=profile_key,
            from_time=from_time,
            to_time=to_time,
        )


@router.post("/schedules/{key}/state")
def schedule_state(
    request: Request, key: ScheduleKey, body: ScheduleState, who: CurrentOwner
) -> StudioScheduleView:
    with request.app.state.engine.begin() as conn:
        row = conn.execute(
            text("SELECT * FROM studio_schedule WHERE schedule_key=:k FOR UPDATE"), {"k": key}
        ).one_or_none()
        if row is None or row.archived_at:
            raise NotFoundError(
                "No current schedule with this key", code="studio.schedule_not_found"
            )
        if row.active != body.active:
            following = (
                cron.next_after(
                    cron.parse(row.cron),
                    utcnow(),
                    ZoneInfo(row.configuration.get("timezone", cron.ZONE.key)),
                )
                if body.active
                else None
            )
            row = conn.execute(
                text(
                    "UPDATE studio_schedule SET active=:a, next_fire_at=:n WHERE "
                    "schedule_key=:k RETURNING *"
                ),
                {"k": key, "a": body.active, "n": following},
            ).one()
            audit.record(
                conn,
                actor=who.actor,
                action="studio.schedule.state",
                entity_type="studio_schedule",
                entity_id=key,
                after={"active": body.active},
            )
        return _schedule_view(dict(row._mapping))
