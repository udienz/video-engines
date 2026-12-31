"""Owner routes for bounded acquisition (Wave F, F01).

The acquisition is a visual asset job, so this module only creates one, reads it, and applies the
same pause/resume/cancel/retry the work queue already offers. No model call happens here; the
coordinator runs the steps. The model is never granted an approval or publication route.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Header, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from ve_api.owner_auth import CurrentOwner
from ve_api.visual_assets import acquisition, adaptation, discovery, jobs
from ve_api.visual_assets.settings import effective
from ve_orchestrator.errors import NotFoundError

router = APIRouter(prefix="/v1/owner/visual-assets/acquisitions", tags=["visual-assets-acquire"])

MAX_PAGE = 100
DEFAULT_PAGE = 25


class AcquireView(BaseModel):
    id: UUID
    status: str
    reason: str | None = None
    attempts: int
    generation: int
    url: str
    brief: str
    step: str | None = None
    steps: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, Any] = Field(default_factory=dict)
    limits: dict[str, Any] = Field(default_factory=dict)
    usage: list[dict[str, Any]] = Field(default_factory=list)
    discovery: dict[str, Any] | None = None
    provenance: dict[str, Any] | None = None
    candidate: dict[str, Any] | None = None
    proposal: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    skill: dict[str, Any] | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    allowed_actions: list[str] = Field(default_factory=list)


class AcquirePage(BaseModel):
    items: list[AcquireView]


class AcquireOptions(BaseModel):
    """The plan contract the Acquire page renders: bounds, defaults and declared style keys."""

    limits: dict[str, Any]
    bounds: dict[str, dict[str, Any]]
    steps: list[str]
    style_parameters: dict[str, Any]
    licenses: list[dict[str, Any]]


class AcquireEvent(BaseModel):
    action: str
    reason: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    at: datetime
    actor: str


def _view(request: Request, job_id: UUID) -> AcquireView:
    with request.app.state.engine.connect() as conn:
        row = acquisition.acquisition_view(conn, job_id)
    return AcquireView(**row, allowed_actions=jobs.allowed_actions(str(row["status"])))


@router.post("", response_model=AcquireView, status_code=202)
def create_acquisition(
    request: Request,
    who: CurrentOwner,
    body: acquisition.AcquireCreate,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=128)] = None,
) -> AcquireView:
    """Queue one acquisition; the same key and request returns the same job."""
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        job_id, _ = acquisition.create_acquisition(
            conn,
            body=body,
            client_key=idempotency_key,
            actor=who.actor,
            now=now,
            settings=effective(conn, request.app.state.visual),
        )
    return _view(request, job_id)


@router.get("", response_model=AcquirePage)
def list_acquisitions(
    request: Request,
    _: CurrentOwner,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = DEFAULT_PAGE,
) -> AcquirePage:
    with request.app.state.engine.connect() as conn:
        ids = [
            row.id
            for row in conn.execute(
                text(
                    "SELECT id FROM visual_asset_job WHERE kind = 'acquire' "
                    "ORDER BY created_at DESC LIMIT :limit"
                ),
                {"limit": limit},
            )
        ]
    return AcquirePage(items=[_view(request, job_id) for job_id in ids])


@router.get("/options", response_model=AcquireOptions)
def acquisition_options(request: Request, _: CurrentOwner) -> AcquireOptions:
    """Server-authoritative defaults and bounds; the page never hardcodes a limit."""
    with request.app.state.engine.connect() as conn:
        defaults = acquisition.limits_from_settings(effective(conn, request.app.state.visual))
    bounds: dict[str, dict[str, Any]] = {}
    for name, field in acquisition.AcquireLimits.model_fields.items():
        limits_for_field = {
            "min": next((item.ge for item in field.metadata if hasattr(item, "ge")), None),
            "max": next((item.le for item in field.metadata if hasattr(item, "le")), None),
        }
        bounds[name] = limits_for_field
    return AcquireOptions(
        limits=defaults.model_dump(),
        bounds=bounds,
        steps=list(acquisition.STEPS),
        style_parameters=adaptation.STYLE_PARAMETERS,
        licenses=[
            {
                "id": identifier,
                "url": spec["url"],
                "commercial_use": spec["commercial_use"],
                "derivative_allowed": spec["derivative_allowed"],
                "redistribution": spec["redistribution"],
                "reusable": discovery.reuse_verdict(identifier)[0],
                # Without a written form, only an adapter that checked the source may assign it.
                "selectable": bool(spec["ids"]),
            }
            for identifier, spec in discovery.LICENSES.items()
        ],
    )


@router.get("/{job_id}", response_model=AcquireView)
def read_acquisition(request: Request, job_id: UUID, _: CurrentOwner) -> AcquireView:
    return _view(request, job_id)


@router.get("/{job_id}/events", response_model=list[AcquireEvent])
def acquisition_events(request: Request, job_id: UUID, _: CurrentOwner) -> list[AcquireEvent]:
    with request.app.state.engine.connect() as conn:
        try:
            acquisition.acquisition_view(conn, job_id)
        except NotFoundError:
            raise
        return [AcquireEvent(**event) for event in jobs.job_events(conn, job_id)]


def _act(
    request: Request, job_id: UUID, who: Any, action: str, reason: str | None = None
) -> AcquireView:
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        getattr(jobs, action)(
            conn,
            job_id=job_id,
            actor=who.actor,
            now=now,
            **({"reason": reason} if action == "cancel" else {}),
        )
    return _view(request, job_id)


@router.post("/{job_id}/pause", response_model=AcquireView)
def pause_acquisition(request: Request, job_id: UUID, who: CurrentOwner) -> AcquireView:
    return _act(request, job_id, who, "pause")


@router.post("/{job_id}/resume", response_model=AcquireView)
def resume_acquisition(request: Request, job_id: UUID, who: CurrentOwner) -> AcquireView:
    return _act(request, job_id, who, "resume")


@router.post("/{job_id}/cancel", response_model=AcquireView)
def cancel_acquisition(
    request: Request,
    job_id: UUID,
    who: CurrentOwner,
    body: Annotated[dict[str, Any] | None, Body()] = None,
) -> AcquireView:
    reason = (body or {}).get("reason")
    return _act(request, job_id, who, "cancel", reason if isinstance(reason, str) else None)


@router.post("/{job_id}/retry", response_model=AcquireView)
def retry_acquisition(request: Request, job_id: UUID, who: CurrentOwner) -> AcquireView:
    return _act(request, job_id, who, "retry")
