"""Encrypted service credentials: stored write-only, read only inside the control plane.

Design: docs/decisions/mvp-managed-configuration.md. No function here returns a credential to
an API caller, and no audit event or log line carries a value.
"""

from __future__ import annotations

from sqlalchemy import Connection, delete, func, select
from sqlalchemy.dialects.postgresql import insert

from ve_orchestrator.errors import NotFoundError
from ve_orchestrator.vault import Vault, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.schema import credential

MAX_VALUE_CHARS = 8000


def destination_credential_name(destination_id: str) -> str:
    return f"destination:{destination_id}"


def _require(vault: Vault | None) -> Vault:
    if vault is None:
        raise VaultUnavailableError("No credential key is configured (ve_credential_key)")
    return vault


def present(conn: Connection) -> dict[str, str]:
    """Name to the time it was last set. Nothing is decrypted."""
    rows = conn.execute(select(credential.c.name, credential.c.updated_at)).all()
    return {r.name: r.updated_at.isoformat() for r in rows}


def store(
    conn: Connection, vault: Vault | None, name: str, value: str, *, actor: audit.Actor
) -> None:
    sealed = _require(vault)
    ciphertext = sealed.seal(name, value)
    existed = conn.execute(select(credential.c.name).where(credential.c.name == name)).first()
    conn.execute(
        insert(credential)
        .values(name=name, ciphertext=ciphertext, key_id=sealed.key_id, updated_by=actor.id)
        .on_conflict_do_update(
            index_elements=["name"],
            set_={
                "ciphertext": ciphertext,
                "key_id": sealed.key_id,
                "updated_by": actor.id,
                "updated_at": func.now(),
            },
        )
    )
    audit.record(
        conn,
        actor=actor,
        action="credential.set",
        entity_type="credential",
        entity_id=name,
        before={"present": existed is not None},
        after={"present": True, "key_id": sealed.key_id},
    )


def clear(conn: Connection, name: str, *, actor: audit.Actor) -> None:
    removed = conn.execute(delete(credential).where(credential.c.name == name)).rowcount
    if not removed:
        raise NotFoundError("No credential with this name", code="credential.not_found")
    audit.record(
        conn,
        actor=actor,
        action="credential.cleared",
        entity_type="credential",
        entity_id=name,
        before={"present": True},
        after={"present": False},
    )


def read(conn: Connection, vault: Vault | None, name: str) -> str | None:
    """The plain value, for the control plane's own use (an adapter, a notification sender)."""
    row = conn.execute(select(credential.c.ciphertext).where(credential.c.name == name)).first()
    if row is None:
        return None
    return _require(vault).open(name, bytes(row.ciphertext))
