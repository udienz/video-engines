"""Relational node/edge projections of a published definition, and drift handling.

Projections are derived from the normalized definition and never edited in
place (lifecycle decision, section 5). ``check_projection`` compares the stored
rows and metadata with what the canonical payload produces today; any
difference marks the definition unavailable for new instances until
``rebuild_projection`` succeeds.

All functions run inside the caller's transaction.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, delete, insert, select, text

from ve_contracts.canonical import sha256_hex
from ve_orchestrator.definitions.upgrade import REGISTRY, DefinitionUpgradeError
from ve_orchestrator.errors import NotFoundError, UnavailableError
from ve_persistence import audit
from ve_persistence.schema import (
    workflow_definition_version,
    workflow_version_edge,
    workflow_version_node,
    workflow_version_projection,
)

PROJECTION_VERSION = 1
TASK_NODE_FK = "fk_task_instance_definition_version_id_node_id_workflow_7a4b"

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Projection:
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]

    @property
    def content_sha256(self) -> str:
        return sha256_hex({"nodes": self.nodes, "edges": self.edges})


@dataclass(frozen=True)
class ProjectionStatus:
    ok: bool
    reason_code: str | None = None


def project(normalized: dict[str, Any]) -> Projection:
    """Rows the projection must contain for a normalized (current-schema) definition."""
    nodes = sorted(
        (
            {
                "node_id": t["id"],
                "task_type": t["task_type"],
                "task_class": t["task_class"],
                "spec": t,
            }
            for t in normalized["tasks"]
        ),
        key=lambda n: n["node_id"],
    )
    edges = sorted(
        (
            {
                "edge_id": e["id"],
                "source_node_id": e["from"],
                "target_node_id": e["to"],
                "artifact_contracts": e.get("artifacts", []),
            }
            for e in normalized.get("edges", [])
        ),
        key=lambda e: e["edge_id"],
    )
    return Projection(nodes, edges)


def write_projection(
    conn: Connection, version_id: UUID, source_sha256: str, normalized: dict[str, Any]
) -> Projection:
    projection = project(normalized)
    conn.execute(
        insert(workflow_version_node),
        [dict(n, definition_version_id=version_id) for n in projection.nodes],
    )
    if projection.edges:
        conn.execute(
            insert(workflow_version_edge),
            [dict(e, definition_version_id=version_id) for e in projection.edges],
        )
    conn.execute(
        insert(workflow_version_projection).values(
            definition_version_id=version_id,
            projection_version=PROJECTION_VERSION,
            source_payload_sha256=source_sha256,
            node_count=len(projection.nodes),
            edge_count=len(projection.edges),
            content_sha256=projection.content_sha256,
        )
    )
    return projection


def _stored(conn: Connection, version_id: UUID) -> Projection:
    nodes = conn.execute(
        select(
            workflow_version_node.c.node_id,
            workflow_version_node.c.task_type,
            workflow_version_node.c.task_class,
            workflow_version_node.c.spec,
        )
        .where(workflow_version_node.c.definition_version_id == version_id)
        .order_by(workflow_version_node.c.node_id)
    ).mappings()
    edges = conn.execute(
        select(
            workflow_version_edge.c.edge_id,
            workflow_version_edge.c.source_node_id,
            workflow_version_edge.c.target_node_id,
            workflow_version_edge.c.artifact_contracts,
        )
        .where(workflow_version_edge.c.definition_version_id == version_id)
        .order_by(workflow_version_edge.c.edge_id)
    ).mappings()
    return Projection([dict(n) for n in nodes], [dict(e) for e in edges])


def check_projection(conn: Connection, version_id: UUID) -> ProjectionStatus:
    version = conn.execute(
        select(
            workflow_definition_version.c.payload, workflow_definition_version.c.payload_sha256
        ).where(workflow_definition_version.c.id == version_id)
    ).one_or_none()
    if version is None:
        raise NotFoundError("Definition version not found", code="version.not_found")
    if sha256_hex(version.payload) != version.payload_sha256:
        return ProjectionStatus(False, "projection.source_checksum_mismatch")
    try:
        expected = project(REGISTRY.upgrade(version.payload).payload)
    except DefinitionUpgradeError as exc:
        return ProjectionStatus(False, exc.code)
    meta = conn.execute(
        select(workflow_version_projection).where(
            workflow_version_projection.c.definition_version_id == version_id
        )
    ).one_or_none()
    if meta is None:
        return ProjectionStatus(False, "projection.missing")
    if meta.projection_version != PROJECTION_VERSION:
        return ProjectionStatus(False, "projection.version_mismatch")
    if meta.source_payload_sha256 != version.payload_sha256:
        return ProjectionStatus(False, "projection.source_mismatch")
    stored = _stored(conn, version_id)
    if (meta.node_count, meta.edge_count) != (len(stored.nodes), len(stored.edges)):
        return ProjectionStatus(False, "projection.count_mismatch")
    if not meta.content_sha256 == stored.content_sha256 == expected.content_sha256:
        return ProjectionStatus(False, "projection.content_mismatch")
    return ProjectionStatus(True)


def lock_version(conn: Connection, version_id: UUID, *, exclusive: bool) -> None:
    """Version-scoped lock: rebuild takes it exclusively, instance creation shares it."""
    query = select(workflow_definition_version.c.id).where(
        workflow_definition_version.c.id == version_id
    )
    row = conn.execute(query.with_for_update(read=not exclusive)).one_or_none()
    if row is None:
        raise NotFoundError("Definition version not found", code="version.not_found")


def rebuild_projection(
    conn: Connection, version_id: UUID, *, actor: audit.Actor
) -> ProjectionStatus:
    """Rebuild the projection from the canonical payload.

    Idempotent, and safe to repeat after an interruption: everything happens in
    the caller's transaction, so a failure leaves the previous rows untouched.
    """
    lock_version(conn, version_id, exclusive=True)
    before = check_projection(conn, version_id)
    if before.ok:
        return before
    version = conn.execute(
        select(
            workflow_definition_version.c.payload, workflow_definition_version.c.payload_sha256
        ).where(workflow_definition_version.c.id == version_id)
    ).one()
    try:
        normalized = REGISTRY.upgrade(version.payload).payload
    except DefinitionUpgradeError as exc:
        log.error(
            "projection rebuild failed",
            extra={"fields": {"definition_version_id": str(version_id), "reason_code": exc.code}},
        )
        raise UnavailableError(
            "Projection cannot be rebuilt",
            code="projection.rebuild_failed",
            details={"reason_code": exc.code},
        ) from None
    # Tasks reference nodes; defer that check so nodes can be deleted and re-inserted.
    conn.execute(text(f'SET CONSTRAINTS "{TASK_NODE_FK}" DEFERRED'))
    for table in (workflow_version_edge, workflow_version_node, workflow_version_projection):
        conn.execute(delete(table).where(table.c.definition_version_id == version_id))
    write_projection(conn, version_id, version.payload_sha256, normalized)
    after = check_projection(conn, version_id)
    if not after.ok:
        raise UnavailableError(
            "Rebuilt projection does not verify",
            code="projection.rebuild_failed",
            details={"reason_code": after.reason_code},
        )
    audit.record(
        conn,
        actor=actor,
        action="projection.rebuild",
        entity_type="workflow_definition_version",
        entity_id=version_id,
        reason_code=before.reason_code,
    )
    return after
