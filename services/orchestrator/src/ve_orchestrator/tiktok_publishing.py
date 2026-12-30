"""TikTok Accounts API publishing state machine.

Design: docs/architecture/publishing-adapters.md. Each TikTok publication has an immutable
snapshot (``tiktok_snapshot``) and per-generation history (``tiktok_attempt``). A generation is
claimed with a short lease, its preconditions are validated, and one transaction records the
unique intent, quota reservation, and short-lived media grant before the single POST.

The rule that keeps a post from being made twice: once ``intent_at`` is committed, an answer
without a task ID is ``UNCERTAIN`` and nothing uploads again without the owner's resolution. Only
an explicit refusal that proves nothing was posted may start a new generation. Status polling is
GET-only, uses the same task ID, never creates a second grant as a substitute for POST, and keeps
a terminal state even when an older response arrives late.

The pass is separate from YouTube and Instagram; a TikTok failure never holds another platform.
``publish.tiktok.enabled`` off stops new POSTs but allows read-only status reconciliation;
``VE_PUBLISHING_ENABLED`` off blocks every external call.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ve_artifacts import ArtifactStore
from ve_orchestrator import (
    credentials,
    notifications,
    protection,
    publication,
    publishing,
    tiktok,
    tiktok_accounts,
    tiktok_export,
    video_finality,
)
from ve_orchestrator.credentials import account_credential_name
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.publishing import MAX_ATTEMPTS, PASS_LIMIT, Remote, UploadError
from ve_orchestrator.tiktok import TargetPlan, TikTokAdapter
from ve_orchestrator.vault import Vault, VaultOpenError, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.schema import (
    approval,
    publication_attempt,
    tiktok_attempt,
    tiktok_grant,
    tiktok_post_id,
    tiktok_snapshot,
)

log = logging.getLogger(__name__)

CLAIM = timedelta(minutes=5)
POLL_STEPS = (15, 30, 60, 120)
PUBLISH_COMPLETE_WAIT = timedelta(seconds=180)
DRAFT_POLL = timedelta(hours=1)
AUTH_POLL = timedelta(hours=1)
MANUAL_EXPORT_WAIT = timedelta(minutes=15)
UNKNOWN_LIMIT = 5
PUBLISH_COMPLETE_LIMIT = 5
STATUS_ERROR_LIMIT = 6
RETRY_DELAYS = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))
MAX_STATUS_RETRIES = 3

UNKNOWN = "publish.outcome_unknown"
PLATFORM_FAILED = "tiktok.platform_failed"
PERMISSION_FAILED = "tiktok.permission_missing"
REMOTE_ID_CONFLICT = "publish.remote_id_conflict"
REMOTE_ID_MISSING = "publish.remote_id_missing"

# The adapter codes that leave the outcome of a committed POST unknown. Everything else it raises
# is a definite refusal: TikTok answered that nothing was posted.
AMBIGUOUS_POST = {"publish.network", "publish.platform_unavailable"}

_TEMP_WORDS = (
    "temporar",
    "timeout",
    "network",
    "busy",
    "retry",
    "rate",
    "limit",
    "server",
    "unavailable",
    "try again",
)
_PERMISSION_WORDS = (
    "permission",
    "scope",
    "auth",
    "token",
    "forbidden",
    "unauthor",
    "access",
)


# --- candidate and queries ---------------------------------------------------------------------

_CANDIDATE = text(
    """
    SELECT p.id AS publication_id, p.artifact_id, p.destination, d.platform, d.brand_id,
           d.enabled AS dest_enabled, d.account_id,
           acc.remote_id AS account_remote_id, acc.label AS account_label,
           acc.permissions AS account_permissions,
           ap.id AS approval_id, ap.decision AS approval_decision,
           ap.artifact_sha256 AS approval_sha256, ap.qc_override, ap.qc_result_ids,
           ap.workflow_instance_id AS instance_id,
           x.object_key, x.sha256 AS artifact_sha256, x.state AS artifact_state,
           coalesce(r.package ->> 'title', w.display_name) AS title,
           pl.publish_at AS publish_at, pl.target_plan AS target_plan,
           s.mode, s.account_id AS snapshot_account_id,
           s.account_remote_id AS snapshot_account_remote_id,
           s.artifact_id AS snapshot_artifact_id, s.sha256 AS snapshot_sha256,
           s.caption, s.brand_organic, s.branded_content, s.ai_generated,
           s.disable_comment, s.disable_duet, s.disable_stitch,
           s.thumbnail_offset_ms, s.payload_version, s.dedupe_key,
           a.id AS aggregate_id, coalesce(a.attempts, 0) AS attempts
    FROM publication p
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval ap ON ap.id = p.approval_id
    JOIN artifact x ON x.id = p.artifact_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN publishing_account acc ON acc.id = d.account_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN publication_plan pl ON pl.publication_id = p.id
    LEFT JOIN publication_attempt a ON a.publication_id = p.id
    LEFT JOIN tiktok_snapshot s ON s.publication_id = p.id
    WHERE d.platform = 'tiktok'
      AND (s.provider = 'native' OR s.provider IS NULL)
      AND ap.decision = 'APPROVED'
      AND (a.id IS NULL OR (a.state = 'RETRY_WAIT' AND a.next_attempt_at <= :now))
      AND (pl.publish_at IS NULL OR pl.publish_at <= :now)
    ORDER BY p.created_at, p.id
    LIMIT 1
    FOR UPDATE OF p SKIP LOCKED
    """
)

_DUE_STATUS = text(
    """
    SELECT t.id AS attempt_id, t.publication_id, t.generation, t.share_id, t.mode,
           t.checks, t.platform_status, t.account_remote_id AS gen_account_remote_id,
           p.destination, d.platform, d.account_id,
           acc.remote_id AS current_remote_id, acc.label AS account_label,
           coalesce(r.package ->> 'title', w.display_name) AS title,
           coalesce(a.attempts, 1) AS attempts, pl.publish_at AS publish_at
    FROM tiktok_attempt t
    JOIN publication p ON p.id = t.publication_id
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval ap ON ap.id = p.approval_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN publishing_account acc ON acc.id = d.account_id
    LEFT JOIN publication_attempt a ON a.publication_id = t.publication_id
    LEFT JOIN publication_plan pl ON pl.publication_id = t.publication_id
    WHERE t.provider = 'native'
      AND t.state = 'PROCESSING' AND t.share_id IS NOT NULL
      AND t.next_check_at <= :now
      AND (t.lease_until IS NULL OR t.lease_until <= :now)
      AND t.generation = (
          SELECT max(g.generation) FROM tiktok_attempt g
          WHERE g.publication_id = t.publication_id
      )
    ORDER BY t.next_check_at
    LIMIT 1
    FOR UPDATE OF t SKIP LOCKED
    """
)


@dataclass(frozen=True)
class Claimed:
    publication_id: UUID
    destination: str
    account_id: str | None
    account_label: str | None
    account_remote_id: str
    title: str
    artifact_id: UUID
    object_key: str
    snapshot: dict[str, Any]
    target_plan: dict[str, Any] | None
    publish_at: datetime | None
    attempts: int
    generation: int
    attempt_id: int


def _row_like(
    publication_id: UUID,
    destination: str,
    account_id: str | None,
    title: str,
    account_label: str | None = None,
) -> Any:
    return SimpleNamespace(
        publication_id=publication_id,
        destination=destination,
        platform=tiktok.PLATFORM,
        account_id=account_id,
        title=title,
        account_label=account_label or account_id,
    )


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


def _finish_failed(
    conn: Connection,
    row: Any,
    code: str,
    *,
    rejected: bool = False,
    attempts: int,
    now: datetime,
    uncertain: bool = False,
) -> None:
    """End the aggregate as FAILED or UNCERTAIN, with the account notice when auth broke."""
    was = False
    if rejected and row.account_id:
        name = account_credential_name(row.account_id)
        was = name in credentials.rejected(conn)
    publishing.finish_failed(
        conn, row, code, rejected=rejected, attempts=attempts, now=now, uncertain=uncertain
    )
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == row.publication_id)
        .values(tiktok_share_id=None)
    )
    if rejected and row.account_id and not was:
        notifications.enqueue_account_broken(
            conn,
            account_id=row.account_id,
            label=str(getattr(row, "account_label", None) or row.account_id),
            now=now,
        )


def _revoke_grants(
    conn: Connection, publication_id: UUID, now: datetime, *, keep_generation: int | None = None
) -> None:
    query = update(tiktok_grant).where(
        tiktok_grant.c.publication_id == publication_id,
        tiktok_grant.c.revoked_at.is_(None),
    )
    if keep_generation is not None:
        query = query.where(tiktok_grant.c.generation != keep_generation)
    conn.execute(query.values(revoked_at=now))


def _static_failure(
    conn: Connection,
    row: Any,
    code: str,
    now: datetime,
) -> None:
    """Fail a candidate before any generation exists (no external call is made)."""
    _ensure_aggregate(conn, row.publication_id, now)
    attempts = max(int(row.attempts or 0), 1)
    _finish_failed(conn, row, code, attempts=attempts, now=now)


def _wait_transient(
    conn: Connection, row: Any, now: datetime, delay: timedelta, code: str | None = None
) -> None:
    """Keep the publication waiting without creating a generation or spending an attempt."""
    _ensure_aggregate(conn, row.publication_id, now)
    values: dict[str, Any] = {
        "state": "RETRY_WAIT",
        "error_code": code,
        "next_attempt_at": now + max(delay, timedelta(seconds=1)),
        "updated_at": now,
    }
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == row.publication_id)
        .values(**values)
    )
    publishing.audit_step(conn, "publication.retry_wait", row.publication_id, error_code=code)


def _quota_wait(conn: Connection, account_remote_id: str, now: datetime) -> timedelta | None:
    """The wait when this account has no TikTok quota left, or ``None`` when a post fits."""
    day_start = now - timedelta(seconds=tiktok.QUOTA_DAY_SECONDS)
    intents: list[datetime] = list(
        conn.execute(
            text(
                """
                SELECT intent_at FROM tiktok_attempt
                WHERE account_remote_id = :a AND intent_at IS NOT NULL AND intent_at > :day
                ORDER BY intent_at
                """
            ),
            {"a": account_remote_id, "day": day_start},
        ).scalars()
    )
    if len(intents) >= tiktok.QUOTA_PER_DAY:
        oldest = min(intents)
        wait = oldest + timedelta(seconds=tiktok.QUOTA_DAY_SECONDS) - now
        return max(wait, timedelta(seconds=1))
    minute_start = now - timedelta(seconds=60)
    recent = [moment for moment in intents if moment > minute_start]
    if len(recent) >= tiktok.QUOTA_PER_MINUTE:
        oldest = min(recent)
        wait = oldest + timedelta(seconds=60) - now
        return max(wait, timedelta(seconds=1))
    return None


def _quota_lock(conn: Connection, account_remote_id: str) -> None:
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"tiktok-quota:{account_remote_id}"},
    )


# --- shared preconditions ----------------------------------------------------------------------


def _validate_static(
    conn: Connection, row: Any, now: datetime
) -> tuple[str | None, timedelta | None]:
    """Return (failure code, wait). Each finding is checked again before the intent commits."""
    if row.mode not in ("public", "draft"):
        return "tiktok.plan_incomplete", None
    if row.publish_at is not None and row.publish_at < now - publishing.HOLD_GRACE:
        return "publish.schedule_passed", None
    if (
        row.artifact_state != "PROMOTED"
        or row.artifact_sha256 != row.snapshot_sha256
        or row.snapshot_artifact_id != row.artifact_id
        or row.approval_sha256 != row.artifact_sha256
    ):
        return "tiktok.file_changed", None
    if protection.enabled() and protection.of_deliverable(conn, row.artifact_id) is None:
        return "publish.unprotected", None
    governing = conn.execute(select(approval).where(approval.c.id == row.approval_id)).one_or_none()
    if governing is None or governing.decision != "APPROVED":
        return "approval.stale", None
    try:
        publication._qc_for_approval(
            conn,
            row.artifact_id,
            SimpleNamespace(instance_id=row.instance_id),
            governing,
        )
        video_finality.require_open(
            conn,
            row.instance_id,
            prefix="publication",
            destination=row.destination,
            artifact_id=row.artifact_id,
            exclude_publication=row.publication_id,
        )
    except ConflictError as exc:
        return exc.code, None
    if not row.dest_enabled:
        return "destination.disabled", None
    if row.account_id is None or row.account_remote_id is None:
        return "tiktok.account_not_connected", None
    if (
        row.snapshot_account_id != row.account_id
        or row.snapshot_account_remote_id != row.account_remote_id
    ):
        return "publish.account_changed", None
    name = account_credential_name(row.account_id)
    if name not in credentials.present(conn):
        return "publish.credential_missing", None
    if name in credentials.rejected(conn):
        return "credential.rejected", None
    permissions = row.account_permissions if isinstance(row.account_permissions, dict) else {}
    if not tiktok_accounts.allow_mode(permissions, row.mode):
        return tiktok.PERMISSION_MISSING, None
    for flag, key in (
        ("disable_comment", "comment_disabled"),
        ("disable_duet", "duet_disabled"),
        ("disable_stitch", "stitch_disabled"),
    ):
        if permissions.get(key) and not getattr(row, flag):
            return tiktok.PERMISSION_MISSING, None
    plan = row.target_plan if isinstance(row.target_plan, dict) else None
    media = plan.get("media") if isinstance(plan, dict) else None
    duration = media.get("duration_ms") if isinstance(media, dict) else None
    limit = permissions.get("max_video_post_duration_sec")
    if (
        isinstance(limit, int)
        and limit > 0
        and duration is not None
        and float(duration) > limit * 1000
    ):
        return tiktok.DURATION_EXCEEDED, None
    if tiktok_accounts.media_origin(conn) is None:
        return tiktok.MEDIA_ORIGIN_MISSING, None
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
        {"k": row.dedupe_key, "p": row.publication_id},
    ).scalar_one_or_none()
    if other is not None:
        return "tiktok.duplicate", None
    blocked = tiktok_export.manual_export_blocks(conn, row.destination, row.artifact_id)
    if blocked == "CONFIRMED":
        return "tiktok.manual_export_confirmed", None
    if blocked == "AWAITING":
        return None, MANUAL_EXPORT_WAIT
    return None, None


def _snapshot_dict(row: Any) -> dict[str, Any]:
    return {
        "mode": row.mode,
        "account_id": row.snapshot_account_id,
        "account_remote_id": row.snapshot_account_remote_id,
        "artifact_id": str(row.snapshot_artifact_id),
        "sha256": row.snapshot_sha256,
        "caption": row.caption,
        "brand_organic": bool(row.brand_organic),
        "branded_content": bool(row.branded_content),
        "ai_generated": bool(row.ai_generated),
        "disable_comment": bool(row.disable_comment),
        "disable_duet": bool(row.disable_duet),
        "disable_stitch": bool(row.disable_stitch),
        "thumbnail_offset_ms": row.thumbnail_offset_ms,
        "payload_version": int(row.payload_version or 1),
        "dedupe_key": row.dedupe_key,
    }


def _claim_one(engine: Engine, now: datetime) -> Claimed | bool | None:
    """Pick one due TikTok publication and claim a generation, or handle a precondition.

    ``None``: nothing is due. ``False``: a candidate was handled (failed or waiting). ``Claimed``:
    this caller owns a new generation under a lease committed before any external call.
    """
    with engine.begin() as conn:
        row = conn.execute(_CANDIDATE, {"now": now}).one_or_none()
        if row is None:
            return None
        code, wait = _validate_static(conn, row, now)
        if code is not None:
            _static_failure(conn, row, code, now)
            return False
        if wait is not None:
            _wait_transient(conn, row, now, wait, "tiktok.manual_export")
            return False
        _quota_lock(conn, row.account_remote_id)
        quota = _quota_wait(conn, row.account_remote_id, now)
        if quota is not None:
            _wait_transient(conn, row, now, quota, "publish.quota_exceeded")
            return False
        _ensure_aggregate(conn, row.publication_id, now)
        generation = (
            int(
                conn.execute(
                    select(func.coalesce(func.max(tiktok_attempt.c.generation), 0)).where(
                        tiktok_attempt.c.publication_id == row.publication_id
                    )
                ).scalar_one()
            )
            + 1
        )
        prior_attempts = int(row.attempts or 0)
        attempts = prior_attempts + 1 if generation > 1 else max(prior_attempts, 1)
        if row.aggregate_id is not None:
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == row.publication_id)
                .values(
                    state="UPLOADING",
                    attempts=attempts,
                    error_code=None,
                    next_attempt_at=None,
                    tiktok_share_id=None,
                    updated_at=now,
                )
            )
        attempt_id = conn.execute(
            pg_insert(tiktok_attempt)
            .values(
                publication_id=row.publication_id,
                generation=generation,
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
        )
        return Claimed(
            publication_id=row.publication_id,
            destination=row.destination,
            account_id=row.account_id,
            account_label=row.account_label,
            account_remote_id=row.snapshot_account_remote_id,
            title=row.title,
            artifact_id=row.artifact_id,
            object_key=row.object_key,
            snapshot=_snapshot_dict(row),
            target_plan=row.target_plan if isinstance(row.target_plan, dict) else None,
            publish_at=row.publish_at,
            attempts=attempts,
            generation=generation,
            attempt_id=attempt_id,
        )


_REVALIDATE = text(
    """
    SELECT p.id AS publication_id, p.artifact_id, p.destination, d.platform, d.brand_id,
           d.enabled AS dest_enabled, d.account_id,
           acc.remote_id AS account_remote_id, acc.label AS account_label,
           acc.permissions AS account_permissions,
           ap.id AS approval_id, ap.decision AS approval_decision,
           ap.artifact_sha256 AS approval_sha256, ap.qc_override, ap.qc_result_ids,
           ap.workflow_instance_id AS instance_id,
           x.object_key, x.sha256 AS artifact_sha256, x.state AS artifact_state,
           coalesce(r.package ->> 'title', w.display_name) AS title,
           pl.publish_at AS publish_at, pl.target_plan AS target_plan,
           s.mode, s.account_id AS snapshot_account_id,
           s.account_remote_id AS snapshot_account_remote_id,
           s.artifact_id AS snapshot_artifact_id, s.sha256 AS snapshot_sha256,
           s.caption, s.brand_organic, s.branded_content, s.ai_generated,
           s.disable_comment, s.disable_duet, s.disable_stitch,
           s.thumbnail_offset_ms, s.payload_version, s.dedupe_key,
           a.id AS aggregate_id, coalesce(a.attempts, 0) AS attempts
    FROM publication p
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval ap ON ap.id = p.approval_id
    JOIN artifact x ON x.id = p.artifact_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN publishing_account acc ON acc.id = d.account_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN publication_plan pl ON pl.publication_id = p.id
    LEFT JOIN publication_attempt a ON a.publication_id = p.id
    LEFT JOIN tiktok_snapshot s ON s.publication_id = p.id
    WHERE p.id = :p
    FOR UPDATE OF p
    """
)


def _fail_gen_in_tx(
    conn: Connection,
    claimed: Claimed,
    code: str,
    now: datetime,
    *,
    retry: bool = False,
    wait: timedelta | None = None,
    rejected: bool = False,
) -> None:
    conn.execute(
        update(tiktok_attempt)
        .where(tiktok_attempt.c.id == claimed.attempt_id)
        .values(state="FAILED", error_code=code, lease_until=None, updated_at=now)
    )
    _revoke_grants(conn, claimed.publication_id, now)
    agg = _row_like(
        claimed.publication_id,
        claimed.destination,
        claimed.account_id,
        claimed.title,
        claimed.account_label,
    )
    if retry and claimed.attempts < MAX_ATTEMPTS:
        delay = wait or publishing.backoff(claimed.attempts)
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.publication_id == claimed.publication_id)
            .values(
                state="RETRY_WAIT",
                error_code=code,
                next_attempt_at=now + max(delay, timedelta(seconds=1)),
                tiktok_share_id=None,
                updated_at=now,
            )
        )
        publishing.audit_step(
            conn, "publication.retry_wait", claimed.publication_id, error_code=code
        )
        return
    _finish_failed(conn, agg, code, rejected=rejected, attempts=claimed.attempts, now=now)


def _release_gen_in_tx(
    conn: Connection, claimed: Claimed, code: str, now: datetime, delay: timedelta
) -> None:
    """Give the claim back without spending the attempt: nothing was sent."""
    conn.execute(
        update(tiktok_attempt)
        .where(tiktok_attempt.c.id == claimed.attempt_id)
        .values(state="FAILED", error_code=code, lease_until=None, updated_at=now)
    )
    _revoke_grants(conn, claimed.publication_id, now)
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == claimed.publication_id)
        .values(
            state="RETRY_WAIT",
            error_code=code,
            next_attempt_at=now + max(delay, timedelta(seconds=1)),
            attempts=func.greatest(publication_attempt.c.attempts - 1, 1),
            tiktok_share_id=None,
            updated_at=now,
        )
    )
    publishing.audit_step(conn, "publication.retry_wait", claimed.publication_id, error_code=code)


def _pre_intent_failure(
    engine: Engine, claimed: Claimed, error: UploadError, now: datetime
) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if gen is None or gen.state != "UPLOADING" or gen.intent_at is not None:
            return
        _fail_gen_in_tx(
            conn,
            claimed,
            error.code,
            now,
            retry=error.retry,
            wait=error.wait,
            rejected=error.rejects_credential,
        )


def _uncertain_after_intent(engine: Engine, claimed: Claimed, now: datetime) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if gen is None or gen.state != "UPLOADING" or gen.intent_at is None:
            return
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(
                state="UNCERTAIN",
                error_code=UNKNOWN,
                lease_until=None,
                next_check_at=None,
                updated_at=now,
            )
        )
        _revoke_grants(conn, claimed.publication_id, now)
        agg = _row_like(
            claimed.publication_id,
            claimed.destination,
            claimed.account_id,
            claimed.title,
            claimed.account_label,
        )
        _finish_failed(conn, agg, UNKNOWN, attempts=claimed.attempts, now=now, uncertain=True)


def _plan_of(snapshot: dict[str, Any]) -> TargetPlan:
    return TargetPlan(
        mode=snapshot["mode"],
        caption=snapshot["caption"],
        brand_organic=bool(snapshot["brand_organic"]),
        branded_content=bool(snapshot["branded_content"]),
        ai_generated=bool(snapshot["ai_generated"]),
        disable_comment=bool(snapshot["disable_comment"]),
        disable_duet=bool(snapshot["disable_duet"]),
        disable_stitch=bool(snapshot["disable_stitch"]),
        thumbnail_offset_ms=snapshot["thumbnail_offset_ms"],
    )


def _reserve_intent(
    engine: Engine, claimed: Claimed, now: datetime
) -> tuple[str, TargetPlan] | None:
    """Recheck everything and commit the unique intent, quota use, and grant before the POST."""
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if gen is None or gen.state != "UPLOADING" or gen.intent_at is not None:
            return None
        if gen.lease_until is not None and gen.lease_until <= now:
            return None
        if not tiktok_accounts.sending_enabled(conn):
            _release_gen_in_tx(conn, claimed, "tiktok.sending_disabled", now, timedelta(0))
            return None
        row = conn.execute(_REVALIDATE, {"p": claimed.publication_id}).one()
        code, wait = _validate_static(conn, row, now)
        if code is not None:
            _fail_gen_in_tx(conn, claimed, code, now)
            return None
        if wait is not None:
            _release_gen_in_tx(conn, claimed, "tiktok.manual_export", now, wait)
            return None
        _quota_lock(conn, claimed.account_remote_id)
        quota = _quota_wait(conn, claimed.account_remote_id, now)
        if quota is not None:
            _release_gen_in_tx(conn, claimed, "publish.quota_exceeded", now, quota)
            return None
        origin = tiktok_accounts.media_origin(conn)
        if origin is None:
            _fail_gen_in_tx(conn, claimed, tiktok.MEDIA_ORIGIN_MISSING, now)
            return None
        token = secrets.token_urlsafe(32)
        ttl = tiktok_accounts.media_ttl_minutes(conn)
        _revoke_grants(conn, claimed.publication_id, now, keep_generation=claimed.generation)
        conn.execute(
            tiktok_grant.insert().values(
                token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                publication_id=claimed.publication_id,
                generation=claimed.generation,
                artifact_id=claimed.artifact_id,
                sha256=claimed.snapshot["sha256"],
                expires_at=now + timedelta(minutes=ttl),
            )
        )
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .values(intent_at=now, lease_until=now + CLAIM, updated_at=now)
        )
        publishing.audit_step(
            conn,
            "publication.publish_requested",
            claimed.publication_id,
            generation=claimed.generation,
        )
        url = f"{origin}/tiktok-media/{token}.mp4"
        return url, _plan_of(claimed.snapshot)


def _store_share(
    engine: Engine, claimed: Claimed, accepted: tiktok.PublishAccepted, now: datetime
) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if gen is None or gen.state != "UPLOADING" or gen.intent_at is None:
            return
        updated = conn.execute(
            update(tiktok_attempt)
            .where(
                tiktok_attempt.c.id == claimed.attempt_id,
                tiktok_attempt.c.state == "UPLOADING",
            )
            .values(
                state="PROCESSING",
                share_id=accepted.share_id,
                request_id=accepted.request_id,
                lease_until=None,
                next_check_at=now + timedelta(seconds=15),
                checks=0,
                error_code=None,
                updated_at=now,
            )
        ).rowcount
        if not updated:
            return
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.publication_id == claimed.publication_id)
            .values(
                state="PROCESSING",
                tiktok_share_id=accepted.share_id,
                error_code=None,
                next_attempt_at=None,
                updated_at=now,
            )
        )
        publishing.audit_step(
            conn,
            "publication.processing",
            claimed.publication_id,
            share_id=accepted.share_id,
            generation=claimed.generation,
        )


def _fail_after_intent(engine: Engine, claimed: Claimed, error: UploadError, now: datetime) -> None:
    """A definite refusal that proves nothing was posted; safe to try again within policy."""
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt)
            .where(tiktok_attempt.c.id == claimed.attempt_id)
            .with_for_update()
        ).one_or_none()
        if gen is None or gen.state != "UPLOADING":
            return
        _fail_gen_in_tx(
            conn,
            claimed,
            error.code,
            now,
            retry=error.retry,
            wait=error.wait,
            rejected=error.rejects_credential,
        )


def _send_one(
    engine: Engine,
    vault: Vault | None,
    adapter: TikTokAdapter,
    claimed: Claimed,
    now: datetime,
) -> None:
    if vault is None or claimed.account_id is None:
        _pre_intent_failure(engine, claimed, UploadError("publish.credential_missing"), now)
        return
    try:
        access = tiktok_accounts.ensure_access(
            engine, vault, claimed.account_id, adapter.http, now=now
        )
    except UploadError as exc:
        _pre_intent_failure(engine, claimed, exc, now)
        return
    except (ConflictError, NotFoundError, VaultOpenError, VaultUnavailableError):
        _pre_intent_failure(engine, claimed, UploadError("publish.credential_missing"), now)
        return
    if access is None:
        _pre_intent_failure(engine, claimed, UploadError("publish.credential_missing"), now)
        return
    reserved = _reserve_intent(engine, claimed, now)
    if reserved is None:
        return
    url, plan = reserved
    try:
        accepted = adapter.publish(access, claimed.account_remote_id, url, plan)
    except tiktok.PublishUnknownError:
        _uncertain_after_intent(engine, claimed, now)
        return
    except UploadError as exc:
        if exc.code in AMBIGUOUS_POST:
            _uncertain_after_intent(engine, claimed, now)
        else:
            _fail_after_intent(engine, claimed, exc, now)
        return
    except Exception:
        log.error(
            "tiktok publish outcome unknown",
            extra={"fields": {"destination": claimed.destination}},
        )
        _uncertain_after_intent(engine, claimed, now)
        return
    _store_share(engine, claimed, accepted, now)


# --- status reconciliation ---------------------------------------------------------------------


def _proc_delay(checks: int, publication_id: UUID) -> timedelta:
    index = min(max(checks - 1, 0), len(POLL_STEPS) - 1)
    base = POLL_STEPS[index]
    fraction = (
        int.from_bytes(hashlib.sha256(f"{publication_id}:{checks}".encode()).digest()[:2], "big")
        / 65535.0
    )
    return timedelta(seconds=base + round(base * 0.25 * fraction))


def _errored_delay(checks: int, publication_id: UUID) -> timedelta:
    base = min(3600, max(60, 60 * 2 ** max(checks - 1, 0)))
    fraction = (
        int.from_bytes(hashlib.sha256(f"e:{publication_id}:{checks}".encode()).digest()[:2], "big")
        / 65535.0
    )
    return timedelta(seconds=base + round(base * 0.2 * fraction))


def _save_poll(conn: Connection, row: Any, *, values: dict[str, Any], now: datetime) -> None:
    conn.execute(
        update(tiktok_attempt)
        .where(tiktok_attempt.c.id == row.attempt_id)
        .values(**values, updated_at=now)
    )
    if "error_code" in values:
        conn.execute(
            update(publication_attempt)
            .where(
                publication_attempt.c.publication_id == row.publication_id,
                publication_attempt.c.state == "PROCESSING",
            )
            .values(error_code=values["error_code"], updated_at=now)
        )


def _escalate_uncertain(conn: Connection, row: Any, code: str, now: datetime) -> None:
    conn.execute(
        update(tiktok_attempt)
        .where(tiktok_attempt.c.id == row.attempt_id)
        .values(
            state="UNCERTAIN",
            error_code=code,
            lease_until=None,
            next_check_at=None,
            updated_at=now,
        )
    )
    _revoke_grants(conn, row.publication_id, now)
    agg = _row_like(
        row.publication_id,
        row.destination,
        row.account_id,
        row.title,
        row.account_label,
    )
    _finish_failed(conn, agg, code, attempts=int(row.attempts), now=now, uncertain=True)


def _mark_rejected(conn: Connection, row: Any, now: datetime) -> None:
    if row.account_id is None:
        return
    name = account_credential_name(row.account_id)
    was = name in credentials.rejected(conn)
    credentials.mark_rejected(conn, name, actor=publishing.SYSTEM)
    if not was:
        notifications.enqueue_account_broken(
            conn,
            account_id=row.account_id,
            label=str(row.account_label or row.account_id),
            now=now,
        )


def _poll_error(engine: Engine, row: Any, error: UploadError, now: datetime) -> bool:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt).where(tiktok_attempt.c.id == row.attempt_id).with_for_update()
        ).one_or_none()
        if gen is None or gen.state != "PROCESSING" or gen.share_id != row.share_id:
            return True
        if error.rejects_credential:
            _mark_rejected(conn, row, now)
            _save_poll(
                conn,
                row,
                now=now,
                values={
                    "next_check_at": now + AUTH_POLL,
                    "lease_until": None,
                    "error_code": "credential.rejected",
                },
            )
            return True
        checks = int(gen.checks) + 1
        if checks > STATUS_ERROR_LIMIT:
            _escalate_uncertain(conn, row, UNKNOWN, now)
            return True
        delay = error.wait or _errored_delay(checks, row.publication_id)
        _save_poll(
            conn,
            row,
            now=now,
            values={
                "next_check_at": now + delay,
                "lease_until": None,
                "error_code": error.code,
                "checks": checks,
            },
        )
    return True


def _apply_status(engine: Engine, row: Any, status: tiktok.Status, now: datetime) -> None:
    with engine.begin() as conn:
        gen = conn.execute(
            select(tiktok_attempt).where(tiktok_attempt.c.id == row.attempt_id).with_for_update()
        ).one_or_none()
        if gen is None or gen.state != "PROCESSING" or gen.share_id != row.share_id:
            return  # a late answer never downgrades a terminal state
        raw = (status.status or "").strip().upper()
        prev_status = gen.platform_status
        prev_checks = int(gen.checks)

        if raw.startswith("PROCESSING"):
            checks = prev_checks + 1 if prev_status == raw else 1
            _save_poll(
                conn,
                row,
                now=now,
                values={
                    "platform_status": raw,
                    "error_code": None,
                    "next_check_at": now + _proc_delay(checks, row.publication_id),
                    "lease_until": None,
                    "checks": checks,
                },
            )
            return

        if raw == "SEND_TO_USER_INBOX":
            checks = prev_checks + 1 if prev_status == raw else 1
            _save_poll(
                conn,
                row,
                now=now,
                values={
                    "platform_status": raw,
                    "error_code": None,
                    "next_check_at": now + DRAFT_POLL,
                    "lease_until": None,
                    "checks": checks,
                },
            )
            if prev_status != raw:
                notifications.enqueue_tiktok_draft_sent(
                    conn,
                    row.publication_id,
                    {
                        "title": row.title,
                        "destination": row.destination,
                        "account": row.account_label or row.account_id,
                        "share_id": row.share_id,
                        "mode": gen.mode,
                    },
                    now=now,
                )
                publishing.audit_step(
                    conn,
                    "publication.draft_sent",
                    row.publication_id,
                    share_id=row.share_id,
                    generation=gen.generation,
                )
            return

        if raw == "PUBLISH_COMPLETE":
            if gen.mode == "draft":
                _save_poll(
                    conn,
                    row,
                    now=now,
                    values={
                        "platform_status": "PUBLISH_COMPLETE",
                        "error_code": None,
                        "next_check_at": now + DRAFT_POLL,
                        "lease_until": None,
                        "checks": prev_checks + 1,
                    },
                )
                return
            ids = _clean_ids(status.post_ids)
            valid: list[str] = []
            for pid in ids:
                taken = conn.execute(
                    text(
                        """
                        SELECT 1 FROM tiktok_post_id
                        WHERE post_id = :p AND publication_id <> :pub
                        UNION ALL
                        SELECT 1 FROM publication_attempt
                        WHERE remote_id = :p AND publication_id <> :pub
                        LIMIT 1
                        """
                    ),
                    {"p": pid, "pub": row.publication_id},
                ).first()
                if taken is None:
                    valid.append(pid)
            if ids and not valid:
                _escalate_uncertain(conn, row, REMOTE_ID_CONFLICT, now)
                return
            if valid:
                primary = valid[0]
                for pid in valid:
                    conn.execute(
                        pg_insert(tiktok_post_id)
                        .values(
                            publication_id=row.publication_id,
                            account_remote_id=row.gen_account_remote_id,
                            post_id=pid,
                            is_primary=(pid == primary),
                        )
                        .on_conflict_do_nothing()
                    )
                own_primary = conn.execute(
                    select(tiktok_post_id.c.id).where(
                        tiktok_post_id.c.publication_id == row.publication_id,
                        tiktok_post_id.c.post_id == primary,
                        tiktok_post_id.c.is_primary,
                    )
                ).first()
                if own_primary is None:
                    _escalate_uncertain(conn, row, REMOTE_ID_CONFLICT, now)
                    return
                updated = conn.execute(
                    update(tiktok_attempt)
                    .where(
                        tiktok_attempt.c.id == row.attempt_id,
                        tiktok_attempt.c.state == "PROCESSING",
                    )
                    .values(
                        state="PUBLISHED",
                        platform_status="PUBLISH_COMPLETE",
                        error_code=None,
                        next_check_at=None,
                        lease_until=None,
                        checks=prev_checks + 1,
                        updated_at=now,
                    )
                ).rowcount
                if not updated:
                    return
                _revoke_grants(conn, row.publication_id, now)
                agg = _row_like(
                    row.publication_id,
                    row.destination,
                    row.account_id,
                    row.title,
                    row.account_label,
                )
                publishing.record_published(
                    conn, agg, Remote(primary, ""), now=now, tiktok_share_id=None
                )
                return
            checks = prev_checks + 1 if prev_status == "PUBLISH_COMPLETE" else 1
            if checks > PUBLISH_COMPLETE_LIMIT:
                _escalate_uncertain(conn, row, REMOTE_ID_MISSING, now)
                return
            _save_poll(
                conn,
                row,
                now=now,
                values={
                    "platform_status": "PUBLISH_COMPLETE",
                    "error_code": None,
                    "next_check_at": now + PUBLISH_COMPLETE_WAIT,
                    "lease_until": None,
                    "checks": checks,
                },
            )
            return

        if raw == "FAILED":
            reason = (status.fail_reason or "").lower()
            temporary = any(word in reason for word in _TEMP_WORDS)
            permission = any(word in reason for word in _PERMISSION_WORDS)
            code = PERMISSION_FAILED if permission and not temporary else PLATFORM_FAILED
            prior = int(
                conn.execute(
                    text(
                        "SELECT count(*) FROM tiktok_attempt WHERE publication_id = :p "
                        "AND state = 'FAILED' AND share_id IS NOT NULL AND id <> :id"
                    ),
                    {"p": row.publication_id, "id": row.attempt_id},
                ).scalar_one()
            )
            schedule_ok = row.publish_at is None or row.publish_at > now - publishing.HOLD_GRACE
            conn.execute(
                update(tiktok_attempt)
                .where(tiktok_attempt.c.id == row.attempt_id)
                .values(
                    state="FAILED",
                    platform_status="FAILED",
                    error_code=code,
                    next_check_at=None,
                    lease_until=None,
                    updated_at=now,
                )
            )
            _revoke_grants(conn, row.publication_id, now)
            if temporary and prior < MAX_STATUS_RETRIES and schedule_ok:
                delay = RETRY_DELAYS[prior]
                conn.execute(
                    update(publication_attempt)
                    .where(publication_attempt.c.publication_id == row.publication_id)
                    .values(
                        state="RETRY_WAIT",
                        error_code=code,
                        next_attempt_at=now + delay,
                        tiktok_share_id=None,
                        updated_at=now,
                    )
                )
                publishing.audit_step(
                    conn,
                    "publication.retry_wait",
                    row.publication_id,
                    error_code=code,
                    attempts=prior + 1,
                )
            else:
                agg = _row_like(
                    row.publication_id,
                    row.destination,
                    row.account_id,
                    row.title,
                    row.account_label,
                )
                _finish_failed(conn, agg, code, attempts=int(row.attempts), now=now)
            return

        checks = prev_checks + 1 if prev_status == raw else 1
        if checks > UNKNOWN_LIMIT:
            _escalate_uncertain(conn, row, UNKNOWN, now)
            return
        _save_poll(
            conn,
            row,
            now=now,
            values={
                "platform_status": raw or "UNKNOWN",
                "error_code": UNKNOWN,
                "next_check_at": now + _proc_delay(checks, row.publication_id),
                "lease_until": None,
                "checks": checks,
            },
        )


def _clean_ids(values: tuple[str, ...]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in values or ():
        if not isinstance(item, str):
            continue
        text_id = item.strip()
        if not text_id or text_id in seen:
            continue
        seen.add(text_id)
        result.append(text_id)
    return result


def _poll_one(engine: Engine, vault: Vault | None, adapter: TikTokAdapter, now: datetime) -> bool:
    with engine.begin() as conn:
        row = conn.execute(_DUE_STATUS, {"now": now}).one_or_none()
        if row is None:
            return False
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == row.attempt_id)
            .values(lease_until=now + CLAIM, updated_at=now)
        )
    if (
        row.account_id is None
        or row.current_remote_id is None
        or row.current_remote_id != row.gen_account_remote_id
    ):
        with engine.begin() as conn:
            gen = conn.execute(
                select(tiktok_attempt)
                .where(tiktok_attempt.c.id == row.attempt_id)
                .with_for_update()
            ).one_or_none()
            if gen is not None and gen.state == "PROCESSING" and gen.share_id == row.share_id:
                _escalate_uncertain(conn, row, "publish.account_changed", now)
        return True
    if vault is None:
        return _poll_error(engine, row, UploadError("publish.credential_missing"), now)
    try:
        access = tiktok_accounts.ensure_access(engine, vault, row.account_id, adapter.http, now=now)
    except UploadError as exc:
        return _poll_error(engine, row, exc, now)
    except (ConflictError, NotFoundError, VaultOpenError, VaultUnavailableError):
        return _poll_error(engine, row, UploadError("publish.credential_missing"), now)
    if access is None:
        return _poll_error(engine, row, UploadError("publish.credential_missing"), now)
    try:
        status = adapter.status(access, row.gen_account_remote_id, row.share_id)
    except UploadError as exc:
        if not exc.rejects_credential:
            return _poll_error(engine, row, exc, now)
        try:
            renewed = tiktok_accounts.ensure_access(
                engine, vault, row.account_id, adapter.http, now=now, force=True
            )
        except UploadError as second:
            return _poll_error(engine, row, second if second.rejects_credential else exc, now)
        except (ConflictError, NotFoundError, VaultOpenError, VaultUnavailableError):
            renewed = None
        if renewed is None:
            return _poll_error(engine, row, exc, now)
        try:
            status = adapter.status(renewed, row.gen_account_remote_id, row.share_id)
        except UploadError as second:
            return _poll_error(engine, row, second, now)
    except Exception:
        log.error(
            "tiktok status check failed",
            extra={"fields": {"destination": row.destination}},
        )
        return _poll_error(engine, row, UploadError("publish.error", retry=True), now)
    _apply_status(engine, row, status, now)
    return True


# --- reaping and the pass ----------------------------------------------------------------------


_STALE = text(
    """
    SELECT t.id AS attempt_id, t.publication_id, t.generation, t.intent_at,
           coalesce(a.attempts, 1) AS attempts,
           p.destination, d.platform, d.account_id,
           coalesce(r.package ->> 'title', w.display_name) AS title,
           acc.label AS account_label
    FROM tiktok_attempt t
    JOIN publication p ON p.id = t.publication_id
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval ap ON ap.id = p.approval_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN publishing_account acc ON acc.id = d.account_id
    LEFT JOIN publication_attempt a ON a.publication_id = t.publication_id
    WHERE t.provider = 'native'
      AND t.state = 'UPLOADING' AND t.lease_until IS NOT NULL AND t.lease_until <= :now
    FOR UPDATE OF t SKIP LOCKED
    """
)


def _reap(engine: Engine, now: datetime) -> int:
    """A claim that outlived its lease ended without a result: safe before intent, else unknown."""
    reaped = 0
    with engine.begin() as conn:
        for row in conn.execute(_STALE, {"now": now}).all():
            reaped += 1
            if row.intent_at is not None:
                conn.execute(
                    update(tiktok_attempt)
                    .where(tiktok_attempt.c.id == row.attempt_id)
                    .values(
                        state="UNCERTAIN",
                        error_code=UNKNOWN,
                        lease_until=None,
                        next_check_at=None,
                        updated_at=now,
                    )
                )
                _revoke_grants(conn, row.publication_id, now)
                agg = _row_like(
                    row.publication_id,
                    row.destination,
                    row.account_id,
                    row.title,
                    row.account_label,
                )
                _finish_failed(
                    conn, agg, UNKNOWN, attempts=int(row.attempts), now=now, uncertain=True
                )
                continue
            conn.execute(
                update(tiktok_attempt)
                .where(tiktok_attempt.c.id == row.attempt_id)
                .values(
                    state="FAILED",
                    error_code="publish.interrupted",
                    lease_until=None,
                    updated_at=now,
                )
            )
            _revoke_grants(conn, row.publication_id, now)
            agg = _row_like(
                row.publication_id,
                row.destination,
                row.account_id,
                row.title,
                row.account_label,
            )
            attempts = int(row.attempts)
            if attempts < MAX_ATTEMPTS:
                conn.execute(
                    update(publication_attempt)
                    .where(publication_attempt.c.publication_id == row.publication_id)
                    .values(
                        state="RETRY_WAIT",
                        error_code="publish.interrupted",
                        next_attempt_at=now + publishing.backoff(attempts),
                        updated_at=now,
                    )
                )
                publishing.audit_step(
                    conn,
                    "publication.retry_wait",
                    row.publication_id,
                    error_code="publish.interrupted",
                )
            else:
                _finish_failed(conn, agg, "publish.interrupted", attempts=attempts, now=now)
    return reaped


def resolve_owner(
    conn: Connection,
    publication_id: UUID,
    *,
    uploaded: bool,
    remote_id: str | None,
    now: datetime,
) -> None:
    """Reconcile TikTok history, post IDs, and grants when the owner resolves an uncertain send.

    The aggregate row, audit, finality, and notification stay in ``publishing.resolve``. A post
    ID from the owner is stored as given and never turned into a link: no handle or URL has been
    verified for it.
    """
    gen = conn.execute(
        select(tiktok_attempt)
        .where(tiktok_attempt.c.publication_id == publication_id)
        .order_by(tiktok_attempt.c.generation.desc())
        .limit(1)
        .with_for_update()
    ).one_or_none()
    if uploaded:
        if not remote_id:
            raise ConflictError(
                "Give the TikTok post ID you found", code="publication.remote_id_required"
            )
        taken = conn.execute(
            text(
                """
                SELECT 1 FROM tiktok_post_id WHERE post_id = :p AND publication_id <> :pub
                UNION ALL
                SELECT 1 FROM publication_attempt
                WHERE remote_id = :p AND publication_id <> :pub
                LIMIT 1
                """
            ),
            {"p": remote_id, "pub": publication_id},
        ).first()
        if taken is not None:
            raise ConflictError(
                "This TikTok post ID belongs to another publication",
                code=REMOTE_ID_CONFLICT,
                details={"remote_id": remote_id},
            )
        account_remote_id = (
            gen.account_remote_id
            if gen is not None
            else conn.execute(
                select(tiktok_snapshot.c.account_remote_id).where(
                    tiktok_snapshot.c.publication_id == publication_id
                )
            ).scalar_one_or_none()
        )
        if account_remote_id is None:
            raise ConflictError(
                "The TikTok account of this publication is unknown",
                code="tiktok.account_missing",
            )
        conn.execute(
            pg_insert(tiktok_post_id)
            .values(
                publication_id=publication_id,
                account_remote_id=account_remote_id,
                post_id=remote_id,
                is_primary=True,
            )
            .on_conflict_do_nothing()
        )
        stored = conn.execute(
            select(tiktok_post_id.c.id).where(
                tiktok_post_id.c.publication_id == publication_id,
                tiktok_post_id.c.post_id == remote_id,
            )
        ).first()
        if stored is None:
            raise ConflictError(
                "This TikTok post ID belongs to another publication",
                code=REMOTE_ID_CONFLICT,
                details={"remote_id": remote_id},
            )
        if gen is not None and gen.state != "PUBLISHED":
            conn.execute(
                update(tiktok_attempt)
                .where(tiktok_attempt.c.id == gen.id)
                .values(
                    state="PUBLISHED",
                    error_code=None,
                    lease_until=None,
                    next_check_at=None,
                    updated_at=now,
                )
            )
    elif gen is not None and gen.state == "UNCERTAIN":
        conn.execute(
            update(tiktok_attempt)
            .where(tiktok_attempt.c.id == gen.id)
            .values(
                state="FAILED",
                lease_until=None,
                next_check_at=None,
                updated_at=now,
            )
        )
    _revoke_grants(conn, publication_id, now)
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == publication_id)
        .values(tiktok_share_id=None)
    )


def request_check(conn: Connection, publication_id: UUID, *, actor: audit.Actor) -> None:
    """The owner asks for a status check now (for example for a draft)."""
    gen = conn.execute(
        select(tiktok_attempt)
        .where(tiktok_attempt.c.publication_id == publication_id)
        .order_by(tiktok_attempt.c.generation.desc())
        .limit(1)
        .with_for_update()
    ).one_or_none()
    if gen is None or gen.state != "PROCESSING" or gen.share_id is None:
        raise ConflictError(
            "There is no TikTok task to check for this publication",
            code="tiktok.not_processing",
            details={"state": None if gen is None else gen.state},
        )
    now = utcnow()
    conn.execute(
        update(tiktok_attempt)
        .where(tiktok_attempt.c.id == gen.id)
        .values(next_check_at=now, lease_until=None, updated_at=now)
    )
    audit.record(
        conn,
        actor=actor,
        action="publication.check_requested",
        entity_type="publication",
        entity_id=publication_id,
        after={"share_id": gen.share_id, "generation": gen.generation},
    )


def run_pass(
    engine: Engine,
    vault: Vault | None,
    adapter: TikTokAdapter,
    store: ArtifactStore,
    *,
    now: datetime | None = None,
) -> int:
    """Move waiting TikTok publications one bounded step. Returns how many were touched."""
    if not publication.publishing_enabled() or vault is None:
        return 0
    now = now or utcnow()
    touched = _reap(engine, now)
    for _ in range(PASS_LIMIT):
        if not _poll_one(engine, vault, adapter, now):
            break
        touched += 1
    with engine.connect() as conn:
        sending = tiktok_accounts.sending_enabled(conn)
    if not sending:
        return touched
    for _ in range(PASS_LIMIT):
        outcome = _claim_one(engine, now)
        if outcome is None:
            break
        touched += 1
        if not isinstance(outcome, Claimed):
            continue
        _send_one(engine, vault, adapter, outcome, now)
    return touched
