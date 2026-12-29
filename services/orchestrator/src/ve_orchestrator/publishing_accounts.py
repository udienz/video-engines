"""Shared logins at a platform: one account that several destinations publish through.

Design: docs/architecture/publishing-adapters.md (Instagram Reels). An Instagram account serves
more than one brand, so its token belongs to the account and not to a destination. The token is a
vault credential named ``account:<id>``; no function here returns it to an API caller.

An account can be used once the platform has shown it to us with the stored token: ``verify``
records its ID there. Until then its destinations are not ready.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from ve_orchestrator import credentials
from ve_orchestrator.credentials import account_credential_name
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_persistence import audit
from ve_persistence.schema import publishing_account as table
from ve_persistence.schema import publishing_destination


@dataclass(frozen=True)
class Account:
    id: str
    platform: str
    label: str
    remote_id: str | None
    handle: str | None
    verified_at: datetime | None
    token_expires_at: datetime | None
    connected: bool  # a token is on file
    rejected: bool  # the platform refused it after it was stored
    destinations: tuple[str, ...]
    token_version: int = 0
    permissions: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Choice:
    """An account the stored token can publish to."""

    remote_id: str
    handle: str


def _view(row: Any, stored: Sequence[str], refused: set[str], linked: dict[str, list[str]]) -> Any:
    name = account_credential_name(row.id)
    return Account(
        id=row.id,
        platform=row.platform,
        label=row.label,
        remote_id=row.remote_id,
        handle=row.handle,
        verified_at=row.verified_at,
        token_expires_at=row.token_expires_at,
        connected=name in stored,
        rejected=name in refused,
        destinations=tuple(linked.get(row.id, ())),
        token_version=int(row.token_version or 0),
        permissions=dict(row.permissions or {}),
    )


def list_all(conn: Connection) -> list[Account]:
    linked: dict[str, list[str]] = {}
    for row in conn.execute(
        select(publishing_destination.c.account_id, publishing_destination.c.id)
        .where(publishing_destination.c.account_id.is_not(None))
        .order_by(publishing_destination.c.id)
    ):
        linked.setdefault(row.account_id, []).append(row.id)
    stored, refused = list(credentials.present(conn)), credentials.rejected(conn)
    return [
        _view(row, stored, refused, linked)
        for row in conn.execute(select(table).order_by(table.c.platform, table.c.id))
    ]


def get(conn: Connection, account_id: str) -> Account:
    found = next((a for a in list_all(conn) if a.id == account_id), None)
    if found is None:
        raise NotFoundError("No publishing account with this ID", code="account.not_found")
    return found


def create(
    conn: Connection, *, account_id: str, platform: str, label: str, actor: audit.Actor
) -> Account:
    try:
        with conn.begin_nested():
            conn.execute(insert(table).values(id=account_id, platform=platform, label=label))
    except IntegrityError:
        raise ConflictError(
            "A publishing account with this ID already exists", code="account.exists"
        ) from None
    audit.record(
        conn,
        actor=actor,
        action="account.created",
        entity_type="publishing_account",
        entity_id=account_id,
        after={"platform": platform, "label": label},
    )
    return get(conn, account_id)


def remove(conn: Connection, account_id: str, *, actor: audit.Actor) -> None:
    """Delete an account no destination uses, with its token."""
    found = get(conn, account_id)
    if found.destinations:
        raise ConflictError(
            "Destinations still publish through this account",
            code="account.in_use",
            details={"destinations": list(found.destinations)},
        )
    if found.connected:
        credentials.clear(conn, account_credential_name(account_id), actor=actor)
    conn.execute(delete(table).where(table.c.id == account_id))
    audit.record(
        conn,
        actor=actor,
        action="account.removed",
        entity_type="publishing_account",
        entity_id=account_id,
        before={"platform": found.platform, "label": found.label, "remote_id": found.remote_id},
    )


def disconnect(conn: Connection, account_id: str, *, actor: audit.Actor) -> Account:
    """Forget the token and which account it was for. Its destinations stop being ready."""
    found = get(conn, account_id)
    if found.connected:
        credentials.clear(conn, account_credential_name(account_id), actor=actor)
    conn.execute(
        update(table)
        .where(table.c.id == account_id)
        .values(
            remote_id=None,
            handle=None,
            verified_at=None,
            token_expires_at=None,
            permissions={},
            token_version=table.c.token_version + 1,
            updated_at=func.now(),
        )
    )
    return get(conn, account_id)


def set_permissions(conn: Connection, account_id: str, permissions: dict[str, Any]) -> None:
    """Merge reported capabilities into the account row; nothing secret is stored here."""
    get(conn, account_id)
    current = (
        conn.execute(select(table.c.permissions).where(table.c.id == account_id)).scalar_one() or {}
    )
    merged = {**dict(current), **permissions}
    conn.execute(
        update(table)
        .where(table.c.id == account_id)
        .values(permissions=merged, updated_at=func.now())
    )


def record_token_expiry(conn: Connection, account_id: str, expires_at: datetime | None) -> None:
    conn.execute(
        update(table)
        .where(table.c.id == account_id)
        .values(token_expires_at=expires_at, updated_at=func.now())
    )


def select_remote(
    conn: Connection,
    account_id: str,
    choices: Sequence[Choice],
    *,
    wanted: str | None,
    actor: audit.Actor,
) -> Account:
    """Record which of the accounts the token reaches this one is.

    ``wanted`` is the owner's pick. Without one, the account it already was is kept, or the only
    one there is. With several and no pick nothing is recorded: the owner chooses.
    """
    conn.execute(select(table.c.id).where(table.c.id == account_id).with_for_update())
    before = get(conn, account_id)
    by_id = {choice.remote_id: choice for choice in choices}
    chosen = by_id.get(wanted or before.remote_id or "")
    if wanted is not None and chosen is None:
        raise ConflictError(
            "This login cannot publish to that account", code="account.choice_unknown"
        )
    if chosen is None and before.remote_id is None and len(choices) == 1:
        chosen = choices[0]
    if chosen is None:
        # The login no longer reaches the account it was verified for: nothing may be sent there.
        conn.execute(
            update(table)
            .where(table.c.id == account_id)
            .values(remote_id=None, handle=None, verified_at=None, updated_at=func.now())
        )
        return get(conn, account_id)
    try:
        with conn.begin_nested():
            conn.execute(
                update(table)
                .where(table.c.id == account_id)
                .values(
                    remote_id=chosen.remote_id,
                    handle=chosen.handle,
                    verified_at=func.now(),
                    updated_at=func.now(),
                )
            )
    except IntegrityError:
        raise ConflictError(
            "Another publishing account already uses this platform account",
            code="account.remote_taken",
        ) from None
    audit.record(
        conn,
        actor=actor,
        action="account.verified",
        entity_type="publishing_account",
        entity_id=account_id,
        before={"remote_id": before.remote_id},
        after={"remote_id": chosen.remote_id, "handle": chosen.handle},
    )
    return get(conn, account_id)
