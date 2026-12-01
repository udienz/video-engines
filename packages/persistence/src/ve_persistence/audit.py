"""Append-only audit events, written in the caller's transaction.

Call ``record`` inside the same transaction as the change it describes, so
the change and its audit event commit or roll back together.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import Connection, insert

from ve_persistence.schema import audit_event
from ve_shared.logging import current_correlation

ActorType = Literal["user", "system", "worker"]


@dataclass(frozen=True)
class Actor:
    type: ActorType
    id: str  # OIDC sub for users, a stable ID for system components and workers


def record(
    conn: Connection,
    *,
    actor: Actor,
    action: str,
    entity_type: str,
    entity_id: object,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
    reason_code: str | None = None,
) -> None:
    conn.execute(
        insert(audit_event).values(
            actor_type=actor.type,
            actor_id=actor.id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            before=before,
            after=after,
            reason=reason,
            reason_code=reason_code,
            correlation=current_correlation(),
        )
    )
