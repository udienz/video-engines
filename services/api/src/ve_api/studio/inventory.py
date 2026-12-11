"""Tell the inventory where a Studio Video stands. Studio writes it in the caller's transaction as
the producer ``studio`` (same authority as ``video_editorial``). Without a producer credential it
does nothing: the inventory is a read-only register and never blocks production."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Connection, text

from ve_api.inventory_auth import InventoryProducer
from ve_api.inventory_models import InventoryEvent, RegisterRequest
from ve_api.inventory_register import STATUS_KIND, register


def report_status(
    conn: Connection, video_id: str, status: str, now: datetime, *, title: str | None = None
) -> None:
    credential = conn.execute(
        text(
            "SELECT id FROM inventory_credential WHERE producer = 'studio' AND revoked_at IS NULL "
            "ORDER BY created_at DESC LIMIT 1"
        )
    ).scalar_one_or_none()
    video = conn.execute(
        text(
            "SELECT v.video_revision, v.next_package_seq, f.topic_id, f.title "
            "FROM studio_video v JOIN studio_family f USING (family_id) WHERE v.video_id = :v"
        ),
        {"v": video_id},
    ).one_or_none()
    if credential is None or video is None:
        return
    other = conn.execute(
        text(
            "SELECT 1 FROM inventory_item WHERE package_id = :v "
            "AND created_by_producer <> 'studio' LIMIT 1"
        ),
        {"v": video_id},
    ).first()
    if other is not None:  # an item another producer started stays theirs
        return
    request = RegisterRequest(
        schema_version=2,
        package_id=video_id,
        package_revision=f"{video.video_revision}.{video.next_package_seq}",
        artifact_type="handoff",
        topic_id=video.topic_id,
        video_id=video_id,
        title=title or video.title,
        observed_at=now,
        events=[
            InventoryEvent(
                event_id=f"studio:{video_id}:{status}:{uuid.uuid4().hex[:8]}",
                kind=STATUS_KIND,
                occurred_at=now,
                to_status=status,  # type: ignore[arg-type]
            )
        ],
    )
    register(conn, InventoryProducer(credential, "studio"), request, now)
