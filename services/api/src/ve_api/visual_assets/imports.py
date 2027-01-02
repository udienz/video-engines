"""Importing candidates: the manifest, its preflight, and the work one item does.

An import is a batch of items. The bytes arrive first — the raw upload endpoint of the registry,
or a bounded HTTPS download here — and each item then becomes an asset version through the same
registry the owner uses by hand: the same deduplication, the same immutable version, the same
technical validation row. What is unsafe is stored and quarantined, not dropped: the evidence of a
refusal is worth keeping.

Nothing here calls a model. The same bytes and the same manifest produce the same rows.
"""

from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine, Row, text

from ve_api.visual_assets import fetch, registry, storage, validation
from ve_api.visual_assets.models import Sha256
from ve_api.visual_assets.settings import MIB, VisualAssetSettings, effective
from ve_artifacts import ArtifactStore
from ve_orchestrator import artifacts
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit

ARTIFACT_TYPE = "visual.asset"
MANIFEST_VERSION = 1
VALIDATOR_VERSION = "visual.assets.import@1"
ITEM_KEY = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
SLUG_SAFE = re.compile(r"[^a-z0-9]+")
ROLE_BY_FAMILY = {
    "raster": "image",
    "svg": "image",
    "glb": "model",
    "gltf": "model",
    "audio": "audio",
}


class ImportSource(BaseModel):
    """Where an item's bytes are: uploaded already, published at a URL, or both."""

    kind: Literal["upload", "url", "original"] = "upload"
    artifact_id: UUID | None = None
    sha256: Sha256 | None = None
    url: Annotated[str | None, Field(default=None, max_length=2048)] = None
    expected_sha256: Sha256 | None = None
    expected_bytes: Annotated[int | None, Field(default=None, ge=0)] = None

    def issue(self) -> str | None:
        if self.kind == "url":
            return None if self.url else "source.url_missing"
        if self.artifact_id is None and self.sha256 is None:
            return "source.bytes_missing"
        return None


class ImportItem(BaseModel):
    """One candidate. The licence is recorded as stated; nothing is assumed about it."""

    item_key: Annotated[str, Field(min_length=1, max_length=64)]
    name: Annotated[str, Field(min_length=1, max_length=200)]
    category: Annotated[str, Field(min_length=1, max_length=64)] = "uncategorised"
    tags: list[str] = Field(default_factory=list)
    description: Annotated[str | None, Field(default=None, max_length=4000)] = None
    format: Annotated[str | None, Field(default=None, max_length=63)] = None
    source: ImportSource = Field(default_factory=ImportSource)
    creator: Annotated[str | None, Field(default=None, max_length=512)] = None
    license_id: Annotated[str | None, Field(default=None, max_length=128)] = None
    license_url: Annotated[str | None, Field(default=None, max_length=2048)] = None
    attribution: Annotated[str | None, Field(default=None, max_length=2048)] = None
    evidence_artifact_id: UUID | None = None
    commercial_use: bool | None = None
    redistribution: bool | None = None
    derivative_allowed: bool | None = None
    preview: bool = False
    demand_ids: list[str] = Field(default_factory=list)

    def licence(self) -> bool:
        return bool(self.license_id or self.license_url)


class ImportManifest(BaseModel):
    """Manifest version 1 (execution runbook B01). Unknown fields are refused."""

    model_config = {"extra": "forbid"}

    schema_version: Literal[1] = 1
    preview: bool = False
    items: list[ImportItem] = Field(min_length=1)


class PreflightIssue(BaseModel):
    item_key: str | None = None
    code: str
    message: str
    field: str | None = None


class PreflightItem(BaseModel):
    item_key: str
    ok: bool
    existing_version_id: UUID | None = None
    issues: list[PreflightIssue] = Field(default_factory=list)


class PreflightResult(BaseModel):
    ok: bool
    items: list[PreflightItem]
    issues: list[PreflightIssue] = Field(default_factory=list)
    limits: dict[str, int] = Field(default_factory=dict)


class BatchItemView(BaseModel):
    id: UUID
    item_key: str
    state: str
    name: str
    asset_id: UUID | None = None
    version_id: UUID | None = None
    quarantined: bool = False
    error_code: str | None = None
    error_detail: dict[str, Any] = Field(default_factory=dict)
    attempts: int = 0
    updated_at: datetime


class BatchView(BaseModel):
    id: UUID
    status: str
    total: int
    succeeded: int
    failed: int
    created_at: datetime
    updated_at: datetime
    items: list[BatchItemView] = Field(default_factory=list)


@dataclass(frozen=True)
class Outcome:
    """What one item did. A refusal is an outcome too, with the code that says why."""

    ok: bool
    asset_id: UUID | None = None
    version_id: UUID | None = None
    code: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    reused: bool = False
    quarantined: bool = False


def actor_of(created_by: str) -> audit.Actor:
    kind, _, ident = created_by.partition(":")
    return audit.Actor("user" if kind == "user" else "system", ident or created_by)


def slug_for(name: str, sha256: str) -> str:
    base = SLUG_SAFE.sub("-", name.strip().lower()).strip("-")[:48] or "asset"
    if not base[0].isalpha():
        base = f"a-{base}"[:48]
    return f"{base[:53]}-{sha256[:8]}"


# --- preflight ---------------------------------------------------------------------------------


def preflight(
    conn: Connection, manifest: ImportManifest, settings: VisualAssetSettings
) -> PreflightResult:
    """Validate the manifest itself and what the database can already answer, without bytes."""
    settings = effective(conn, settings)
    issues: list[PreflightIssue] = []
    if len(manifest.items) > settings.max_batch_items:
        issues.append(
            PreflightIssue(
                code="batch.too_large",
                message=f"A batch holds at most {settings.max_batch_items} items",
            )
        )
    seen: set[str] = set()
    items: list[PreflightItem] = []
    for item in manifest.items:
        found: list[PreflightIssue] = []
        if not ITEM_KEY.match(item.item_key):
            found.append(
                PreflightIssue(
                    item_key=item.item_key,
                    code="item.key_invalid",
                    field="item_key",
                    message="Use 1-64 lowercase letters, digits, dot, dash or underscore",
                )
            )
        if item.item_key in seen:
            found.append(
                PreflightIssue(
                    item_key=item.item_key,
                    code="item.key_duplicate",
                    field="item_key",
                    message="Another item in this batch already uses this key",
                )
            )
        seen.add(item.item_key)
        source_issue = item.source.issue()
        if source_issue:
            found.append(
                PreflightIssue(
                    item_key=item.item_key,
                    code=source_issue,
                    field="source",
                    message="Give the uploaded artifact, its SHA-256, or an https URL",
                )
            )
        if item.source.url and not item.source.url.lower().startswith("https://"):
            found.append(
                PreflightIssue(
                    item_key=item.item_key,
                    code="visual.url_scheme",
                    field="source.url",
                    message="Only an https URL can be imported",
                )
            )
        if item.evidence_artifact_id is not None and not _artifact_exists(
            conn, item.evidence_artifact_id
        ):
            found.append(
                PreflightIssue(
                    item_key=item.item_key,
                    code="source.evidence_missing",
                    field="evidence_artifact_id",
                    message="No artifact with that id",
                )
            )
        existing = _version_by_sha(conn, item.source.expected_sha256 or item.source.sha256)
        items.append(
            PreflightItem(
                item_key=item.item_key,
                ok=not found,
                existing_version_id=existing.version_id if existing else None,
                issues=found,
            )
        )
        issues.extend(found)
    return PreflightResult(
        ok=not issues,
        items=items,
        issues=issues,
        limits={
            "max_batch_items": settings.max_batch_items,
            "max_item_bytes": settings.max_item_bytes,
            "max_texture_dimension": settings.max_texture_dimension,
        },
    )


def _artifact_exists(conn: Connection, artifact_id: UUID) -> bool:
    return (
        conn.execute(
            text("SELECT 1 FROM artifact WHERE id = :id AND state = 'PROMOTED'"),
            {"id": artifact_id},
        ).one_or_none()
        is not None
    )


@dataclass(frozen=True)
class _KnownVersion:
    asset_id: UUID
    version_id: UUID


def _version_by_sha(conn: Connection, sha256: str | None) -> _KnownVersion | None:
    if not sha256:
        return None
    row = conn.execute(
        text(
            "SELECT asset_id, id FROM visual_asset_version WHERE sha256 = :sha "
            "ORDER BY created_at, id LIMIT 1"
        ),
        {"sha": sha256},
    ).one_or_none()
    if row is None:
        return None
    return _KnownVersion(row.asset_id, row.id)


# --- creating a batch --------------------------------------------------------------------------


def create_batch(
    conn: Connection,
    *,
    manifest: ImportManifest,
    client_key: str | None,
    actor: audit.Actor,
    now: datetime,
) -> tuple[UUID, bool]:
    """Insert the batch, its items and one import job per item. Returns (id, created)."""
    if client_key:
        existing = conn.execute(
            text("SELECT id FROM visual_asset_batch WHERE client_key = :key"),
            {"key": client_key},
        ).one_or_none()
        if existing is not None:
            return existing.id, False
    batch_id = uuid4()
    conn.execute(
        text(
            "INSERT INTO visual_asset_batch (id, client_key, status, total, succeeded, failed, "
            "created_by, created_at, updated_at) VALUES (:id, :key, 'queued', :total, 0, 0, :by, "
            ":now, :now)"
        ),
        {
            "id": batch_id,
            "key": client_key,
            "total": len(manifest.items),
            "by": f"{actor.type}:{actor.id}",
            "now": now,
        },
    )
    for item in manifest.items:
        item_id = uuid4()
        payload = item.model_dump(mode="json")
        payload["preview"] = manifest.preview or item.preview
        conn.execute(
            text(
                "INSERT INTO visual_asset_batch_item (id, batch_id, item_key, state, payload, "
                "attempts, created_at, updated_at) VALUES (:id, :batch, :key, 'queued', "
                "CAST(:payload AS jsonb), 0, :now, :now)"
            ),
            {
                "id": item_id,
                "batch": batch_id,
                "key": item.item_key,
                "payload": json.dumps(payload),
                "now": now,
            },
        )
        conn.execute(
            text(
                "INSERT INTO visual_asset_job (id, kind, status, batch_id, batch_item_id, "
                "params, attempts, next_attempt_at, generation, created_by, created_at, "
                "updated_at) VALUES (:id, 'import', 'queued', :batch, :item, "
                "CAST(:params AS jsonb), 0, :now, 0, :by, :now, :now)"
            ),
            {
                "id": uuid4(),
                "batch": batch_id,
                "item": item_id,
                "params": json.dumps({"batch_item_id": str(item_id)}),
                "by": f"{actor.type}:{actor.id}",
                "now": now,
            },
        )
    audit.record(
        conn,
        actor=actor,
        action="visual_asset.batch.created",
        entity_type="visual_asset_batch",
        entity_id=batch_id,
        after={"items": len(manifest.items), "client_key": client_key},
    )
    return batch_id, True


def batch(conn: Connection, batch_id: UUID) -> BatchView:
    from ve_orchestrator.errors import NotFoundError

    row = conn.execute(
        text(
            "SELECT id, status, total, succeeded, failed, created_at, updated_at "
            "FROM visual_asset_batch WHERE id = :id"
        ),
        {"id": batch_id},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such import batch", code="visual.batch_not_found")
    items = list(
        conn.execute(
            text(
                """
                SELECT i.id, i.item_key, i.state, i.asset_id, i.version_id, i.error_code,
                       i.error_detail, i.attempts, i.updated_at, i.payload->>'name' AS name,
                       v.status AS version_status
                  FROM visual_asset_batch_item i
                  LEFT JOIN visual_asset_version v ON v.id = i.version_id
                 WHERE i.batch_id = :id ORDER BY i.created_at, i.item_key
                """
            ),
            {"id": batch_id},
        )
    )
    return BatchView(
        id=row.id,
        status=row.status,
        total=row.total,
        succeeded=row.succeeded,
        failed=row.failed,
        created_at=row.created_at,
        updated_at=row.updated_at,
        items=[
            BatchItemView(
                id=item.id,
                item_key=item.item_key,
                state=item.state,
                name=item.name or item.item_key,
                asset_id=item.asset_id,
                version_id=item.version_id,
                quarantined=str(item.version_status or "") == "quarantined",
                error_code=item.error_code,
                error_detail=item.error_detail or {},
                attempts=item.attempts,
                updated_at=item.updated_at,
            )
            for item in items
        ],
    )


def retry_failed(conn: Connection, batch_id: UUID, actor: audit.Actor, now: datetime) -> int:
    """Queue the failed items of a batch again. Their successes are left as they are."""
    rows = list(
        conn.execute(
            text(
                "SELECT id FROM visual_asset_batch_item WHERE batch_id = :id AND state = 'failed'"
            ),
            {"id": batch_id},
        )
    )
    for row in rows:
        conn.execute(
            text(
                "UPDATE visual_asset_batch_item SET state = 'queued', error_code = NULL, "
                "error_detail = '{}'::jsonb, updated_at = :now WHERE id = :id"
            ),
            {"id": row.id, "now": now},
        )
        conn.execute(
            text(
                "UPDATE visual_asset_job SET status = 'queued', reason = NULL, attempts = 0, "
                "next_attempt_at = :now, updated_at = :now "
                "WHERE batch_item_id = :item AND status IN ('failed', 'cancelled', 'needs_action')"
            ),
            {"item": row.id, "now": now},
        )
    if rows:
        conn.execute(
            text(
                "UPDATE visual_asset_batch SET status = 'queued', updated_at = :now WHERE id = :id"
            ),
            {"id": batch_id, "now": now},
        )
        audit.record(
            conn,
            actor=actor,
            action="visual_asset.batch.retried",
            entity_type="visual_asset_batch",
            entity_id=batch_id,
            after={"items": len(rows)},
        )
    return len(rows)


def cancel_batch(conn: Connection, batch_id: UUID, actor: audit.Actor, now: datetime) -> int:
    """Cancel what has not run. An item already imported keeps its asset."""
    rows = list(
        conn.execute(
            text(
                "SELECT id FROM visual_asset_batch_item WHERE batch_id = :id "
                "AND state IN ('queued', 'running')"
            ),
            {"id": batch_id},
        )
    )
    for row in rows:
        conn.execute(
            text(
                "UPDATE visual_asset_batch_item SET state = 'cancelled', updated_at = :now "
                "WHERE id = :id"
            ),
            {"id": row.id, "now": now},
        )
        conn.execute(
            text(
                "UPDATE visual_asset_job SET status = 'cancelled', finished_at = :now, "
                "updated_at = :now WHERE batch_item_id = :item "
                "AND status IN ('queued', 'retry_wait', 'paused')"
            ),
            {"item": row.id, "now": now},
        )
    if rows:
        _refresh_batch(conn, batch_id, now)
        audit.record(
            conn,
            actor=actor,
            action="visual_asset.batch.cancelled",
            entity_type="visual_asset_batch",
            entity_id=batch_id,
            after={"items": len(rows)},
        )
    return len(rows)


def _refresh_batch(conn: Connection, batch_id: UUID, now: datetime) -> None:
    counts = conn.execute(
        text(
            """
            SELECT count(*) AS total,
                   count(*) FILTER (WHERE state = 'succeeded') AS succeeded,
                   count(*) FILTER (WHERE state = 'failed') AS failed,
                   count(*) FILTER (WHERE state IN ('queued', 'running')) AS open
              FROM visual_asset_batch_item WHERE batch_id = :id
            """
        ),
        {"id": batch_id},
    ).one()
    if counts.open:
        status = "running" if counts.succeeded or counts.failed else "queued"
    elif counts.failed and counts.succeeded:
        status = "partial"
    elif counts.failed:
        status = "failed"
    else:
        status = "succeeded"
    conn.execute(
        text(
            "UPDATE visual_asset_batch SET status = :status, total = :total, succeeded = :ok, "
            "failed = :failed, updated_at = :now WHERE id = :id"
        ),
        {
            "id": batch_id,
            "status": status,
            "total": counts.total,
            "ok": counts.succeeded,
            "failed": counts.failed,
            "now": now,
        },
    )


# --- one item ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Deps:
    """Everything the work needs that is not a row: the store, its bounds and its owner."""

    engine: Engine
    store: ArtifactStore
    storage: StorageSettings
    settings: VisualAssetSettings
    owner: str = "visual-asset-studio"
    vault: Any = None
    acquire_router: Any = None
    acquire_fetch: Any = None
    look_router: Any = None  # stands in for the picture reader in tests
    recipe_router: Any = None  # stands in for the recipe writer in tests


def process_item(
    deps: Deps,
    *,
    batch_item_id: UUID,
    actor: audit.Actor,
    now: datetime,
) -> Outcome:
    """Import one candidate. The download and the checks happen before the transaction."""
    with deps.engine.connect() as conn:
        row = conn.execute(
            text("SELECT batch_id, payload FROM visual_asset_batch_item WHERE id = :id"),
            {"id": batch_item_id},
        ).one_or_none()
        deps = replace(deps, settings=effective(conn, deps.settings))
    if row is None:
        return Outcome(ok=False, code="visual.batch_item_not_found", detail={})
    try:
        item = ImportItem.model_validate(row.payload)
    except ValueError as exc:
        return _finish(deps, batch_item_id, actor, now, _failed("visual.item_invalid", str(exc)))

    with tempfile.TemporaryDirectory(prefix="visual-import-") as scratch:
        try:
            path, sha256, size, artifact_id = _materialize(deps, item, Path(scratch), actor)
        except fetch.DownloadError as exc:
            return _finish(
                deps,
                batch_item_id,
                actor,
                now,
                _failed(exc.code, exc.message),
            )
        except UnprocessableError as exc:
            return _finish(
                deps,
                batch_item_id,
                actor,
                now,
                _failed(exc.code, str(exc)),
            )
        if size > deps.settings.max_item_bytes:
            return _finish(
                deps,
                batch_item_id,
                actor,
                now,
                _failed(
                    "file.too_large",
                    f"The file is larger than {deps.settings.max_item_bytes // MIB} MB",
                    {"bytes": size, "limit_mb": deps.settings.max_item_bytes // MIB},
                ),
            )
        check = validation.inspect(
            path,
            declared=item.format,
            max_bytes=deps.settings.max_item_bytes,
            max_pixels=deps.settings.max_image_pixels,
            max_texture=deps.settings.max_texture_dimension,
            max_svg_bytes=deps.settings.max_svg_bytes,
        )
        if check.detail.get("issue") == "texture.too_large":
            # Not kept as evidence: the bytes are sound, and a raised limit lets them in.
            refused = _failed("texture.too_large", str(check.detail["message"]), check.detail)
            return _finish(deps, batch_item_id, actor, now, refused)
        return _record(deps, item, actor, now, batch_item_id, artifact_id, sha256, size, check)


def _materialize(
    deps: Deps, item: ImportItem, scratch: Path, actor: audit.Actor
) -> tuple[Path, str, int, UUID]:
    """The bytes on disk, their SHA-256 and size, and the artifact that holds them."""
    if item.source.kind == "url" and item.source.url:
        body = fetch.download(
            item.source.url,
            limit=deps.settings.max_item_bytes,
            timeout=deps.settings.download_timeout_seconds,
            max_redirects=deps.settings.download_max_redirects,
        )
        if body[:512].lstrip().lower().startswith((b"<!doctype html", b"<html")):
            raise UnprocessableError(
                "The address is a web page, not a file. Use Acquire Resources for a page, "
                "or give the file's direct download address",
                code="visual.url_is_page",
            )
        path = scratch / "download"
        path.write_bytes(body)
        sha256, size = storage.measure(path)
        if item.source.expected_sha256 and item.source.expected_sha256 != sha256:
            raise UnprocessableError(
                "The downloaded bytes have another SHA-256",
                code="visual.sha_mismatch",
                details={"expected": item.source.expected_sha256, "found": sha256},
            )
        if item.source.expected_bytes is not None and item.source.expected_bytes != size:
            raise UnprocessableError(
                "The downloaded bytes are another size",
                code="visual.size_mismatch",
                details={"expected": item.source.expected_bytes, "found": size},
            )
        media_type = _declared_media_type(item)
        asset = _store_bytes(deps, body, media_type=media_type, actor=actor)
        stored = storage.readable_path(deps.store, _object_key(deps, asset.artifact_id))
        return stored, asset.sha256, asset.size_bytes, asset.artifact_id

    artifact: Row[Any] | None = None
    with deps.engine.connect() as conn:
        if item.source.artifact_id is not None:
            artifact = registry.artifact_row(conn, item.source.artifact_id)
        elif item.source.sha256 is not None:
            artifact = conn.execute(
                text(
                    "SELECT id, state, sha256, size_bytes, media_type, object_key FROM artifact "
                    "WHERE sha256 = :sha AND artifact_type = :type AND state = 'PROMOTED' "
                    "ORDER BY created_at, id LIMIT 1"
                ),
                {"sha": item.source.sha256, "type": ARTIFACT_TYPE},
            ).one_or_none()
            if artifact is None:
                raise UnprocessableError(
                    "No promoted artifact holds that SHA-256",
                    code="visual.artifact_not_found",
                )
        else:
            raise UnprocessableError("The item names no bytes", code="source.bytes_missing")
    if artifact is None:  # the check above raised; this keeps the type honest
        raise UnprocessableError("The item names no bytes", code="source.bytes_missing")
    path = storage.readable_path(deps.store, artifact.object_key)
    sha256, size = storage.measure(path)
    if sha256 != artifact.sha256:
        raise UnprocessableError(
            "The stored bytes no longer match the artifact's SHA-256",
            code="visual.artifact_corrupt",
            details={"stored": sha256},
        )
    if item.source.expected_sha256 and item.source.expected_sha256 != sha256:
        raise UnprocessableError(
            "The artifact's bytes are not the expected SHA-256",
            code="visual.sha_mismatch",
        )
    return path, sha256, size, artifact.id


def store_bytes(deps: Deps, body: bytes, *, media_type: str, actor: audit.Actor) -> artifacts.Asset:
    """Store one file group as a promoted artifact, through the same store the imports use."""
    return _store_bytes(deps, body, media_type=media_type, actor=actor)


def import_bytes(
    deps: Deps,
    item: ImportItem,
    body: bytes,
    *,
    actor: audit.Actor,
    now: datetime,
    manifest_extra: dict[str, Any] | None = None,
    verified_catalog: bool = False,
) -> Outcome:
    """Import bytes the caller already fetched and verified, without a batch row.

    The acquisition pipeline uses this: it owns the fetch, the digest check and the job checkpoint,
    and it still wants the immutable version, the technical validation and the source row.
    """
    with tempfile.TemporaryDirectory(prefix="visual-import-") as scratch:
        path = Path(scratch) / "payload"
        path.write_bytes(body)
        sha256, size = storage.measure(path)
        if item.source.expected_sha256 and item.source.expected_sha256 != sha256:
            return _failed(
                "visual.sha_mismatch",
                "The fetched bytes have another SHA-256",
                {"expected": item.source.expected_sha256, "found": sha256},
            )
        if size > deps.settings.max_item_bytes:
            return _failed(
                "file.too_large",
                f"The file is larger than {deps.settings.max_item_bytes // MIB} MB",
                {"bytes": size},
            )
        check = validation.inspect(
            path,
            declared=item.format,
            max_bytes=deps.settings.max_item_bytes,
            max_pixels=deps.settings.max_image_pixels,
            max_texture=deps.settings.max_texture_dimension,
            max_svg_bytes=deps.settings.max_svg_bytes,
        )
        if not check.safe:
            return _failed(
                str(check.detail.get("issue", "format.unsupported")),
                str(check.detail.get("message", "The bytes cannot become a version")),
                check.detail,
            )
        media_type = check.media_type
        stored = _store_bytes(deps, body, media_type=media_type, actor=actor)
        return _record(
            deps,
            item,
            actor,
            now,
            None,
            stored.artifact_id,
            stored.sha256,
            stored.size_bytes,
            check,
            manifest_extra,
            verified_catalog=verified_catalog,
        )


def _object_key(deps: Deps, artifact_id: UUID) -> str:
    with deps.engine.connect() as conn:
        row = conn.execute(
            text("SELECT object_key FROM artifact WHERE id = :id"), {"id": artifact_id}
        ).one()
    return str(row.object_key)


def _store_bytes(
    deps: Deps, body: bytes, *, media_type: str, actor: audit.Actor
) -> artifacts.Asset:
    upload = deps.store.upload(deps.storage.max_artifact_bytes)
    try:
        upload.write(body)
        measured = upload.seal()
        return artifacts.register_asset(
            deps.engine,
            deps.storage,
            upload,
            measured,
            artifact_type=ARTIFACT_TYPE,
            media_type=media_type,
            actor=actor,
        )
    finally:
        upload.abort()


def _declared_media_type(item: ImportItem) -> str:
    if item.format:
        known = validation.FORMATS.get(item.format.strip().lower())
        if known:
            return known[0]
    return "application/octet-stream"


def _failed(code: str, message: str, detail: dict[str, Any] | None = None) -> Outcome:
    return Outcome(
        ok=False,
        code=code,
        detail={"message": message, **(detail or {})},
    )


def _record(
    deps: Deps,
    item: ImportItem,
    actor: audit.Actor,
    now: datetime,
    batch_item_id: UUID | None,
    artifact_id: UUID,
    sha256: str,
    size: int,
    check: validation.Validation,
    manifest_extra: dict[str, Any] | None = None,
    verified_catalog: bool = False,
) -> Outcome:
    """Write the version, its file, its source and its validation, or reuse what exists."""
    declared = (item.format or "").lower().lstrip(".")
    fmt = check.format or (declared if declared in validation.FORMATS else "bin")
    media_type = check.media_type
    family = validation.FORMATS.get(fmt, ("", "document"))[1]
    role = ROLE_BY_FAMILY.get(family, "document")
    with deps.engine.begin() as conn:
        reused = _version_by_sha(conn, sha256)
        if reused is not None:
            outcome = Outcome(
                ok=True,
                asset_id=reused.asset_id,
                version_id=reused.version_id,
                reused=True,
                detail={"sha256": sha256},
            )
            if batch_item_id is not None:
                _settle(conn, batch_item_id, now, outcome)
            return outcome
        source_id = registry.add_source(
            conn,
            {
                "source_url": item.source.url,
                "creator": item.creator,
                "license_id": item.license_id,
                "license_url": item.license_url,
                "attribution": item.attribution,
                "retrieved_at": now if item.source.kind == "url" else None,
                "commercial_use": item.commercial_use,
                "redistribution": item.redistribution,
                "derivative_allowed": item.derivative_allowed,
                "evidence_artifact_id": item.evidence_artifact_id,
            },
        )
        # Only the server-side catalogue adapter has re-resolved the licence and
        # manifest against the downloaded bytes. Never promote a duplicate's source.
        if verified_catalog and item.license_id and item.commercial_use and item.derivative_allowed:
            conn.execute(
                text(
                    "UPDATE visual_asset_source SET verification_status='verified', "
                    "checked_by=:actor, checked_at=:now WHERE id=:id"
                ),
                {"actor": f"{actor.type}:{actor.id}", "now": now, "id": source_id},
            )
        asset_id = registry.create_asset(
            conn,
            slug=_free_slug(conn, item.name, sha256),
            name=item.name,
            description=item.description,
            category=item.category,
            tags=item.tags,
            now=now,
        )
        relative = f"{role}/{Path(item.name).stem or 'asset'}-{sha256[:8]}.{fmt}"
        version = registry.add_version(
            conn,
            asset_id=asset_id,
            artifact_id=artifact_id,
            sha256=sha256,
            format_=fmt,
            manifest={
                "schema_version": 1,
                "name": item.name,
                "category": item.category,
                "tags": item.tags,
                "formats": [fmt],
                "files": [
                    {
                        "role": role,
                        "path": relative,
                        "sha256": sha256,
                        "bytes": size,
                    }
                ],
                "demand_ids": item.demand_ids,
                **(
                    {"actions": check.detail["animations"]}
                    if check.detail.get("animations")
                    else {}
                ),
                **(manifest_extra or {}),
            },
            source_id=source_id,
            actor=actor,
            now=now,
        )
        registry.add_file(
            conn,
            version_id=version.id,
            role=role,
            relative_path=relative,
            artifact_id=artifact_id,
            sha256=sha256,
            bytes=size,
        )
        validation_id = registry.record_validation(
            conn,
            version_id=version.id,
            validator_version=VALIDATOR_VERSION,
            kind="technical",
            result=check.result,
            detail=check.detail,
        )
        quarantined = not check.safe
        if quarantined:
            registry.change_status(
                conn,
                version_id=version.id,
                target="quarantined",
                actor=actor,
                reason=str(check.detail.get("message", "technical validation failed")),
                expected_status="draft",
            )
        audit.record(
            conn,
            actor=actor,
            action="visual_asset.imported",
            entity_type="visual_asset_version",
            entity_id=version.id,
            after={
                "asset_id": str(asset_id),
                "sha256": sha256,
                "format": fmt,
                "media_type": media_type,
                "validation_id": str(validation_id),
                "quarantined": quarantined,
            },
        )
        outcome = Outcome(
            ok=True,
            asset_id=asset_id,
            version_id=version.id,
            quarantined=quarantined,
            detail={"sha256": sha256, "format": fmt, **check.detail},
            code="visual.quarantined" if quarantined else None,
        )
        if batch_item_id is not None:
            _settle(conn, batch_item_id, now, outcome)
        if not quarantined and item.preview:
            _queue_preview(conn, version.id, actor, now, deps.settings)
        return outcome


def _free_slug(conn: Connection, name: str, sha256: str) -> str:
    slug = slug_for(name, sha256)
    for length in (8, 12, 16, 64):
        candidate = f"{slug[:-8]}{sha256[:length]}"[:63]
        taken = conn.execute(
            text("SELECT 1 FROM visual_asset WHERE slug = :slug"), {"slug": candidate}
        ).one_or_none()
        if taken is None:
            return candidate
    return f"asset-{sha256[:24]}"


def _settle(conn: Connection, batch_item_id: UUID, now: datetime, outcome: Outcome) -> None:
    row = conn.execute(
        text("SELECT batch_id FROM visual_asset_batch_item WHERE id = :id"),
        {"id": batch_item_id},
    ).one()
    state = "succeeded" if outcome.ok else "failed"
    conn.execute(
        text(
            "UPDATE visual_asset_batch_item SET state = :state, asset_id = :asset, "
            "version_id = :version, error_code = :code, error_detail = CAST(:detail AS jsonb), "
            "updated_at = :now WHERE id = :id"
        ),
        {
            "id": batch_item_id,
            "state": state,
            "asset": outcome.asset_id,
            "version": outcome.version_id,
            "code": outcome.code,
            "detail": json.dumps(outcome.detail),
            "now": now,
        },
    )
    _refresh_batch(conn, row.batch_id, now)


def _finish(
    deps: Deps,
    batch_item_id: UUID,
    actor: audit.Actor,
    now: datetime,
    outcome: Outcome,
) -> Outcome:
    with deps.engine.begin() as conn:
        conn.execute(
            text("UPDATE visual_asset_batch_item SET attempts = attempts + 1 WHERE id = :id"),
            {"id": batch_item_id},
        )
        _settle(conn, batch_item_id, now, outcome)
        audit.record(
            conn,
            actor=actor,
            action="visual_asset.import.failed",
            entity_type="visual_asset_batch_item",
            entity_id=batch_item_id,
            reason=outcome.code,
            after={"detail": outcome.detail},
        )
    return outcome


def _queue_preview(
    conn: Connection,
    version_id: UUID,
    actor: audit.Actor,
    now: datetime,
    settings: VisualAssetSettings,
) -> None:
    from ve_api.visual_assets import previews

    previews.queue(conn, version_id=version_id, params={}, actor=actor, now=now, settings=settings)
