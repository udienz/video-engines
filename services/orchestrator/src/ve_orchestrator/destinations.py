"""Publishing destinations: where a finished deliverable can go, one per platform and brand.

Design: docs/decisions/mvp-publishing-destinations.md. This module only keeps the list and
answers which destination fits a platform and brand. It publishes nothing; adapters come later.
A destination is ready when it is enabled and has a credential on file: its own, or on a platform
in ``ACCOUNT_PLATFORMS`` the one of the verified account it publishes through.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, delete, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError

from ve_orchestrator import publish_metadata
from ve_orchestrator.credentials import (
    account_credential_name,
    destination_credential_name,
    present,
    rejected,
)
from ve_orchestrator.credentials import clear as clear_credential
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_persistence import audit
from ve_persistence.schema import (
    ACCOUNT_PLATFORMS,
    intake_record,
    publishing_account,
    tiktok_manual_export,
    zernio_binding,
)
from ve_persistence.schema import publishing_destination as table

# The ``brand_id`` of a destination that serves every brand without a destination of its own on that
# platform. It is what a new destination gets unless the owner limits it to one brand.
EVERY_BRAND = "all"

Readiness = Literal["ready", "disabled", "credential_missing", "credential_rejected"]


@dataclass(frozen=True)
class Destination:
    id: str
    platform: str
    brand_id: str
    label: str
    enabled: bool
    auto_private: bool
    readiness: Readiness
    credential_updated_at: str | None
    defaults: dict[str, Any]
    account_id: str | None
    zernio_bound: bool = False


def serves_brand(platform: str, destination_brand: str, brand: str, *, bound: bool) -> bool:
    return destination_brand in (brand, EVERY_BRAND) or (
        platform == "tiktok" and bound and {destination_brand, brand} == {"science", "storytelling"}
    )


def matches(destination: Destination, brand: str) -> bool:
    return serves_brand(
        destination.platform, destination.brand_id, brand, bound=destination.zernio_bound
    )


def serves(known: list[Destination], destination: Destination, brand: str) -> bool:
    """Whether a brand's Videos may go there. The one for every brand yields to the brand's own."""
    if destination.brand_id == EVERY_BRAND:
        found = for_brand(known, brand).get(destination.platform)
        return found is not None and found.id == destination.id
    return matches(destination, brand)


def for_brand(known: list[Destination], brand: str) -> dict[str, Destination]:
    """The destination of each platform for a brand: its own, else the one for every brand."""
    selected = {d.platform: d for d in known if d.brand_id == EVERY_BRAND}
    selected |= {d.platform: d for d in known if d.brand_id == brand}
    shared = [
        d for d in known if d.zernio_bound and d.brand_id != EVERY_BRAND and matches(d, brand)
    ]
    if len(shared) == 1:
        selected["tiktok"] = shared[0]
    return selected


def credential_name(platform: str, destination_id: str, account_id: str | None) -> str | None:
    """The credential a destination publishes with; ``None`` when it still needs an account."""
    if platform not in ACCOUNT_PLATFORMS:
        return destination_credential_name(destination_id)
    return None if account_id is None else account_credential_name(account_id)


def _readiness(enabled: bool, has_credential: bool, refused: bool) -> Readiness:
    if not enabled:
        return "disabled"
    if not has_credential:
        return "credential_missing"
    return "credential_rejected" if refused else "ready"


def _view(row: Any, credentials: dict[str, str], refused: set[str]) -> Destination:
    name = credential_name(row.platform, row.id, row.account_id)
    stored = credentials.get(name) if name else None
    usable = stored is not None and (row.account_id is None or row.account_remote_id is not None)
    expired = row.account_expired
    if row.platform == "tiktok":
        name = row.binding_credential
        stored = credentials.get(name) if name else None
        usable = stored is not None
        expired = False
    return Destination(
        zernio_bound=row.platform == "tiktok" and row.binding_credential is not None,
        id=row.id,
        platform=row.platform,
        brand_id=row.brand_id,
        label=row.label,
        enabled=row.enabled,
        auto_private=row.auto_private,
        readiness=_readiness(row.enabled, usable, name in refused or expired),
        credential_updated_at=stored,
        defaults=dict(row.defaults or {}),
        account_id=row.account_id,
    )


def _snapshot(row: Any) -> dict[str, Any]:
    return {
        "platform": row.platform,
        "brand_id": row.brand_id,
        "label": row.label,
        "enabled": row.enabled,
        "auto_private": row.auto_private,
        "defaults": dict(row.defaults or {}),
        "account_id": row.account_id,
    }


# The account's ID at the platform says that the platform confirmed it.
_ROWS = (
    select(
        table,
        zernio_binding.c.credential_name.label("binding_credential"),
        publishing_account.c.remote_id.label("account_remote_id"),
        # A token past its end is as useless as a refused one.
        func.coalesce(publishing_account.c.token_expires_at <= func.now(), False).label(
            "account_expired"
        ),
    )
    .outerjoin(publishing_account, publishing_account.c.id == table.c.account_id)
    .outerjoin(
        zernio_binding,
        (zernio_binding.c.destination_id == table.c.id)
        & (zernio_binding.c.brand_id == table.c.brand_id),
    )
)


def list_all(conn: Connection) -> list[Destination]:
    rows = conn.execute(_ROWS.order_by(table.c.platform, table.c.brand_id)).all()
    credentials, refused = present(conn), rejected(conn)
    return [_view(r, credentials, refused) for r in rows]


def get(conn: Connection, destination_id: str) -> Destination:
    row = conn.execute(_ROWS.where(table.c.id == destination_id)).one_or_none()
    if row is None:
        raise NotFoundError("No destination with this ID", code="destination.not_found")
    return _view(row, present(conn), rejected(conn))


def create(
    conn: Connection,
    *,
    destination_id: str,
    platform: str,
    brand_id: str,
    label: str,
    actor: audit.Actor,
) -> Destination:
    # A new TikTok destination starts on: choosing its account is the only setup step left, and
    # nothing is sent without a key, a binding and an approval. Other platforms start off.
    enabled = platform == "tiktok"
    try:
        with conn.begin_nested():
            conn.execute(
                insert(table).values(
                    id=destination_id,
                    platform=platform,
                    brand_id=brand_id,
                    label=label,
                    enabled=enabled,
                )
            )
    except IntegrityError:
        taken = conn.execute(select(table.c.id).where(table.c.id == destination_id)).first()
        raise ConflictError(
            "A destination with this ID already exists"
            if taken
            else "This platform and brand already have a destination",
            code="destination.exists" if taken else "destination.platform_brand_taken",
        ) from None
    audit.record(
        conn,
        actor=actor,
        action="destination.created",
        entity_type="destination",
        entity_id=destination_id,
        after={"platform": platform, "brand_id": brand_id, "label": label, "enabled": enabled},
    )
    return get(conn, destination_id)


def change(
    conn: Connection,
    destination_id: str,
    *,
    actor: audit.Actor,
    label: str | None = None,
    enabled: bool | None = None,
    auto_private: bool | None = None,
    defaults: Mapping[str, Any] | None = None,
    account_id: str | None = None,
) -> Destination:
    before = conn.execute(
        select(table).where(table.c.id == destination_id).with_for_update()
    ).one_or_none()
    if before is None:
        raise NotFoundError("No destination with this ID", code="destination.not_found")
    values: dict[str, Any] = {}
    if label is not None:
        values["label"] = label
    if enabled is not None:
        values["enabled"] = enabled
    if auto_private is not None:
        values["auto_private"] = auto_private
    if account_id is not None:
        account = conn.execute(
            select(publishing_account.c.platform).where(publishing_account.c.id == account_id)
        ).scalar_one_or_none()
        if account is None:
            raise NotFoundError("No publishing account with this ID", code="account.not_found")
        if account != before.platform:
            raise ConflictError(
                "This account belongs to another platform", code="account.platform_mismatch"
            )
        values["account_id"] = account_id
    if defaults is not None:
        # A name with a null value is removed, so the field is not sent again.
        clean = publish_metadata.check_defaults(
            {k: v for k, v in defaults.items() if v is not None}
        )
        merged = {**(before.defaults or {}), **clean}
        for name, value in defaults.items():
            if value is None:
                merged.pop(name, None)
        values["defaults"] = merged
    if before.platform == "tiktok" and values.get("auto_private"):
        raise ConflictError(
            "TikTok has no automatic private upload; every post needs the owner's approval",
            code="auto.no_private_upload",
            details={"destination": destination_id},
        )
    if values and any(getattr(before, k) != v for k, v in values.items()):
        conn.execute(
            update(table)
            .where(table.c.id == destination_id)
            .values(**values, updated_at=func.now())
        )
        audit.record(
            conn,
            actor=actor,
            action="destination.changed",
            entity_type="destination",
            entity_id=destination_id,
            before=_snapshot(before),
            after={**_snapshot(before), **values},
        )
    return get(conn, destination_id)


def remove(conn: Connection, destination_id: str, *, actor: audit.Actor) -> None:
    """Delete a disabled destination and what belongs to it; publication history stays as text."""
    before = conn.execute(
        select(table).where(table.c.id == destination_id).with_for_update()
    ).one_or_none()
    if before is None:
        raise NotFoundError("No destination with this ID", code="destination.not_found")
    if before.enabled:
        raise ConflictError(
            "Turn this destination off before deleting it",
            code="destination.delete_enabled",
            details={"destination": destination_id},
        )
    waiting = conn.execute(
        text(
            "SELECT count(*) FROM publication p WHERE p.destination = :d AND NOT EXISTS ("
            "SELECT 1 FROM publication_attempt a WHERE a.publication_id = p.id "
            "AND a.state IN ('PUBLISHED', 'FAILED'))"
        ),
        {"d": destination_id},
    ).scalar_one()
    if waiting:
        raise ConflictError(
            "This destination still has posts waiting to be sent",
            code="destination.delete_pending",
            details={"destination": destination_id, "waiting": waiting},
        )
    conn.execute(
        delete(tiktok_manual_export).where(tiktok_manual_export.c.destination_id == destination_id)
    )
    conn.execute(delete(zernio_binding).where(zernio_binding.c.destination_id == destination_id))
    credential = destination_credential_name(destination_id)
    if credential in present(conn):
        clear_credential(conn, credential, actor=actor)
    conn.execute(delete(table).where(table.c.id == destination_id))
    audit.record(
        conn,
        actor=actor,
        action="destination.deleted",
        entity_type="destination",
        entity_id=destination_id,
        before=_snapshot(before),
    )


def resolve(conn: Connection, platform: str, brand_id: str) -> Destination:
    """The destination for a platform and brand. No match is an error, never a default."""
    found = for_brand(list_all(conn), brand_id).get(platform)
    if found is None:
        raise ConflictError(
            "No destination for this platform and brand",
            code="destination.unresolved",
            details={"platform": platform, "brand_id": brand_id},
        )
    return found


@dataclass(frozen=True)
class Blocker:
    code: str
    detail: dict[str, Any]


def blocker(conn: Connection, instance_id: UUID) -> Blocker | None:
    """Why a production cannot reach a publishing destination, or ``None`` when it can.

    Only a production that came from an intake with ``target_platforms`` is checked: without
    them the engine does not know where the video should go, and the owner chooses at approval.
    """
    package = conn.execute(
        select(intake_record.c.package).where(intake_record.c.workflow_instance_id == instance_id)
    ).scalar_one_or_none()
    if package is None:
        return None
    return package_blocker(conn, package)


def package_blocker(conn: Connection, package: dict[str, Any]) -> Blocker | None:
    """Why a package has nowhere to go, or ``None`` when one requested destination is ready.

    A platform without a destination (or one that is not ready) is skipped, not an error: the
    video still goes to the destinations that are ready. Only a package none of whose requested
    platforms can be reached is held, with the first reason found.
    """
    platforms = package.get("target_platforms") or []
    if not platforms:
        return None
    brand = package.get("brand_id")
    if brand is None:
        return Blocker("destination.brand_unknown", {"target_platforms": platforms})
    first: Blocker | None = None
    for platform in platforms:
        try:
            found = resolve(conn, platform, brand)
        except ConflictError as exc:
            first = first or Blocker(exc.code, exc.details)
            continue
        if found.readiness == "ready":
            return None
        first = first or Blocker(
            f"destination.{found.readiness}",
            {"destination": found.id, "platform": platform, "brand_id": brand},
        )
    return first


def require_ready(conn: Connection, destination_id: str) -> Destination:
    """Refuse a destination that is unknown, disabled, or has no credential on file."""
    try:
        found = get(conn, destination_id)
    except NotFoundError:
        raise ConflictError(
            "This destination is not configured",
            code="destination.unknown",
            details={"destination": destination_id},
        ) from None
    if found.readiness != "ready":
        raise ConflictError(
            "This destination is not ready",
            code=f"destination.{found.readiness}",
            details={"destination": destination_id, "readiness": found.readiness},
        )
    return found
