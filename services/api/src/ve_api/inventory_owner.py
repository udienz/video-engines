"""The owner's read-only view of the inventory: a list and one item with its timeline.

Both routes need the owner session and write nothing. Producers write through
``POST /v1/inventory`` (``ve_api.inventory``).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request
from pydantic import BaseModel

from ve_api import inventory_query, inventory_videos
from ve_api.inventory_query import ItemPage, ItemRow, TimelineEvent
from ve_api.inventory_videos import VideoDetail, VideoPage
from ve_api.owner_auth import CurrentOwner
from ve_orchestrator.errors import NotFoundError

router = APIRouter(prefix="/v1/owner/inventory", tags=["owner-inventory"])

EditorialFilter = Literal[
    "draft",
    "in_research",
    "in_review",
    "revision_required",
    "approved",
    "approved_for_handoff",
    "on_hold",
    "rejected",
    "superseded",
    "none",
]
ArtifactFilter = Literal["topic", "research", "concept", "treatment", "deliverable", "handoff"]
EngineFilter = Literal[
    "accepted", "in_progress", "awaiting_approval", "hold", "done", "failed", "cancelled", "none"
]
ProducerFilter = Literal["video_editorial", "git_repository", "studio", "engine"]
PosisiFilter = Literal[
    "terbit",
    "di_engine",
    "siap_ke_engine",
    "belum_direview",
    "ditunda",
    "disetujui",
    "baru_dimulai",
    "hanya_di_git",
    "belum_dilaporkan",
]


class ItemDetail(BaseModel):
    item: ItemRow
    timeline: list[TimelineEvent]
    editorial_authority: Literal["video_editorial"]


@router.get("")
def list_inventory(
    request: Request,
    who: CurrentOwner,
    editorial_status: Annotated[EditorialFilter | None, Query()] = None,
    engine_status: Annotated[EngineFilter | None, Query()] = None,
    producer: Annotated[ProducerFilter | None, Query()] = None,
    artifact_type: Annotated[ArtifactFilter | None, Query()] = None,
    topic_id: Annotated[str | None, Query(max_length=200)] = None,
    posisi: Annotated[PosisiFilter | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    sort: Annotated[Literal["package", "title", "editorial", "updated"] | None, Query()] = None,
    order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> ItemPage:
    """Every package the engine or a producer knows, newest first, in numbered pages."""
    with request.app.state.engine.connect() as conn:
        return inventory_query.list_items(
            conn,
            editorial_status=editorial_status,
            engine_status=engine_status,
            producer=producer,
            artifact_type=artifact_type,
            topic_id=topic_id,
            posisi_filter=posisi,
            q=q,
            page=page,
            page_size=page_size,
            sort=sort,
            descending=order == "desc",
        )


@router.get("/{package_id}/{revision}")
def inventory_item(
    request: Request,
    who: CurrentOwner,
    package_id: Annotated[str, Path(max_length=200)],
    revision: Annotated[str, Path(max_length=200)],
) -> ItemDetail:
    """One item with its timeline. Video Editorial is the authority on its editorial status."""
    with request.app.state.engine.connect() as conn:
        item = inventory_query.get_item(conn, package_id, revision)
        if item is None:
            raise NotFoundError("No such package revision", code="inventory.not_found")
        return ItemDetail(
            item=item,
            timeline=inventory_query.timeline(conn, package_id, revision),
            editorial_authority="video_editorial",
        )


videos_router = APIRouter(prefix="/v1/owner/videos", tags=["owner-inventory"])


@videos_router.get("")
def list_videos(
    request: Request,
    who: CurrentOwner,
    topic_id: Annotated[str | None, Query(max_length=200)] = None,
    series_id: Annotated[str | None, Query(max_length=200)] = None,
    family_id: Annotated[str | None, Query(max_length=200)] = None,
    lang: Annotated[str | None, Query(max_length=20)] = None,
    format: Annotated[Literal["short", "long"] | None, Query()] = None,
    final: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 100,
    sort: Annotated[Literal["video", "title", "updated", "packages"] | None, Query()] = None,
    order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> VideoPage:
    """Every Video, one row each: Topic, Series, Episode order unless ``sort`` asks."""
    with request.app.state.engine.connect() as conn:
        return inventory_videos.list_videos(
            conn,
            topic_id=topic_id,
            series_id=series_id,
            family_id=family_id,
            lang=lang,
            format=format,
            final=final,
            page=page,
            page_size=page_size,
            sort=sort,
            descending=order == "desc",
        )


@videos_router.get("/{video_id}")
def inventory_video(
    request: Request, who: CurrentOwner, video_id: Annotated[str, Path(max_length=200)]
) -> VideoDetail:
    """One Video: its revisions and the timeline of every artifact that belongs to it."""
    with request.app.state.engine.connect() as conn:
        found = inventory_videos.get_video(conn, video_id)
        if found is None:
            raise NotFoundError("No such video", code="inventory.video_not_found")
        return found
