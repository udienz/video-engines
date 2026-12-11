"""Register an inventory item and its events, in the caller's transaction.

Each field has one authoritative producer: ``video_editorial`` owns the title, the editorial
status, and ``editorial.*`` events; ``git_repository`` owns the repository metadata and
``repository.*`` events. A request outside that authority is refused whole.

The editorial state is the status event with the greatest ``(occurred_at, event_id)``, so the
result does not depend on arrival order. An older event is stored as late and leaves the
item alone. Every status event keeps the status before and after it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import Connection, text

from ve_api.inventory_auth import InventoryProducer
from ve_api.inventory_models import (
    EventOutcome,
    InventoryEvent,
    Label,
    RegisterRequest,
    RegisterResult,
)
from ve_contracts.canonical import sha256_hex
from ve_persistence import audit
from ve_shared.errors import VideoEnginesError

STATUS_KIND = "editorial.status_changed"
FUTURE_TOLERANCE = timedelta(minutes=5)
KIND_PREFIX = {
    "video_editorial": "editorial.",
    "git_repository": "repository.",
    "studio": "editorial.",
}
# Studio holds the same authority as video_editorial for the Videos it owns.
EDITORIAL_PRODUCERS = ("video_editorial", "studio")
ID_PREFIX_TYPE = {
    "TOP-": "topic",
    "RES-": "research",
    "CON-": "concept",
    "TRT-": "treatment",
    "DEL-": "deliverable",
    "PH-": "handoff",
}


class FieldNotAuthorizedError(VideoEnginesError):
    code = "inventory.field_not_authorized"
    http_status = 403


class EventConflictError(VideoEnginesError):
    code = "inventory.event_conflict"
    http_status = 409


class LinkConflictError(VideoEnginesError):
    code = "inventory.link_conflict"
    http_status = 409


class InvalidRequestError(VideoEnginesError):
    code = "inventory.invalid_request"
    http_status = 422


def _check_authority(producer: InventoryProducer, req: RegisterRequest) -> None:
    name = producer.name
    refused: list[str] = []
    if req.title is not None and name not in EDITORIAL_PRODUCERS:
        refused.append("title")
    if req.labels and name not in EDITORIAL_PRODUCERS:
        refused.append("labels")
    if req.repository is not None and name != "git_repository":
        refused.append("repository")
    for event in req.events:
        if not event.kind.startswith(KIND_PREFIX[name]):
            refused.append(f"event {event.event_id}: kind {event.kind}")
        elif event.to_status is not None and name not in EDITORIAL_PRODUCERS:
            refused.append(f"event {event.event_id}: to_status")
    if refused:
        raise FieldNotAuthorizedError(
            f"{name} may not write: {', '.join(refused)}", details={"fields": refused}
        )


def _check_shape(req: RegisterRequest, now: datetime) -> None:
    if req.observed_at is not None and req.observed_at > now + FUTURE_TOLERANCE:
        raise InvalidRequestError("observed_at is more than 5 minutes in the future")
    for event in req.events:
        if (event.kind == STATUS_KIND) != (event.to_status is not None):
            raise InvalidRequestError(
                f"Event {event.event_id}: to_status is required on {STATUS_KIND} and allowed "
                "only there"
            )
        if event.occurred_at > now + FUTURE_TOLERANCE:
            raise InvalidRequestError(
                f"Event {event.event_id}: occurred_at is more than 5 minutes in the future"
            )


def _payload_hash(req: RegisterRequest, event: InventoryEvent) -> str:
    return sha256_hex(
        {
            "package_id": req.package_id,
            "package_revision": req.package_revision,
            "kind": event.kind,
            "occurred_at": event.occurred_at.astimezone(UTC).isoformat(),
            "to_status": event.to_status,
            "detail": event.detail or {},
        }
    )


def _artifact_type(req: RegisterRequest) -> str:
    if req.artifact_type is not None:
        return req.artifact_type
    for prefix, kind in ID_PREFIX_TYPE.items():
        if req.package_id.startswith(prefix):
            return kind
    raise InvalidRequestError(
        f"artifact_type is required: {req.package_id} has none of the prefixes "
        f"{', '.join(ID_PREFIX_TYPE)}"
    )


def _is_newer(observed_at: datetime | None, stored: datetime | None) -> bool:
    return observed_at is not None and (stored is None or observed_at > stored)


def _set_label(conn: Connection, label: Label, observed_at: datetime | None) -> bool:
    """Write one title unless the stored one was observed at the same time or later."""
    stored = conn.execute(
        text("SELECT title, observed_at FROM inventory_label WHERE kind = :k AND label_id = :i"),
        {"k": label.kind, "i": label.id},
    ).one_or_none()
    if stored is not None and not _is_newer(observed_at, stored.observed_at):
        return False
    conn.execute(
        text(
            "INSERT INTO inventory_label (kind, label_id, title, observed_at) "
            "VALUES (:k, :i, :t, :at) ON CONFLICT (kind, label_id) "
            "DO UPDATE SET title = :t, observed_at = :at"
        ),
        {"k": label.kind, "i": label.id, "t": label.title, "at": observed_at},
    )
    return stored is None or stored.title != label.title


def register(
    conn: Connection, producer: InventoryProducer, req: RegisterRequest, now: datetime
) -> RegisterResult:
    _check_authority(producer, req)
    _check_shape(req, now)
    artifact_type = _artifact_type(req)
    key = {"p": req.package_id, "r": req.package_revision}
    created = (
        conn.execute(
            text(
                "INSERT INTO inventory_item (package_id, package_revision, artifact_type, "
                "created_by_producer) VALUES (:p, :r, :type, :by) ON CONFLICT DO NOTHING "
                "RETURNING 1"
            ),
            {**key, "type": artifact_type, "by": producer.name},
        ).first()
        is not None
    )
    item = conn.execute(
        text(
            "SELECT * FROM inventory_item WHERE package_id = :p AND package_revision = :r "
            "FOR UPDATE"
        ),
        key,
    ).one()

    changed = False
    # The stage and the Topic are set once: a different value later is a conflict, not a rewrite.
    if req.artifact_type is not None and req.artifact_type != item.artifact_type:
        raise LinkConflictError(
            f"{req.package_id}/{req.package_revision} is a {item.artifact_type}, not a "
            f"{req.artifact_type}"
        )
    if req.topic_id is not None and req.topic_id != item.topic_id:
        if item.topic_id is not None:
            raise LinkConflictError(
                f"{req.package_id}/{req.package_revision} already belongs to {item.topic_id}"
            )
        conn.execute(
            text(
                "UPDATE inventory_item SET topic_id = :v "
                "WHERE package_id = :p AND package_revision = :r"
            ),
            {**key, "v": req.topic_id},
        )
        changed = True
    if req.video_id is not None and req.video_id != item.video_id:
        if item.video_id is not None:
            raise LinkConflictError(
                f"{req.package_id}/{req.package_revision} already belongs to video {item.video_id}"
            )
        conn.execute(
            text(
                "UPDATE inventory_item SET video_id = :v "
                "WHERE package_id = :p AND package_revision = :r"
            ),
            {**key, "v": req.video_id},
        )
        changed = True
    for label in req.labels:
        changed = _set_label(conn, label, req.observed_at) or changed
    # A value observed before the stored one is ignored; at the same instant the first one stays.
    if req.title is not None and _is_newer(req.observed_at, item.title_observed_at):
        conn.execute(
            text(
                "UPDATE inventory_item SET title = :v, title_observed_at = :at "
                "WHERE package_id = :p AND package_revision = :r"
            ),
            {**key, "v": req.title, "at": req.observed_at},
        )
        changed = changed or req.title != item.title
    if req.repository is not None and _is_newer(req.observed_at, item.repository_observed_at):
        repository = req.repository.model_dump()
        conn.execute(
            text(
                "UPDATE inventory_item SET repository = CAST(:v AS jsonb), "
                "repository_observed_at = :at WHERE package_id = :p AND package_revision = :r"
            ),
            {**key, "v": json.dumps(repository), "at": req.observed_at},
        )
        changed = changed or repository != item.repository

    status, status_at, status_event_id = (
        item.editorial_status,
        item.editorial_status_at,
        item.editorial_status_event_id,
    )
    outcomes: list[EventOutcome] = []
    for event in req.events:
        digest = _payload_hash(req, event)
        is_status = event.kind == STATUS_KIND
        newer = is_status and (
            status_at is None or (event.occurred_at, event.event_id) > (status_at, status_event_id)
        )
        inserted = conn.execute(
            text(
                "INSERT INTO inventory_event (package_id, package_revision, producer, event_id, "
                "kind, occurred_at, recorded_at, from_status, to_status, late, payload_sha256, "
                "detail) VALUES (:p, :r, :producer, :event_id, :kind, :at, :now, :from_status, "
                ":to_status, :late, :hash, CAST(:detail AS jsonb)) "
                "ON CONFLICT (producer, event_id) DO NOTHING RETURNING 1"
            ),
            {
                **key,
                "producer": producer.name,
                "event_id": event.event_id,
                "kind": event.kind,
                "at": event.occurred_at,
                "now": now,
                "from_status": status if is_status else None,
                "to_status": event.to_status,
                "late": is_status and not newer,
                "hash": digest,
                "detail": json.dumps(event.detail or {}),
            },
        ).first()
        if inserted is None:
            stored = conn.execute(
                text(
                    "SELECT payload_sha256 FROM inventory_event "
                    "WHERE producer = :producer AND event_id = :event_id"
                ),
                {"producer": producer.name, "event_id": event.event_id},
            ).scalar_one()
            if stored != digest:
                raise EventConflictError(
                    f"Event {event.event_id} was already recorded with a different payload",
                    details={"event_id": event.event_id},
                )
            outcomes.append(EventOutcome(event_id=event.event_id, outcome="duplicate"))
            continue
        changed = True
        if newer:
            status, status_at, status_event_id = event.to_status, event.occurred_at, event.event_id
        outcomes.append(
            EventOutcome(
                event_id=event.event_id,
                outcome="late" if is_status and not newer else "recorded",
            )
        )

    synced = (
        "editorial_synced_at" if producer.name in EDITORIAL_PRODUCERS else "repository_synced_at"
    )
    conn.execute(
        text(
            "UPDATE inventory_item SET editorial_status = :s, editorial_status_at = :at, "
            "editorial_status_event_id = :eid, "
            "editorial_synced_at = CASE WHEN :synced = 'editorial_synced_at' THEN :now "
            "ELSE editorial_synced_at END, "
            "repository_synced_at = CASE WHEN :synced = 'repository_synced_at' THEN :now "
            "ELSE repository_synced_at END "
            "WHERE package_id = :p AND package_revision = :r"
        ),
        {**key, "s": status, "at": status_at, "eid": status_event_id, "now": now, "synced": synced},
    )

    if created:
        result = "created"
    elif changed:
        result = "updated"
    elif outcomes:
        result = "duplicate_event"
    else:
        result = "unchanged"
    audit.record(
        conn,
        actor=producer.actor,
        action="inventory.registered",
        entity_type="inventory_item",
        entity_id=f"{req.package_id}/{req.package_revision}",
        after={"result": result, "events": [o.model_dump() for o in outcomes]},
    )
    return RegisterResult(
        result=result,  # type: ignore[arg-type]
        package_id=req.package_id,
        package_revision=req.package_revision,
        events=outcomes,
    )
