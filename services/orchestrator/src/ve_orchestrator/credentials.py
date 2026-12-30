"""Encrypted service credentials: stored write-only, read only inside the control plane.

Design: docs/decisions/mvp-managed-configuration.md. No function here returns a credential to
an API caller, and no audit event or log line carries a value.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import Connection, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.vault import Vault, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.schema import credential, zernio_credential

MAX_VALUE_BYTES = 8000
ZERNIO_CREDENTIAL_NAME = "zernio.api_key"


def destination_credential_name(destination_id: str) -> str:
    return f"destination:{destination_id}"


def account_credential_name(account_id: str) -> str:
    return f"account:{account_id}"


def _require(vault: Vault | None) -> Vault:
    if vault is None:
        raise VaultUnavailableError("No credential key is configured (ve_credential_key)")
    return vault


def present(conn: Connection) -> dict[str, str]:
    """Name to the time it was last set. Nothing is decrypted."""
    rows = conn.execute(select(credential.c.name, credential.c.updated_at)).all()
    return {r.name: r.updated_at.isoformat() for r in rows}


def rejected(conn: Connection) -> set[str]:
    """Names the platform refused after their value was last set. Nothing is decrypted."""
    rows = conn.execute(
        select(credential.c.name).where(
            credential.c.rejected_at.is_not(None),
            credential.c.rejected_at >= credential.c.updated_at,
        )
    ).all()
    return {r.name for r in rows}


def mark_rejected(conn: Connection, name: str, *, actor: audit.Actor) -> None:
    """The platform refused this credential (for example a revoked refresh token)."""
    done = conn.execute(
        update(credential).where(credential.c.name == name).values(rejected_at=func.now())
    ).rowcount
    if done:
        audit.record(
            conn,
            actor=actor,
            action="credential.rejected",
            entity_type="credential",
            entity_id=name,
        )


def clear_rejected(conn: Connection, name: str, *, actor: audit.Actor) -> bool:
    """A later check or refresh showed the platform accepts this credential again."""
    done = conn.execute(
        update(credential)
        .where(credential.c.name == name, credential.c.rejected_at.is_not(None))
        .values(rejected_at=None)
    ).rowcount
    if done:
        audit.record(
            conn,
            actor=actor,
            action="credential.recovered",
            entity_type="credential",
            entity_id=name,
        )
    return bool(done)


Freshness = Literal["current", "stale", "never"]


@dataclass(frozen=True)
class Copies:
    """Whether the copies of a credential outside the database are as new as its value."""

    file: Freshness
    confirmation: Freshness


def _freshness(at: datetime | None, updated_at: datetime) -> Freshness:
    if at is None:
        return "never"
    return "current" if at >= updated_at else "stale"


def copies(conn: Connection) -> dict[str, Copies]:
    """Per credential: its file copy and the owner's confirmation of an outside copy."""
    rows = conn.execute(
        select(
            credential.c.name,
            credential.c.updated_at,
            credential.c.exported_at,
            credential.c.confirmed_at,
        )
    ).all()
    return {
        r.name: Copies(
            _freshness(r.exported_at, r.updated_at), _freshness(r.confirmed_at, r.updated_at)
        )
        for r in rows
    }


def confirm(conn: Connection, name: str, *, actor: audit.Actor) -> None:
    """The owner says a copy of this credential exists outside the server."""
    done = conn.execute(
        update(credential).where(credential.c.name == name).values(confirmed_at=func.now())
    ).rowcount
    if not done:
        raise NotFoundError("No credential with this name", code="credential.not_found")
    audit.record(
        conn,
        actor=actor,
        action="credential.confirmed",
        entity_type="credential",
        entity_id=name,
    )


def export(conn: Connection, vault: Vault | None, name: str, *, actor: audit.Actor) -> str:
    """The plain value, for writing to a file on the host. Records that it was exported."""
    value = read(conn, vault, name)
    if value is None:
        raise NotFoundError("No credential with this name", code="credential.not_found")
    conn.execute(update(credential).where(credential.c.name == name).values(exported_at=func.now()))
    audit.record(
        conn,
        actor=actor,
        action="credential.exported",
        entity_type="credential",
        entity_id=name,
    )
    return value


def rekey(conn: Connection, old: Vault, new: Vault, *, actor: audit.Actor) -> list[str]:
    """Open every credential with the old key and seal it with the new one, in this transaction.

    Names are returned, never values. One credential that does not open stops the whole change,
    so no credential is left under a key nobody will have.
    """
    # Locked, so a credential saved at the same moment is not overwritten with its old value.
    rows = conn.execute(select(credential.c.name, credential.c.ciphertext).with_for_update()).all()
    names: list[str] = []
    for row in rows:
        value = old.open(row.name, bytes(row.ciphertext))
        conn.execute(
            update(credential)
            .where(credential.c.name == row.name)
            .values(ciphertext=new.seal(row.name, value), key_id=new.key_id)
        )
        names.append(row.name)
    audit.record(
        conn,
        actor=actor,
        action="credential.rekeyed",
        entity_type="credential",
        entity_id="*",
        before={"key_id": old.key_id},
        after={"key_id": new.key_id, "count": len(names)},
    )
    return names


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


# --- Zernio write-only API key ---------------------------------------------------------------


def store_zernio_key(
    conn: Connection, vault: Vault | None, value: str, *, actor: audit.Actor
) -> None:
    """Save or replace the Zernio API key; the value is sealed and never recorded in audit."""
    cleaned = value.strip()
    if not cleaned or len(cleaned.encode()) > MAX_VALUE_BYTES:
        raise ConflictError("Zernio API key is empty or too long", code="zernio.key_invalid")
    store(conn, vault, ZERNIO_CREDENTIAL_NAME, cleaned, actor=actor)
    conn.execute(
        insert(zernio_credential)
        .values(credential_name=ZERNIO_CREDENTIAL_NAME)
        .on_conflict_do_update(
            index_elements=["credential_name"], set_={"updated_at": func.now()}
        )
    )


def zernio_key_status(conn: Connection) -> dict[str, object]:
    """Readback metadata only: whether a key is stored and when it last changed."""
    row = conn.execute(
        select(credential.c.updated_at).where(credential.c.name == ZERNIO_CREDENTIAL_NAME)
    ).first()
    if row is None:
        return {"configured": False, "updated_at": None}
    return {"configured": True, "updated_at": row.updated_at}


def read_zernio_api_key(conn: Connection, vault: Vault | None) -> str | None:
    """Server-side read for the adapter; never reads ZERNIO_API_KEY/LATE_API_KEY from env."""
    return read(conn, vault, ZERNIO_CREDENTIAL_NAME)


class VaultZernioCredentialProvider:
    """Zernio credential provider backed by the database vault."""

    def __init__(self, conn: Connection, vault: Vault | None) -> None:
        self._conn = conn
        self._vault = vault

    def api_key(self) -> str | None:
        return read_zernio_api_key(self._conn, self._vault)
