"""Draft authoring, publishing, and rollback (lifecycle decision, sections 1 and 6).

Single owner, one mutable draft per workflow, optimistic concurrency through a
revision number. A successful strict validation publishes and activates the
version in one transaction; a failed one changes nothing. Published versions
are never edited: the next change starts a new draft.

All functions run inside the caller's transaction (``with engine.begin()``).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ve_contracts.canonical import sha256_hex
from ve_orchestrator.definitions.projection import check_projection, write_projection
from ve_orchestrator.definitions.upgrade import REGISTRY, DefinitionUpgradeError, UpgradeResult
from ve_orchestrator.definitions.validation import (
    DEFAULT_LIMITS,
    GraphLimits,
    ValidationIssue,
    validate_definition,
)
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_persistence import audit
from ve_persistence.schema import (
    workflow_definition,
    workflow_definition_normalization,
    workflow_definition_version,
    workflow_draft,
)

VALIDATOR_VERSION = "1"


@dataclass(frozen=True)
class PublishedVersion:
    id: UUID
    version_number: int


def create_workflow(
    conn: Connection,
    *,
    key: str,
    display_name: str,
    actor: audit.Actor,
    description: str | None = None,
) -> UUID:
    workflow_id: UUID = conn.execute(
        insert(workflow_definition)
        .values(key=key, display_name=display_name, description=description, owner_subject=actor.id)
        .returning(workflow_definition.c.id)
    ).scalar_one()
    audit.record(
        conn,
        actor=actor,
        action="workflow.create",
        entity_type="workflow_definition",
        entity_id=workflow_id,
        after={"key": key},
    )
    return workflow_id


def _lock_workflow(conn: Connection, workflow_id: UUID) -> Any:
    row = conn.execute(
        select(workflow_definition).where(workflow_definition.c.id == workflow_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise NotFoundError("Workflow not found", code="workflow.not_found")
    return row


def save_draft(
    conn: Connection,
    *,
    workflow_id: UUID,
    payload: dict[str, Any],
    expected_revision: int | None,
    actor: audit.Actor,
) -> int:
    """Create (``expected_revision=None``) or replace the draft; returns the new revision.

    Drafts may be incomplete, so only ``schema_version`` is required here; use
    ``validate_draft`` for the full check.
    """
    schema_version = payload.get("schema_version")
    if type(schema_version) is not int:
        raise UnprocessableError(
            "Draft needs an integer schema_version", code="definition.schema_version_missing"
        )
    if expected_revision is None:
        _lock_workflow(conn, workflow_id)  # serializes concurrent draft creation
        exists = conn.execute(
            select(workflow_draft.c.revision).where(workflow_draft.c.workflow_id == workflow_id)
        ).scalar_one_or_none()
        if exists is not None:
            raise ConflictError(
                "A draft already exists",
                code="draft.revision_conflict",
                details={"current_revision": exists},
            )
        conn.execute(
            insert(workflow_draft).values(
                workflow_id=workflow_id,
                schema_version=schema_version,
                payload=payload,
                updated_by=actor.id,
            )
        )
        return 1
    revision = conn.execute(
        update(workflow_draft)
        .where(
            workflow_draft.c.workflow_id == workflow_id,
            workflow_draft.c.revision == expected_revision,
        )
        .values(
            payload=payload,
            schema_version=schema_version,
            updated_by=actor.id,
            revision=workflow_draft.c.revision + 1,
            updated_at=func.now(),
        )
        .returning(workflow_draft.c.revision)
    ).scalar_one_or_none()
    if revision is None:
        current = conn.execute(
            select(workflow_draft.c.revision).where(workflow_draft.c.workflow_id == workflow_id)
        ).scalar_one_or_none()
        if current is None:
            raise NotFoundError("No draft for this workflow", code="draft.not_found")
        raise ConflictError(
            "The draft changed since it was read",
            code="draft.revision_conflict",
            details={"current_revision": current},
        )
    return int(revision)


def _normalize_and_validate(
    payload: dict[str, Any], *, limits: GraphLimits, allow_test_types: bool
) -> tuple[UpgradeResult | None, list[ValidationIssue]]:
    try:
        upgraded = REGISTRY.upgrade(payload)
    except DefinitionUpgradeError as exc:
        return None, [ValidationIssue(exc.code, "schema_version", exc.message, exc.details)]
    return upgraded, validate_definition(
        upgraded.payload, limits=limits, allow_test_types=allow_test_types
    )


def validate_draft(
    conn: Connection,
    *,
    workflow_id: UUID,
    limits: GraphLimits = DEFAULT_LIMITS,
    allow_test_types: bool = False,
) -> list[ValidationIssue]:
    payload = conn.execute(
        select(workflow_draft.c.payload).where(workflow_draft.c.workflow_id == workflow_id)
    ).scalar_one_or_none()
    if payload is None:
        raise NotFoundError("No draft for this workflow", code="draft.not_found")
    return _normalize_and_validate(payload, limits=limits, allow_test_types=allow_test_types)[1]


def _invalid(issues: list[ValidationIssue]) -> UnprocessableError:
    return UnprocessableError(
        "Definition failed strict validation",
        code="definition.invalid",
        details={"issues": [asdict(i) for i in issues]},
    )


def ensure_normalization(conn: Connection, version_id: UUID, upgraded: UpgradeResult) -> UUID:
    """Get or create the cached normalized payload for this version and chain."""
    key = {
        "definition_version_id": version_id,
        "target_schema_version": upgraded.target_version,
        "chain_fingerprint": upgraded.fingerprint,
    }
    conn.execute(
        pg_insert(workflow_definition_normalization)
        .values(
            **key,
            source_payload_sha256=upgraded.source_sha256,
            normalized_payload=upgraded.payload,
            normalized_sha256=upgraded.normalized_sha256,
        )
        .on_conflict_do_nothing()
    )
    cache_id: UUID = conn.execute(
        select(workflow_definition_normalization.c.id).filter_by(**key)
    ).scalar_one()
    return cache_id


def publish_draft(
    conn: Connection,
    *,
    workflow_id: UUID,
    expected_revision: int,
    actor: audit.Actor,
    limits: GraphLimits = DEFAULT_LIMITS,
    allow_test_types: bool = False,
) -> PublishedVersion:
    """Validate the draft and, if it passes, publish and activate it atomically."""
    workflow = _lock_workflow(conn, workflow_id)
    draft = conn.execute(
        select(workflow_draft).where(workflow_draft.c.workflow_id == workflow_id).with_for_update()
    ).one_or_none()
    if draft is None:
        raise NotFoundError("No draft for this workflow", code="draft.not_found")
    if draft.revision != expected_revision:
        raise ConflictError(
            "The draft changed since it was read",
            code="draft.revision_conflict",
            details={"current_revision": draft.revision},
        )
    upgraded, issues = _normalize_and_validate(
        draft.payload, limits=limits, allow_test_types=allow_test_types
    )
    if issues or upgraded is None:
        raise _invalid(issues)

    number = conn.execute(
        select(func.coalesce(func.max(workflow_definition_version.c.version_number), 0) + 1).where(
            workflow_definition_version.c.workflow_id == workflow_id
        )
    ).scalar_one()
    version_id: UUID = conn.execute(
        insert(workflow_definition_version)
        .values(
            workflow_id=workflow_id,
            version_number=number,
            schema_version=draft.schema_version,
            payload=draft.payload,
            payload_sha256=sha256_hex(draft.payload),
            validator_version=VALIDATOR_VERSION,
            published_by=actor.id,
        )
        .returning(workflow_definition_version.c.id)
    ).scalar_one()
    write_projection(conn, version_id, sha256_hex(draft.payload), upgraded.payload)
    ensure_normalization(conn, version_id, upgraded)
    conn.execute(
        update(workflow_definition)
        .where(workflow_definition.c.id == workflow_id)
        .values(active_version_id=version_id, updated_at=func.now())
    )
    conn.execute(delete(workflow_draft).where(workflow_draft.c.workflow_id == workflow_id))
    audit.record(
        conn,
        actor=actor,
        action="workflow.publish",
        entity_type="workflow_definition",
        entity_id=workflow_id,
        before={"active_version_id": _str(workflow.active_version_id)},
        after={
            "active_version_id": str(version_id),
            "version_number": number,
            "draft_revision": draft.revision,
        },
    )
    return PublishedVersion(version_id, number)


def reactivate_version(
    conn: Connection,
    *,
    workflow_id: UUID,
    version_id: UUID,
    actor: audit.Actor,
    reason: str | None = None,
    allow_test_types: bool = False,
) -> bool:
    """Make an earlier published version active for new instances (rollback).

    Returns False when it is already active. Existing instances stay pinned.
    """
    workflow = _lock_workflow(conn, workflow_id)
    version = conn.execute(
        select(workflow_definition_version).where(
            workflow_definition_version.c.id == version_id,
            workflow_definition_version.c.workflow_id == workflow_id,
        )
    ).one_or_none()
    if version is None:
        raise NotFoundError("Version not found for this workflow", code="version.not_found")
    if workflow.active_version_id == version_id:
        return False
    if sha256_hex(version.payload) != version.payload_sha256:
        raise UnprocessableError(
            "Stored payload does not match its checksum",
            code="rollback.not_eligible",
            details={"reason_code": "version.checksum_mismatch"},
        )
    _, issues = _normalize_and_validate(
        version.payload, limits=DEFAULT_LIMITS, allow_test_types=allow_test_types
    )
    if issues:
        raise UnprocessableError(
            "Version fails current validation",
            code="rollback.not_eligible",
            details={"reason_code": "version.invalid", "issues": [asdict(i) for i in issues]},
        )
    status = check_projection(conn, version_id)
    if not status.ok:
        raise UnprocessableError(
            "Version projection is not consistent",
            code="rollback.not_eligible",
            details={"reason_code": status.reason_code},
        )
    conn.execute(
        update(workflow_definition)
        .where(workflow_definition.c.id == workflow_id)
        .values(active_version_id=version_id, updated_at=func.now())
    )
    audit.record(
        conn,
        actor=actor,
        action="workflow.reactivate",
        entity_type="workflow_definition",
        entity_id=workflow_id,
        before={"active_version_id": _str(workflow.active_version_id)},
        after={"active_version_id": str(version_id), "version_number": version.version_number},
        reason=reason,
    )
    return True


def _str(value: object) -> str | None:
    return None if value is None else str(value)
