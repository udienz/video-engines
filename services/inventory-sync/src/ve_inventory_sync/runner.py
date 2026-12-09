"""One sync of one source: lease it, clone it, scan it, register what was found, record the run."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import Engine, text

from ve_inventory_sync import SERVICE_NAME
from ve_inventory_sync.config import SyncSettings
from ve_inventory_sync.gitfetch import Credential, FetchError, checkout
from ve_inventory_sync.scan import Found, scan
from ve_orchestrator.vault import Vault, VaultOpenError, VaultUnavailableError

LOG = logging.getLogger(SERVICE_NAME)


@dataclass(frozen=True)
class Leased:
    source: Any
    run_id: int
    trigger: str
    started_at: datetime


def lease_next(engine: Engine, settings: SyncSettings, now: datetime) -> Leased | None:
    """The next source that is due, locked for this runner; another runner skips it."""
    with engine.begin() as conn:
        row = conn.execute(
            text(
                "SELECT *, (sync_requested_at IS NOT NULL) AS manual FROM inventory_source "
                "WHERE (locked_until IS NULL OR locked_until < :now) AND ("
                "  sync_requested_at IS NOT NULL OR (enabled AND interval_seconds IS NOT NULL "
                "  AND (next_run_at IS NULL OR next_run_at <= :now))) "
                "ORDER BY sync_requested_at NULLS LAST, next_run_at NULLS FIRST "
                "LIMIT 1 FOR UPDATE SKIP LOCKED"
            ),
            {"now": now},
        ).one_or_none()
        if row is None:
            return None
        conn.execute(
            text("UPDATE inventory_source SET locked_until = :until WHERE id = :s"),
            {"until": now + timedelta(seconds=settings.lease_seconds), "s": row.id},
        )
        trigger = "manual" if row.manual else "schedule"
        run_id = conn.execute(
            text(
                "INSERT INTO inventory_source_run (source_id, trigger, started_at, result) "
                "VALUES (:s, :t, :now, 'running') RETURNING id"
            ),
            {"s": row.id, "t": trigger, "now": now},
        ).scalar_one()
    return Leased(source=row, run_id=run_id, trigger=trigger, started_at=now)


def _credential(engine: Engine, vault: Vault | None, source_id: UUID) -> Credential | None:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT kind, ciphertext FROM inventory_source_credential WHERE source_id = :s"),
            {"s": source_id},
        ).one_or_none()
    if row is None:
        return None
    if vault is None:
        raise VaultUnavailableError("No credential key is configured")
    # A pasted token often carries a trailing newline; an SSH key is re-terminated when written.
    value = vault.open(f"inventory_source:{source_id}", bytes(row.ciphertext)).strip()
    return Credential(row.kind, value)


def _body(source: Any, commit: str, item: Found, now: datetime) -> dict[str, object]:
    body: dict[str, object] = {
        "schema_version": 1,
        "package_id": item.package_id,
        "package_revision": item.package_revision,
        "artifact_type": item.artifact_type,
        "repository": {
            "url": source.url,
            "path": item.path,
            "branch": source.branch,
            "commit": commit,
        },
        "observed_at": now.isoformat(),
    }
    if item.topic_id:
        body["topic_id"] = item.topic_id
    return body


def register_all(
    client: httpx.Client,
    headers: dict[str, str],
    source: Any,
    commit: str,
    found: list[Found],
    now: datetime,
) -> tuple[int, int]:
    """(registered, rejected). A rejected item is skipped; a refused credential stops the run."""
    registered = rejected = 0
    for item in found:
        reply = client.post("/v1/inventory", json=_body(source, commit, item, now), headers=headers)
        if reply.status_code in (401, 403):
            raise FetchError("inventory.token_refused")
        if reply.is_success:
            registered += 1
        else:
            rejected += 1
            LOG.warning(
                "item rejected",
                extra={"fields": {"package_id": item.package_id, "status": reply.status_code}},
            )
    return registered, rejected


def run_one(
    engine: Engine,
    settings: SyncSettings,
    vault: Vault | None,
    leased: Leased,
    client: httpx.Client | None = None,
) -> None:
    source = leased.source
    found: list[Found] = []
    commit: str | None = None
    registered = 0
    reason: str | None = None
    try:
        credential = _credential(engine, vault, source.id)
        with checkout(
            source.url,
            source.branch,
            credential,
            source.host_keys,
            timeout=settings.git_timeout_seconds,
        ) as repo:
            commit = repo.commit
            found = scan(
                repo.root, max_files=settings.max_files, max_file_bytes=settings.max_file_bytes
            )
        headers = {"Authorization": f"Bearer {settings.inventory_token.get_secret_value()}"}
        # Tests pass a client bound to an in-process API.
        own = client or httpx.Client(base_url=settings.inventory_url, timeout=30)
        try:
            registered, rejected = register_all(
                own, headers, source, commit, found, datetime.now(UTC)
            )
        finally:
            if client is None:
                own.close()
        if rejected:
            reason = "inventory.items_rejected"
    except FetchError as exc:
        reason = exc.reason_code
    except (VaultUnavailableError, VaultOpenError) as exc:
        reason = exc.code
    except httpx.HTTPError:
        reason = "inventory.api_unreachable"
    except ValueError:
        reason = "source.too_many_files"
    except Exception:
        LOG.exception("sync failed", extra={"fields": {"source": source.name}})
        reason = "source.unexpected_error"
    finish(engine, leased, commit, len(found), registered, reason)


def finish(
    engine: Engine,
    leased: Leased,
    commit: str | None,
    found: int,
    registered: int,
    reason: str | None,
) -> None:
    now = datetime.now(UTC)
    source = leased.source
    with engine.begin() as conn:
        conn.execute(
            text(
                'UPDATE inventory_source_run SET finished_at = :now, result = :r, "commit" = :c, '
                "found = :f, registered = :g, reason_code = :why WHERE id = :id"
            ),
            {
                "now": now,
                "r": "failed" if reason else "ok",
                "c": commit,
                "f": found,
                "g": registered,
                "why": reason,
                "id": leased.run_id,
            },
        )
        # A request made while this run was going stays for the next one.
        conn.execute(
            text(
                "UPDATE inventory_source SET locked_until = NULL, "
                "sync_requested_at = CASE WHEN sync_requested_at <= :started THEN NULL "
                "ELSE sync_requested_at END, "
                "next_run_at = CASE WHEN interval_seconds IS NULL THEN NULL "
                "ELSE :now + make_interval(secs => interval_seconds) END WHERE id = :s"
            ),
            {"started": leased.started_at, "now": now, "s": source.id},
        )
    LOG.info(
        "sync finished",
        extra={
            "fields": {
                "source": source.name,
                "found": found,
                "registered": registered,
                "reason_code": reason,
            }
        },
    )


def run_due(
    engine: Engine,
    settings: SyncSettings,
    vault: Vault | None,
    client: httpx.Client | None = None,
) -> int:
    """Run every source that is due now, one after the other. Returns how many ran."""
    ran = 0
    seen: set[UUID] = set()
    while (leased := lease_next(engine, settings, datetime.now(UTC))) is not None:
        if leased.source.id in seen:
            # A request made during its run is for the next pass, not for a spin on this one.
            release(engine, leased)
            break
        seen.add(leased.source.id)
        run_one(engine, settings, vault, leased, client)
        ran += 1
    return ran


def release(engine: Engine, leased: Leased) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE inventory_source SET locked_until = NULL WHERE id = :s"),
            {"s": leased.source.id},
        )
        conn.execute(text("DELETE FROM inventory_source_run WHERE id = :r"), {"r": leased.run_id})
