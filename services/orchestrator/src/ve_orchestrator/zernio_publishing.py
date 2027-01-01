"""Zernio TikTok publishing orchestrator: streaming upload, validate, one create, GET polling.

Contract: docs/architecture/zernio-tiktok-contract-v1.md. Every query filters explicitly on
``tiktok_snapshot.provider = 'zernio'`` and a matching ``zernio_binding``; native rows are left
to the native path with a local ``tiktok.native_disabled`` audit entry and never consume a Zernio
queue slot. The Zernio API key is read only from the server vault. Upload progress is durable in
``zernio_upload``; the one create intent, its stable key, payload digest, and ``intent_at`` are
committed atomically before ``create_post``. Any uncertain answer becomes ``UNCERTAIN`` with
read-only reconciliation and can never create a second post.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ve_artifacts import ArtifactStore
from ve_contracts.canonical import sha256_hex
from ve_orchestrator import (
    credentials,
    publication,
    publishing,
    tiktok,
    tiktok_export,
    zernio_transfer,
)
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.publishing import Remote
from ve_orchestrator.vault import Vault
from ve_orchestrator.zernio import (
    PUBLIC_PRIVACY,
    ZernioAdapter,
    ZernioAdapterError,
)
from ve_persistence.schema import (
    publication_attempt,
    tiktok_attempt,
    tiktok_post_id,
    zernio_upload,
)

log = logging.getLogger(__name__)

PROVIDER = "zernio"
CLAIM = timedelta(minutes=5)
PASS_LIMIT = 8
MAX_UPLOAD_ATTEMPTS = 3
MAX_COMPLETE_CHECKS = 5
MAX_STATUS_CHECKS = 20
MAX_POLL_ERRORS = 5
MAX_REFUSED_RETRIES = 3
POLL_DELAYS = (15, 30, 60, 120, 300)
BACKOFF_DELAYS = (60, 300, 900, 1800)
UNKNOWN = "publish.outcome_unknown"
NATIVE_DISABLED = "tiktok.native_disabled"
REMOTE_CONFLICT = "publish.remote_id_conflict"

_CANDIDATE = text(
    """
    SELECT p.id AS publication_id, p.artifact_id, p.destination, d.platform, d.brand_id,
           d.enabled AS dest_enabled, s.account_remote_id AS account_id,
           s.account_remote_id AS account_remote_id,
           s.account_remote_id AS account_label,
           ap.id AS approval_id, ap.decision AS approval_decision,
           ap.artifact_sha256 AS approval_sha256,
           ap.workflow_instance_id AS instance_id,
           x.object_key, x.size_bytes AS artifact_size, x.sha256 AS artifact_sha256,
           x.state AS artifact_state,
           coalesce(r.package ->> 'title', w.display_name) AS title,
           pl.publish_at AS publish_at, pl.target_plan AS target_plan,
           s.mode, s.account_id AS snapshot_account_id,
           s.account_remote_id AS snapshot_account_remote_id,
           s.artifact_id AS snapshot_artifact_id, s.sha256 AS snapshot_sha256,
           s.caption, s.brand_organic, s.branded_content, s.ai_generated,
           s.disable_comment, s.disable_duet, s.disable_stitch,
           s.thumbnail_offset_ms, s.payload_version, s.dedupe_key, s.provider,
           a.id AS aggregate_id, coalesce(a.attempts, 0) AS attempts
    FROM publication p
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval ap ON ap.id = p.approval_id
    JOIN artifact x ON x.id = p.artifact_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN publication_plan pl ON pl.publication_id = p.id AND pl.publication_id = p.id
    LEFT JOIN publication_attempt a ON a.publication_id = p.id
    JOIN tiktok_snapshot s ON s.publication_id = p.id AND s.provider = 'zernio'
    WHERE d.platform = 'tiktok'
      AND ap.decision = 'APPROVED'
      AND (a.id IS NULL OR (a.state = 'RETRY_WAIT' AND a.next_attempt_at <= :now))
      AND (pl.publish_at IS NULL OR pl.publish_at <= :now)
      AND pl.publication_id IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM tiktok_attempt busy WHERE busy.account_remote_id=s.account_remote_id
          AND busy.state='UPLOADING' AND busy.publication_id<>p.id
      )
    ORDER BY p.created_at, p.id
    LIMIT 1
    FOR UPDATE OF p SKIP LOCKED
    """
)

_RESUME = text(
    """
    SELECT p.id AS publication_id, p.artifact_id, p.destination, d.platform, d.brand_id,
           d.enabled AS dest_enabled, s.account_remote_id AS account_id,
           s.account_remote_id AS account_remote_id,
           s.account_remote_id AS account_label,
           ap.id AS approval_id, ap.decision AS approval_decision,
           ap.artifact_sha256 AS approval_sha256,
           ap.workflow_instance_id AS instance_id,
           x.object_key, x.size_bytes AS artifact_size, x.sha256 AS artifact_sha256,
           x.state AS artifact_state,
           coalesce(r.package ->> 'title', w.display_name) AS title,
           pl.publish_at AS publish_at, pl.target_plan AS target_plan,
           s.mode, s.account_id AS snapshot_account_id,
           s.account_remote_id AS snapshot_account_remote_id,
           s.artifact_id AS snapshot_artifact_id, s.sha256 AS snapshot_sha256,
           s.caption, s.brand_organic, s.branded_content, s.ai_generated,
           s.disable_comment, s.disable_duet, s.disable_stitch,
           s.thumbnail_offset_ms, s.payload_version, s.dedupe_key, s.provider,
           a.id AS aggregate_id, coalesce(a.attempts, 1) AS attempts,
           t.id AS attempt_id, t.generation, t.idempotency_key, t.payload_digest
    FROM tiktok_attempt t
    JOIN publication p ON p.id = t.publication_id
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval ap ON ap.id = p.approval_id
    JOIN artifact x ON x.id = p.artifact_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN publication_plan pl ON pl.publication_id = p.id
    LEFT JOIN publication_attempt a ON a.publication_id = p.id
    JOIN tiktok_snapshot s ON s.publication_id = p.id AND s.provider = 'zernio'
    WHERE t.provider = 'zernio' AND t.state = 'UPLOADING' AND t.intent_at IS NULL
      AND (t.next_check_at IS NULL OR t.next_check_at <= :now)
      AND (t.lease_until IS NULL OR t.lease_until <= :now)
      AND t.generation = (
          SELECT max(g.generation) FROM tiktok_attempt g
          WHERE g.publication_id = t.publication_id AND g.provider = 'zernio'
      )
    ORDER BY t.next_check_at
    LIMIT 1
    FOR UPDATE OF t SKIP LOCKED
    """
)

_DUE_POLL = text(
    """
    SELECT t.id AS attempt_id, t.publication_id, t.generation, t.share_id, t.mode,
           t.checks, t.retries, t.platform_status, t.error_code,
           t.account_remote_id AS gen_account_remote_id, t.intent_at,
           t.idempotency_key, t.payload_digest, t.zernio_upload_id,
           p.destination, p.artifact_id, d.platform, d.brand_id, s.account_remote_id AS account_id,
           s.account_remote_id AS account_label, x.object_key, x.sha256 AS artifact_sha256,
           x.state AS artifact_state,
           coalesce(r.package ->> 'title', w.display_name) AS title,
           s.sha256 AS snapshot_sha256, s.artifact_id AS snapshot_artifact_id,
           s.account_id AS snapshot_account_id,
           s.account_remote_id AS snapshot_account_remote_id, s.caption,
           s.mode AS snapshot_mode, s.provider,
           s.brand_organic, s.branded_content, s.ai_generated, s.disable_comment,
           s.disable_duet, s.disable_stitch, s.thumbnail_offset_ms, s.payload_version,
           pl.publish_at, pl.target_plan, a.id AS aggregate_id,
           ap.id AS approval_id,
           ap.decision AS approval_decision, ap.artifact_sha256 AS approval_sha256,
           d.enabled AS dest_enabled
    FROM tiktok_attempt t
    JOIN publication p ON p.id = t.publication_id
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval ap ON ap.id = p.approval_id
    JOIN artifact x ON x.id = p.artifact_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN publication_attempt a ON a.publication_id = t.publication_id
    LEFT JOIN publication_plan pl ON pl.publication_id = t.publication_id
    JOIN tiktok_snapshot s ON s.publication_id = t.publication_id AND s.provider = 'zernio'
    WHERE t.provider = 'zernio' AND t.state = 'PROCESSING' AND t.share_id IS NOT NULL
      AND t.next_check_at IS NOT NULL AND t.next_check_at <= :now
      AND (t.lease_until IS NULL OR t.lease_until <= :now)
      AND t.generation = (
          SELECT max(g.generation) FROM tiktok_attempt g
          WHERE g.publication_id = t.publication_id AND g.provider = 'zernio'
      )
    ORDER BY t.next_check_at
    LIMIT 1
    FOR UPDATE OF t SKIP LOCKED
    """
)

_ABANDONED_INTENT = text(
    """
    SELECT t.id AS attempt_id, t.publication_id, t.generation, t.idempotency_key,
           t.payload_digest, t.account_remote_id, t.mode, t.payload_version
    FROM tiktok_attempt t
    JOIN publication p ON p.id = t.publication_id
    JOIN tiktok_snapshot s ON s.publication_id = t.publication_id AND s.provider = 'zernio'
    WHERE t.provider = 'zernio' AND t.state = 'UPLOADING' AND t.intent_at IS NOT NULL
      AND (t.lease_until IS NULL OR t.lease_until <= :now)
    ORDER BY t.id
    LIMIT 1
    FOR UPDATE OF t SKIP LOCKED
    """
)


@dataclass(frozen=True)
class Claimed:
    lease_until: datetime
    clock: Callable[[], datetime]
    key_version: object
    publication_id: UUID
    destination: str
    account_id: str | None
    account_label: str | None
    account_remote_id: str
    title: str
    artifact_id: UUID
    object_key: str
    artifact_size: int | None
    snapshot: dict[str, Any]
    target_plan: dict[str, Any] | None
    publish_at: datetime | None
    attempts: int
    generation: int
    attempt_id: int
    idempotency_key: str
    payload_digest: str
    resumed: bool = False


def _row_like(row: Any) -> Any:
    return SimpleNamespace(
        publication_id=row.publication_id,
        destination=row.destination,
        platform="tiktok",
        account_id=row.account_id,
        title=row.title,
        account_label=row.account_label or row.account_id,
    )


def _snapshot(row: Any) -> dict[str, Any]:
    return {
        "reviewed": row.approval_decision == "APPROVED"
        and bool(row.approval_id)
        and isinstance(row.target_plan, dict)
        and row.target_plan.get("review_contract") == "explicit-interactions-v1",
        "mode": row.mode,
        "caption": row.caption,
        "brand_organic": bool(row.brand_organic),
        "branded_content": bool(row.branded_content),
        "ai_generated": bool(row.ai_generated),
        "disable_comment": bool(row.disable_comment),
        "disable_duet": bool(row.disable_duet),
        "disable_stitch": bool(row.disable_stitch),
        "thumbnail_offset_ms": row.thumbnail_offset_ms,
        "account_remote_id": row.snapshot_account_remote_id,
        "account_id": row.snapshot_account_id,
        "artifact_id": str(row.artifact_id),
        "sha256": row.snapshot_sha256,
        "payload_version": int(row.payload_version or 1),
    }


def _upload_key(publication_id: UUID, generation: int) -> str:
    return f"zup:{publication_id}:{generation}"


def _create_key(publication_id: UUID, generation: int) -> str:
    return f"zcreate:{publication_id}:{generation}"


def _placeholder_digest(publication_id: UUID, generation: int) -> str:
    return hashlib.sha256(f"pending:{publication_id}:{generation}".encode()).hexdigest()


def _delay(steps: tuple[int, ...], count: int) -> timedelta:
    index = max(0, min(count - 1, len(steps) - 1))
    return timedelta(seconds=steps[index])


def _backoff(attempts: int) -> timedelta:
    index = max(0, min(attempts - 1, len(BACKOFF_DELAYS) - 1))
    return timedelta(seconds=BACKOFF_DELAYS[index])


def _retry_delay(retry_after: float | None, default: timedelta) -> timedelta:
    if isinstance(retry_after, (int, float)) and retry_after > 0:
        return timedelta(seconds=float(retry_after))
    return default


def _canonical(payload: Mapping[str, Any]) -> tuple[str, str]:
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return body, hashlib.sha256(body.encode("utf-8")).hexdigest()


def _create_payload(
    snapshot: Mapping[str, Any],
    *,
    media_url: str,
    external_id: str,
) -> dict[str, Any]:
    options: dict[str, Any] = {
        "privacyLevel": PUBLIC_PRIVACY,
        "draft": snapshot["mode"] == "draft",
        "allowComment": not snapshot["disable_comment"],
        "allowDuet": not snapshot["disable_duet"],
        "allowStitch": not snapshot["disable_stitch"],
        "contentPreviewConfirmed": snapshot["reviewed"],
        "expressConsentGiven": snapshot["reviewed"],
        "isBrandOrganicPost": snapshot["brand_organic"],
        "brandPartnerPromote": snapshot["branded_content"],
        "videoMadeWithAi": bool(snapshot["ai_generated"]),
        "commercialContentType": (
            "brand_organic"
            if snapshot["brand_organic"]
            else "brand_content"
            if snapshot["branded_content"]
            else "none"
        ),
    }
    if snapshot["thumbnail_offset_ms"] is not None:
        options["videoCoverTimestampMs"] = int(snapshot["thumbnail_offset_ms"])
    return {
        "content": snapshot["caption"],
        "mediaItems": [{"type": "video", "url": media_url}],
        "platforms": [
            {
                "platform": "tiktok",
                "accountId": snapshot["account_remote_id"],
                "platformOptions": options,
            }
        ],
        "publishNow": True,
        "externalId": external_id,
    }


def _binding_matches(
    conn: Connection, destination: str, brand: str, target_plan: Any, account: str
) -> bool:
    """Compare the active binding with the reviewed snapshot; never adopt a new account."""
    binding = tiktok_export.zernio_binding(conn, destination)
    plan = target_plan if isinstance(target_plan, dict) else None
    if binding is None or plan is None:
        return False
    if binding.brand_id != brand or plan.get("brand_id") != brand:
        return False
    if plan.get("destination_id") != destination or plan.get("platform") != tiktok.PLATFORM:
        return False
    if binding.account_id != account:
        return False
    expected = plan.get("zernio_binding")
    if not isinstance(expected, dict) or expected != tiktok_export._binding_dict(binding):
        return False
    identity = plan.get("identity")
    if not isinstance(identity, dict):
        return False
    return (
        identity.get("platform") == tiktok.PLATFORM
        and identity.get("profile_id") == binding.profile_id
        and identity.get("account_id") == binding.account_id
        and identity.get("connection_id") == binding.connection_id
    )


def _static_problem(
    conn: Connection, row: Any, now: datetime
) -> tuple[str | None, timedelta | None, bool]:
    """Local recheck. Returns (code, wait, cancelled_schedule)."""
    if row.mode != "public":
        return "tiktok.plan_incomplete", None, False
    schedule = conn.execute(
        text("SELECT publish_at FROM publication_plan WHERE publication_id = :p"),
        {"p": row.publication_id},
    ).one_or_none()
    publish_at = schedule.publish_at if schedule is not None else None
    governing = publication._governing(conn, row.artifact_id, row.destination)
    if governing is None or governing.id != row.approval_id:
        return "approval.stale", None, False
    # The owner approved the time too, so a scheduled post is late only after its own time.
    if publish_at is None:
        if publication.created_expired(governing):
            return "approval.stale", None, False
    elif publish_at < now - publishing.HOLD_GRACE:
        return "publish.schedule_passed", None, False
    if row.approval_decision != "APPROVED":
        return "approval.stale", None, False
    if (
        row.artifact_state != "PROMOTED"
        or row.artifact_sha256 != row.snapshot_sha256
        or row.snapshot_artifact_id != row.artifact_id
        or row.approval_sha256 != row.artifact_sha256
    ):
        return "tiktok.file_changed", None, False
    if not row.dest_enabled:
        return "destination.disabled", None, False
    if row.snapshot_account_id != row.account_id:
        return "publish.account_changed", None, False
    if schedule is None:
        return "zernio.schedule_cancelled", None, True
    plan = row.target_plan if isinstance(row.target_plan, dict) else None
    if plan is None or plan.get("review_contract") != "explicit-interactions-v1":
        return "approval.stale", None, False
    if plan.get("provider") != PROVIDER:
        return "zernio.provider_changed", None, False
    if plan.get("snapshot_version") != sha256_hex(tiktok_export._snapshot_fields(plan)) or any(
        plan.get(key) != value for key, value in _snapshot(row).items() if key != "reviewed"
    ):
        return "approval.plan_changed", None, False
    if not _binding_matches(
        conn, row.destination, row.brand_id, plan, row.snapshot_account_remote_id
    ):
        return "zernio.binding_changed", None, False
    if publish_at is not None and publish_at > now:
        return None, publish_at - now, False
    if tiktok_export.manual_export_blocks(conn, str(row.destination), row.artifact_id) is not None:
        return "tiktok.manual_export", None, False
    return None, None, False


def _ensure_aggregate(conn: Connection, publication_id: UUID, now: datetime) -> None:
    exists = conn.execute(
        select(publication_attempt.c.id).where(
            publication_attempt.c.publication_id == publication_id
        )
    ).first()
    if exists is None:
        conn.execute(
            publication_attempt.insert().values(
                publication_id=publication_id,
                state="UPLOADING",
                attempts=1,
                updated_at=now,
            )
        )


def _claimed_from_row(
    row: Any,
    *,
    now: datetime,
    clock: Callable[[], datetime],
    key_version: object,
    attempt_id: int,
    generation: int,
    resumed: bool,
) -> Claimed:
    return Claimed(
        lease_until=now + CLAIM,
        clock=clock,
        key_version=key_version,
        publication_id=row.publication_id,
        destination=row.destination,
        account_id=row.account_id,
        account_label=row.account_label,
        account_remote_id=row.snapshot_account_remote_id,
        title=row.title,
        artifact_id=row.artifact_id,
        object_key=row.object_key,
        artifact_size=row.artifact_size,
        snapshot=_snapshot(row),
        target_plan=row.target_plan if isinstance(row.target_plan, dict) else None,
        publish_at=row.publish_at,
        attempts=int(row.attempts or 1),
        generation=generation,
        attempt_id=attempt_id,
        idempotency_key=(
            row.idempotency_key if resumed else _create_key(row.publication_id, generation)
        ),
        payload_digest=(
            row.payload_digest if resumed else _placeholder_digest(row.publication_id, generation)
        ),
        resumed=resumed,
    )


def _claim_one(
    engine: Engine,
    now: datetime,
    *,
    allow_new: bool,
    clock: Callable[[], datetime],
    key_version: object,
) -> Claimed | None:
    with engine.begin() as conn:
        if allow_new:
            row = conn.execute(_CANDIDATE, {"now": now}).one_or_none()
            if row is not None:
                # Serialize claims on the provider identity even across different destinations.
                conn.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:account, 0))"),
                    {"account": row.snapshot_account_remote_id},
                )
                busy = conn.execute(
                    text(
                        "SELECT 1 FROM tiktok_attempt WHERE account_remote_id=:account "
                        "AND state='UPLOADING' AND publication_id<>:pub LIMIT 1"
                    ),
                    {"account": row.snapshot_account_remote_id, "pub": row.publication_id},
                ).first()
                if busy is not None:
                    return None
                _ensure_aggregate(conn, row.publication_id, now)
                generation = (
                    int(
                        conn.execute(
                            select(func.coalesce(func.max(tiktok_attempt.c.generation), 0)).where(
                                tiktok_attempt.c.publication_id == row.publication_id,
                                tiktok_attempt.c.provider == PROVIDER,
                            )
                        ).scalar_one()
                    )
                    + 1
                )
                attempts = max(int(row.attempts or 0), 1)
                if attempts == 0:
                    attempts = 1
                conn.execute(
                    update(publication_attempt)
                    .where(publication_attempt.c.publication_id == row.publication_id)
                    .values(
                        state="UPLOADING",
                        attempts=attempts,
                        error_code=None,
                        next_attempt_at=None,
                        updated_at=now,
                    )
                )
                attempt_id = conn.execute(
                    pg_insert(tiktok_attempt)
                    .values(
                        publication_id=row.publication_id,
                        generation=generation,
                        provider=PROVIDER,
                        idempotency_key=_create_key(row.publication_id, generation),
                        payload_digest=_placeholder_digest(row.publication_id, generation),
                        account_remote_id=row.snapshot_account_remote_id,
                        state="UPLOADING",
                        mode=row.mode,
                        payload_version=int(row.payload_version or 1),
                        lease_until=now + CLAIM,
                        updated_at=now,
                    )
                    .returning(tiktok_attempt.c.id)
                ).scalar_one()
                publishing.audit_step(
                    conn,
                    "publication.upload_started",
                    row.publication_id,
                    destination=row.destination,
                    generation=generation,
                    provider=PROVIDER,
                )
                return _claimed_from_row(
                    row,
                    now=now,
                    clock=clock,
                    key_version=key_version,
                    attempt_id=attempt_id,
                    generation=generation,
                    resumed=False,
                )
        row = conn.execute(_RESUME, {"now": now}).one_or_none()
        if row is None:
            return None
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == row.attempt_id)
            .values(lease_until=now + CLAIM, updated_at=now)
        )
        return _claimed_from_row(
            row,
            now=now,
            clock=clock,
            key_version=key_version,
            attempt_id=row.attempt_id,
            generation=row.generation,
            resumed=True,
        )


_STATE_BY_PUB = text(
    """
    SELECT p.id AS publication_id, p.artifact_id, p.destination, d.platform, d.brand_id,
           d.enabled AS dest_enabled, s.account_remote_id AS account_id,
           s.account_remote_id AS account_remote_id,
           s.account_remote_id AS account_label,
           ap.id AS approval_id, ap.decision AS approval_decision,
           ap.artifact_sha256 AS approval_sha256,
           ap.workflow_instance_id AS instance_id,
           x.object_key, x.size_bytes AS artifact_size, x.sha256 AS artifact_sha256,
           x.state AS artifact_state,
           coalesce(r.package ->> 'title', w.display_name) AS title,
           pl.publish_at AS publish_at, pl.target_plan AS target_plan,
           s.mode, s.account_id AS snapshot_account_id,
           s.account_remote_id AS snapshot_account_remote_id,
           s.artifact_id AS snapshot_artifact_id, s.sha256 AS snapshot_sha256,
           s.caption, s.brand_organic, s.branded_content, s.ai_generated,
           s.disable_comment, s.disable_duet, s.disable_stitch,
           s.thumbnail_offset_ms, s.payload_version, s.dedupe_key, s.provider,
           a.id AS aggregate_id, coalesce(a.attempts, 1) AS attempts
    FROM publication p
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval ap ON ap.id = p.approval_id
    JOIN artifact x ON x.id = p.artifact_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN publication_plan pl ON pl.publication_id = p.id
    LEFT JOIN publication_attempt a ON a.publication_id = p.id
    JOIN tiktok_snapshot s ON s.publication_id = p.id AND s.provider = 'zernio'
    WHERE p.id = :p
    """
)


def _reload(engine: Engine, publication_id: UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(_STATE_BY_PUB, {"p": publication_id}).one()


def _owns(gen: Any, claim: Any) -> bool:
    return (
        gen is not None
        and gen.generation == claim.generation
        and gen.lease_until == claim.lease_until
        and claim.lease_until > claim.clock()
    )


def _upload_owned(conn: Connection, claimed: Claimed) -> bool:
    gen = conn.execute(
        select(tiktok_attempt).where(tiktok_attempt.c.id == claimed.attempt_id).with_for_update()
    ).one_or_none()
    return (
        gen is not None
        and _owns(gen, claimed)
        and gen.state == "UPLOADING"
        and gen.intent_at is None
    )


def _duplicate(conn: Connection, claimed: Claimed) -> bool:
    # Include historical provider attempts for the same logical account and protected master.
    return (
        conn.execute(
            text("""
        SELECT 1 FROM tiktok_attempt t
        JOIN tiktok_snapshot s ON s.publication_id=t.publication_id
        LEFT JOIN media_protection m ON m.protected_artifact_id=s.artifact_id
        WHERE t.account_remote_id=:account AND t.publication_id<>:pub
          AND t.state IN ('UPLOADING','PROCESSING','PUBLISHED','UNCERTAIN')
          AND (s.sha256=:sha OR coalesce(m.source_artifact_id,s.artifact_id)=:master)
        LIMIT 1
    """),
            {
                "account": claimed.account_remote_id,
                "pub": claimed.publication_id,
                "sha": claimed.snapshot["sha256"],
                "master": tiktok_export._source_id(conn, claimed.artifact_id),
            },
        ).first()
        is not None
    )


def _authorized(conn: Connection, claimed: Claimed, row: Any) -> bool:
    return (
        publication.publishing_enabled()
        and credentials.zernio_key_status(conn)["updated_at"] == claimed.key_version
        and _snapshot(row) == claimed.snapshot
        and row.target_plan == claimed.target_plan
        and row.destination == claimed.destination
    )


def _static_check(engine: Engine, claimed: Claimed, now: datetime) -> tuple[bool, str | None]:
    """Return (go, problem). On a problem the generation is stopped or waits."""
    now = claimed.clock()
    row = _reload(engine, claimed.publication_id)
    with engine.connect() as conn:
        if not _upload_owned(conn, claimed):
            return False, "lease_lost"
        code, wait, _cancelled = _static_problem(conn, row, now)
        if code is None and _duplicate(conn, claimed):
            code = "zernio.duplicate_content"
        if code is None and not _authorized(conn, claimed, row):
            code = "zernio.authorization_changed"
    if code is not None:
        _fail_generation(engine, claimed, code, now)
        return False, code
    if wait is not None:
        _wait_generation(engine, claimed, "zernio.schedule_wait", now, wait)
        return False, "zernio.schedule_wait"
    return True, None


def _definite_adapter(exc: ZernioAdapterError) -> bool:
    """True for permanent provider refusals that must never trigger a new generation/key."""
    status = int(exc.status or 0)
    if 300 <= status < 500:
        return status not in (408, 425, 429)
    return False


def _definite_transfer(exc: zernio_transfer.ZernioTransferError) -> bool:
    status = int(exc.status or 0)
    if 300 <= status < 500:
        return status not in (408, 425, 429)
    return exc.code in (
        "zernio.transfer_invalid_url",
        "zernio.transfer_invalid_arguments",
        "zernio.transfer_file_error",
        "zernio.transfer_size_mismatch",
        "zernio.transfer_hash_mismatch",
        "zernio.transfer_redirect_blocked",
    )


def _error_code(prefix: str, exc: ZernioAdapterError) -> str:
    status = int(exc.status or 0)
    if status == 410:
        return f"{prefix}_expired"
    if status == 400:
        return f"{prefix}_invalid_request"
    if status == 401:
        return f"{prefix}_unauthorized"
    if status == 402:
        return f"{prefix}_payment_required"
    if status == 403:
        return f"{prefix}_forbidden"
    if status == 404:
        return f"{prefix}_not_found"
    if status == 422:
        return f"{prefix}_unprocessable"
    if status == 429:
        return f"{prefix}_rate_limited"
    if status >= 500:
        return f"{prefix}_unavailable"
    tail = exc.code.split(".", 1)[-1] if exc.code else "failed"
    return f"{prefix}_{tail}"


def _fail_upload(
    engine: Engine, claimed: Claimed, upload_id: str, code: str, now: datetime
) -> None:
    with engine.begin() as conn:
        if not _upload_owned(conn, claimed):
            return
        conn.execute(
            update(zernio_upload)
            .where(zernio_upload.c.id == upload_id)
            .values(
                state="UPLOAD_FAILED",
                reason=code,
                lease_until=None,
                next_check_at=None,
                updated_at=now,
            )
        )


def _fail_generation(
    engine: Engine,
    claimed: Claimed,
    code: str,
    now: datetime,
    *,
    reasons: dict[str, Any] | None = None,
) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if (
            gen is None
            or not _owns(gen, claimed)
            or gen.state in ("PUBLISHED", "FAILED", "UNCERTAIN")
        ):
            return
        if gen.state == "UPLOADING" and gen.intent_at is not None:
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(
                state="FAILED",
                error_code=code,
                lease_until=None,
                next_check_at=None,
                updated_at=now,
            )
        )
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.publication_id == claimed.publication_id)
            .values(
                state="FAILED",
                error_code=code,
                next_attempt_at=None,
                updated_at=now,
            )
        )
        publishing.audit_step(
            conn,
            "publication.failed",
            claimed.publication_id,
            error_code=code,
            provider=PROVIDER,
            **(reasons or {}),
        )


def _wait_generation(
    engine: Engine, claimed: Claimed, code: str, now: datetime, wait: timedelta
) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if (
            gen is None
            or not _owns(gen, claimed)
            or gen.state != "UPLOADING"
            or gen.intent_at is not None
        ):
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(
                error_code=code,
                next_check_at=now + wait,
                lease_until=None,
                updated_at=now,
            )
        )


def _pre_create_retry(
    engine: Engine,
    claimed: Claimed,
    code: str,
    now: datetime,
    *,
    reason: str | None = None,
    retry_after: float | None = None,
) -> None:
    """A transient pre-create failure keeps the same generation/upload, bounded; never a new key."""
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if (
            gen is None
            or not _owns(gen, claimed)
            or gen.state != "UPLOADING"
            or gen.intent_at is not None
        ):
            return
        retries = int(gen.retries or 0) + 1
        if retries >= (
            MAX_COMPLETE_CHECKS if code == "zernio.upload_not_ready" else MAX_UPLOAD_ATTEMPTS
        ):
            conn.execute(
                update(tiktok_attempt)
                .where(tiktok_attempt.c.id == claimed.attempt_id)
                .values(
                    state="FAILED",
                    error_code=code,
                    retries=retries,
                    lease_until=None,
                    next_check_at=None,
                    updated_at=now,
                )
            )
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == claimed.publication_id)
                .values(
                    state="FAILED",
                    error_code=code,
                    next_attempt_at=None,
                    updated_at=now,
                )
            )
            publishing.audit_step(
                conn,
                "publication.failed",
                claimed.publication_id,
                error_code=code,
                provider=PROVIDER,
            )
            return
        delay = _retry_delay(retry_after, _backoff(retries))
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(
                retries=retries,
                error_code=code,
                next_check_at=now + delay,
                lease_until=None,
                updated_at=now,
            )
        )
        if reason:
            conn.execute(
                update(zernio_upload)
                .where(
                    zernio_upload.c.publication_id == claimed.publication_id,
                    zernio_upload.c.generation == claimed.generation,
                )
                .values(reason=reason, next_check_at=now + delay, updated_at=now)
            )


def _mark_uncertain(engine: Engine, claimed: Claimed, reason: str, now: datetime) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if gen is None or not _owns(gen, claimed) or gen.state in ("PUBLISHED", "FAILED"):
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(
                state="UNCERTAIN",
                status_uncertain=True,
                uncertainty_reason=reason,
                reconcile_required=True,
                error_code=UNKNOWN,
                next_check_at=None,
                lease_until=None,
                updated_at=now,
            )
        )
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.publication_id == claimed.publication_id)
            .values(
                state="UNCERTAIN",
                error_code=UNKNOWN,
                next_attempt_at=None,
                updated_at=now,
            )
        )
        publishing.audit_step(
            conn,
            "publication.uncertain",
            claimed.publication_id,
            reason=reason,
            provider=PROVIDER,
            generation=claimed.generation,
        )


def _existing_post_id(exc: ZernioAdapterError) -> str | None:
    cause = exc.__context__
    if cause is None:
        return None
    details = getattr(cause, "details", None)
    if isinstance(details, Mapping):
        value = details.get("existingPostId")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _upload_row(engine: Engine, claimed: Claimed) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(zernio_upload).where(
                zernio_upload.c.publication_id == claimed.publication_id,
                zernio_upload.c.generation == claimed.generation,
            )
        ).one_or_none()


def _limits_problem(
    adapter: ZernioAdapter, snapshot: Mapping[str, Any], claimed: Claimed
) -> str | None:
    account = claimed.account_remote_id
    plan = claimed.target_plan or {}
    identity = plan.get("identity") or {}
    profile = identity.get("profile_id")
    if not profile:
        return "zernio.profile_missing"
    matching = [
        a
        for a in adapter.list_accounts(profile_id=profile)
        if a.id == account and a.profile_id == profile
    ]
    if len(matching) != 1:
        return "zernio.account_mismatch"
    target = matching[0]
    if (
        target.platform != "tiktok"
        or target.status != "connected"
        or not target.is_active
        or not target.is_enabled
        or target.needs_reconnection
        or target.platform_status == "restricted"
        or identity.get("username") != target.username
    ):
        return "zernio.account_disconnected"
    limits = adapter.get_publishing_limits(account)
    duration = (plan.get("media") or {}).get("duration_ms")
    if (
        not isinstance(duration, (int, float))
        or not limits.max_video_duration_sec
        or not 0 < duration <= limits.max_video_duration_sec * 1000
    ):
        return "tiktok.duration_invalid"
    if not limits.can_post_more:
        return "zernio.quota_exhausted"
    if limits.platform != "tiktok" or snapshot["mode"] != "public" or not limits.supports_public:
        return "tiktok.permission_missing"
    for interaction in ("comment", "duet", "stitch"):
        if not snapshot["disable_" + interaction] and not limits.interaction_settings.get(
            "allow_" + interaction
        ):
            return "tiktok.permission_missing"
    if (snapshot["brand_organic"] and "brand_organic" not in limits.commercial_content_types) or (
        snapshot["branded_content"] and "brand_content" not in limits.commercial_content_types
    ):
        return "tiktok.permission_missing"
    return None


def _retry_same_intent(
    engine: Engine,
    claimed: Claimed,
    code: str,
    now: datetime,
    retry_after: float | None = None,
) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if gen is None or not _owns(gen, claimed) or gen.state != "UPLOADING":
            return
        retries = int(gen.retries or 0) + 1
        if retries >= MAX_REFUSED_RETRIES:
            conn.execute(
                update(tiktok_attempt)
                .where(tiktok_attempt.c.id == claimed.attempt_id)
                .values(
                    state="FAILED",
                    error_code=code,
                    retries=retries,
                    lease_until=None,
                    next_check_at=None,
                    updated_at=now,
                )
            )
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == claimed.publication_id)
                .values(state="FAILED", error_code=code, next_attempt_at=None, updated_at=now)
            )
            publishing.audit_step(
                conn,
                "publication.failed",
                claimed.publication_id,
                error_code=code,
                provider=PROVIDER,
            )
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(
                intent_at=None,
                retries=retries,
                error_code=code,
                next_check_at=now + _retry_delay(retry_after, _backoff(retries)),
                lease_until=None,
                updated_at=now,
            )
        )


def _fail_after_intent(engine: Engine, claimed: Claimed, code: str, now: datetime) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if gen is None or not _owns(gen, claimed) or gen.state in ("PUBLISHED", "FAILED"):
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(
                state="FAILED",
                error_code=code,
                lease_until=None,
                next_check_at=None,
                updated_at=now,
            )
        )
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.publication_id == claimed.publication_id)
            .values(
                state="FAILED",
                error_code=code,
                next_attempt_at=None,
                updated_at=now,
            )
        )
        publishing.audit_step(
            conn,
            "publication.failed",
            claimed.publication_id,
            error_code=code,
            provider=PROVIDER,
        )


def _adopt_existing(
    engine: Engine, claimed: Claimed, post_id: str, now: datetime, *, reason: str
) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if gen is None or not _owns(gen, claimed) or gen.state != "UPLOADING":
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(
                state="UNCERTAIN",
                share_id=post_id,
                platform_status="duplicate_existing",
                error_code="zernio.duplicate_content",
                status_uncertain=True,
                uncertainty_reason="zernio.duplicate_content",
                reconcile_required=True,
                next_check_at=None,
                lease_until=None,
                updated_at=now,
            )
        )
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.publication_id == claimed.publication_id)
            .values(
                state="UNCERTAIN",
                error_code="zernio.duplicate_content",
                next_attempt_at=None,
                updated_at=now,
            )
        )
        publishing.audit_step(
            conn,
            "publication.uncertain",
            claimed.publication_id,
            post_id=post_id,
            reason=reason,
            provider=PROVIDER,
            generation=claimed.generation,
        )


def _handle_create_error(
    engine: Engine,
    claimed: Claimed,
    exc: ZernioAdapterError,
    now: datetime,
) -> None:
    if exc.provider_code == "duplicate_content":
        existing = _existing_post_id(exc)
        if existing:
            _adopt_existing(engine, claimed, existing, now, reason="duplicate_content")
        else:
            _mark_uncertain(engine, claimed, "zernio.duplicate_content", now)
        return
    if exc.status == 409:
        if exc.provider_code in ("in_flight", "request_in_progress", "post_pending"):
            _mark_uncertain(engine, claimed, "zernio.in_flight", now)
        else:
            _mark_uncertain(engine, claimed, f"zernio.{exc.provider_code or 'conflict'}", now)
        return
    if exc.status == 429:
        _retry_same_intent(engine, claimed, "zernio.rate_limited", now, exc.retry_after)
        return
    if exc.uncertain or exc.status == 0 or exc.status >= 500:
        _mark_uncertain(engine, claimed, exc.code or "zernio.outcome_unknown", now)
        return
    code = "zernio.payload_mismatch" if exc.status == 422 else "zernio.create_refused"
    if exc.status in (401, 402, 403):
        code = _error_code("zernio.create", exc)
    _fail_after_intent(engine, claimed, code, now)


def _store_created(engine: Engine, claimed: Claimed, post: Any, now: datetime) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if (
            gen is None
            or not _owns(gen, claimed)
            or gen.state != "UPLOADING"
            or gen.intent_at is None
        ):
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(
                state="PROCESSING",
                share_id=post.id,
                platform_status=post.status or "pending",
                error_code=None,
                reconcile_required=False,
                next_check_at=now + _delay(POLL_DELAYS, 1),
                lease_until=None,
                updated_at=now,
            )
        )
        publishing.audit_step(
            conn,
            "publication.post_created",
            claimed.publication_id,
            post_id=post.id,
            job_id=f"job_post_{post.id}",
            http_status=post.http_status,
            provider=PROVIDER,
        )


def _advance(
    engine: Engine,
    adapter: ZernioAdapter,
    store: ArtifactStore,
    claimed: Claimed,
    now: datetime,
    *,
    transfer_transport: Any,
) -> None:
    snapshot = claimed.snapshot
    if not _static_check(engine, claimed, now)[0]:
        return
    up = _upload_row(engine, claimed)
    upload_id: str | None = up.id if up is not None else None
    media_url: str | None = None

    if up is None or up.state in ("UPLOAD_REQUESTED", "UPLOAD_URL_READY"):
        go, _ = _static_check(engine, claimed, now)
        if not go:
            return
        path = store.readable_path(claimed.object_key)
        try:
            size = int(path.stat().st_size)
        except OSError:
            _fail_generation(engine, claimed, "tiktok.file_changed", now)
            return
        try:
            with path.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
        except OSError:
            _fail_generation(engine, claimed, "tiktok.file_changed", now)
            return
        if (
            digest != snapshot["sha256"]
            or size != claimed.artifact_size
            or size > tiktok_export.PILOT_MAX_BYTES
        ):
            _fail_generation(engine, claimed, "tiktok.file_changed", now)
            return
        try:
            problem = _limits_problem(adapter, snapshot, claimed)
        except ZernioAdapterError as exc:
            problem = _error_code("zernio.limits", exc)
            if not _definite_adapter(exc):
                _pre_create_retry(
                    engine, claimed, problem, claimed.clock(), retry_after=exc.retry_after
                )
                return
        if problem:
            _fail_generation(engine, claimed, problem, now)
            return
        if not _static_check(engine, claimed, now)[0]:
            return
        filename = f"{claimed.artifact_id}.mp4"
        upload_key = _upload_key(claimed.publication_id, claimed.generation)
        put_url: str | None = None
        if up is None:
            try:
                created = adapter.create_media_upload(
                    filename=filename,
                    content_type="video/mp4",
                    size=size,
                    idempotency_key=upload_key,
                )
            except ZernioAdapterError as exc:
                if _definite_adapter(exc):
                    _fail_generation(engine, claimed, _error_code("zernio.upload", exc), now)
                else:
                    _pre_create_retry(
                        engine,
                        claimed,
                        _error_code("zernio.upload", exc),
                        now,
                        retry_after=exc.retry_after,
                    )
                return
            upload_id = created.id
            put_url = created.upload_url
            with engine.begin() as conn:
                if not _upload_owned(conn, claimed):
                    return
                inserted = conn.execute(
                    insert_upload(created.id, claimed, snapshot, size, now).on_conflict_do_nothing()
                )
                if inserted.rowcount == 0:
                    return  # a concurrent claim of this attempt recorded the same upload first
                conn.execute(
                    update(tiktok_attempt)
                    .where(tiktok_attempt.c.id == claimed.attempt_id)
                    .values(zernio_upload_id=created.id, updated_at=now)
                )
        else:
            try:
                again = adapter.create_media_upload(
                    filename=filename,
                    content_type="video/mp4",
                    size=size,
                    idempotency_key=upload_key,
                )
            except ZernioAdapterError as exc:
                if _definite_adapter(exc):
                    _fail_generation(engine, claimed, _error_code("zernio.upload", exc), now)
                else:
                    _pre_create_retry(
                        engine,
                        claimed,
                        _error_code("zernio.upload", exc),
                        now,
                        retry_after=exc.retry_after,
                    )
                return
            if again.id != up.id:
                _fail_generation(engine, claimed, "zernio.upload_id_conflict", now)
                return
            upload_id = up.id
            put_url = again.upload_url
        if upload_id is None or put_url is None:
            _fail_generation(engine, claimed, "zernio.upload_invalid", now)
            return
        if not _static_check(engine, claimed, now)[0]:
            return
        # A crash after dispatch must reconcile the same upload before any repeat PUT.
        with engine.begin() as conn:
            if not _upload_owned(conn, claimed):
                return
            conn.execute(
                update(zernio_upload)
                .where(zernio_upload.c.id == upload_id)
                .values(state="UPLOAD_PUT_AMBIGUOUS", updated_at=now)
            )
        remaining = (claimed.lease_until - claimed.clock()).total_seconds()
        if remaining <= 0:
            return
        try:
            receipt = zernio_transfer.upload_file_streaming(
                path,
                upload_url=put_url,
                expected_size=size,
                expected_sha256=snapshot["sha256"],
                lease_seconds=remaining,
                transport=transfer_transport,
            )
        except zernio_transfer.ZernioTransferError as exc:
            if _definite_transfer(exc):
                code = exc.code
                if exc.status:
                    code = f"{exc.code}_{exc.status}"
                _fail_upload(engine, claimed, upload_id, code, now)
                _fail_generation(engine, claimed, code, now)
                return
            with engine.begin() as conn:
                if not _upload_owned(conn, claimed):
                    return
                conn.execute(
                    update(zernio_upload)
                    .where(zernio_upload.c.id == upload_id)
                    .values(
                        state="UPLOAD_PUT_AMBIGUOUS",
                        reason=exc.code,
                        lease_until=None,
                        next_check_at=now + _backoff(1),
                        updated_at=now,
                    )
                )
            _pre_create_retry(engine, claimed, exc.code, now, reason=exc.code)
            return
        with engine.begin() as conn:
            if not _upload_owned(conn, claimed):
                return
            conn.execute(
                update(zernio_upload)
                .where(zernio_upload.c.id == upload_id)
                .values(
                    state="UPLOAD_COMPLETE_PENDING",
                    bytes_sent=receipt.bytes_sent,
                    sha256=receipt.sha256,
                    reason=None,
                    lease_until=None,
                    next_check_at=None,
                    updated_at=now,
                )
            )
        up = _upload_row(engine, claimed)

    if up is None:
        return
    upload_id = up.id
    if up.state == "UPLOAD_CONFIRMED":
        media_url = up.media_url
        if not media_url:
            _fail_generation(engine, claimed, "zernio.media_reference_missing", now)
            return
    if up.state in ("UPLOAD_COMPLETE_PENDING", "UPLOAD_PUT_AMBIGUOUS"):
        go, _ = _static_check(engine, claimed, now)
        if not go:
            return
        try:
            problem = _limits_problem(adapter, snapshot, claimed)
        except ZernioAdapterError as exc:
            code = _error_code("zernio.limits", exc)
            if _definite_adapter(exc):
                _fail_upload(engine, claimed, upload_id, code, now)
                _fail_generation(engine, claimed, code, now)
            else:
                _pre_create_retry(engine, claimed, code, now, retry_after=exc.retry_after)
            return
        if problem is not None:
            _fail_upload(engine, claimed, upload_id, problem, now)
            _fail_generation(engine, claimed, problem, now)
            return
        if not _static_check(engine, claimed, now)[0]:
            return
        try:
            completed = adapter.complete_media_upload(upload_id)
        except ZernioAdapterError as exc:
            is_not_found = exc.status == 404 or exc.code == "zernio.not_found"
            if is_not_found:
                with engine.begin() as conn:
                    if not _upload_owned(conn, claimed):
                        return
                    conn.execute(
                        update(zernio_upload)
                        .where(zernio_upload.c.id == upload_id)
                        .values(
                            state="UPLOAD_COMPLETE_PENDING",
                            reason="zernio.upload_not_ready",
                            lease_until=None,
                            next_check_at=now + _delay(POLL_DELAYS, 1),
                            updated_at=now,
                        )
                    )
                _pre_create_retry(
                    engine,
                    claimed,
                    "zernio.upload_not_ready",
                    now,
                    reason="zernio.upload_not_ready",
                )
                return
            code = _error_code("zernio.complete", exc)
            if _definite_adapter(exc):
                _fail_upload(engine, claimed, upload_id, code, now)
                _fail_generation(engine, claimed, code, now)
            else:
                _pre_create_retry(
                    engine, claimed, code, now, reason=code, retry_after=exc.retry_after
                )
            return
        if (
            completed.status != "completed"
            or completed.id != upload_id
            or not re.fullmatch(r"https://media\.zernio\.com/[A-Za-z0-9_./-]+", completed.url)
        ):
            _fail_generation(engine, claimed, "zernio.invalid_completion", now)
            return
        with engine.begin() as conn:
            if not _upload_owned(conn, claimed):
                return
            conn.execute(
                update(zernio_upload)
                .where(zernio_upload.c.id == upload_id)
                .values(
                    state="UPLOAD_CONFIRMED",
                    media_url=completed.url,
                    sha256=snapshot["sha256"],
                    bytes_sent=claimed.artifact_size,
                    reason=None,
                    lease_until=None,
                    next_check_at=None,
                    updated_at=now,
                )
            )
        media_url = completed.url

    if media_url is None:
        return
    _create_phase(engine, adapter, claimed, snapshot, media_url, upload_id, now)


def insert_upload(
    upload_id: str, claimed: Claimed, snapshot: Mapping[str, Any], size: int, now: datetime
) -> Any:
    return pg_insert(zernio_upload).values(
        id=upload_id,
        publication_id=claimed.publication_id,
        generation=claimed.generation,
        artifact_id=claimed.artifact_id,
        provider=PROVIDER,
        state="UPLOAD_URL_READY",
        bytes_sent=0,
        sha256=None,
        lease_until=None,
        next_check_at=None,
        reason=None,
        updated_at=now,
    )


def _reserve_create(
    engine: Engine,
    claimed: Claimed,
    payload: Mapping[str, Any],
    upload_id: str,
    now: datetime,
) -> tuple[str, str, str] | None:
    """Atomically persist the one create intent, key, digest, and intent_at. No I/O inside."""
    _body, digest = _canonical(payload)
    key = _create_key(claimed.publication_id, claimed.generation)
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if (
            gen is None
            or not _owns(gen, claimed)
            or gen.state != "UPLOADING"
            or gen.intent_at is not None
        ):
            return None
        if gen.lease_until is None or gen.lease_until <= now:
            return None
        latest = conn.execute(
            select(func.max(tiktok_attempt.c.generation)).where(
                tiktok_attempt.c.publication_id == claimed.publication_id,
                tiktok_attempt.c.provider == PROVIDER,
            )
        ).scalar_one()
        if int(latest or 0) != claimed.generation:
            return None
        row = conn.execute(_STATE_BY_PUB, {"p": claimed.publication_id}).one()
        code, wait, _cancelled = _static_problem(conn, row, now)
        if (
            code is not None
            or wait is not None
            or not _authorized(conn, claimed, row)
            or _duplicate(conn, claimed)
        ):
            return None
        up = conn.execute(
            select(zernio_upload).where(
                zernio_upload.c.publication_id == claimed.publication_id,
                zernio_upload.c.generation == claimed.generation,
            )
        ).one_or_none()
        if up is None or up.id != upload_id or up.state != "UPLOAD_CONFIRMED":
            return None
        quota = conn.execute(
            text("""
        SELECT 1 FROM tiktok_attempt t
        WHERE t.account_remote_id = :account AND t.publication_id <> :pub
          AND t.state = 'UPLOADING' AND t.intent_at IS NOT NULL
          AND (t.lease_until IS NULL OR t.lease_until > :now)
        LIMIT 1
    """),
            {"account": claimed.account_remote_id, "pub": claimed.publication_id, "now": now},
        ).first()
        if quota is not None:
            return None
        previous = gen.payload_digest
        placeholder = _placeholder_digest(claimed.publication_id, claimed.generation)
        if previous is not None and previous != placeholder and previous != digest:
            return None
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(
                idempotency_key=key,
                payload_digest=digest,
                zernio_upload_id=upload_id,
                intent_at=now,
                lease_until=claimed.lease_until,
                error_code=None,
                updated_at=now,
            )
        )
        publishing.audit_step(
            conn,
            "publication.publish_requested",
            claimed.publication_id,
            generation=claimed.generation,
            provider=PROVIDER,
            idempotency_key=key,
            payload_digest=digest,
        )
    return key, digest, _body


def _create_phase(
    engine: Engine,
    adapter: ZernioAdapter,
    claimed: Claimed,
    snapshot: Mapping[str, Any],
    media_url: str,
    upload_id: str,
    now: datetime,
) -> None:
    go, _ = _static_check(engine, claimed, now)
    if not go:
        return
    try:
        problem = _limits_problem(adapter, snapshot, claimed)
    except ZernioAdapterError as exc:
        code = _error_code("zernio.limits", exc)
        if _definite_adapter(exc):
            _fail_generation(engine, claimed, code, now)
        else:
            _pre_create_retry(engine, claimed, code, now, retry_after=exc.retry_after)
        return
    if problem is not None:
        _fail_generation(engine, claimed, problem, now)
        return
    key = _create_key(claimed.publication_id, claimed.generation)
    payload = _create_payload(snapshot, media_url=media_url, external_id=key)
    if not _static_check(engine, claimed, now)[0]:
        return
    try:
        validation = adapter.validate_post(payload)
    except ZernioAdapterError as exc:
        if _definite_adapter(exc):
            _fail_generation(engine, claimed, _error_code("zernio.validation", exc), now)
        else:
            _pre_create_retry(
                engine,
                claimed,
                _error_code("zernio.validation", exc),
                now,
                retry_after=exc.retry_after,
            )
        return
    legs = [leg for leg in validation.destinations if leg.platform == "tiktok"]
    matching = [leg for leg in legs if leg.account_id == claimed.account_remote_id]
    if (
        not validation.valid
        or not matching
        or any(leg.account_id != claimed.account_remote_id for leg in legs)
        or any(not leg.can_publish for leg in matching)
    ):
        _fail_generation(engine, claimed, "zernio.validation_failed", now)
        return
    now = claimed.clock()
    if not _static_check(engine, claimed, now)[0]:
        return
    reserved = _reserve_create(engine, claimed, payload, upload_id, now)
    if reserved is None:
        return
    key, _digest, _body = reserved
    with engine.connect() as conn:
        latest = conn.execute(
            select(tiktok_attempt).where(tiktok_attempt.c.id == claimed.attempt_id)
        ).one_or_none()
        approved = conn.execute(_STATE_BY_PUB, {"p": claimed.publication_id}).one()
        revoke_code, wait, _ = _static_problem(conn, approved, claimed.clock())
        if (
            latest is None
            or not _owns(latest, claimed)
            or latest.intent_at is None
            or latest.state != "UPLOADING"
        ):
            return
        revoked = (
            revoke_code is not None or wait is not None or not _authorized(conn, claimed, approved)
        )
    if revoked:
        _mark_uncertain(
            engine, claimed, revoke_code or "zernio.authorization_changed", claimed.clock()
        )
        return
    try:
        post = adapter.create_post(payload, idempotency_key=key)
    except ZernioAdapterError as exc:
        _handle_create_error(engine, claimed, exc, now)
        return
    except Exception:
        _mark_uncertain(engine, claimed, "zernio.outcome_unknown", now)
        return
    _store_created(engine, claimed, post, now)


def _agg_row(row: Any) -> Any:
    return SimpleNamespace(
        publication_id=row.publication_id,
        destination=row.destination,
        platform="tiktok",
        account_id=row.account_id,
        title=row.title,
        account_label=row.account_label or row.account_id,
    )


def _poll_claim_one(engine: Engine, now: datetime, clock: Callable[[], datetime]) -> Any | None:
    with engine.begin() as conn:
        row = conn.execute(_DUE_POLL, {"now": now}).one_or_none()
        if row is None:
            return None
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == row.attempt_id)
            .values(lease_until=now + CLAIM, updated_at=now)
        )
        return SimpleNamespace(**row._mapping, lease_until=now + CLAIM, clock=clock)


def _save_poll(
    engine: Engine,
    row: Any,
    now: datetime,
    *,
    values: dict[str, Any],
    publication_values: dict[str, Any] | None = None,
) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt).where(tiktok_attempt.c.id == row.attempt_id).with_for_update()
        ).one_or_none()
        if (
            gen is None
            or not _owns(gen, row)
            or gen.state != "PROCESSING"
            or gen.share_id != row.share_id
        ):
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == row.attempt_id)
            .values(**values, updated_at=now)
        )
        if publication_values:
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == row.publication_id)
                .values(**publication_values, updated_at=now)
            )


def _escalate_poll(engine: Engine, row: Any, reason: str, now: datetime) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt).where(tiktok_attempt.c.id == row.attempt_id).with_for_update()
        ).one_or_none()
        if gen is None or not _owns(gen, row) or gen.state != "PROCESSING":
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == row.attempt_id)
            .values(
                state="UNCERTAIN",
                status_uncertain=True,
                uncertainty_reason=reason,
                reconcile_required=True,
                error_code=UNKNOWN,
                next_check_at=None,
                lease_until=None,
                updated_at=now,
            )
        )
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.publication_id == row.publication_id)
            .values(state="UNCERTAIN", error_code=UNKNOWN, next_attempt_at=None, updated_at=now)
        )
        publishing.audit_step(
            conn,
            "publication.uncertain",
            row.publication_id,
            reason=reason,
            provider=PROVIDER,
            post_id=row.share_id,
        )


def _valid_post_id(value: str | None) -> bool:
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    return (
        0 < len(cleaned) <= 128
        and cleaned == value
        and all(not ch.isspace() for ch in cleaned)
        and all(ch.isalnum() or ch in "._:-" for ch in cleaned)
    )


def _remote_conflict(conn: Connection, row: Any, post_id: str, now: datetime) -> None:
    conn.execute(
        update(tiktok_attempt)
        .where(tiktok_attempt.c.id == row.attempt_id)
        .values(
            state="UNCERTAIN",
            status_uncertain=True,
            uncertainty_reason=REMOTE_CONFLICT,
            reconcile_required=True,
            error_code=REMOTE_CONFLICT,
            lease_until=None,
            next_check_at=None,
            updated_at=now,
        )
    )
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == row.publication_id)
        .values(
            state="UNCERTAIN",
            error_code=REMOTE_CONFLICT,
            next_attempt_at=None,
            updated_at=now,
        )
    )
    publishing.audit_step(
        conn,
        "publication.uncertain",
        row.publication_id,
        reason=REMOTE_CONFLICT,
        post_id=post_id,
        provider=PROVIDER,
    )


def _publish_once(engine: Engine, row: Any, leg: Any, now: datetime) -> None:
    post_id = leg.platform_post_id
    if not _valid_post_id(post_id):
        return
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt).where(tiktok_attempt.c.id == row.attempt_id).with_for_update()
        ).one_or_none()
        if (
            gen is None
            or not _owns(gen, row)
            or gen.state != "PROCESSING"
            or gen.share_id != row.share_id
        ):
            return
        agg = conn.execute(
            select(publication_attempt)
            .where(publication_attempt.c.publication_id == row.publication_id)
            .with_for_update()
        ).one_or_none()
        if agg is None or agg.state == "PUBLISHED":
            return
        conflict = conn.execute(
            text(
                "SELECT publication_id FROM tiktok_post_id "
                "WHERE account_remote_id = :a AND post_id = :i AND publication_id <> :p LIMIT 1"
            ),
            {
                "a": row.gen_account_remote_id,
                "i": post_id,
                "p": row.publication_id,
            },
        ).scalar_one_or_none()
        if conflict is not None:
            _remote_conflict(conn, row, post_id, now)
            return
        existing = conn.execute(
            text(
                "SELECT post_id FROM tiktok_post_id "
                "WHERE publication_id = :p ORDER BY is_primary DESC, id LIMIT 1"
            ),
            {"p": row.publication_id},
        ).one_or_none()
        if existing is not None and existing.post_id != post_id:
            _remote_conflict(conn, row, post_id, now)
            return
        if existing is None:
            inserted = conn.execute(
                pg_insert(tiktok_post_id)
                .values(
                    publication_id=row.publication_id,
                    account_remote_id=row.gen_account_remote_id,
                    post_id=post_id,
                    is_primary=True,
                )
                .on_conflict_do_nothing()
                .returning(tiktok_post_id.c.id)
            ).scalar_one_or_none()
            if inserted is None:
                # A concurrent transaction claimed the same remote post id between the check
                # above and this insert. That row is not ours, so reconciliation is required.
                _remote_conflict(conn, row, post_id, now)
                return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == row.attempt_id)
            .values(
                state="PUBLISHED",
                platform_status=str(leg.status),
                error_code=None,
                reconcile_required=False,
                next_check_at=None,
                lease_until=None,
                updated_at=now,
            )
        )
        publishing.record_published(
            conn,
            _agg_row(row),
            Remote(post_id, leg.platform_post_url or ""),
            now=now,
        )
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.publication_id == row.publication_id)
            .values(state="PUBLISHED", error_code=None, next_attempt_at=None, updated_at=now)
        )


def _poll_identity(conn: Connection, row: Any, gen: Any) -> bool:
    state = conn.execute(_STATE_BY_PUB, {"p": row.publication_id}).one_or_none()
    if state is None:
        return False
    if (
        state.destination != row.destination
        or state.brand_id != row.brand_id
        or state.approval_id != row.approval_id
        or state.approval_decision != row.approval_decision
        or state.target_plan != row.target_plan
        or _snapshot(state) != _snapshot(row)
    ):
        return False
    plan = state.target_plan if isinstance(state.target_plan, dict) else None
    if (
        plan is None
        or plan.get("review_contract") != "explicit-interactions-v1"
        or plan.get("provider") != PROVIDER
        or plan.get("snapshot_version") != sha256_hex(tiktok_export._snapshot_fields(plan))
        or plan.get("destination_id") != state.destination
        or plan.get("brand_id") != state.brand_id
        or plan.get("platform") != tiktok.PLATFORM
    ):
        return False
    if (
        state.snapshot_account_id != state.account_id
        or state.account_id != state.snapshot_account_remote_id
        or state.account_id != row.gen_account_remote_id
        or state.account_id != row.account_id
        or gen.account_remote_id != row.gen_account_remote_id
    ):
        return False
    binding = tiktok_export.zernio_binding(conn, state.destination)
    if binding is None or not _binding_matches(
        conn, state.destination, state.brand_id, plan, state.snapshot_account_remote_id
    ):
        return False
    account_id = binding.account_id
    return bool(
        plan.get("account_id") == account_id and plan.get("account_remote_id") == account_id
    )


def _poll_guard(
    engine: Engine,
    row: Any,
    now: datetime,
    key_version: object,
) -> bool:
    """Guard every read-only poll request by global flag, lease, key version and identity."""
    reason: str | None = None
    with engine.connect() as conn:
        current = conn.execute(
            select(tiktok_attempt).where(tiktok_attempt.c.id == row.attempt_id)
        ).one_or_none()
        if (
            current is None
            or not _owns(current, row)
            or current.state != "PROCESSING"
            or current.share_id != row.share_id
        ):
            return False
        if not publication.publishing_enabled():
            return False
        if credentials.zernio_key_status(conn)["updated_at"] != key_version:
            reason = "zernio.authorization_changed"
        elif not _poll_identity(conn, row, current):
            reason = "zernio.binding_changed"
    if reason is not None:
        _escalate_poll(engine, row, reason, now)
        return False
    return True


def _poll_one(
    engine: Engine,
    adapter: ZernioAdapter,
    row: Any,
    now: datetime,
    *,
    key_version: object,
) -> bool:
    if not _poll_guard(engine, row, now, key_version):
        return True
    post_id = row.share_id
    job_id = f"job_post_{post_id}"
    try:
        job = adapter.get_job(job_id)
    except ZernioAdapterError as exc:
        return _poll_failure(engine, row, exc, now)
    if job.id != job_id or (job.post_id is not None and job.post_id != post_id):
        _escalate_poll(engine, row, REMOTE_CONFLICT, now)
        return True
    if job.status in ("failed", "error", "cancelled"):
        _poll_permanent_failure(engine, row, job.error_code or "zernio.job_failed", now)
        return True
    if not _poll_guard(engine, row, now, key_version):
        return True
    try:
        result = adapter.get_post(post_id)
    except ZernioAdapterError as exc:
        return _poll_failure(engine, row, exc, now)
    if result.id != post_id or len(result.legs) != 1:
        _escalate_poll(engine, row, REMOTE_CONFLICT, now)
        return True
    leg = next(
        (
            item
            for item in result.legs
            if item.platform == "tiktok" and item.account_id == row.gen_account_remote_id
        ),
        None,
    )
    if leg is None or any(
        item.platform == "tiktok"
        and item.account_id != row.gen_account_remote_id
        and item.status in ("published", "processing", "pending")
        for item in result.legs
    ):
        _escalate_poll(
            engine, row, REMOTE_CONFLICT if leg is None else "zernio.account_mismatch", now
        )
        return True
    raw = (leg.status or "").strip().lower()
    checks = int(row.checks or 0) + 1
    if raw in ("published", "success") and row.mode == "public":
        if (
            job.status == "succeeded"
            and job.post_id == post_id
            and not job.error_code
            and result.confirmed_public
            and _valid_post_id(leg.platform_post_id)
        ):
            _publish_once(engine, row, leg, now)
            return True
        reason = (
            "zernio.public_unconfirmed" if leg.public_unconfirmed else "zernio.public_id_missing"
        )
        _wait_poll(engine, row, now, raw, reason, checks)
        return True
    if raw in ("published", "success") and row.mode == "draft":
        _wait_poll(engine, row, now, raw, "zernio.draft_not_public", checks)
        return True
    if raw in ("failed", "error", "rejected", "cancelled"):
        _poll_permanent_failure(engine, row, leg.error_code or "zernio.post_failed", now)
        return True
    reason = (
        leg.deferral_reason or leg.hold_reason or leg.error_code or f"zernio.{raw or 'pending'}"
    )
    _wait_poll(engine, row, now, raw or "unknown", reason, checks)
    return True


def _wait_poll(
    engine: Engine, row: Any, now: datetime, status: str, reason: str, checks: int
) -> None:
    if checks >= MAX_STATUS_CHECKS:
        _escalate_poll(engine, row, "zernio.status_check_limit", now)
        return
    delay = _delay(POLL_DELAYS, checks)
    _save_poll(
        engine,
        row,
        now,
        values={
            "platform_status": status,
            "error_code": reason,
            "checks": checks,
            "next_check_at": now + delay,
            "lease_until": None,
        },
        publication_values={"state": "UPLOADING", "error_code": reason},
    )


def _poll_failure(engine: Engine, row: Any, exc: ZernioAdapterError, now: datetime) -> bool:
    if exc.status in (401, 402, 403):
        _poll_permanent_failure(engine, row, _error_code("zernio.poll", exc), now)
        return True
    retries = int(row.retries or 0) + 1
    if retries >= MAX_POLL_ERRORS:
        _escalate_poll(engine, row, "zernio.poll_failed", now)
        return True
    delay = _retry_delay(exc.retry_after, _delay(POLL_DELAYS, retries))
    _save_poll(
        engine,
        row,
        now,
        values={
            "retries": retries,
            "error_code": exc.code or "zernio.poll_failed",
            "next_check_at": now + delay,
            "lease_until": None,
        },
    )
    return True


def _poll_permanent_failure(engine: Engine, row: Any, code: str, now: datetime) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt).where(tiktok_attempt.c.id == row.attempt_id).with_for_update()
        ).one_or_none()
        if gen is None or not _owns(gen, row) or gen.state != "PROCESSING":
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == row.attempt_id)
            .values(
                state="FAILED",
                error_code=code,
                lease_until=None,
                next_check_at=None,
                updated_at=now,
            )
        )
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.publication_id == row.publication_id)
            .values(state="FAILED", error_code=code, next_attempt_at=None, updated_at=now)
        )
        publishing.audit_step(
            conn,
            "publication.failed",
            row.publication_id,
            error_code=code,
            provider=PROVIDER,
            post_id=row.share_id,
        )


def _recover(engine: Engine, now: datetime) -> int:
    """Mark abandoned intents UNCERTAIN: read-only, never a second create."""
    touched = 0
    for _ in range(PASS_LIMIT):
        with engine.begin() as conn:
            row = conn.execute(_ABANDONED_INTENT, {"now": now}).one_or_none()
            if row is None:
                break
            conn.execute(
                update(tiktok_attempt)
                .where(tiktok_attempt.c.id == row.attempt_id)
                .values(
                    state="UNCERTAIN",
                    status_uncertain=True,
                    uncertainty_reason="zernio.intent_without_response",
                    reconcile_required=True,
                    error_code=UNKNOWN,
                    lease_until=None,
                    next_check_at=None,
                    updated_at=now,
                )
            )
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == row.publication_id)
                .values(state="UNCERTAIN", error_code=UNKNOWN, next_attempt_at=None, updated_at=now)
            )
            publishing.audit_step(
                conn,
                "publication.uncertain",
                row.publication_id,
                reason="zernio.intent_without_response",
                provider=PROVIDER,
                generation=row.generation,
            )
            touched += 1
    return touched


def _note_native(engine: Engine, now: datetime) -> None:
    """Native snapshots are ignored locally with a stable reason and no Zernio queue use."""
    with engine.begin() as conn:
        natives = conn.execute(
            text(
                """
                SELECT s.publication_id FROM tiktok_snapshot s
                JOIN publication p ON p.id = s.publication_id
                JOIN publishing_destination d ON d.id = p.destination
                LEFT JOIN publication_attempt a ON a.publication_id = s.publication_id
                WHERE d.platform = 'tiktok' AND s.provider = 'native'
                  AND (a.id IS NULL OR a.state IN ('UPLOADING', 'RETRY_WAIT'))
                  AND NOT EXISTS (
                      SELECT 1 FROM audit_event e
                      WHERE e.action = :action AND e.entity_type = 'publication'
                        AND e.entity_id = s.publication_id::text
                  )
                ORDER BY p.created_at, p.id
                LIMIT :limit
                """
            ),
            {"action": NATIVE_DISABLED, "limit": PASS_LIMIT},
        ).all()
        for item in natives:
            publishing.audit_step(
                conn,
                NATIVE_DISABLED,
                item.publication_id,
                reason="Native TikTok is disabled; use an explicit Zernio binding",
                provider="native",
            )


def _adapter_for(engine: Engine, vault: Vault | None, transport: Any) -> ZernioAdapter | None:
    if vault is None:
        return None
    with engine.connect() as conn:
        try:
            key = credentials.read_zernio_api_key(conn, vault)
        except Exception:
            return None
    if not isinstance(key, str) or not key.strip():
        return None
    return ZernioAdapter(key.strip(), transport=transport)


def run_pass(
    engine: Engine,
    vault: Vault | None,
    store: ArtifactStore,
    *,
    adapter: ZernioAdapter | None = None,
    now: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
    transport: Any = None,
    transfer_transport: Any = None,
) -> int:
    """Move waiting Zernio TikTok publications one bounded step. Returns touched count."""
    if not publication.publishing_enabled():
        return 0
    fixed_now = now
    clock = clock or (utcnow if fixed_now is None else lambda: fixed_now)
    now = clock()
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    touched = _recover(engine, now)
    _note_native(engine, now)
    with engine.connect() as conn:
        key_version = credentials.zernio_key_status(conn)["updated_at"]
    created_adapter = False
    if adapter is None:
        adapter = _adapter_for(engine, vault, transport)
        created_adapter = adapter is not None
    if adapter is None:
        return touched
    try:
        # Polling already-created posts is read-only. It stops with everything else when global
        # publishing is off, and resumes from the database once it is on again.
        for _ in range(PASS_LIMIT):
            now = clock()
            with engine.connect() as conn:
                if not (
                    publication.publishing_enabled()
                    and credentials.zernio_key_status(conn)["updated_at"] == key_version
                ):
                    return touched
            row = _poll_claim_one(engine, now, clock)
            if row is None:
                break
            touched += 1
            _poll_one(engine, adapter, row, now, key_version=key_version)
        for _ in range(PASS_LIMIT):
            now = clock()
            with engine.connect() as conn:
                if not (
                    publication.publishing_enabled()
                    and credentials.zernio_key_status(conn)["updated_at"] == key_version
                ):
                    return touched
            claimed = _claim_one(engine, now, allow_new=True, clock=clock, key_version=key_version)
            if claimed is None:
                break
            touched += 1
            _advance(
                engine,
                adapter,
                store,
                claimed,
                now,
                transfer_transport=(
                    transfer_transport if transfer_transport is not None else transport
                ),
            )
        return touched
    finally:
        if created_adapter:
            adapter.close()


async def run_zernio_publisher(
    engine: Engine,
    vault: Vault | None,
    store: ArtifactStore,
    stop: Any,
) -> None:
    """Dedicated Zernio pass; sends only while global publishing is enabled."""
    import asyncio

    while not stop.is_set():
        try:
            await asyncio.to_thread(run_pass, engine, vault, store)
        except Exception:
            log.exception("zernio publisher pass failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=10.0)
        except TimeoutError:
            continue
