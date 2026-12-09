"""Git sources of the inventory scanner: what to read, how often, and with whose credential.

Every source has its own credential, sealed with the service credential key and never returned.
There is no global credential and no fallback to an environment variable. Changes are audited
in the same transaction. The scanner (``ve_inventory_sync``) reads these rows; this module is the
owner's way to write them.
"""

from __future__ import annotations

import ipaddress
import re
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from ve_api.owner_auth import CurrentOwner
from ve_orchestrator.errors import NotFoundError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.vault import Vault, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.schema import MIN_SYNC_INTERVAL_SECONDS
from ve_shared.errors import VideoEnginesError

router = APIRouter(prefix="/v1/owner/inventory/sources", tags=["owner-inventory-sources"])

MAX_SECRET_BYTES = 8000
SSH_URL = re.compile(r"^(ssh://[^@/\s]+@[^/\s]+/\S+|[A-Za-z0-9._-]+@[A-Za-z0-9.-]+:\S+)$")
SourceName = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][\w .-]*$")]


class SourceNameTakenError(VideoEnginesError):
    code = "inventory.source_name_taken"
    http_status = 409


class SourceInvalidError(VideoEnginesError):
    code = "inventory.source_invalid"
    http_status = 422


def url_scheme(url: str) -> Literal["https", "ssh"]:
    """``https`` or ``ssh``; anything else, a credential in the URL, or a local host is refused."""
    if SSH_URL.match(url):
        return "ssh"
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("an https:// or ssh git URL without a user name or password in it")
    host = parts.hostname.lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if host == "localhost" or host.endswith(".local"):
            raise ValueError("a public host name") from None
    else:
        if not address.is_global:
            raise ValueError("a public host address")
    return "https"


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: SourceName
    url: Annotated[str, Field(min_length=1, max_length=500)]
    branch: Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[\w./-]+$")] = "main"
    layout: Literal["video_editorial"] = "video_editorial"
    enabled: bool = True
    interval_seconds: Annotated[int, Field(ge=MIN_SYNC_INTERVAL_SECONDS)] | None = None
    host_keys: Annotated[str, Field(max_length=4000)] | None = None

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        url_scheme(value)
        return value

    @model_validator(mode="after")
    def _ssh_needs_host_keys(self) -> SourceIn:
        if url_scheme(self.url) == "ssh" and not (self.host_keys or "").strip():
            raise ValueError("an ssh source needs host_keys (known_hosts lines)")
        return self


class SourcePatch(BaseModel):
    """Only what is sent changes. ``interval_seconds`` null makes the source manual only."""

    model_config = ConfigDict(extra="forbid")

    name: SourceName | None = None
    branch: Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[\w./-]+$")] | None = None
    enabled: bool | None = None
    interval_seconds: Annotated[int, Field(ge=MIN_SYNC_INTERVAL_SECONDS)] | None = None
    host_keys: Annotated[str, Field(max_length=4000)] | None = None


class CredentialIn(BaseModel):
    """Write-only: nothing the API returns contains ``value``."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["https_token", "ssh_key"]
    value: SecretStr
    owner_label: Annotated[str, Field(min_length=1, max_length=64)] | None = None

    @field_validator("value")
    @classmethod
    def _clean(cls, secret: SecretStr) -> SecretStr:
        # A pasted value often ends in a newline; an ssh key must keep its own.
        text_value = secret.get_secret_value().strip() + "\n"
        if len(text_value.encode()) > MAX_SECRET_BYTES or len(text_value.strip()) < 8:
            raise ValueError(f"a value of 8 to {MAX_SECRET_BYTES} bytes")
        return SecretStr(text_value)

    @model_validator(mode="after")
    def _shape(self) -> CredentialIn:
        value = self.value.get_secret_value()
        if self.kind == "ssh_key" and "PRIVATE KEY" not in value.splitlines()[0]:
            raise ValueError("an ssh_key must be a private key in PEM or OpenSSH format")
        if self.kind == "https_token" and "\n" in value.strip():
            raise ValueError("an https_token is one line")
        return self


class CredentialState(BaseModel):
    kind: str
    owner_label: str | None
    updated_at: datetime


class RunOut(BaseModel):
    id: int
    trigger: str
    started_at: datetime
    finished_at: datetime | None
    result: str
    commit: str | None
    found: int | None
    registered: int | None
    reason_code: str | None


class SourceOut(BaseModel):
    id: UUID
    name: str
    url: str
    branch: str
    layout: str
    enabled: bool
    interval_seconds: int | None
    host_keys: str | None
    next_run_at: datetime | None
    sync_requested_at: datetime | None
    credential: CredentialState | None
    last_run: RunOut | None


def credential_name(source_id: UUID) -> str:
    """The name bound into the sealed value, so it cannot be moved to another source."""
    return f"inventory_source:{source_id}"


def _out(conn: Connection, row: Any) -> SourceOut:
    credential = conn.execute(
        text(
            "SELECT kind, owner_label, updated_at FROM inventory_source_credential "
            "WHERE source_id = :s"
        ),
        {"s": row.id},
    ).one_or_none()
    run = conn.execute(
        text(
            "SELECT id, trigger, started_at, finished_at, result, commit, found, registered, "
            "reason_code FROM inventory_source_run WHERE source_id = :s "
            "ORDER BY started_at DESC, id DESC LIMIT 1"
        ),
        {"s": row.id},
    ).one_or_none()
    return SourceOut(
        id=row.id,
        name=row.name,
        url=row.url,
        branch=row.branch,
        layout=row.layout,
        enabled=row.enabled,
        interval_seconds=row.interval_seconds,
        host_keys=row.host_keys,
        next_run_at=row.next_run_at,
        sync_requested_at=row.sync_requested_at,
        credential=CredentialState(
            kind=credential.kind,
            owner_label=credential.owner_label,
            updated_at=credential.updated_at,
        )
        if credential
        else None,
        last_run=RunOut(**run._mapping) if run else None,
    )


def _row(conn: Connection, source_id: UUID) -> Any:
    row = conn.execute(
        text("SELECT * FROM inventory_source WHERE id = :s"), {"s": source_id}
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such source", code="inventory.source_not_found")
    return row


def _vault(request: Request) -> Vault:
    vault: Vault | None = request.app.state.vault
    if vault is None:
        raise VaultUnavailableError("No credential key is configured")
    return vault


def _audit(conn: Connection, who: Any, action: str, source_id: object, **after: object) -> None:
    audit.record(
        conn,
        actor=who.actor,
        action=action,
        entity_type="inventory_source",
        entity_id=source_id,
        after=dict(after),
    )


@router.get("")
def list_sources(request: Request, who: CurrentOwner) -> list[SourceOut]:
    with request.app.state.engine.connect() as conn:
        rows = conn.execute(text("SELECT * FROM inventory_source ORDER BY name")).all()
        return [_out(conn, row) for row in rows]


@router.post("", status_code=201)
def create_source(request: Request, body: SourceIn, who: CurrentOwner) -> SourceOut:
    now = utcnow()
    first = now + timedelta(seconds=body.interval_seconds) if body.interval_seconds else None
    try:
        with request.app.state.engine.begin() as conn:
            row = conn.execute(
                text(
                    "INSERT INTO inventory_source (name, url, branch, layout, enabled, "
                    "interval_seconds, host_keys, next_run_at) VALUES (:name, :url, :branch, "
                    ":layout, :enabled, :interval, :host_keys, :next) RETURNING *"
                ),
                {
                    **body.model_dump(exclude={"interval_seconds"}),
                    "interval": body.interval_seconds,
                    "next": first,
                },
            ).one()
            _audit(conn, who, "inventory.source_created", row.id, name=body.name, url=body.url)
            return _out(conn, row)
    except IntegrityError:
        raise SourceNameTakenError(f"A source named {body.name} already exists") from None


@router.patch("/{source_id}")
def update_source(
    request: Request, source_id: UUID, body: SourcePatch, who: CurrentOwner
) -> SourceOut:
    changes = body.model_dump(exclude_unset=True)
    try:
        with request.app.state.engine.begin() as conn:
            row = _row(conn, source_id)
            if "interval_seconds" in changes:
                seconds = changes["interval_seconds"]
                changes["next_run_at"] = utcnow() + timedelta(seconds=seconds) if seconds else None
            if changes:
                # Column names come from the fixed model above, never from the request text.
                sets = ", ".join(f"{column} = :{column}" for column in changes)
                conn.execute(
                    text(f"UPDATE inventory_source SET {sets}, updated_at = now() WHERE id = :id"),  # noqa: S608
                    {**changes, "id": source_id},
                )
                _audit(conn, who, "inventory.source_updated", source_id, fields=sorted(changes))
            return _out(conn, _row(conn, source_id) if changes else row)
    except IntegrityError:
        raise SourceNameTakenError("Another source already has this name") from None


@router.delete("/{source_id}", status_code=204)
def delete_source(request: Request, source_id: UUID, who: CurrentOwner) -> None:
    with request.app.state.engine.begin() as conn:
        row = _row(conn, source_id)
        conn.execute(text("DELETE FROM inventory_source WHERE id = :s"), {"s": source_id})
        _audit(conn, who, "inventory.source_deleted", source_id, name=row.name)


@router.put("/{source_id}/credential", status_code=204)
def set_credential(
    request: Request, source_id: UUID, body: CredentialIn, who: CurrentOwner
) -> None:
    vault = _vault(request)
    with request.app.state.engine.begin() as conn:
        row = _row(conn, source_id)
        if url_scheme(row.url) != ("ssh" if body.kind == "ssh_key" else "https"):
            raise SourceInvalidError(f"A {body.kind} does not fit the URL of this source")
        conn.execute(
            text(
                "INSERT INTO inventory_source_credential (source_id, kind, ciphertext, key_id, "
                "owner_label) VALUES (:s, :kind, :sealed, :key, :label) "
                "ON CONFLICT (source_id) DO UPDATE SET kind = :kind, ciphertext = :sealed, "
                "key_id = :key, owner_label = :label, updated_at = now()"
            ),
            {
                "s": source_id,
                "kind": body.kind,
                "sealed": vault.seal(credential_name(source_id), body.value.get_secret_value()),
                "key": vault.key_id,
                "label": body.owner_label,
            },
        )
        _audit(conn, who, "inventory.source_credential_set", source_id, kind=body.kind)


@router.delete("/{source_id}/credential", status_code=204)
def clear_credential(request: Request, source_id: UUID, who: CurrentOwner) -> None:
    with request.app.state.engine.begin() as conn:
        _row(conn, source_id)
        conn.execute(
            text("DELETE FROM inventory_source_credential WHERE source_id = :s"), {"s": source_id}
        )
        _audit(conn, who, "inventory.source_credential_cleared", source_id)


@router.post("/{source_id}/sync", status_code=202)
def request_sync(request: Request, source_id: UUID, who: CurrentOwner) -> SourceOut:
    """Ask for a sync now. The scanner picks it up on its next pass."""
    with request.app.state.engine.begin() as conn:
        row = _row(conn, source_id)
        if not row.enabled:
            raise SourceInvalidError("A disabled source cannot be synced")
        conn.execute(
            text("UPDATE inventory_source SET sync_requested_at = now() WHERE id = :s"),
            {"s": source_id},
        )
        _audit(conn, who, "inventory.source_sync_requested", source_id)
        return _out(conn, _row(conn, source_id))


@router.get("/{source_id}/runs")
def list_runs(
    request: Request,
    source_id: UUID,
    who: CurrentOwner,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[RunOut]:
    with request.app.state.engine.connect() as conn:
        _row(conn, source_id)
        rows = conn.execute(
            text(
                "SELECT id, trigger, started_at, finished_at, result, commit, found, registered, "
                "reason_code FROM inventory_source_run WHERE source_id = :s "
                "ORDER BY started_at DESC, id DESC LIMIT :n"
            ),
            {"s": source_id, "n": limit},
        )
        return [RunOut(**row._mapping) for row in rows]
