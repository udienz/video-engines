"""Change the metadata of a video that is already published (owner only).

The upload is final: this never touches the artifact, the Video, its identity, or its finality. It
sends the agreed fields (``publishing.METADATA_FIELDS``) to the platform with one read and one
update, and records what the platform showed before and returned after, who asked, and when. The
same idempotency key with the same changes is a replay and calls the platform at most once more
only if the first call never finished.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Path, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

from ve_api.oauth import http_client
from ve_api.owner_auth import CurrentOwner
from ve_orchestrator import description_footer, publication
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.publish_metadata import MAX_DESCRIPTION_BYTES, MAX_TAG_CHARS, tag_length
from ve_orchestrator.publishing import UploadError, YouTubeAdapter, _secrets
from ve_orchestrator.vault import VaultOpenError, VaultUnavailableError
from ve_persistence import audit

router = APIRouter(prefix="/v1/owner/publications", tags=["owner-publications"])

Key = Annotated[str, Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")]


class MetadataChanges(BaseModel):
    """Only the agreed fields. A field that is left out is not changed."""

    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    description: Annotated[str, Field(max_length=5000)] | None = None
    tags: (
        Annotated[list[Annotated[str, Field(min_length=1, max_length=500)]], Field(max_length=500)]
        | None
    ) = None
    category_id: Annotated[str, Field(pattern=r"^[0-9]{1,3}$")] | None = None
    license: Literal["standard", "creative_commons"] | None = None
    embeddable: bool | None = None
    public_stats_viewable: bool | None = None
    contains_synthetic_media: bool | None = None

    @model_validator(mode="after")
    def _something_and_small(self) -> MetadataChanges:
        given = self.model_dump(exclude_none=True)
        if not given:
            raise ValueError("give at least one field to change")
        if tag_length(self.tags or []) > MAX_TAG_CHARS:
            raise ValueError(f"tags are longer than {MAX_TAG_CHARS} characters in all")
        return self


class MetadataRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: Key
    reason: Annotated[str, Field(min_length=1, max_length=500)]
    changes: MetadataChanges


class MetadataUpdate(BaseModel):
    id: UUID
    publication_id: UUID
    idempotency_key: str
    requested_by: str
    requested_at: datetime
    state: Literal["PENDING", "APPLIED", "FAILED"]
    changes: dict[str, Any]
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    error_code: str | None
    finished_at: datetime | None
    replayed: bool = False


class MetadataState(BaseModel):
    publication_id: UUID
    remote_url: str | None
    current: dict[str, Any] | None  # the agreed fields as the platform shows them now
    current_error: str | None  # the stable code when the platform could not be read
    history: list[MetadataUpdate]  # newest first


def _publication(conn: Connection, publication_id: UUID, owner: str) -> Any:
    """The published YouTube video behind a handoff of this owner, locked for the request."""
    found = conn.execute(
        text(
            "SELECT p.id, p.destination, d.platform, t.state, t.remote_id, t.remote_url, "
            "w.owner_subject, pl.footer FROM publication p "
            "JOIN publishing_destination d ON d.id = p.destination "
            "JOIN approval ap ON ap.id = p.approval_id "
            "JOIN workflow_instance i ON i.id = ap.workflow_instance_id "
            "JOIN workflow_definition w ON w.id = i.workflow_id "
            "LEFT JOIN publication_attempt t ON t.publication_id = p.id "
            "LEFT JOIN publication_plan pl ON pl.publication_id = p.id "
            "WHERE p.id = :id FOR UPDATE OF p"
        ),
        {"id": publication_id},
    ).one_or_none()
    if found is None or found.owner_subject != owner:
        raise NotFoundError("No handoff with this ID", code="publication.not_found")
    if found.platform != "youtube":
        raise UnprocessableError(
            "Only a YouTube video can have its metadata changed",
            code="publication.metadata_unsupported",
        )
    if found.state != "PUBLISHED" or not found.remote_id:
        raise ConflictError(
            "The video is not published yet",
            code="publication.not_published",
            details={"state": found.state},
        )
    return found


def _view(row: Any, *, replayed: bool = False) -> MetadataUpdate:
    return MetadataUpdate(
        id=row.id,
        publication_id=row.publication_id,
        idempotency_key=row.idempotency_key,
        requested_by=row.requested_by,
        requested_at=row.requested_at,
        state=row.state,
        changes=row.changes,
        before=row.before,
        after=row.after,
        error_code=row.error_code,
        finished_at=row.finished_at,
        replayed=replayed,
    )


def _secrets_for(request: Request, conn: Connection, platform: str, destination: str) -> Any:
    vault = request.app.state.vault
    if vault is None:
        return None
    try:
        return _secrets(conn, vault, platform, destination)
    except (VaultOpenError, VaultUnavailableError):
        return None


@router.post("/{publication_id}/metadata")
def change_metadata(
    request: Request,
    publication_id: Annotated[UUID, Path()],
    body: MetadataRequest,
    who: CurrentOwner,
) -> MetadataUpdate:
    """Change the agreed fields of a published video, once per idempotency key."""
    publication.require_publishing()
    changes = body.changes.model_dump(exclude_none=True)
    engine = request.app.state.engine
    with engine.begin() as conn:
        found = _publication(conn, publication_id, who.subject)
        existing = conn.execute(
            text(
                "SELECT * FROM publication_metadata_update "
                "WHERE publication_id = :p AND idempotency_key = :k"
            ),
            {"p": publication_id, "k": body.idempotency_key},
        ).one_or_none()
        if existing is not None:
            if existing.changes != changes:
                raise ConflictError(
                    "This key was used for other changes", code="publication.metadata_key_reused"
                )
            if existing.state != "PENDING":
                return _view(existing, replayed=True)
            row = existing  # asked before, never finished: do it now
        else:
            row = conn.execute(
                text(
                    "INSERT INTO publication_metadata_update "
                    "(publication_id, idempotency_key, requested_by, changes) "
                    "VALUES (:p, :k, :who, CAST(:c AS jsonb)) RETURNING *"
                ),
                {
                    "p": publication_id,
                    "k": body.idempotency_key,
                    "who": who.subject,
                    "c": _json(changes),
                },
            ).one()
            audit.record(
                conn,
                actor=who.actor,
                action="publication.metadata_requested",
                entity_type="publication",
                entity_id=publication_id,
                after={"idempotency_key": body.idempotency_key, "changes": changes},
                reason=body.reason,
            )
        secrets = _secrets_for(request, conn, found.platform, found.destination)
        remote_id = found.remote_id
        sent = dict(changes)
        if "description" in sent:
            # A new description keeps the footer the video was published with.
            sent["description"] = description_footer.compose(
                sent["description"], found.footer, MAX_DESCRIPTION_BYTES
            )
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    error: str | None = None
    if secrets is None:
        error = "publish.credential_missing"
    else:
        try:
            with http_client(request) as client:
                before, after = YouTubeAdapter(client).update_metadata(remote_id, sent, secrets)
        except UploadError as failure:
            error = failure.code
    with engine.begin() as conn:
        done = conn.execute(
            text(
                "UPDATE publication_metadata_update SET state = :s, before = CAST(:b AS jsonb), "
                "after = CAST(:a AS jsonb), error_code = :e, finished_at = :now "
                "WHERE id = :id AND state = 'PENDING' RETURNING *"
            ),
            {
                "s": "FAILED" if error else "APPLIED",
                "b": _json(before),
                "a": _json(after),
                "e": error,
                "now": utcnow(),
                "id": row.id,
            },
        ).one_or_none()
        if done is None:  # another request with the same key finished first
            done = conn.execute(
                text("SELECT * FROM publication_metadata_update WHERE id = :id"), {"id": row.id}
            ).one()
            return _view(done, replayed=True)
        audit.record(
            conn,
            actor=who.actor,
            action="publication.metadata_failed" if error else "publication.metadata_updated",
            entity_type="publication",
            entity_id=publication_id,
            before=before,
            after={"idempotency_key": body.idempotency_key, "changes": changes}
            | ({"error_code": error} if error else {"after": after}),
            reason=body.reason,
            reason_code=error,
        )
    return _view(done)


@router.get("/{publication_id}/metadata")
def metadata_state(
    request: Request, publication_id: Annotated[UUID, Path()], who: CurrentOwner
) -> MetadataState:
    """The agreed fields as the platform shows them now, and every change made here."""
    with request.app.state.engine.begin() as conn:
        found = _publication(conn, publication_id, who.subject)
        history = [
            _view(r)
            for r in conn.execute(
                text(
                    "SELECT * FROM publication_metadata_update WHERE publication_id = :p "
                    "ORDER BY requested_at DESC, id DESC"
                ),
                {"p": publication_id},
            )
        ]
        if not publication.publishing_enabled():
            return MetadataState(
                publication_id=publication_id,
                remote_url=found.remote_url,
                current=None,
                current_error="publication.disabled",
                history=history,
            )
        secrets = _secrets_for(request, conn, found.platform, found.destination)
    current: dict[str, Any] | None = None
    error: str | None = None
    if secrets is None:
        error = "publish.credential_missing"
    else:
        try:
            with http_client(request) as client:
                current = YouTubeAdapter(client).read_metadata(found.remote_id, secrets)
        except UploadError as failure:
            error = failure.code
    return MetadataState(
        publication_id=publication_id,
        remote_url=found.remote_url,
        current=current,
        current_error=error,
        history=history,
    )


def _json(value: dict[str, Any] | None) -> str | None:
    return None if value is None else json.dumps(value)
