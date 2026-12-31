"""Video protection for the owner: the shared logo, the description footer, the check of a
suspect video, and one approval for every target of a publication
(docs/architecture/media-protection.md).
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import tempfile
from pathlib import Path as FilePath
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from ve_api import asset_store
from ve_api.operations import PublishOverrides, _owned_artifact
from ve_api.owner_auth import CurrentOwner
from ve_artifacts import ArtifactStore
from ve_contracts import protection as contract
from ve_contracts import video_fingerprint
from ve_orchestrator import (
    app_settings,
    description_footer,
    destinations,
    footage_credits,
    instagram,
    protection,
    publication,
    publish_metadata,
    publishing,
    tiktok,
    tiktok_accounts,
    tiktok_export,
    video_finality,
)
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError

router = APIRouter(prefix="/v1/owner", tags=["owner-video-protection"])

# Technical limits of an upload, shown to the dashboard so it can refuse early.
LOGO_MAX_BYTES = 1536 * 1024  # under the 2 MiB an owner-API proxy accepts by default
LOGO_MIN_PIXELS, LOGO_MAX_PIXELS = 128, 2048
SUSPECT_MAX_BYTES = 512 * 1024 * 1024
MATCH_LIMIT = 5


# --- the logo ---------------------------------------------------------------------------------


class Logo(BaseModel):
    version: int
    sha256: str
    created_at: str


class Limits(BaseModel):
    logo_max_bytes: int = LOGO_MAX_BYTES
    logo_min_pixels: int = LOGO_MIN_PIXELS
    logo_max_pixels: int = LOGO_MAX_PIXELS
    suspect_max_bytes: int = SUSPECT_MAX_BYTES


class PreviewZone(BaseModel):
    """Where the logo is drawn first, as parts of the frame, for the dashboard's preview."""

    left: float
    top: float
    width_scale: float


def _zone(*, landscape: bool) -> PreviewZone:
    left, top, scale = contract.first_zone(landscape=landscape)
    return PreviewZone(left=left, top=top, width_scale=scale)


class ProtectionSettings(BaseModel):
    enabled: bool
    logo: Logo | None
    width_percent: float
    opacity: float
    portrait: PreviewZone
    landscape: PreviewZone
    limits: Limits


def _settings(conn: Connection) -> ProtectionSettings:
    logo = protection.current_logo(conn)
    width, opacity = protection.look(app_settings.stored(conn))
    return ProtectionSettings(
        enabled=protection.enabled(),
        logo=None
        if logo is None
        else Logo(version=logo.version, sha256=logo.sha256, created_at=logo.created_at.isoformat()),
        width_percent=width,
        opacity=opacity,
        portrait=_zone(landscape=False),
        landscape=_zone(landscape=True),
        limits=Limits(),
    )


# The pass runs in the API, not the orchestrator: it writes the plan of a run into the artifact
# store, which the orchestrator only mounts read-only.
PASS_SECONDS = 10.0


async def run_protection_loop(app: Any, stop: asyncio.Event) -> None:
    """Start protection for new masters and record the finished runs."""
    while True:
        try:
            await asyncio.wait_for(stop.wait(), timeout=PASS_SECONDS)
            return
        except TimeoutError:
            pass
        try:
            state = app.state
            await asyncio.to_thread(
                protection.protect_pass, state.engine, state.store, state.storage
            )
        except Exception:
            logging.getLogger(__name__).exception("protection pass failed")


@router.get("/protection")
def protection_settings(request: Request, who: CurrentOwner) -> ProtectionSettings:
    with request.app.state.engine.connect() as conn:
        return _settings(conn)


def _check_logo(data: bytes) -> None:
    def refuse(reason: str) -> UnprocessableError:
        return UnprocessableError(
            reason, code="protection.logo_invalid", details={"reason": reason}
        )

    if len(data) > LOGO_MAX_BYTES:
        raise refuse(f"The logo is larger than {LOGO_MAX_BYTES // 1024} KB")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
            width, height = image.size
            sides = (width, height)
            if min(sides) < LOGO_MIN_PIXELS or max(sides) > LOGO_MAX_PIXELS:
                raise refuse(
                    f"Each side must be {LOGO_MIN_PIXELS} to {LOGO_MAX_PIXELS} pixels, "
                    f"this is {width} x {height}"
                )
            lowest, _ = image.convert("RGBA").getchannel("A").getextrema()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise refuse("This is not a readable PNG picture") from None
    if lowest == 255:
        raise refuse("The picture has no transparent area; save it with a transparent background")


@router.put("/protection/logo")
async def save_logo(request: Request, who: CurrentOwner) -> ProtectionSettings:
    """Save the PNG sent as the body as the logo of every protection run from now on."""
    who.require_owner()
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > LOGO_MAX_BYTES:
            break
    state = request.app.state

    def save() -> ProtectionSettings:
        _check_logo(bytes(data))
        stored = asset_store.store_bytes(
            state.store,
            state.engine,
            state.storage,
            bytes(data),
            artifact_type=contract.LOGO_TYPE,
            media_type="image/png",
            actor=who.actor,
        )
        with state.engine.begin() as conn:
            protection.save_logo(
                conn, artifact_id=stored.artifact_id, sha256=stored.sha256, actor=who.actor
            )
            return _settings(conn)

    return await asyncio.to_thread(save)


@router.get("/protection/logo")
def logo_picture(request: Request, who: CurrentOwner) -> FileResponse:
    with request.app.state.engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT x.object_key FROM protection_logo l JOIN artifact x "
                "ON x.id = l.artifact_id ORDER BY l.version DESC LIMIT 1"
            )
        ).scalar_one_or_none()
    if found is None:
        raise NotFoundError("No logo saved yet", code="protection.logo_missing")
    return FileResponse(
        request.app.state.store.readable_path(found),
        media_type="image/png",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


class Started(BaseModel):
    protection_instance_id: UUID


@router.post("/protection/sources/{artifact_id}", status_code=201)
def protect_again(request: Request, artifact_id: UUID, who: CurrentOwner) -> Started:
    """Protect a clean master again: with the current logo, or after a failed run."""
    who.require_owner()
    state = request.app.state
    with state.engine.connect() as conn:
        _owned_artifact(conn, artifact_id, who.subject)
    return Started(
        protection_instance_id=protection.reprotect(
            state.engine, state.store, state.storage, artifact_id, who.actor
        )
    )


# --- a suspect video ----------------------------------------------------------------------------


class SuspectMatch(BaseModel):
    artifact_id: UUID
    title: str
    # "exact": the same bytes. "candidate": it looks alike; watch both before concluding.
    kind: Literal["exact", "candidate"]
    score: float
    matched_seconds: int
    starts_at_seconds: int


class Verification(BaseModel):
    result: Literal["exact", "candidate", "none"]
    sha256: str
    algorithm: str = f"{video_fingerprint.ALGORITHM} v{video_fingerprint.VERSION}"
    matches: list[SuspectMatch]


_PROTECTED = text(
    """
    SELECT m.protected_artifact_id AS artifact_id, m.protected_sha256, m.fingerprint,
           x.sha256 AS master_sha256, coalesce(r.package ->> 'title', w.display_name) AS title
    FROM media_protection m
    JOIN artifact x ON x.id = m.source_artifact_id
    JOIN workflow_instance i ON i.id = m.production_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    WHERE m.protected_artifact_id IS NOT NULL AND w.owner_subject = :owner
    ORDER BY m.id DESC
    """
)


def _compare(request: Request, path: FilePath, sha256: str, owner: str) -> Verification:
    with request.app.state.engine.connect() as conn:
        known = conn.execute(_PROTECTED, {"owner": owner}).all()
    exact = [
        SuspectMatch(
            artifact_id=row.artifact_id,
            title=row.title,
            kind="exact",
            score=1.0,
            matched_seconds=0,
            starts_at_seconds=0,
        )
        for row in known
        if sha256 in (row.protected_sha256, row.master_sha256)
    ]
    if exact:
        return Verification(result="exact", sha256=sha256, matches=exact[:MATCH_LIMIT])
    try:
        frames = video_fingerprint.of_file(path)
    except video_fingerprint.FingerprintError:
        raise UnprocessableError(
            "This file cannot be read as a video", code="protection.suspect_unreadable"
        ) from None
    found = []
    for row in known:
        stored = row.fingerprint or {}
        if (stored.get("algorithm"), stored.get("version")) != (
            video_fingerprint.ALGORITHM,
            video_fingerprint.VERSION,
        ):
            continue
        match = video_fingerprint.compare(frames, stored.get("frames") or [])
        if match is not None and video_fingerprint.similar(match):
            found.append(
                SuspectMatch(
                    artifact_id=row.artifact_id,
                    title=row.title,
                    kind="candidate",
                    score=round(match.score, 3),
                    matched_seconds=match.frames,
                    starts_at_seconds=max(0, match.offset_seconds),
                )
            )
    found.sort(key=lambda m: (m.score, m.matched_seconds), reverse=True)
    return Verification(
        result="candidate" if found else "none", sha256=sha256, matches=found[:MATCH_LIMIT]
    )


@router.post("/protection/verify")
async def verify_suspect(request: Request, who: CurrentOwner) -> Verification:
    """Compare the video sent as the body with every protected output. Nothing of it is kept."""
    who.require_owner()
    digest = hashlib.sha256()
    received = 0
    with tempfile.TemporaryDirectory(prefix="ve-suspect-") as folder:
        path = FilePath(folder) / "suspect"
        with path.open("wb") as target:
            async for chunk in request.stream():
                received += len(chunk)
                if received > SUSPECT_MAX_BYTES:
                    raise UnprocessableError(
                        "The file is too large to check; send an excerpt of it",
                        code="protection.suspect_too_large",
                        http_status=413,
                    )
                digest.update(chunk)
                await asyncio.to_thread(target.write, chunk)
        return await asyncio.to_thread(_compare, request, path, digest.hexdigest(), who.subject)


# --- the description footer ---------------------------------------------------------------------


class FooterLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    url: str


class FooterChannel(BaseModel):
    destination_id: str
    platform: str
    brand_id: str
    destination_label: str
    label: str
    url: str
    required: bool


class FooterLimits(BaseModel):
    text_chars: int = description_footer.MAX_TEXT_CHARS
    links: int = description_footer.MAX_LINKS
    label_chars: int = description_footer.MAX_LABEL_CHARS
    url_chars: int = description_footer.MAX_URL_CHARS
    description_bytes: int = publish_metadata.MAX_DESCRIPTION_BYTES


class Footer(BaseModel):
    version: int | None
    text: str
    links: list[FooterLink]
    channels: list[FooterChannel]
    # Destinations that must name their channel before anything can be handed off.
    missing: list[str]
    # What a new upload gets appended, exactly.
    preview: str
    limits: FooterLimits


class ChannelAddress(BaseModel):
    model_config = ConfigDict(extra="forbid")

    destination_id: str
    label: str = ""
    url: str = ""


class FooterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The version the form was opened with: a save over a newer one is refused.
    expected_version: int | None
    text: str
    links: list[FooterLink]
    channels: list[ChannelAddress] = []


def _preview(found: dict[str, Any]) -> str:
    return description_footer.compose("", found, publish_metadata.MAX_DESCRIPTION_BYTES) or ""


def _footer(conn: Connection) -> Footer:
    version, body, links = description_footer.stored(conn)
    found, missing = description_footer.snapshot(conn)
    return Footer(
        version=version,
        text=body,
        links=[FooterLink(**link) for link in links],
        channels=[FooterChannel(**c) for c in description_footer.channels(conn)],
        missing=missing,
        preview=_preview(found),
        limits=FooterLimits(),
    )


@router.get("/publishing-footer")
def description_footer_settings(request: Request, who: CurrentOwner) -> Footer:
    with request.app.state.engine.connect() as conn:
        return _footer(conn)


@router.put("/publishing-footer")
def save_description_footer(request: Request, body: FooterRequest, who: CurrentOwner) -> Footer:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('publishing:footer', 0))"))
        if description_footer.stored(conn)[0] != body.expected_version:
            raise ConflictError(
                "The footer was changed elsewhere; reload and try again", code="footer.stale"
            )
        description_footer.save(
            conn,
            text=body.text,
            links=[(link.label, link.url) for link in body.links],
            profiles=[(c.destination_id, c.label, c.url) for c in body.channels],
            actor=who.actor,
        )
        return _footer(conn)


# --- one approval for every target --------------------------------------------------------------

TargetState = Literal["ready", "done", "not_ready", "missing", "unsupported"]


class Target(BaseModel):
    platform: str
    destination_id: str | None
    label: str | None
    readiness: str | None
    # "ready": this approval uploads there. "done": it is already queued or published.
    state: TargetState
    # The text as this platform gets it, when that is not the plan's ``description``.
    caption: str | None = None
    # YouTube only: who can watch after an approved, unscheduled upload (private, unlisted, public).
    privacy: str | None = None
    provider: str | None = None
    reason_code: str | None = None
    reason: str | None = None
    consequence: str | None = None


class TikTokTargetPlan(BaseModel):
    """The owner's choices for one TikTok target; the server computes the effective values."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["public", "draft"] | None = None
    overrides: PublishOverrides | None = None
    brand_organic: bool = False
    branded_content: bool = False
    ai_generated: bool | None = None
    allow_comment: bool = Field(default=False, strict=True)
    allow_duet: bool = Field(default=False, strict=True)
    allow_stitch: bool = Field(default=False, strict=True)
    explicit_disables: dict[str, bool] | None = None
    thumbnail_offset_ms: int | None = None
    publish_at: AwareDatetime | None = None
    snapshot_version: str | None = None


class TargetPlanView(BaseModel):
    """The validated plan of one TikTok target as the server computed it."""

    destination_id: str
    platform: str
    label: str | None
    account_id: str | None
    account_remote_id: str | None
    artifact_id: UUID
    sha256: str
    mode: str | None
    caption: str | None
    brand_organic: bool
    branded_content: bool
    ai_generated: bool | None
    disable_comment: bool
    disable_duet: bool
    disable_stitch: bool
    thumbnail_offset_ms: int | None
    publish_at: str | None
    snapshot_version: str
    issues: list[dict[str, Any]]
    document: dict[str, Any]
    provider: str = "native"
    contract_version: str | None = None
    audience: str | None = None
    zernio_binding: dict[str, Any] | None = None
    identity: dict[str, Any] | None = None
    capabilities: dict[str, Any] | None = None
    interactions: dict[str, Any] | None = None
    disclosure: dict[str, Any] | None = None
    cover: dict[str, Any] | None = None


class PublicationPlan(BaseModel):
    artifact_id: UUID
    sha256: str
    # "planned": the handoff names a brand and platforms. "manual": the owner picks.
    mode: Literal["planned", "manual"]
    brand_id: str | None
    targets: list[Target]
    # The destinations one approval would hand off to.
    approve: list[str]
    description: str
    missing_channels: list[str]
    protected: bool
    # Keyed by destination ID: the full preview each TikTok target will send.
    target_plans: dict[str, TargetPlanView] = Field(default_factory=dict)


_PLANNED_PACKAGE = text(
    """
    SELECT x.sha256, r.package || coalesce(um.metadata, '{}'::jsonb) AS package,
           r.assets, r.submitter_credential_id AS submitter_id,
           coalesce(mp.source_artifact_id, x.id) AS source_artifact_id,
           coalesce(mp.production_instance_id, t.workflow_instance_id) AS instance_id
    FROM artifact x
    JOIN task_attempt a ON a.id = x.produced_by_attempt_id
    JOIN task_instance t ON t.id = a.task_id
    LEFT JOIN media_protection mp ON mp.protected_artifact_id = x.id
    LEFT JOIN intake_record r
      ON r.workflow_instance_id = coalesce(mp.production_instance_id, t.workflow_instance_id)
    LEFT JOIN LATERAL (
        SELECT u.metadata FROM intake_metadata_update u
        WHERE u.intake_record_id = r.id ORDER BY u.id DESC LIMIT 1
    ) um ON true
    WHERE x.id = :a
    """
)


def _caption(
    conn: Connection, store: ArtifactStore, row: Any, defaults: dict[str, Any], footer: Any
) -> str | None:
    """What Instagram gets, exactly, unless the credits or the footer cannot be composed."""
    try:
        return instagram.caption(
            publish_metadata.resolve(None, row.package, defaults),
            footage_credits.for_assets(conn, store, row.assets, row.submitter_id),
            footer,
        )
    except (footage_credits.CreditsError, UnprocessableError):
        return None


def _tiktok_prepared(
    conn: Connection,
    store: ArtifactStore,
    artifact_id: UUID,
    destination_id: str,
    vault: Any,
    choice: TikTokTargetPlan | None,
    overrides: dict[str, Any],
    publish_at: Any,
) -> tiktok_export.Prepared:
    choice = choice or TikTokTargetPlan()
    chosen_overrides = (
        choice.overrides.model_dump(exclude_none=True)
        if choice.overrides is not None
        else overrides
    )
    when = choice.publish_at if choice.publish_at is not None else publish_at
    return tiktok_export.prepare(
        conn,
        store,
        artifact_id,
        destination_id,
        vault=vault,
        mode=choice.mode,
        caption_overrides=chosen_overrides or None,
        publish_at=when,
        brand_organic=choice.brand_organic,
        branded_content=choice.branded_content,
        ai_generated=(... if choice.ai_generated is None else choice.ai_generated),
        allow_comment=choice.allow_comment,
        allow_duet=choice.allow_duet,
        allow_stitch=choice.allow_stitch,
        explicit_disables=choice.explicit_disables,
        thumbnail_offset_ms=choice.thumbnail_offset_ms,
    )


def _view_of(prepared: tiktok_export.Prepared, label: str | None) -> TargetPlanView:
    doc = prepared.document
    return TargetPlanView(
        destination_id=prepared.destination_id,
        platform=tiktok.PLATFORM,
        label=label,
        account_id=prepared.account_id,
        account_remote_id=prepared.account_remote_id,
        artifact_id=prepared.artifact_id,
        sha256=prepared.artifact_sha256,
        mode=doc.get("mode"),
        caption=doc.get("caption"),
        brand_organic=bool(doc.get("brand_organic")),
        branded_content=bool(doc.get("branded_content")),
        ai_generated=doc.get("ai_generated") if isinstance(doc.get("ai_generated"), bool) else None,
        disable_comment=bool(doc.get("disable_comment")),
        disable_duet=bool(doc.get("disable_duet")),
        disable_stitch=bool(doc.get("disable_stitch")),
        thumbnail_offset_ms=doc.get("thumbnail_offset_ms"),
        publish_at=doc.get("publish_at"),
        snapshot_version=prepared.snapshot_version,
        issues=[issue.as_dict() for issue in prepared.issues],
        document=doc,
        provider=prepared.provider,
        contract_version=prepared.contract_version,
        audience=doc.get("audience"),
        zernio_binding=prepared.zernio_binding,
        identity=prepared.identity,
        capabilities=prepared.capabilities,
        interactions=doc.get("interactions"),
        disclosure=doc.get("disclosure"),
        cover=doc.get("cover"),
    )


def _plan(
    conn: Connection,
    store: ArtifactStore,
    artifact_id: UUID,
    *,
    vault: Any = None,
    prepared_targets: dict[str, tiktok_export.Prepared] | None = None,
    choices: dict[str, TikTokTargetPlan] | None = None,
    overrides: dict[str, Any] | None = None,
    publish_at: Any = None,
) -> PublicationPlan:
    row = conn.execute(_PLANNED_PACKAGE, {"a": artifact_id}).one()
    package = row.package or {}
    brand = package.get("brand_id")
    platforms = [p for p in package.get("target_platforms") or [] if isinstance(p, str)]
    every = destinations.for_brand(destinations.list_all(conn), str(brand))
    # The same video in another file counts too: a protected copy, or an earlier revision.
    handed = video_finality.taken(conn, row.instance_id) | set(
        conn.execute(
            text(
                "SELECT p.destination FROM publication p "
                "LEFT JOIN publication_attempt t ON t.publication_id = p.id "
                "WHERE (t.state IS NULL OR t.state <> 'FAILED') AND (p.artifact_id = :a "
                "OR p.artifact_id IN (SELECT protected_artifact_id FROM media_protection "
                "WHERE source_artifact_id = :a))"
            ),
            {"a": row.source_artifact_id},
        ).scalars()
    )
    final = video_finality.is_final_bytes(conn, artifact_id)
    if final and brand:
        # A published video may also go where its handoff did not ask, if the brand has a place.
        platforms += [p for p in publication.UPLOAD_PLATFORMS if p not in platforms and p in every]
    footer, missing = description_footer.snapshot(conn)
    privacy = publishing.youtube_privacy(app_settings.stored(conn))
    targets = []
    plans: dict[str, TargetPlanView] = {}
    choices = choices or {}
    overrides = overrides or {}
    for platform in platforms if brand else []:
        found = every.get(platform)
        state: TargetState
        binding = (
            tiktok_export.zernio_binding(conn, found.id)
            if found is not None and platform == tiktok.PLATFORM
            else None
        )
        provider = (
            "zernio"
            if binding is not None
            else ("native" if platform == tiktok.PLATFORM and found is not None else None)
        )
        readiness: str | None = None if found is None else found.readiness
        reason_code: str | None = None
        reason: str | None = None
        consequence: str | None = None
        if platform not in publication.UPLOAD_PLATFORMS:
            state = "unsupported"
            reason_code = "destination.platform_unsupported"
            reason = f"{platform} has no uploader"
            consequence = "This target is shown but cannot be approved."
        elif found is None:
            state = "missing"
            reason_code = "destination.missing"
            reason = "No destination is configured for this platform and brand"
            consequence = "Add the destination in Settings before it can be approved."
        elif found.id in handed or (final and platform == video_finality.FINAL_PLATFORM):
            state = "done"
        elif platform == tiktok.PLATFORM and binding is None:
            state = "not_ready"
            readiness = "native_disabled"
            reason_code = tiktok_accounts.NATIVE_DISABLED_CODE
            reason = "TikTok is not connected through Zernio yet"
            consequence = (
                "This TikTok target will not be published until a Zernio account is bound; "
                "other ready targets can still be approved."
            )
        elif platform == tiktok.PLATFORM and not found.enabled:
            state = "not_ready"
            reason_code = "destination.disabled"
            reason = "This destination is disabled"
            consequence = "Enable this destination in Settings before approving it."
        elif (
            platform == tiktok.PLATFORM
            and binding is not None
            and binding.brand_id != found.brand_id
        ):
            state = "not_ready"
            reason_code = "zernio.binding_brand_mismatch"
            reason = "The Zernio binding serves another brand than this destination"
            consequence = "Reconnect the Zernio account for this brand before approving."
        elif platform == tiktok.PLATFORM and binding is not None:
            state = "ready"
            readiness = "ready"
        else:
            state = "ready" if found.readiness == "ready" else "not_ready"
            if state == "not_ready":
                reason_code = f"destination.{found.readiness}"
                reason = f"This destination is {found.readiness}"
                consequence = "Repair or reconnect this destination before approving it."
        targets.append(
            Target(
                platform=platform,
                destination_id=None if found is None else found.id,
                label=None if found is None else found.label,
                readiness=readiness,
                state=state,
                caption=None
                if platform != instagram.PLATFORM or found is None
                else _caption(conn, store, row, found.defaults, footer),
                privacy=privacy if platform == video_finality.FINAL_PLATFORM else None,
                provider=provider,
                reason_code=reason_code,
                reason=reason,
                consequence=consequence,
            )
        )
        if (
            platform == tiktok.PLATFORM
            and found is not None
            and binding is not None
            and binding.brand_id == found.brand_id
        ):
            try:
                prepared = _tiktok_prepared(
                    conn,
                    store,
                    artifact_id,
                    found.id,
                    vault,
                    choices.get(found.id),
                    overrides,
                    publish_at,
                )
            except ConflictError as exc:
                targets[-1].state = "not_ready"
                targets[-1].reason_code = exc.code
                targets[-1].reason = "Cannot verify the TikTok account and posting limits"
                targets[-1].consequence = "Check Zernio in Settings and refresh the review."
                continue
            if prepared_targets is not None:
                prepared_targets[found.id] = prepared
            plans[found.id] = _view_of(prepared, found.label)
    metadata = publish_metadata.resolve(None, package, {})
    return PublicationPlan(
        artifact_id=artifact_id,
        sha256=row.sha256,
        mode="planned" if targets else "manual",
        brand_id=brand,
        targets=targets,
        approve=[t.destination_id for t in targets if t.state == "ready" and t.destination_id],
        description=_preview_description(metadata.description, footer),
        missing_channels=missing if protection.enabled() else [],
        protected=not protection.enabled()
        or protection.of_deliverable(conn, artifact_id) is not None,
        target_plans=plans,
    )


def _preview_description(description: str | None, footer: dict[str, Any]) -> str:
    try:
        composed = description_footer.compose(
            description, footer, publish_metadata.MAX_DESCRIPTION_BYTES
        )
    except UnprocessableError:
        composed = description  # too long: the approval says so
    return composed or ""


@router.get("/publication-plan")
def publication_plan(
    request: Request, who: CurrentOwner, artifact_id: Annotated[UUID, Query()]
) -> PublicationPlan:
    """Where this output goes when it is approved, and what stands in the way."""
    with request.app.state.engine.connect() as conn:
        _owned_artifact(conn, artifact_id, who.subject)
        return _plan(
            conn,
            request.app.state.store,
            artifact_id,
            vault=getattr(request.app.state, "vault", None),
        )


class PlanPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: UUID
    overrides: PublishOverrides | None = None
    publish_at: AwareDatetime | None = None
    target_plans: dict[str, TikTokTargetPlan] = Field(default_factory=dict)


@router.post("/publication-plan/preview")
def preview_publication_plan(
    request: Request, body: PlanPreviewRequest, who: CurrentOwner
) -> PublicationPlan:
    """Recalculate the effective values and snapshot version of the choices before submit."""
    with request.app.state.engine.connect() as conn:
        _owned_artifact(conn, body.artifact_id, who.subject)
        return _plan(
            conn,
            request.app.state.store,
            body.artifact_id,
            vault=getattr(request.app.state, "vault", None),
            choices=body.target_plans,
            overrides=body.overrides.model_dump(exclude_none=True) if body.overrides else {},
            publish_at=body.publish_at,
        )


class PlanApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: UUID
    # What the owner looked at: other bytes or other targets need a new look.
    sha256: str
    destinations: list[str] = Field(min_length=1, max_length=10)
    reason: str | None = Field(default=None, max_length=20000)
    qc_override: bool = False
    overrides: PublishOverrides | None = None
    publish_at: AwareDatetime | None = None
    # Additive: per-destination reviewed plans. Required for every TikTok target.
    target_plans: dict[str, TikTokTargetPlan] = Field(default_factory=dict)


class PlanApproved(BaseModel):
    publication_ids: list[UUID]


@router.post("/publication-approvals", status_code=201)
def approve_publication(request: Request, body: PlanApproval, who: CurrentOwner) -> PlanApproved:
    """One decision: approve these bytes and hand them to every target, or to none."""
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        _owned_artifact(conn, body.artifact_id, who.subject)
        overrides = body.overrides.model_dump(exclude_none=True) if body.overrides else {}
        prepared_targets: dict[str, tiktok_export.Prepared] = {}
        plan = _plan(
            conn,
            request.app.state.store,
            body.artifact_id,
            vault=getattr(request.app.state, "vault", None),
            choices=body.target_plans,
            overrides=overrides,
            prepared_targets=prepared_targets,
            publish_at=body.publish_at,
        )
        if body.sha256 != plan.sha256:
            raise ConflictError("The file changed; look at it again", code="approval.stale")
        by_dest = {t.destination_id: t for t in plan.targets if t.destination_id is not None}
        for destination in sorted(set(body.destinations)):
            target = by_dest.get(destination)
            if (
                target is not None
                and target.platform == tiktok.PLATFORM
                and target.reason_code == tiktok_accounts.NATIVE_DISABLED_CODE
            ):
                raise ConflictError(
                    "TikTok is not connected through Zernio yet",
                    code=tiktok_accounts.NATIVE_DISABLED_CODE,
                    details={
                        "destination": destination,
                        "action": "Bind a Zernio profile and TikTok account to this destination",
                    },
                )
        if plan.mode == "planned" and sorted(set(body.destinations)) != sorted(plan.approve):
            raise ConflictError(
                "The targets changed since you looked; check them again",
                code="approval.plan_changed",
                details={
                    "destinations": plan.approve,
                    "target_plans": {
                        key: value.model_dump(mode="json")
                        for key, value in plan.target_plans.items()
                    },
                },
            )
        prepared_for: dict[str, tuple[tiktok_export.Prepared, Any]] = {}
        for destination in sorted(set(body.destinations)):
            target = by_dest.get(destination)
            if target is None:
                raise UnprocessableError(
                    "This destination is not a target of the file",
                    code="approval.target_unknown",
                    details={"field": "destinations", "destination": destination},
                )
            if target.platform != tiktok.PLATFORM:
                continue
            choice = body.target_plans.get(destination)
            if choice is None:
                raise UnprocessableError(
                    "A TikTok target needs its reviewed plan with a mode and disclosure",
                    code="tiktok.plan_required",
                    details={
                        "field": "target_plans",
                        "destination": destination,
                        "action": "Preview the TikTok target and choose public",
                    },
                )
            if (
                not set(tiktok_export.INTERACTIONS).issubset(choice.model_fields_set)
                or choice.ai_generated is None
            ):
                raise UnprocessableError(
                    "Choose the interaction settings and AI disclosure shown in Review",
                    code="tiktok.plan_required",
                )
            prepared = prepared_targets[destination]
            if not choice.snapshot_version:
                raise UnprocessableError(
                    "Preview the TikTok target before approving it",
                    code="tiktok.plan_required",
                    details={
                        "field": "target_plans.snapshot_version",
                        "destination": destination,
                        "action": "Refresh the review and submit the previewed plan",
                    },
                )
            tiktok_export.raise_blocking(prepared.issues)
            if choice.snapshot_version != prepared.snapshot_version:
                raise ConflictError(
                    "The TikTok plan changed since you looked; preview it again",
                    code="approval.plan_changed",
                    details={
                        "destination": destination,
                        "snapshot_version": prepared.snapshot_version,
                        "target_plans": {
                            destination: _view_of(prepared, target.label).model_dump(mode="json")
                        },
                    },
                )
            when = choice.publish_at if choice.publish_at is not None else body.publish_at
            prepared_for[destination] = (prepared, when)
        made = []
        # All approvals and handoffs commit together, so every target is queued before any upload.
        for destination in sorted(set(body.destinations)):
            target = by_dest[destination]
            publication.decide(
                conn,
                artifact_id=body.artifact_id,
                destination=destination,
                decision="APPROVED",
                actor=who.actor,
                reason=body.reason,
                qc_override=body.qc_override,
            )
            if target.platform == tiktok.PLATFORM:
                prepared, when = prepared_for[destination]
                done = publication.hand_off(
                    conn,
                    artifact_id=body.artifact_id,
                    destination=destination,
                    actor=who.actor,
                    target_plan=prepared,
                    publish_at=when,
                )
            else:
                done = publication.hand_off(
                    conn, artifact_id=body.artifact_id, destination=destination, actor=who.actor
                )
                if done.created and (overrides or body.publish_at is not None):
                    publishing.save_plan(
                        conn,
                        done.publication_id,
                        overrides=overrides,
                        publish_at=body.publish_at,
                        actor=who.actor,
                    )
            made.append(done.publication_id)
    return PlanApproved(publication_ids=made)


# --- a published video on another platform ------------------------------------------------------


class OtherPlatforms(BaseModel):
    """What it takes to send an already published video to another platform."""

    # The file that was published; protecting it starts from here. None: nothing is published.
    published_artifact_id: UUID | None
    # "needed": it was published without the logo, and only the owner can ask for a copy.
    protection: Literal["ready", "needed", "running", "failed", "waiting_logo"]
    # The file to review and approve, once there is one.
    review_artifact_id: UUID | None
    targets: list[Target]
    target_plans: dict[str, TargetPlanView] = Field(default_factory=dict)


_PUBLISHED = text(
    """
    SELECT f.artifact_id, m.source_artifact_id FROM video v
    JOIN publication f ON f.id = v.final_publication_id
    LEFT JOIN media_protection m ON m.protected_artifact_id = f.artifact_id
    WHERE v.video_id = :v
    """
)
_LATEST_COPY = text(
    """
    SELECT protected_artifact_id FROM media_protection
    WHERE source_artifact_id = :s AND protected_artifact_id IS NOT NULL
    ORDER BY id DESC LIMIT 1
    """
)


@router.get("/videos/{video_id}/other-platforms")
def other_platforms(
    request: Request, video_id: Annotated[str, Path(max_length=200)], who: CurrentOwner
) -> OtherPlatforms:
    """Where a published video can still go. Nothing is prepared or sent by asking."""
    with request.app.state.engine.connect() as conn:
        found = conn.execute(_PUBLISHED, {"v": video_id}).one_or_none()
        if found is None:
            return OtherPlatforms(
                published_artifact_id=None,
                protection="needed",
                review_artifact_id=None,
                targets=[],
                target_plans={},
            )
        _owned_artifact(conn, found.artifact_id, who.subject)
        source = found.source_artifact_id or found.artifact_id
        copy = conn.execute(_LATEST_COPY, {"s": source}).scalar_one_or_none()
        review = copy if protection.enabled() else found.artifact_id
        run = protection.statuses(conn, [source]).get(source)
        state: Literal["ready", "needed", "running", "failed", "waiting_logo"] = "needed"
        if review is not None:
            state = "ready"
        elif run is not None and run.state in ("running", "failed"):
            state = "failed" if run.state == "failed" else "running"
        elif protection.current_logo(conn) is None:
            state = "waiting_logo"
        plan = _plan(
            conn,
            request.app.state.store,
            review or found.artifact_id,
            vault=getattr(request.app.state, "vault", None),
        )
    shown = [t for t in plan.targets if t.platform != video_finality.FINAL_PLATFORM]
    allowed = {t.destination_id for t in shown if t.destination_id is not None}
    return OtherPlatforms(
        published_artifact_id=found.artifact_id,
        protection=state,
        review_artifact_id=review,
        targets=shown,
        target_plans={k: v for k, v in plan.target_plans.items() if k in allowed},
    )
