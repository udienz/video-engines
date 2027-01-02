"""One validated TikTok metadata document, shared by review, export, and snapshot creation.

Design: docs/architecture/publishing-adapters.md. The caption is composed once from the
editorial package, required credits, and the pinned description footer. The same validation is used
by the review preview, the authenticated manual export, and the immutable snapshot written with a
TikTok handoff, so no surface can disagree about limits or stable codes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, insert, select, text, update

from ve_artifacts import ArtifactStore
from ve_contracts.canonical import sha256_hex
from ve_orchestrator import (
    description_footer,
    destinations,
    footage_credits,
    publish_metadata,
    tiktok,
    tiktok_accounts,
)
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.vault import Vault
from ve_orchestrator.zernio import PUBLIC_PRIVACY, ZernioAdapter, ZernioAdapterError
from ve_persistence import audit
from ve_persistence.schema import tiktok_manual_export, tiktok_snapshot

PAYLOAD_VERSION = 1
PROVIDER_NATIVE = "native"
PROVIDER_ZERNIO = "zernio"
ZERNIO_CONTRACT_VERSION = "zernio-tiktok-contract-v1"

PILOT_MAX_BYTES = 287_600_000
INTERACTIONS = ("allow_comment", "allow_duet", "allow_stitch")

_ZERNIO_BINDING = text(
    """
    SELECT destination_id, brand_id, profile_id, account_id, connection_id, credential_name
    FROM zernio_binding WHERE destination_id = :d
    """
)

_SOURCE = text(
    """
    SELECT x.id AS artifact_id, x.sha256, x.object_key, x.size_bytes,
           r.package || coalesce(um.metadata, '{}'::jsonb) AS package,
           r.assets AS assets, r.submitter_credential_id AS submitter_id,
           coalesce(mp.source_artifact_id, x.id) AS source_artifact_id,
           coalesce(mp.production_instance_id, t.workflow_instance_id) AS instance_id,
           r.package_id, r.package_revision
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

_DESTINATION = text(
    """
    SELECT d.id, d.platform, d.brand_id, d.label, d.enabled, d.defaults, d.account_id,
           acc.remote_id AS account_remote_id, acc.permissions AS account_permissions,
           acc.handle AS account_handle, acc.token_expires_at AS account_token_expires_at
    FROM publishing_destination d
    LEFT JOIN publishing_account acc ON acc.id = d.account_id
    WHERE d.id = :d
    """
)


@dataclass(frozen=True)
class Prepared:
    """The validated TikTok choices of one target and their bound snapshot version."""

    artifact_id: UUID
    destination_id: str
    account_id: str | None
    account_remote_id: str | None
    artifact_sha256: str
    mode: str | None
    caption: str | None
    plan: tiktok.TargetPlan | None
    document: dict[str, Any]
    snapshot_version: str
    issues: list[tiktok.Issue]
    probe: tiktok.MediaProbe | None
    provider: str = PROVIDER_NATIVE
    contract_version: str | None = None
    zernio_binding: dict[str, Any] | None = None
    identity: dict[str, Any] | None = None
    capabilities: dict[str, Any] | None = None


def _source(conn: Connection, artifact_id: UUID) -> Any:
    row = conn.execute(_SOURCE, {"a": artifact_id}).one_or_none()
    if row is None:
        raise NotFoundError("No task output with this ID", code="artifact.not_found")
    return row


def _destination(conn: Connection, destination_id: str) -> Any:
    row = conn.execute(_DESTINATION, {"d": destination_id}).one_or_none()
    if row is None:
        raise NotFoundError("No destination with this ID", code="destination.not_found")
    if row.platform != tiktok.PLATFORM:
        raise UnprocessableError(
            "This destination is not a TikTok destination",
            code="tiktok.destination_required",
            details={
                "field": "destination_id",
                "actual": row.platform,
                "limit": "tiktok",
                "action": "Choose a TikTok destination",
            },
        )
    return row


def _account_permissions(row: Any) -> dict[str, Any]:
    found = row.account_permissions
    return found if isinstance(found, dict) else {}


def zernio_binding(conn: Connection, destination_id: str) -> Any:
    """The explicit Zernio profile/account binding of a TikTok destination, or ``None``."""
    return conn.execute(_ZERNIO_BINDING, {"d": destination_id}).one_or_none()


def _binding_dict(row: Any) -> dict[str, Any]:
    return {
        "profile_id": row.profile_id,
        "account_id": row.account_id,
        "connection_id": row.connection_id,
        "credential_name": row.credential_name,
    }


def review_account(
    conn: Connection, vault: Vault | None, binding: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve the exact account under the active workspace, without creating or refreshing it."""
    from ve_orchestrator import publication, zernio_profiles

    publication.require_publishing()
    secret = zernio_profiles._key(conn, vault)
    if not secret:
        raise ConflictError("Save a Zernio key in Settings", code="zernio.credential_missing")
    adapter = ZernioAdapter(secret)
    try:
        profile = next((p for p in adapter.list_profiles() if p.id == binding.profile_id), None)
        if profile is None:
            raise ConflictError("Reconnect the Zernio profile", code="zernio.profile_missing")
        account = next(
            (
                a
                for a in adapter.list_accounts(profile_id=profile.id)
                if a.profile_id == profile.id
                and a.id == binding.account_id
                and a.platform == "tiktok"
            ),
            None,
        )
        if (
            account is None
            or not zernio_profiles._limit_state(account, None, None).connection_valid
        ):
            raise ConflictError(
                "Check the TikTok account in Settings", code="approval.plan_changed"
            )
        limits = adapter.get_publishing_limits(account.id)
        check = zernio_profiles._limit_state(account, limits, None)
        if (
            not check.send_ready
            or limits.platform != "tiktok"
            or not limits.max_video_duration_sec
            or limits.max_video_duration_sec < 0
        ):
            raise ConflictError(
                "Refresh the TikTok publishing limits",
                code=next(iter(check.problems), "zernio.limits_missing"),
            )
        identity = {
            "platform": account.platform,
            "profile_id": profile.id,
            "profile_name": profile.name,
            "timezone": profile.timezone,
            "account_id": account.id,
            "username": account.username,
            "display_name": account.display_name,
            "connection_id": binding.connection_id,
            "connection_status": account.status,
            "account_status": account.status,
        }
        capabilities = {
            "platform": limits.platform,
            "can_post_more": limits.can_post_more,
            "privacy_levels": [{"value": x.value, "label": x.label} for x in limits.privacy_levels],
            "supports_public": limits.supports_public,
            "max_video_duration_sec": limits.max_video_duration_sec,
            "interaction_settings": {
                k: {"enabled": limits.interaction_settings.get(k, False)} for k in INTERACTIONS
            },
            "commercial_content_types": [{"value": v} for v in limits.commercial_content_types],
        }
        return identity, capabilities
    except ZernioAdapterError as exc:
        raise ConflictError("Check the Zernio account and retry", code=exc.code) from None
    finally:
        adapter.close()


def _zernio_permissions(capabilities: dict[str, Any]) -> dict[str, Any]:
    interactions = capabilities["interaction_settings"]
    return {
        "public": bool(capabilities["supports_public"]),
        "draft": False,
        "max_video_post_duration_sec": capabilities.get("max_video_duration_sec"),
        "comment_disabled": not bool(interactions["allow_comment"]["enabled"]),
        "duet_disabled": not bool(interactions["allow_duet"]["enabled"]),
        "stitch_disabled": not bool(interactions["allow_stitch"]["enabled"]),
    }


def _snapshot_fields(document: dict[str, Any]) -> dict[str, Any]:
    """The fields bound by the version; presentation-only data is left out."""
    return {
        "review_contract": document.get("review_contract"),
        "destination_id": document.get("destination_id"),
        "platform": tiktok.PLATFORM,
        "provider": document.get("provider"),
        "contract_version": document.get("contract_version"),
        "zernio_binding": document.get("zernio_binding"),
        "identity": document.get("identity"),
        "capabilities": document.get("capabilities"),
        "account_id": document.get("account_id"),
        "account_remote_id": document.get("account_remote_id"),
        "artifact_id": str(document.get("artifact_id")),
        "sha256": document.get("sha256"),
        "mode": document.get("mode"),
        "audience": document.get("audience"),
        "interactions": document.get("interactions"),
        "disclosure": document.get("disclosure"),
        "cover": document.get("cover"),
        "caption": document.get("caption"),
        "brand_organic": bool(document.get("brand_organic")),
        "branded_content": bool(document.get("branded_content")),
        "ai_generated": document.get("ai_generated"),
        "disable_comment": bool(document.get("disable_comment")),
        "disable_duet": bool(document.get("disable_duet")),
        "disable_stitch": bool(document.get("disable_stitch")),
        "thumbnail_offset_ms": document.get("thumbnail_offset_ms"),
        "publish_at": document.get("publish_at"),
        "payload_version": PAYLOAD_VERSION,
        "policy": document.get("policy"),
    }


def prepare(
    conn: Connection,
    store: ArtifactStore,
    artifact_id: UUID,
    destination_id: str,
    *,
    vault: Vault | None = None,
    mode: str | None = None,
    caption_overrides: dict[str, Any] | None = None,
    publish_at: datetime | None = None,
    brand_organic: bool = False,
    branded_content: bool = False,
    ai_generated: Any = ...,
    allow_comment: bool = True,
    allow_duet: bool = True,
    allow_stitch: bool = True,
    explicit_disables: dict[str, bool] | None = None,
    thumbnail_offset_ms: int | None = None,
    footer: dict[str, Any] | None = None,
    require_mode: bool = True,
    require_disclosure: bool = True,
    require_origin: bool = True,
) -> Prepared:
    """Compose and validate the TikTok document for one artifact and destination."""
    source = _source(conn, artifact_id)
    destination = _destination(conn, destination_id)
    package = source.package or {}
    binding = zernio_binding(conn, destination.id)
    brand = package.get("brand_id")
    if brand is not None and not (
        destinations.serves(
            destinations.list_all(conn), destinations.get(conn, destination.id), brand
        )
        if destination.brand_id == destinations.EVERY_BRAND
        else destinations.serves_brand(
            destination.platform, destination.brand_id, brand, bound=binding is not None
        )
    ):
        raise ConflictError(
            "The destination serves another brand than the package",
            code="destination.brand_mismatch",
            details={
                "destination": destination.id,
                "package_brand": package.get("brand_id"),
                "destination_brand": destination.brand_id,
            },
        )
    provider = PROVIDER_ZERNIO if binding is not None else PROVIDER_NATIVE
    zernio_identity: dict[str, Any] | None = None
    capabilities: dict[str, Any] | None = None
    binding_document: dict[str, Any] | None = None
    if binding is not None:
        if binding.brand_id != destination.brand_id:
            raise ConflictError(
                "The Zernio binding serves another brand than the destination",
                code="zernio.binding_brand_mismatch",
                details={
                    "destination": destination.id,
                    "binding_brand": binding.brand_id,
                    "destination_brand": destination.brand_id,
                },
            )
        zernio_identity, capabilities = review_account(conn, vault, binding)
        binding_document = _binding_dict(binding)
        permissions = _zernio_permissions(capabilities)
        account_id = binding.account_id
        account_remote_id = binding.account_id
    else:
        permissions = _account_permissions(destination)
        account_id = destination.account_id
        account_remote_id = destination.account_remote_id
    if footer is None:
        footer = description_footer.snapshot(conn)[0]
    metadata = publish_metadata.resolve(caption_overrides, package, destination.defaults or {})
    issues: list[tiktok.Issue] = []
    if capabilities is not None:
        kind = "brand_organic" if brand_organic else "brand_content" if branded_content else "none"
        if (brand_organic and branded_content) or kind not in {
            x["value"] for x in capabilities["commercial_content_types"]
        }:
            issues.append(
                tiktok.Issue(
                    tiktok.PERMISSION_MISSING,
                    "disclosure",
                    "Choose one supported commercial declaration",
                    action="Check the account settings and disclosure",
                )
            )
        for key, allowed in zip(
            INTERACTIONS, (allow_comment, allow_duet, allow_stitch), strict=True
        ):
            if allowed and not capabilities["interaction_settings"][key]["enabled"]:
                issues.append(
                    tiktok.Issue(
                        tiktok.PERMISSION_MISSING,
                        key,
                        "This interaction is unavailable",
                        action="Disable this interaction",
                    )
                )
    if require_origin and provider == PROVIDER_NATIVE:
        if tiktok_accounts.media_origin(conn) is None:
            issues.append(
                tiktok.Issue(
                    tiktok.MEDIA_ORIGIN_MISSING,
                    "media_origin",
                    "No HTTPS media origin is configured for TikTok video transfers",
                    actual=None,
                    limit="https:// origin",
                    action="Set the verified HTTPS media origin in Settings",
                )
            )
        if not tiktok_accounts.sending_enabled(conn):
            issues.append(
                tiktok.Issue(
                    tiktok.SENDING_DISABLED,
                    "enabled",
                    "TikTok sending is off; this publication will wait until it is turned on",
                    actual=False,
                    limit=True,
                    action="Turn on TikTok sending in Settings when the media origin is ready",
                    warning=True,
                )
            )
    if require_mode:
        found = tiktok.validate_mode(mode)
        if found is not None:
            issues.append(found)
        elif not tiktok_accounts.allow_mode(permissions, str(mode)):
            issues.append(
                tiktok.Issue(
                    tiktok.PERMISSION_MISSING,
                    "mode",
                    f"The TikTok account is not allowed to send {mode} posts",
                    actual=mode,
                    limit=[
                        m for m in ("public", "draft") if tiktok_accounts.allow_mode(permissions, m)
                    ],
                    action="Check the account permissions in Settings, or choose an allowed mode",
                )
            )
    if ai_generated is ...:
        ai_generated = metadata.contains_synthetic_media
    if require_disclosure:
        disclosure = tiktok.validate_disclosure(ai_generated)
        if disclosure is not None:
            issues.append(disclosure)
    elif not isinstance(ai_generated, bool):
        ai_generated = None

    # Account-level prohibitions always win; an explicit request to turn one back on is refused.
    account_disabled = {
        "disable_comment": bool(permissions.get("comment_disabled")),
        "disable_duet": bool(permissions.get("duet_disabled")),
        "disable_stitch": bool(permissions.get("stitch_disabled")),
    }
    flags = tiktok.disable_flags(
        account_comment_disabled=account_disabled["disable_comment"],
        account_duet_disabled=account_disabled["disable_duet"],
        account_stitch_disabled=account_disabled["disable_stitch"],
        allow_comment=allow_comment,
        allow_duet=allow_duet,
        allow_stitch=allow_stitch,
    )
    for field, forced in account_disabled.items():
        if forced and explicit_disables is not None and explicit_disables.get(field) is False:
            issues.append(
                tiktok.Issue(
                    tiktok.PERMISSION_MISSING,
                    field,
                    "The TikTok account has disabled this interaction",
                    actual=False,
                    limit=True,
                    action=(
                        "Leave this interaction disabled; the account does not allow enabling it"
                    ),
                )
            )

    caption: str | None = None
    try:
        credits = footage_credits.for_assets(conn, store, source.assets, source.submitter_id)
        caption = tiktok.caption(metadata, credits, footer)
    except footage_credits.CreditsError:
        issues.append(
            tiktok.Issue(
                tiktok.CAPTION_TOO_LONG,
                "caption",
                "Required credits cannot be composed for the TikTok caption",
                action="Fix the footage credits or the package assets",
            )
        )
    except UnprocessableError as exc:
        issues.append(tiktok.issue_from_error(exc))

    chosen_offset: int | None = (
        thumbnail_offset_ms if thumbnail_offset_ms is not None else metadata.thumb_offset_ms
    )
    if chosen_offset is not None and not isinstance(chosen_offset, int):
        chosen_offset = int(chosen_offset)
    probe: tiktok.MediaProbe | None = None
    try:
        path = store.readable_path(source.object_key)
        probe = tiktok.probe_file(path)
    except UnprocessableError as exc:
        issues.append(tiktok.issue_from_error(exc))
    except Exception:
        issues.append(
            tiktok.Issue(
                tiktok.UNREADABLE,
                "file",
                "The approved video file cannot be read for TikTok validation",
                actual="unreadable file",
                limit="a readable MP4",
                action="Restore the approved artifact or choose another protected output",
            )
        )
    if probe is not None:
        if binding is not None and (
            probe.size_bytes > PILOT_MAX_BYTES
            or (probe.width, probe.height, probe.fps, probe.audio_codec)
            != (1080, 1920, Fraction(30), "aac")
            or "mp4" not in probe.format_name.split(",")
        ):
            issues.append(
                tiktok.Issue(
                    "zernio.pilot_media",
                    "file",
                    "Video does not meet the TikTok pilot limits",
                    actual=[
                        probe.size_bytes,
                        probe.width,
                        probe.height,
                        str(probe.fps),
                        probe.audio_codec,
                    ],
                    limit=[PILOT_MAX_BYTES, 1080, 1920, 30, "aac"],
                    action="Use MP4 at 1080x1920, 30 fps, AAC within the pilot byte limit",
                )
            )
        max_duration = permissions.get("max_video_post_duration_sec")
        issues.extend(
            tiktok.validate_media(
                probe,
                max_video_post_duration_sec=(
                    int(max_duration)
                    if isinstance(max_duration, int) and max_duration > 0
                    else None
                ),
            )
        )
        issues.extend(tiktok.validate_thumbnail_offset(chosen_offset, probe.duration_ms))

    plan: tiktok.TargetPlan | None = None
    if caption is not None and mode in ("public", "draft") and isinstance(ai_generated, bool):
        plan = tiktok.TargetPlan(
            mode=mode,  # type: ignore[arg-type]
            caption=caption,
            brand_organic=bool(brand_organic),
            branded_content=bool(branded_content),
            ai_generated=ai_generated,
            disable_comment=flags["disable_comment"],
            disable_duet=flags["disable_duet"],
            disable_stitch=flags["disable_stitch"],
            thumbnail_offset_ms=chosen_offset,
        )

    when = publish_at.astimezone(UTC).isoformat() if publish_at is not None else None
    document: dict[str, Any] = {
        "review_contract": "explicit-interactions-v1",
        "destination_id": destination.id,
        "platform": tiktok.PLATFORM,
        "destination_label": destination.label,
        "brand_id": destination.brand_id,
        "provider": provider,
        "contract_version": ZERNIO_CONTRACT_VERSION if provider == PROVIDER_ZERNIO else None,
        "zernio_binding": binding_document,
        "identity": zernio_identity,
        "capabilities": capabilities,
        "account_id": account_id,
        "account_remote_id": account_remote_id,
        "artifact_id": str(artifact_id),
        "sha256": source.sha256,
        "source_artifact_id": str(source.source_artifact_id),
        "instance_id": str(source.instance_id),
        "package_id": source.package_id,
        "package_revision": source.package_revision,
        "mode": mode if mode in ("public", "draft") else None,
        "caption": caption,
        "brand_organic": bool(brand_organic),
        "branded_content": bool(branded_content),
        "ai_generated": ai_generated if isinstance(ai_generated, bool) else None,
        "allow_comment": bool(allow_comment),
        "allow_duet": bool(allow_duet),
        "allow_stitch": bool(allow_stitch),
        "disable_comment": flags["disable_comment"],
        "disable_duet": flags["disable_duet"],
        "disable_stitch": flags["disable_stitch"],
        "thumbnail_offset_ms": chosen_offset,
        "audience": (
            PUBLIC_PRIVACY
            if capabilities is not None and mode == "public"
            else (mode if mode in ("public", "draft") else None)
        ),
        "interactions": {
            "allow_comment": bool(allow_comment),
            "allow_duet": bool(allow_duet),
            "allow_stitch": bool(allow_stitch),
            "disable_comment": flags["disable_comment"],
            "disable_duet": flags["disable_duet"],
            "disable_stitch": flags["disable_stitch"],
        },
        "disclosure": {
            "ai_generated": ai_generated if isinstance(ai_generated, bool) else None,
            "brand_organic": bool(brand_organic),
            "branded_content": bool(branded_content),
        },
        "cover": {"thumbnail_offset_ms": chosen_offset},
        "publish_at": when,
        "payload_version": PAYLOAD_VERSION,
        "policy": {
            "min_side_px": tiktok.MIN_SIDE_PX,
            "min_fps": float(tiktok.MIN_FPS),
            "max_fps": float(tiktok.MAX_FPS),
            "max_bytes": PILOT_MAX_BYTES if binding is not None else tiktok.MAX_BYTES,
            "min_duration_ms": int(tiktok.MIN_DURATION_MS),
            "max_duration_ms": int(tiktok.MAX_DURATION_MS),
            "max_caption_utf16": tiktok.CAPTION_UTF16_LIMIT,
            "max_mentions": tiktok.MAX_MENTIONS,
            "allowed_modes": [
                m for m in ("public", "draft") if tiktok_accounts.allow_mode(permissions, m)
            ],
            "max_video_post_duration_sec": permissions.get("max_video_post_duration_sec"),
        },
        "issues": [issue.as_dict() for issue in issues],
    }
    if probe is not None:
        document["media"] = {
            "width": probe.width,
            "height": probe.height,
            "fps": float(probe.fps) if probe.fps is not None else None,
            "duration_ms": float(probe.duration_ms) if probe.duration_ms is not None else None,
            "size_bytes": probe.size_bytes,
            "has_audio": probe.has_audio,
        }
    version = sha256_hex(_snapshot_fields(document))
    return Prepared(
        artifact_id=artifact_id,
        destination_id=destination.id,
        account_id=account_id,
        account_remote_id=account_remote_id,
        artifact_sha256=source.sha256,
        mode=document["mode"],
        caption=caption,
        plan=plan,
        document=document,
        snapshot_version=version,
        issues=issues,
        probe=probe,
        provider=provider,
        contract_version=document["contract_version"],
        zernio_binding=binding_document,
        identity=zernio_identity,
        capabilities=capabilities,
    )


def raise_blocking(issues: list[tiktok.Issue]) -> None:
    tiktok.raise_issues(issues)


def verify_reviewed(
    conn: Connection,
    prepared: Prepared,
    *,
    artifact_id: UUID,
    destination_id: str,
) -> None:
    """Recompute and compare the reviewed plan with the current local binding and artifact."""
    if prepared.provider != PROVIDER_ZERNIO:
        tiktok_accounts.reject_native()
    if prepared.destination_id != destination_id or prepared.artifact_id != artifact_id:
        raise ConflictError(
            "The reviewed TikTok plan does not match this target",
            code="approval.plan_changed",
            details={"destination": destination_id},
        )
    if prepared.snapshot_version != sha256_hex(_snapshot_fields(prepared.document)):
        raise ConflictError(
            "The TikTok plan changed since it was reviewed; preview it again",
            code="approval.plan_changed",
            details={"destination": destination_id},
        )
    binding = zernio_binding(conn, destination_id)
    if binding is None or _binding_dict(binding) != prepared.zernio_binding:
        raise ConflictError(
            "The TikTok account binding changed since it was reviewed; preview it again",
            code="approval.plan_changed",
            details={"destination": destination_id, "field": "zernio_binding"},
        )
    source = _source(conn, artifact_id)
    if source.sha256 != prepared.artifact_sha256:
        raise ConflictError(
            "The file changed since the TikTok plan was reviewed", code="approval.stale"
        )
    if (prepared.document.get("identity") or {}).get("account_id") != binding.account_id:
        raise ConflictError(
            "The TikTok account identity changed since it was reviewed; preview it again",
            code="approval.plan_changed",
            details={"destination": destination_id, "field": "identity"},
        )


def write_snapshot(
    conn: Connection, publication_id: UUID, prepared: Prepared, *, publish_at: datetime | None
) -> dict[str, Any]:
    """Write the immutable TikTok snapshot and its bound reviewed plan with the handoff."""
    verify_reviewed(
        conn,
        prepared,
        artifact_id=prepared.artifact_id,
        destination_id=prepared.destination_id,
    )
    if prepared.plan is None:
        raise_blocking(prepared.issues)
        raise UnprocessableError(
            "The TikTok target needs a mode, a caption, and a disclosure choice",
            code="tiktok.plan_incomplete",
            details={
                "field": "target_plans",
                "action": "Review the TikTok target and choose public",
            },
        )
    if prepared.provider == PROVIDER_ZERNIO and prepared.plan.mode != "public":
        raise UnprocessableError(
            "Zernio TikTok publishing accepts only public posts",
            code="tiktok.plan_incomplete",
            details={
                "field": "mode",
                "action": "Choose public for the TikTok target",
            },
        )
    if prepared.account_remote_id is None or prepared.account_id is None:
        raise UnprocessableError(
            "Connect the TikTok account before approving",
            code="tiktok.account_not_connected",
            details={
                "field": "account_id",
                "action": "Connect the shared TikTok account in Settings",
            },
        )
    raise_blocking(prepared.issues)
    source = _source(conn, prepared.artifact_id)
    key = (
        f"{prepared.account_id}:{source.source_artifact_id}:"
        f"{source.package_revision or source.instance_id}"
    )
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"tiktok-dedupe:{key}"},
    )
    blocked = manual_export_blocks(conn, prepared.destination_id, prepared.artifact_id)
    if blocked:
        raise ConflictError(
            "This video is being exported manually to TikTok; cancel that export or do not send "
            "it through the API",
            code="tiktok.manual_export",
            details={"state": blocked},
        )
    other = conn.execute(
        text(
            """
            SELECT s.publication_id FROM tiktok_snapshot s
            LEFT JOIN publication_attempt a ON a.publication_id = s.publication_id
            WHERE s.dedupe_key = :k AND s.publication_id <> :p
              AND (a.id IS NULL OR a.state <> 'FAILED')
            LIMIT 1
            """
        ),
        {"k": key, "p": publication_id},
    ).scalar_one_or_none()
    if other is not None:
        raise ConflictError(
            "Another publication of this video on the same TikTok account already exists",
            code="tiktok.duplicate",
            details={"publication_id": str(other)},
        )
    when = publish_at.astimezone(UTC) if publish_at is not None else None
    plan = prepared.plan
    conn.execute(
        insert(tiktok_snapshot).values(
            publication_id=publication_id,
            provider=prepared.provider,
            account_id=prepared.account_id,
            account_remote_id=prepared.account_remote_id,
            mode=plan.mode,
            payload_version=PAYLOAD_VERSION,
            artifact_id=prepared.artifact_id,
            sha256=prepared.artifact_sha256,
            caption=plan.caption,
            brand_organic=plan.brand_organic,
            branded_content=plan.branded_content,
            ai_generated=plan.ai_generated,
            disable_comment=plan.disable_comment,
            disable_duet=plan.disable_duet,
            disable_stitch=plan.disable_stitch,
            thumbnail_offset_ms=plan.thumbnail_offset_ms,
            publish_at=when,
            dedupe_key=key,
        )
    )
    return {
        **prepared.document,
        "publish_at": when.isoformat() if when is not None else None,
        "snapshot_version": prepared.snapshot_version,
    }


# --- manual export evidence --------------------------------------------------------------------


def _source_id(conn: Connection, artifact_id: UUID) -> UUID:
    row = conn.execute(
        text(
            "SELECT coalesce((SELECT source_artifact_id FROM media_protection "
            "WHERE protected_artifact_id = :a), "
            "(SELECT source_artifact_id FROM media_protection "
            "WHERE source_artifact_id = :a LIMIT 1), "
            ":a)"
        ),
        {"a": artifact_id},
    ).scalar_one()
    return UUID(str(row))


def manual_export_blocks(conn: Connection, destination_id: str, artifact_id: UUID) -> str | None:
    """The active manual export state blocking an API send, or ``None``.

    A shared TikTok login can serve more than one brand destination, so an active manual
    export for the same verified account on any TikTok destination blocks the API path too.
    """
    source = _source_id(conn, artifact_id)
    rows = conn.execute(
        text(
            """
            SELECT e.state, e.artifact_id FROM tiktok_manual_export e
            JOIN publishing_destination d ON d.id = e.destination_id
            WHERE d.platform = 'tiktok' AND e.state IN ('AWAITING', 'CONFIRMED')
              AND (
                e.destination_id = :d
                OR EXISTS (
                    SELECT 1 FROM zernio_binding b
                    WHERE b.destination_id = :d AND b.account_id IN (
                        SELECT b2.account_id FROM zernio_binding b2
                        WHERE b2.destination_id = e.destination_id
                    )
                )
              )
            """
        ),
        {"d": destination_id},
    ).all()
    states = {
        str(row.state)
        for row in rows
        if UUID(str(row.artifact_id)) == artifact_id or _source_id(conn, row.artifact_id) == source
    }
    if "CONFIRMED" in states:
        return "CONFIRMED"
    if "AWAITING" in states:
        return "AWAITING"
    return None


def manual_document(
    conn: Connection,
    store: ArtifactStore,
    artifact_id: UUID,
    destination_id: str,
) -> dict[str, Any]:
    """What the owner downloads and copies for a manual TikTok upload."""
    prepared = prepare(
        conn,
        store,
        artifact_id,
        destination_id,
        mode=None,
        require_mode=False,
        require_disclosure=False,
        require_origin=False,
    )
    blocking = [
        issue
        for issue in prepared.issues
        if not issue.warning and issue.code != tiktok.ACCOUNT_LIMIT_UNAVAILABLE
    ]
    raise_blocking(blocking)
    # The manual path needs the caption even when disclosure is undecided (it is a checklist).
    if prepared.caption is None:
        raise UnprocessableError(
            "The TikTok caption cannot be composed",
            code=tiktok.CAPTION_TOO_LONG,
            details={"field": "caption", "action": "Shorten the description or footer"},
        )
    document = {
        **prepared.document,
        "caption": prepared.caption,
        "snapshot_version": prepared.snapshot_version,
        "issues": [issue.as_dict() for issue in prepared.issues],
        "checklist": [
            "The caption, credits, and description footer are copied unchanged.",
            "Confirm the AI-generated label and any paid promotion labels in TikTok.",
            "Posting this manually is recorded as manual export evidence, not an API publication.",
        ],
    }
    return document


def _export_row(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "artifact_id": str(row.artifact_id),
        "destination_id": row.destination_id,
        "video_id": row.video_id,
        "sha256": row.sha256,
        "state": row.state,
        "document": row.document,
        "note": row.note,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "confirmed_by": row.confirmed_by,
        "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
    }


def start_manual_export(
    conn: Connection,
    *,
    artifact_id: UUID,
    destination_id: str,
    video_id: str | None,
    document: dict[str, Any],
    actor: audit.Actor,
) -> dict[str, Any]:
    """Record a manual export as awaiting confirmation. Never creates a PUBLISHED row."""
    _destination(conn, destination_id)
    source = _source_id(conn, artifact_id)
    active = conn.execute(
        text(
            """
            SELECT p.id FROM publication p
            JOIN tiktok_snapshot s ON s.publication_id = p.id
            LEFT JOIN publication_attempt a ON a.publication_id = p.id
            WHERE p.destination = :d AND (a.id IS NULL OR a.state <> 'FAILED')
              AND (p.artifact_id = :a OR p.artifact_id IN (
                  SELECT protected_artifact_id FROM media_protection
                  WHERE source_artifact_id = :source))
            LIMIT 1
            """
        ),
        {"d": destination_id, "a": artifact_id, "source": source},
    ).scalar_one_or_none()
    if active is not None:
        raise ConflictError(
            "This video already has a TikTok publication queued or published; do not also "
            "export it manually",
            code="tiktok.api_publication_active",
            details={"publication_id": str(active)},
        )
    existing = conn.execute(
        select(tiktok_manual_export)
        .where(
            tiktok_manual_export.c.artifact_id == artifact_id,
            tiktok_manual_export.c.destination_id == destination_id,
            tiktok_manual_export.c.state.in_(("AWAITING", "CONFIRMED")),
        )
        .order_by(tiktok_manual_export.c.created_at.desc())
        .with_for_update()
    ).first()
    if existing is not None:
        if existing.state == "CONFIRMED":
            raise ConflictError(
                "This video was already confirmed as a manual TikTok export; it cannot be sent "
                "through the API",
                code="tiktok.manual_export_confirmed",
                details={"export_id": str(existing.id)},
            )
        return _export_row(existing)
    row = conn.execute(
        insert(tiktok_manual_export)
        .values(
            artifact_id=artifact_id,
            destination_id=destination_id,
            video_id=video_id,
            sha256=document["sha256"],
            state="AWAITING",
            document=document,
            created_by=actor.id,
        )
        .returning(tiktok_manual_export)
    ).one()
    audit.record(
        conn,
        actor=actor,
        action="tiktok.manual_export_started",
        entity_type="tiktok_manual_export",
        entity_id=row.id,
        after={
            "artifact_id": str(artifact_id),
            "destination_id": destination_id,
            "sha256": document["sha256"],
        },
    )
    return _export_row(row)


def get_manual_export(conn: Connection, export_id: UUID) -> Any:
    row = conn.execute(
        select(tiktok_manual_export).where(tiktok_manual_export.c.id == export_id)
    ).one_or_none()
    if row is None:
        raise NotFoundError("No manual export with this ID", code="tiktok.manual_export_not_found")
    return row


def confirm_manual_export(
    conn: Connection, export_id: UUID, *, note: str | None, actor: audit.Actor
) -> dict[str, Any]:
    row = conn.execute(
        select(tiktok_manual_export).where(tiktok_manual_export.c.id == export_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise NotFoundError("No manual export with this ID", code="tiktok.manual_export_not_found")
    if row.state != "AWAITING":
        raise ConflictError(
            "Only a manual export awaiting confirmation can be confirmed",
            code="tiktok.manual_export_not_awaiting",
            details={"state": row.state},
        )
    now = datetime.now(UTC)
    updated = conn.execute(
        update(tiktok_manual_export)
        .where(tiktok_manual_export.c.id == export_id)
        .values(
            state="CONFIRMED",
            confirmed_by=actor.id,
            confirmed_at=now,
            note=note,
        )
        .returning(tiktok_manual_export)
    ).one()
    audit.record(
        conn,
        actor=actor,
        action="tiktok.manual_export_confirmed",
        entity_type="tiktok_manual_export",
        entity_id=export_id,
        after={
            "artifact_id": str(updated.artifact_id),
            "destination_id": updated.destination_id,
            "sha256": updated.sha256,
        },
        reason=note,
    )
    return _export_row(updated)


def cancel_manual_export(
    conn: Connection, export_id: UUID, *, actor: audit.Actor
) -> dict[str, Any]:
    row = conn.execute(
        select(tiktok_manual_export).where(tiktok_manual_export.c.id == export_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise NotFoundError("No manual export with this ID", code="tiktok.manual_export_not_found")
    if row.state != "AWAITING":
        raise ConflictError(
            "Only a manual export awaiting confirmation can be cancelled",
            code="tiktok.manual_export_not_awaiting",
            details={"state": row.state},
        )
    updated = conn.execute(
        update(tiktok_manual_export)
        .where(tiktok_manual_export.c.id == export_id)
        .values(state="CANCELLED")
        .returning(tiktok_manual_export)
    ).one()
    audit.record(
        conn,
        actor=actor,
        action="tiktok.manual_export_cancelled",
        entity_type="tiktok_manual_export",
        entity_id=export_id,
        after={"artifact_id": str(updated.artifact_id), "destination_id": updated.destination_id},
    )
    return _export_row(updated)


def list_manual_exports(
    conn: Connection, *, artifact_id: UUID | None, destination_id: str | None
) -> list[dict[str, Any]]:
    query = select(tiktok_manual_export).order_by(tiktok_manual_export.c.created_at.desc())
    if artifact_id is not None:
        query = query.where(tiktok_manual_export.c.artifact_id == artifact_id)
    if destination_id is not None:
        query = query.where(tiktok_manual_export.c.destination_id == destination_id)
    return [_export_row(row) for row in conn.execute(query).all()]
