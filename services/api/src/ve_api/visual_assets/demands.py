"""The Demand Inbox: what a Video needs, what waits for the owner, and the actions that unblock it.

A demand is created by the resolver, never by a person. The owner fulfils it by attaching an
uploaded asset version, approving one of the candidates, or cancelling it with a reason. Approval
goes through the same path as an automatic match: the demand is satisfied, every linked
requirement is re-resolved, and a Video whose gate is automatic continues to packaging.

Everything here is under ``/v1/owner/visual-assets``, so the owner session, the origin check and
the CSRF token come from ``CurrentOwner`` as they do for the registry.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from ve_api.owner_auth import CurrentOwner
from ve_api.studio import visuals
from ve_orchestrator.errors import NotFoundError
from ve_persistence import audit

router = APIRouter(prefix="/v1/owner/visual-assets", tags=["visual-demands"])

MAX_PAGE = 100


class DemandCandidate(BaseModel):
    id: UUID
    asset_id: UUID
    asset_slug: str | None
    version_id: UUID
    version: int | None
    status: str
    note: str | None
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime


class DemandLink(BaseModel):
    video_id: str
    video_revision: int
    requirement_key: str
    scene_ids: list[str]
    required: bool
    resolution: str
    resolution_reason: str | None
    editorial_status: str


class DemandSummary(BaseModel):
    id: UUID
    concept: str
    category: str
    projection: str
    style: str | None
    features: list[str]
    actions: list[str]
    factuality: str
    preferred_formats: list[str]
    state: str
    priority: int
    waiting_reason: str | None
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None
    videos: int
    required_videos: int
    candidates: int


class DemandPage(BaseModel):
    items: list[DemandSummary]
    total: int


class DemandDetail(DemandSummary):
    satisfied_asset_id: UUID | None
    satisfied_version_id: UUID | None
    links: list[DemandLink]
    candidate_rows: list[DemandCandidate]
    next_action: str
    # The search or the generation ended without a model and may be started again (reopen).
    can_retry: bool


class CandidateInput(BaseModel):
    version_id: UUID
    note: Annotated[str | None, Field(default=None, max_length=2000)] = None


class SatisfyInput(BaseModel):
    version_id: UUID
    note: Annotated[str | None, Field(default=None, max_length=2000)] = None


class DecisionInput(BaseModel):
    decision: Literal["approved", "rejected", "quarantined"]
    reason: Annotated[str, Field(min_length=1, max_length=2000)]


class StateInput(BaseModel):
    reason: Annotated[str, Field(min_length=1, max_length=2000)]


class CompatibleVersion(BaseModel):
    """An approved version the owner may attach, and why it cannot serve when it cannot."""

    version_id: UUID
    asset_id: UUID
    asset_slug: str
    asset_name: str
    version: int
    format: str
    sha256: str
    compatible: bool
    reason: str | None


class RequirementView(BaseModel):
    requirement_key: str
    concept: str
    category: str
    scene_ids: list[str]
    required: bool
    resolution: str
    resolution_reason: str | None
    demand_id: UUID | None
    version_id: UUID | None
    source: str
    demand_state: str | None = None
    # Where the search or the generation of the model stands, or why it ended without one.
    demand_reason: str | None = None


class SceneModel(BaseModel):
    """One scene with a model, or with a choreography, as the last package built it."""

    scene_id: str
    shown: bool
    reason: str | None


class VideoVisuals(BaseModel):
    video_id: str
    video_revision: int
    ready: bool
    blocked: list[dict[str, Any]]
    requirements: list[RequirementView]
    scene_models: list[SceneModel] = []
    scene_moves: list[SceneModel] = []
    bindings: list[dict[str, Any]]


_SUMMARY = (
    "SELECT d.*, "
    "(SELECT count(*) FROM visual_requirement r WHERE r.demand_id = d.id) AS videos, "
    "(SELECT count(*) FROM visual_requirement r WHERE r.demand_id = d.id AND r.required) "
    "AS required_videos, "
    "(SELECT count(*) FROM visual_demand_candidate c WHERE c.demand_id = d.id "
    "AND c.status = 'proposed') AS candidates "
    "FROM visual_demand d"
)


_SORT = {
    "concept": "lower(d.concept)",
    "state": "d.state",
    "priority": "d.priority",
    "videos": "videos",
    "candidates": "candidates",
    "updated": "d.updated_at",
}


def _summary(row: Any) -> DemandSummary:
    return DemandSummary(
        id=row.id,
        concept=row.concept,
        category=row.category,
        projection=row.projection,
        style=row.style,
        features=list(row.features or []),
        actions=list(row.actions or []),
        factuality=row.factuality,
        preferred_formats=list(row.preferred_formats or []),
        state=row.state,
        priority=row.priority,
        waiting_reason=row.waiting_reason,
        created_at=row.created_at,
        updated_at=row.updated_at,
        closed_at=row.closed_at,
        videos=row.videos,
        required_videos=row.required_videos,
        candidates=row.candidates,
    )


def _next_action(state: str, candidates: int) -> str:
    if state == "open":
        return (
            "Nothing while the search runs; attach a compatible asset to answer it yourself"
            if not candidates
            else "Review the attached candidate"
        )
    if state == "paused":
        return "Reopen the demand when an asset is available"
    if state == "satisfied":
        return "Nothing; the linked Videos continue"
    return "Nothing; the demand was cancelled"


def _candidates(conn: Connection, demand_id: UUID) -> list[DemandCandidate]:
    rows = conn.execute(
        text(
            "SELECT c.*, a.slug AS asset_slug, v.version FROM visual_demand_candidate c "
            "JOIN visual_asset a ON a.id = c.asset_id "
            "JOIN visual_asset_version v ON v.id = c.version_id "
            "WHERE c.demand_id = :d ORDER BY c.created_at DESC"
        ),
        {"d": demand_id},
    ).all()
    return [
        DemandCandidate(
            id=row.id,
            asset_id=row.asset_id,
            asset_slug=row.asset_slug,
            version_id=row.version_id,
            version=row.version,
            status=row.status,
            note=row.note,
            decided_by=row.decided_by,
            decided_at=row.decided_at,
            created_at=row.created_at,
        )
        for row in rows
    ]


def _links(conn: Connection, demand_id: UUID) -> list[DemandLink]:
    return [
        DemandLink(
            video_id=row.video_id,
            video_revision=row.video_revision,
            requirement_key=row.requirement_key,
            scene_ids=list(row.scene_ids or []),
            required=row.required,
            resolution=row.resolution,
            resolution_reason=row.resolution_reason,
            editorial_status=row.editorial_status,
        )
        for row in visuals.links_of(conn, demand_id)
    ]


def _detail(conn: Connection, demand_id: UUID) -> DemandDetail:
    row = conn.execute(text(f"{_SUMMARY} WHERE d.id = :id"), {"id": demand_id}).one_or_none()
    if row is None:
        raise NotFoundError("No such demand", code="visual.demand_not_found")
    summary = _summary(row)
    can_retry = row.state == "open" and row.waiting_reason in visuals.RETRY_REASONS
    return DemandDetail(
        **summary.model_dump(),
        satisfied_asset_id=row.satisfied_asset_id,
        satisfied_version_id=row.satisfied_version_id,
        links=_links(conn, demand_id),
        candidate_rows=_candidates(conn, demand_id),
        next_action=_next_action(row.state, row.candidates),
        can_retry=can_retry,
    )


@router.get("/demands", response_model=DemandPage)
def list_demands(
    request: Request,
    _: CurrentOwner,
    q: Annotated[str | None, Query(max_length=200)] = None,
    state: Annotated[str | None, Query(pattern="^(open|paused|satisfied|cancelled)$")] = None,
    category: Annotated[str | None, Query(max_length=64)] = None,
    min_priority: Annotated[int | None, Query(ge=0, le=100)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 50,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    sort: Literal["concept", "state", "priority", "videos", "candidates", "updated"] | None = None,
    order: Literal["asc", "desc"] = "desc",
) -> DemandPage:
    where = ["TRUE"]
    params: dict[str, Any] = {"limit": limit, "offset": (page - 1) * limit}
    if state:
        where.append("d.state = :state")
        params["state"] = state
    if category:
        where.append("lower(d.category) = lower(:category)")
        params["category"] = category
    if min_priority is not None:
        where.append("d.priority >= :priority")
        params["priority"] = min_priority
    if q:
        where.append("(d.concept ILIKE :q OR d.style ILIKE :q OR d.category ILIKE :q)")
        params["q"] = f"%{q}%"
    clause = " AND ".join(where)
    # Both parts come from fixed sets; without a choice the open demands come first.
    by = (
        f"{_SORT[sort]} {order.upper()}"
        if sort
        else "(d.state = 'open') DESC, d.priority DESC, d.created_at DESC"
    )
    with request.app.state.engine.connect() as conn:
        rows = conn.execute(
            text(f"{_SUMMARY} WHERE {clause} ORDER BY {by}, d.id LIMIT :limit OFFSET :offset"),
            params,
        ).all()
        total = conn.execute(
            text(f"SELECT count(*) FROM visual_demand d WHERE {clause}"),  # noqa: S608
            {k: v for k, v in params.items() if k not in ("limit", "offset")},
        ).scalar_one()
    return DemandPage(items=[_summary(row) for row in rows], total=int(total))


@router.get("/demands/{demand_id}", response_model=DemandDetail)
def demand_detail(request: Request, demand_id: UUID, _: CurrentOwner) -> DemandDetail:
    with request.app.state.engine.connect() as conn:
        return _detail(conn, demand_id)


@router.get("/demands/{demand_id}/manifest", response_model=None)
def demand_manifest(request: Request, demand_id: UUID, _: CurrentOwner) -> dict[str, Any]:
    """What a person or a worker needs to produce the asset, as one portable document."""
    with request.app.state.engine.connect() as conn:
        detail = _detail(conn, demand_id)
    return {
        "schema_version": 1,
        "demand_id": str(detail.id),
        "concept": detail.concept,
        "category": detail.category,
        "projection": detail.projection,
        "style": detail.style,
        "features": detail.features,
        "actions": detail.actions,
        "factuality": detail.factuality,
        "preferred_formats": detail.preferred_formats,
        "state": detail.state,
        "priority": detail.priority,
        "waiting_reason": detail.waiting_reason,
        "scenes": [
            {
                "video_id": link.video_id,
                "video_revision": link.video_revision,
                "requirement_key": link.requirement_key,
                "scene_ids": link.scene_ids,
            }
            for link in detail.links
        ],
    }


@router.get("/demands/{demand_id}/compatible", response_model=list[CompatibleVersion])
def compatible_versions(
    request: Request, demand_id: UUID, _: CurrentOwner
) -> list[CompatibleVersion]:
    """The approved versions of this demand's category, each with its compatibility verdict."""
    with request.app.state.engine.connect() as conn:
        row = visuals.demand(conn, demand_id)
        spec = visuals.spec_of(row)
        found = visuals.compatible_versions(conn, spec)
    return [
        CompatibleVersion(
            version_id=version.version_id,
            asset_id=version.asset_id,
            asset_slug=version.slug,
            asset_name=version.name,
            version=version.version,
            format=version.format,
            sha256=version.sha256,
            compatible=reason is None,
            reason=reason,
        )
        for version, reason in found
    ]


@router.post("/demands/{demand_id}/candidates", response_model=DemandDetail, status_code=201)
def attach_candidate(
    request: Request, demand_id: UUID, body: CandidateInput, who: CurrentOwner
) -> DemandDetail:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        visuals.attach_candidate(conn, demand_id, body.version_id, who.actor, now, body.note)
        return _detail(conn, demand_id)


@router.post("/demands/candidates/{candidate_id}/decision", response_model=DemandDetail)
def decide_candidate(
    request: Request, candidate_id: UUID, body: DecisionInput, who: CurrentOwner
) -> DemandDetail:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        row = conn.execute(
            text("SELECT demand_id FROM visual_demand_candidate WHERE id = :id"),
            {"id": candidate_id},
        ).one_or_none()
        if row is None:
            raise NotFoundError("No such candidate", code="visual.candidate_not_found")
        visuals.decide_candidate(conn, candidate_id, body.decision, who.actor, now, body.reason)
        return _detail(conn, row.demand_id)


@router.post("/demands/{demand_id}/satisfy", response_model=DemandDetail)
def satisfy_demand(
    request: Request, demand_id: UUID, body: SatisfyInput, who: CurrentOwner
) -> DemandDetail:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        visuals.satisfy(conn, demand_id, body.version_id, who.actor, now, body.note)
        return _detail(conn, demand_id)


@router.post("/demands/{demand_id}/pause", response_model=DemandDetail)
def pause_demand(
    request: Request, demand_id: UUID, body: StateInput, who: CurrentOwner
) -> DemandDetail:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        visuals.set_state(conn, demand_id, "paused", who.actor, now, body.reason)
        return _detail(conn, demand_id)


@router.post("/demands/{demand_id}/reopen", response_model=DemandDetail)
def reopen_demand(
    request: Request, demand_id: UUID, body: StateInput, who: CurrentOwner
) -> DemandDetail:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        visuals.set_state(conn, demand_id, "open", who.actor, now, body.reason)
        return _detail(conn, demand_id)


@router.post("/demands/{demand_id}/cancel", response_model=DemandDetail)
def cancel_demand(
    request: Request, demand_id: UUID, body: StateInput, who: CurrentOwner
) -> DemandDetail:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        visuals.set_state(conn, demand_id, "cancelled", who.actor, now, body.reason)
        return _detail(conn, demand_id)


@router.post("/demands/{demand_id}/priority", response_model=DemandDetail)
def set_priority(
    request: Request,
    demand_id: UUID,
    priority: Annotated[int, Query(ge=0, le=100)],
    who: CurrentOwner,
) -> DemandDetail:
    with request.app.state.engine.begin() as conn:
        visuals.demand(conn, demand_id)
        conn.execute(
            text("UPDATE visual_demand SET priority = :p, updated_at = now() WHERE id = :id"),
            {"p": priority, "id": demand_id},
        )
        audit.record(
            conn,
            actor=who.actor,
            action="studio.visual.demand_priority",
            entity_type="visual_demand",
            entity_id=str(demand_id),
            after={"priority": priority},
        )
        return _detail(conn, demand_id)


@router.get("/videos/{video_id}/visual-requirements", response_model=VideoVisuals)
def video_visuals(request: Request, video_id: str, _: CurrentOwner) -> VideoVisuals:
    with request.app.state.engine.connect() as conn:
        revision = conn.execute(
            text("SELECT video_revision FROM studio_video WHERE video_id = :v"), {"v": video_id}
        ).scalar_one_or_none()
        if revision is None:
            raise NotFoundError("No such Video", code="studio.video_not_found")
        rows = conn.execute(
            text(
                "SELECT r.requirement_key, r.concept, r.category, r.scene_ids, r.required, "
                "r.resolution, r.resolution_reason, r.demand_id, r.resolved_version_id, r.source, "
                "d.state AS demand_state, d.waiting_reason AS demand_reason "
                "FROM visual_requirement r LEFT JOIN visual_demand d ON d.id = r.demand_id "
                "WHERE r.video_id = :v AND r.video_revision = :r ORDER BY r.requirement_key"
            ),
            {"v": video_id, "r": revision},
        ).all()
        built = conn.execute(
            text(
                "SELECT report->'models' AS models, report->'moving' AS moving "
                "FROM studio_gate WHERE video_id = :v AND video_revision = :r "
                "AND gate = 'pre_handoff'"
            ),
            {"v": video_id, "r": revision},
        ).one_or_none()
        ready, blocked = visuals.gate(conn, video_id, revision)
        bindings = visuals.material(visuals.bindings(conn, video_id, revision))
    return VideoVisuals(
        video_id=video_id,
        video_revision=revision,
        ready=ready,
        blocked=blocked,
        scene_models=[SceneModel(**item) for item in (built.models if built else None) or []],
        scene_moves=[SceneModel(**item) for item in (built.moving if built else None) or []],
        requirements=[
            RequirementView(
                requirement_key=row.requirement_key,
                concept=row.concept,
                category=row.category,
                scene_ids=list(row.scene_ids or []),
                required=row.required,
                resolution=row.resolution,
                resolution_reason=row.resolution_reason,
                demand_id=row.demand_id,
                version_id=row.resolved_version_id,
                source=row.source,
                demand_state=row.demand_state,
                demand_reason=row.demand_reason,
            )
            for row in rows
        ],
        bindings=bindings,
    )
