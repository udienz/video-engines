"""The owner's visual asset registry: search, register, review, and read the bytes.

Everything here is under ``/v1/owner/visual-assets``, so the owner session, the origin check and
the CSRF token come from ``CurrentOwner`` exactly as they do for Studio. Bytes are uploaded first
as the raw body of ``PUT /objects/{sha256}`` and then registered as a version, which is why a
version only ever points at an artifact the store already holds.

A version's content is written once. Correcting bytes is a new version; withdrawing one is a
quarantine or a deprecation, with its reason.
"""

from __future__ import annotations

import base64
import binascii
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import Connection, text

from ve_api import sorting
from ve_api.owner_auth import CurrentOwner, Owner
from ve_api.studio import visuals
from ve_api.visual_assets import discovery, registry, storage
from ve_api.visual_assets.models import (
    AssetChange,
    AssetDetail,
    AssetPage,
    AssetRegistration,
    AssetSummary,
    ChecksumResult,
    LibraryChoices,
    ScienceTemplate,
    SourceVerification,
    SourceView,
    UploadedObject,
    VersionRegistration,
    VersionReview,
    VisualFile,
    VisualValidation,
    VisualVersion,
    VisualVersionDetail,
)
from ve_contracts import science_templates
from ve_orchestrator.errors import NotFoundError, UnprocessableError
from ve_persistence import audit

router = APIRouter(prefix="/v1/owner/visual-assets", tags=["visual-assets"])

SHA256_PATH = r"^[0-9a-f]{64}$"
DEFAULT_PAGE = 24
MAX_PAGE = 100
_TEMPLATE_FIELDS = (
    "id", "title", "purpose", "accuracy", "keywords", "projections", "dimensions", "params",
)  # fmt: skip
CHECKSUM_VALIDATOR = "visual-assets.checksum@1"


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode() + b"=" * (-len(cursor) % 4)).decode()
        stamp, ident = raw.split("|", 1)
        return datetime.fromisoformat(stamp), UUID(ident)
    except (ValueError, binascii.Error) as exc:
        raise UnprocessableError(
            "The cursor is not one we issued", code="visual.bad_cursor"
        ) from exc


def _sorted_cursor(cursor: str) -> UUID:
    """A sorted list continues after one asset; its cursor is that asset's id."""
    try:
        return UUID(cursor)
    except ValueError as exc:
        raise UnprocessableError(
            "The cursor is not one we issued", code="visual.bad_cursor"
        ) from exc


def _encode_cursor(created_at: datetime, asset_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{asset_id}".encode()).decode()


def _science(manifest: dict[str, Any] | None) -> dict[str, Any]:
    """The summary fields a scientific library entry adds; empty for every other asset."""
    science = manifest or {}
    return {
        "names": science.get("name"),
        "descriptions": science.get("description"),
        "kind": science.get("type"),
    }


def _summary(row: Any) -> AssetSummary:
    return AssetSummary(
        id=row.id,
        slug=row.slug,
        name=row.name,
        category=row.category,
        tags=list(row.tags),
        description=row.description,
        created_at=row.created_at,
        updated_at=row.updated_at,
        versions=row.versions,
        latest_version=row.latest_version,
        status=row.latest_status,
        formats=sorted(row.formats or []),
        thumbnail_artifact_id=row.thumbnail,
        dimension=row.dimension,
        license_id=row.license_id,
        **_science(row.science),
    )


def _source_view(row: Any | None) -> SourceView | None:
    if row is None:
        return None
    return SourceView(
        id=row.id,
        source_url=row.source_url,
        creator=row.creator,
        license_id=row.license_id,
        license_url=row.license_url,
        attribution=row.attribution,
        retrieved_at=row.retrieved_at,
        commercial_use=row.commercial_use,
        redistribution=row.redistribution,
        derivative_allowed=row.derivative_allowed,
        evidence_artifact_id=row.evidence_artifact_id,
        verification_status=row.verification_status,
        checked_by=row.checked_by,
        checked_at=row.checked_at,
    )


def _version_view(conn: Connection, row: Any) -> VisualVersion:
    return VisualVersion(
        id=row.id,
        asset_id=row.asset_id,
        version=row.version,
        artifact_id=row.artifact_id,
        sha256=row.sha256,
        format=row.format,
        status=row.status,
        created_by=row.created_by,
        created_at=row.created_at,
        approved_by=row.approved_by,
        approved_at=row.approved_at,
        reason=row.reason,
        manifest=row.manifest or {},
        source=_source_view(registry.source(conn, row.source_id) if row.source_id else None),
    )


def _version_detail(conn: Connection, row: Any) -> VisualVersionDetail:
    base = _version_view(conn, row)
    return VisualVersionDetail(
        **base.model_dump(),
        files=[
            VisualFile(
                role=file.role,
                relative_path=file.relative_path,
                artifact_id=file.artifact_id,
                sha256=file.sha256,
                bytes=file.bytes,
            )
            for file in registry.files_of(conn, row.id)
        ],
        validations=[
            VisualValidation(
                id=item.id,
                validator_version=item.validator_version,
                kind=item.kind,
                result=item.result,
                detail=item.detail or {},
                report_artifact_id=item.report_artifact_id,
                reviewer=item.reviewer,
                created_at=item.created_at,
            )
            for item in registry.validations_of(conn, row.id)
        ],
    )


def _verified_artifact(
    request: Request, conn: Connection, registration: VersionRegistration
) -> Any:
    """Check the artifact is promoted and that its bytes still hash to the declared SHA-256."""
    artifact_row = registry.artifact_row(conn, registration.artifact_id)
    if artifact_row.sha256 != registration.sha256:
        raise UnprocessableError(
            "The declared SHA-256 is not the artifact's",
            code="visual.asset_invalid",
            details={"artifact_sha256": artifact_row.sha256},
        )
    store = request.app.state.store
    path = storage.readable_path(store, artifact_row.object_key)
    sha256, size = storage.measure(path)
    if sha256 != registration.sha256:
        raise UnprocessableError(
            "The stored bytes no longer match the artifact's SHA-256",
            code="visual.asset_invalid",
            details={"stored_sha256": sha256},
        )
    if artifact_row.size_bytes is not None and size != artifact_row.size_bytes:
        raise UnprocessableError(
            "The stored bytes are not the size the artifact recorded",
            code="visual.asset_invalid",
            details={"stored_bytes": size, "recorded_bytes": artifact_row.size_bytes},
        )
    return artifact_row


def _add_version(
    request: Request,
    conn: Connection,
    *,
    asset_id: UUID,
    registration: VersionRegistration,
    who: Owner,
    now: datetime,
) -> tuple[Any, bool]:
    """Register a version, or hand back the one that already holds these bytes."""
    _verified_artifact(request, conn, registration)
    duplicate = registry.version_with_duplicate(conn, asset_id, registration.sha256)
    if duplicate is not None:
        return duplicate, False
    source_id = (
        registry.add_source(conn, registration.source.model_dump())
        if registration.source is not None
        else None
    )
    row = registry.add_version(
        conn,
        asset_id=asset_id,
        artifact_id=registration.artifact_id,
        sha256=registration.sha256,
        format_=registration.format,
        manifest=registration.manifest.model_dump(exclude_none=True),
        source_id=source_id,
        actor=who.actor,
        now=now,
    )
    registry.touch_asset(conn, asset_id, now)
    audit.record(
        conn,
        actor=who.actor,
        action="visual_asset.version.created",
        entity_type="visual_asset_version",
        entity_id=row.id,
        after={
            "asset_id": str(asset_id),
            "version": row.version,
            "sha256": row.sha256,
            "format": row.format,
        },
    )
    return row, True


@router.put("/objects/{sha256}", response_model=UploadedObject)
async def upload_object(
    request: Request,
    response: Response,
    who: CurrentOwner,
    sha256: Annotated[str, Path(pattern=SHA256_PATH)],
    content_type: Annotated[str | None, Query(max_length=128)] = None,
) -> UploadedObject:
    """Upload the bytes of one asset file. Repeating the same content returns the same artifact."""
    uploaded = await storage.upload_object(
        request, sha256=sha256, content_type=content_type, actor=who.actor
    )
    response.status_code = 201 if uploaded.created else 200
    return UploadedObject(
        artifact_id=uploaded.artifact_id,
        sha256=uploaded.sha256,
        bytes=uploaded.bytes,
        created=uploaded.created,
    )


@router.get("", response_model=AssetPage)
def search_assets(
    request: Request,
    _: CurrentOwner,
    q: Annotated[str | None, Query(max_length=200)] = None,
    category: Annotated[str | None, Query(max_length=64)] = None,
    format: Annotated[str | None, Query(max_length=63)] = None,
    status: Annotated[
        str | None, Query(pattern="^(draft|approved|quarantined|deprecated)$")
    ] = None,
    tag: Annotated[str | None, Query(max_length=64)] = None,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = DEFAULT_PAGE,
    sort: Literal["name", "category", "status", "versions", "created", "updated"] | None = None,
    order: sorting.SortOrder = "desc",
    domain: Annotated[str | None, Query(max_length=64)] = None,
    dimension: Literal["2d", "3d"] | None = None,
    kind: Annotated[str | None, Query(max_length=64)] = None,
) -> AssetPage:
    with request.app.state.engine.connect() as conn:
        rows, more = registry.search(
            conn,
            q=q,
            category=category,
            format_=format,
            status=status,
            tag=tag,
            cursor=_decode_cursor(cursor) if cursor and sort is None else None,
            limit=limit,
            sort=sort,
            descending=order == "desc",
            after=_sorted_cursor(cursor) if cursor and sort is not None else None,
            domain=domain,
            dimension=dimension,
            kind=kind,
        )
        items = [_summary(row) for row in rows]
    next_cursor = None
    if more and rows:
        last = rows[-1]
        next_cursor = str(last.id) if sort else _encode_cursor(last.created_at, last.id)
    return AssetPage(items=items, next_cursor=next_cursor)


def _template(manifest: dict[str, Any]) -> ScienceTemplate:
    domain = manifest["category"].removeprefix("science.").split(".")[0]
    return ScienceTemplate(domain=domain, **{k: manifest[k] for k in _TEMPLATE_FIELDS})


@router.get("/choices", response_model=LibraryChoices)
def library_choices(request: Request, _: CurrentOwner) -> LibraryChoices:
    """The filters of the library and the scene templates that ship with this release."""
    templates = [_template(f.manifest()) for f in science_templates.FAMILIES.values()]
    with request.app.state.engine.connect() as conn:
        domains, kinds = registry.choices(conn)
    return LibraryChoices(
        domains=sorted({*domains, *(t.domain for t in templates)}),
        kinds=kinds,
        templates=templates,
    )


@router.post("", response_model=AssetDetail, status_code=201)
def register_asset(
    request: Request,
    response: Response,
    who: CurrentOwner,
    body: AssetRegistration,
) -> AssetDetail:
    """Register an asset, with its first version when the bytes are already uploaded."""
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        asset_id = registry.create_asset(
            conn,
            slug=body.slug,
            name=body.name,
            description=body.description,
            category=body.category,
            tags=body.tags,
            now=now,
        )
        audit.record(
            conn,
            actor=who.actor,
            action="visual_asset.created",
            entity_type="visual_asset",
            entity_id=asset_id,
            after={"slug": body.slug, "name": body.name, "category": body.category},
        )
        if body.version is not None:
            _, created = _add_version(
                request, conn, asset_id=asset_id, registration=body.version, who=who, now=now
            )
            response.status_code = 201 if created else 200
    return _asset_detail(request, asset_id)


@router.get("/{asset_id}", response_model=AssetDetail)
def asset_detail(request: Request, asset_id: UUID, _: CurrentOwner) -> AssetDetail:
    return _asset_detail(request, asset_id)


@router.patch("/{asset_id}", response_model=AssetDetail)
def change_asset(
    request: Request, asset_id: UUID, who: CurrentOwner, body: AssetChange
) -> AssetDetail:
    """Correct the name, description, category or tags. Versions and their approval stay."""
    with request.app.state.engine.begin() as conn:
        current = registry.asset(conn, asset_id, lock=True)
        before = {field: getattr(current, field) for field in body.values()}
        changed = {key: value for key, value in body.values().items() if before[key] != value}
        if changed:
            registry.change_asset(conn, asset_id, changed, datetime.now(UTC))
            audit.record(
                conn,
                actor=who.actor,
                action="visual_asset.changed",
                entity_type="visual_asset",
                entity_id=asset_id,
                before={key: before[key] for key in changed},
                after=changed,
            )
    return _asset_detail(request, asset_id)


def _asset_detail(request: Request, asset_id: UUID) -> AssetDetail:
    with request.app.state.engine.connect() as conn:
        asset = registry.asset(conn, asset_id)
        versions = registry.versions_of(conn, asset_id)
        latest = versions[0] if versions else None
        formats = sorted({row.format for row in versions})
        thumbnail = None
        if latest is not None:
            previews = [
                file for file in registry.files_of(conn, latest.id) if str(file.role) == "preview"
            ]
            thumbnail = previews[0].artifact_id if previews else None
        summary = AssetSummary(
            id=asset.id,
            slug=asset.slug,
            name=asset.name,
            description=asset.description,
            category=asset.category,
            tags=list(asset.tags),
            created_at=asset.created_at,
            updated_at=asset.updated_at,
            versions=len(versions),
            latest_version=latest.version if latest else None,
            status=latest.status if latest else None,
            formats=formats,
            thumbnail_artifact_id=thumbnail,
            **_science(
                (latest.manifest.get("science") or latest.manifest.get("generated"))
                if latest
                else None
            ),
        )
        return AssetDetail(
            **summary.model_dump(),
            version_list=[_version_view(conn, row) for row in versions],
        )


@router.post("/{asset_id}/versions", response_model=VisualVersionDetail, status_code=201)
def add_version(
    request: Request,
    response: Response,
    who: CurrentOwner,
    asset_id: UUID,
    body: VersionRegistration,
) -> VisualVersionDetail:
    """Append a version. The bytes must already be uploaded; the same bytes return their version."""
    now = datetime.now(UTC)
    with request.app.state.engine.begin() as conn:
        registry.asset(conn, asset_id)
        row, created = _add_version(
            request, conn, asset_id=asset_id, registration=body, who=who, now=now
        )
        response.status_code = 201 if created else 200
        return _version_detail(conn, row)


@router.get("/versions/{version_id}", response_model=VisualVersionDetail)
def version_detail(request: Request, version_id: UUID, _: CurrentOwner) -> VisualVersionDetail:
    with request.app.state.engine.connect() as conn:
        return _version_detail(conn, registry.version(conn, version_id))


@router.get("/versions/{version_id}/content", response_model=None)
def version_content(request: Request, version_id: UUID, _: CurrentOwner) -> Response:
    """Serve the primary bytes. The path comes from the artifact row, never from the request."""
    with request.app.state.engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT x.object_key, x.media_type FROM visual_asset_version v "
                "JOIN artifact x ON x.id = v.artifact_id WHERE v.id = :v"
            ),
            {"v": version_id},
        ).one_or_none()
    if row is None:
        raise NotFoundError("No such version", code="visual.version_not_found")
    path = storage.readable_path(request.app.state.store, row.object_key)
    return FileResponse(
        path,
        media_type=storage.shown_type(row.media_type),
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, max-age=60",
        },
    )


@router.post("/versions/{version_id}/checksum", response_model=ChecksumResult)
def verify_checksum(request: Request, version_id: UUID, who: CurrentOwner) -> ChecksumResult:
    """Recompute the bytes and record the answer as a technical validation."""
    with request.app.state.engine.begin() as conn:
        row = registry.version(conn, version_id)
        artifact_row = registry.artifact_row(conn, row.artifact_id)
        path = storage.readable_path(request.app.state.store, artifact_row.object_key)
        sha256, size = storage.measure(path)
        ok = sha256 == row.sha256
        validation_id = registry.record_validation(
            conn,
            version_id=version_id,
            validator_version=CHECKSUM_VALIDATOR,
            kind="technical",
            result="pass" if ok else "fail",
            detail={"declared": row.sha256, "stored": sha256, "bytes": size},
            reviewer=f"{who.actor.type}:{who.actor.id}",
        )
        audit.record(
            conn,
            actor=who.actor,
            action="visual_asset.version.checksum",
            entity_type="visual_asset_version",
            entity_id=version_id,
            after={"ok": ok, "sha256": sha256, "bytes": size},
        )
    return ChecksumResult(
        version_id=version_id, ok=ok, sha256=sha256, bytes=size, validation_id=validation_id
    )


def _review(
    request: Request,
    version_id: UUID,
    who: Owner,
    body: VersionReview,
    target: str,
) -> VisualVersionDetail:
    with request.app.state.engine.begin() as conn:
        before, after = registry.change_status(
            conn,
            version_id=version_id,
            target=target,
            actor=who.actor,
            reason=body.reason,
            expected_status=body.expected_status,
        )
        audit.record(
            conn,
            actor=who.actor,
            action=f"visual_asset.version.{target}",
            entity_type="visual_asset_version",
            entity_id=version_id,
            before={"status": before.status},
            after={"status": after.status, "evidence": body.evidence},
            reason=body.reason,
        )
        if target != "approved":
            visuals.withdraw(conn, version_id, datetime.now(UTC))
        return _version_detail(conn, after)


_NOT_REUSABLE = {
    "visual.license_unknown": "The licence is not one the registry knows",
    "visual.license_not_commercial": "The licence does not allow commercial use",
    "visual.license_no_derivative": "The licence does not allow changes",
    "visual.license_not_redistributable": "The licence does not allow redistribution",
}


@router.post("/versions/{version_id}/verify-source", response_model=VisualVersionDetail)
def verify_source(
    request: Request, version_id: UUID, who: CurrentOwner, body: SourceVerification
) -> VisualVersionDetail:
    """Record that the source and licence were checked. The rights come from the licence."""
    with request.app.state.engine.begin() as conn:
        row = registry.version(conn, version_id)
        source = registry.source(conn, row.source_id) if row.source_id else None
        if source is None:
            raise UnprocessableError(
                "This version has no recorded source; add a revision that states one",
                code="visual.source_missing",
            )
        reusable, refusal = discovery.reuse_verdict(source.license_id)
        if not reusable:
            raise UnprocessableError(
                f"{_NOT_REUSABLE[str(refusal)]}; this asset cannot be used in production",
                code=str(refusal),
            )
        spec = discovery.LICENSES[source.license_id]
        conn.execute(
            text(
                "UPDATE visual_asset_source SET verification_status = 'verified', "
                "commercial_use = :commercial, derivative_allowed = :derivative, "
                "redistribution = :redistribution, checked_by = :by, checked_at = :at "
                "WHERE id = :id"
            ),
            {
                "commercial": spec["commercial_use"],
                "derivative": spec["derivative_allowed"],
                "redistribution": spec["redistribution"],
                "by": f"{who.actor.type}:{who.actor.id}",
                "at": datetime.now(UTC),
                "id": row.source_id,
            },
        )
        audit.record(
            conn,
            actor=who.actor,
            action="visual_asset.source.verified",
            entity_type="visual_asset_version",
            entity_id=version_id,
            before={"verification_status": source.verification_status},
            after={"verification_status": "verified", "license_id": source.license_id},
            reason=body.reason,
        )
        return _version_detail(conn, row)


@router.post("/versions/{version_id}/approve", response_model=VisualVersionDetail)
def approve_version(
    request: Request, version_id: UUID, who: CurrentOwner, body: VersionReview
) -> VisualVersionDetail:
    """Say a version may be used. The check that justified it is recorded in the audit trail."""
    return _review(request, version_id, who, body, "approved")


@router.post("/versions/{version_id}/quarantine", response_model=VisualVersionDetail)
def quarantine_version(
    request: Request, version_id: UUID, who: CurrentOwner, body: VersionReview
) -> VisualVersionDetail:
    """Withdraw a version without deleting it, and keep the reason."""
    return _review(request, version_id, who, body, "quarantined")


@router.post("/versions/{version_id}/deprecate", response_model=VisualVersionDetail)
def deprecate_version(
    request: Request, version_id: UUID, who: CurrentOwner, body: VersionReview
) -> VisualVersionDetail:
    """Retire a version for good; a deprecated version does not move again."""
    return _review(request, version_id, who, body, "deprecated")
