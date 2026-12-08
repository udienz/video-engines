"""The control-plane side of a footage worker: claim hits, receive files, close the request.

Design: docs/decisions/mvp-footage-worker-on-dell.md. A request the loop has searched waits as
``searched``. A worker claims it, downloads what each hit points to, and sends every file here.
This module checks the bytes itself (type from the bytes, size, length of a clip), takes the
provenance from the saved hit and not from the worker, and writes the candidate. Every call after
the claim carries the generation of the claim, so a worker whose lease ran out changes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ve_artifacts import ArtifactStore, StorageError, StorageUnavailableError
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import (
    ConflictError,
    NotFoundError,
    UnavailableError,
    UnprocessableError,
)
from ve_orchestrator.footage import (
    CANDIDATES_PER_ITEM,
    NO_RESULT,
    SYSTEM,
    _store,
    request_state,
)
from ve_orchestrator.footage_providers import (
    DOWNLOAD_HOSTS,
    MAX_IMAGE_BYTES,
    MAX_VIDEO_BYTES,
    inspect_image,
    inspect_video,
)
from ve_persistence import audit
from ve_persistence.schema import footage_candidate, footage_request
from ve_shared.errors import VideoEnginesError

CAPABILITY = "media.footage"
MAX_REQUEST_BYTES = 256 * 1024 * 1024  # all the files of one request, as the bundle reads them
FILE_CODES = ("footage.no_result", "footage.provider_error", "footage.rate_limited")


class StaleRequestError(ConflictError):
    def __init__(self, request_id: UUID) -> None:
        super().__init__(
            "This footage request was taken back or is closed",
            code="footage.stale",
            details={"request_id": str(request_id)},
        )


def limit_for(media_type: str) -> int:
    return MAX_VIDEO_BYTES if media_type == "video" else MAX_IMAGE_BYTES


def _live(conn: Connection, request_id: UUID, generation: int) -> Any:
    """The request row, locked, when it is the one this worker claimed and still holds."""
    row = conn.execute(
        select(footage_request).where(footage_request.c.id == request_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such footage request", code="footage.not_found")
    if row.state != "downloading" or row.generation != generation:
        raise StaleRequestError(request_id)
    return row


def claim(conn: Connection, now: datetime) -> dict[str, Any] | None:
    """Take the oldest searched request. Returns what the worker needs to download, or None."""
    row = conn.execute(
        select(footage_request)
        .where(footage_request.c.state == "searched")
        .order_by(footage_request.c.updated_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).one_or_none()
    if row is None:
        return None
    generation = row.generation + 1
    conn.execute(
        update(footage_request)
        .where(footage_request.c.id == row.id)
        .values(state="downloading", claimed_at=now, generation=generation)
    )
    items = [
        {
            "id": item_id,
            "media_type": spec["media_type"],
            "orientation": spec["orientation"],
            "min_seconds": spec["min_seconds"],
            "max_seconds": spec["max_seconds"],
            "max_bytes": limit_for(spec["media_type"]),
            "hits": spec["hits"],
        }
        for item_id, spec in row.hits["items"].items()
    ]
    used = {hit["provider"] for item in items for hit in item["hits"]}
    return {
        "request_id": str(row.id),
        "generation": generation,
        "download_hosts": {
            p: sorted(DOWNLOAD_HOSTS[p]) for p in sorted(used) if p in DOWNLOAD_HOSTS
        },
        "items": items,
    }


def heartbeat(conn: Connection, request_id: UUID, generation: int, now: datetime) -> None:
    _live(conn, request_id, generation)
    conn.execute(
        update(footage_request).where(footage_request.c.id == request_id).values(claimed_at=now)
    )


@dataclass(frozen=True)
class Received:
    sha256: str
    rank: int
    size_bytes: int
    duplicate: bool


def _spec(row: Any, item_id: str, hit_index: int) -> tuple[dict[str, Any], dict[str, Any]]:
    spec = row.hits["items"].get(item_id)
    if spec is None or not 0 <= hit_index < len(spec["hits"]):
        raise NotFoundError("No such hit in this request", code="footage.hit_not_found")
    return spec, spec["hits"][hit_index]


def check(conn: Connection, request_id: UUID, generation: int, item_id: str, hit_index: int) -> str:
    """Before the first byte: the claim is live and the hit exists. Returns its media type."""
    spec, _ = _spec(_live(conn, request_id, generation), item_id, hit_index)
    media_type: str = spec["media_type"]
    return media_type


def receive(
    engine: Engine,
    store: ArtifactStore,
    settings: StorageSettings,
    request_id: UUID,
    generation: int,
    item_id: str,
    hit_index: int,
    data: bytes,
) -> Received:
    """Check one downloaded file and keep it as the next candidate of its item."""
    with engine.connect() as conn:
        row = _live(conn, request_id, generation)
        spec, hit = _spec(row, item_id, hit_index)
        taken = conn.execute(
            select(
                footage_candidate.c.item_id,
                footage_candidate.c.sha256,
                footage_candidate.c.size_bytes,
            ).where(footage_candidate.c.request_id == request_id)
        ).all()
    media_type = spec["media_type"]
    if len(data) > limit_for(media_type):
        raise UnprocessableError("The file is above the limit", code="footage.file_too_large")
    if sum(t.size_bytes for t in taken) + len(data) > MAX_REQUEST_BYTES:
        raise UnprocessableError("The request holds too much", code="footage.request_too_large")
    if media_type == "video":
        clip = inspect_video(data)
        if clip is None or not spec["min_seconds"] <= clip.duration <= spec["max_seconds"]:
            raise UnprocessableError("Not a clip of the asked length", code="footage.file_refused")
        mime_type, width, height, duration = "video/mp4", clip.width, clip.height, clip.duration
    else:
        image = inspect_image(data)
        if image is None:
            raise UnprocessableError("Not a PNG or JPEG picture", code="footage.file_refused")
        mime_type, width, height, duration = image.mime_type, image.width, image.height, None
    mine = [t for t in taken if t.item_id == item_id]
    if len(mine) >= CANDIDATES_PER_ITEM:
        raise UnprocessableError("The item holds enough candidates", code="footage.item_full")
    try:
        asset = _store(engine, store, settings, data, mime_type, media_type)
    except (StorageUnavailableError, UnavailableError):
        raise
    except (StorageError, VideoEnginesError):
        raise UnprocessableError("The file was not stored", code="footage.file_refused") from None
    if any(t.sha256 == asset.sha256 for t in mine):
        return Received(asset.sha256, 0, asset.size_bytes, True)
    rank = len(mine) + 1
    with engine.begin() as conn:
        _live(conn, request_id, generation)  # a fence that came meanwhile wins
        conn.execute(
            pg_insert(footage_candidate)
            .values(
                request_id=request_id,
                item_id=item_id,
                rank=rank,
                artifact_id=asset.artifact_id,
                sha256=asset.sha256,
                provider=hit["provider"],
                source_url=hit["page_url"],
                author=hit["author"],
                license=hit["license"],
                mime_type=mime_type,
                width=width,
                height=height,
                size_bytes=asset.size_bytes,
                duration_seconds=duration,
            )
            .on_conflict_do_nothing(index_elements=["request_id", "item_id", "rank"])
        )
    return Received(asset.sha256, rank, asset.size_bytes, False)


def report_item(
    conn: Connection,
    request_id: UUID,
    generation: int,
    item_id: str,
    error_code: str | None,
    error_message: str | None,
) -> None:
    """The worker is done with an item. A code says why it found nothing."""
    row = _live(conn, request_id, generation)
    if item_id not in row.hits["items"]:
        raise NotFoundError("No such item in this request", code="footage.item_not_found")
    if error_code is not None and error_code not in FILE_CODES:
        raise UnprocessableError("Unknown failure code", code="footage.code_invalid")
    reported = dict(row.hits.get("reported", {}))
    reported[item_id] = {"code": error_code, "message": (error_message or "")[:500]}
    conn.execute(
        update(footage_request)
        .where(footage_request.c.id == request_id)
        .values(hits={**row.hits, "reported": reported})
    )


def complete(conn: Connection, request_id: UUID, generation: int, now: datetime) -> str:
    """Close the request. Every item the worker was given must have been reported."""
    row = _live(conn, request_id, generation)
    wanted = row.hits["items"]
    reported = row.hits.get("reported", {})
    missing = sorted(set(wanted) - set(reported))
    if missing:
        raise UnprocessableError(
            "Items not reported yet", code="footage.items_missing", details={"items": missing}
        )
    counts: dict[str, int] = dict(
        conn.execute(
            select(footage_candidate.c.item_id, func.count())
            .where(footage_candidate.c.request_id == request_id)
            .group_by(footage_candidate.c.item_id)
        ).all()
    )
    done: dict[str, dict[str, Any]] = {}
    for item_id in wanted:
        if counts.get(item_id):
            done[item_id] = {"id": item_id, "state": "found"}
        else:
            note = reported[item_id]
            done[item_id] = {
                "id": item_id,
                "state": "failed",
                "error": {
                    "code": note["code"] or NO_RESULT,
                    "message": note["message"] or "No result for the queries",
                },
            }
    failed = {i["id"]: i for i in row.hits["failed"]}
    items = [failed.get(i["id"]) or done[i["id"]] for i in row.request["items"]]
    state = request_state(items)
    conn.execute(
        update(footage_request)
        .where(footage_request.c.id == request_id)
        .values(state=state, items=items, hits=None, updated_at=now)
    )
    states = [i["state"] for i in items]
    audit.record(
        conn,
        actor=SYSTEM,
        action="footage.completed",
        entity_type="footage_request",
        entity_id=request_id,
        after={
            "state": state,
            "found": states.count("found"),
            "failed": states.count("failed"),
            "codes": sorted({i["error"]["code"] for i in items if "error" in i}),
        },
    )
    return state
