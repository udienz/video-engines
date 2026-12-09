"""The owner's read-only view of the inventory: a list and one item with its timeline.

Both routes need the owner session and write nothing. Producers write through
``POST /v1/inventory`` (``ve_api.inventory``).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request
from pydantic import BaseModel

from ve_api import inventory_query
from ve_api.inventory_query import ItemPage, ItemRow, TimelineEvent
from ve_api.owner_auth import CurrentOwner
from ve_orchestrator.errors import NotFoundError

router = APIRouter(prefix="/v1/owner/inventory", tags=["owner-inventory"])

EditorialFilter = Literal["draft", "not_ready", "ready", "rejected", "cancelled", "none"]
EngineFilter = Literal[
    "accepted", "in_progress", "awaiting_approval", "hold", "done", "failed", "cancelled", "none"
]
ProducerFilter = Literal["video_editorial", "git_repository", "engine"]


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
    q: Annotated[str | None, Query(max_length=200)] = None,
    before: Annotated[str | None, Query(max_length=500)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ItemPage:
    """Every package the engine or a producer knows, newest first, in cursor pages."""
    with request.app.state.engine.connect() as conn:
        return inventory_query.list_items(
            conn,
            editorial_status=editorial_status,
            engine_status=engine_status,
            producer=producer,
            q=q,
            before=before,
            limit=limit,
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
