"""The approval gate: a person decides, and only then is an artifact handed to a destination.

Design: docs/architecture/qc-and-approval.md. This module is the only writer of ``approval``
and ``publication``; database triggers refuse a handoff without a governing approval even if
some other code tries. Passing QC or an explicit owner override is necessary and never sufficient.

The one exception is ``auto_hand_off``: an automatic private upload on a destination whose owner
opted in (docs/architecture/automatic-private-handoff.md). It is the only writer of
``AUTO_APPROVED``, takes no actor, and records its evaluated conditions in the row.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, Engine, insert, select, text

from ve_orchestrator import (
    app_settings,
    description_footer,
    destinations,
    protection,
    supersession,
    switches,
    video_finality,
)
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution import qc_policy
from ve_persistence import audit
from ve_persistence.schema import (
    AUTO_ACTOR,
    approval,
    artifact,
    intake_record,
    publication,
    qc_result,
    task_attempt,
    task_instance,
    workflow_instance,
)

Decision = Literal["APPROVED", "REJECTED"]
APPROVAL_TTL = timedelta(hours=24)


@dataclass(frozen=True)
class Handoff:
    publication_id: UUID
    approval_id: int
    created: bool


def publishing_enabled() -> bool:
    """Whether this deployment may hand an artifact to a destination.

    Publishing is on unless ``VE_PUBLISHING_ENABLED`` turns it off, which is how the Visual Lab
    keeps a working configuration without any path to a real upload. The refusal happens here, at
    the publication boundary, so a queued automatic upload is refused as well. The owner's pause
    in the dashboard (``features.publishing``) refuses the same way.
    """
    raw = os.environ.get("VE_PUBLISHING_ENABLED", "true").strip().lower()
    if raw not in {"1", "true", "yes", "on"}:
        return False
    # The owner may pause uploads in the dashboard; that never turns on what the host switched off.
    return not switches.paused_by_owner(app_settings.PUBLISHING_SWITCH_KEY)


def require_publishing() -> None:
    if not publishing_enabled():
        raise ConflictError(
            "Publishing is disabled here. Keep the draft and use an authorized environment.",
            code="publication.disabled",
        )


def _require_person(actor: audit.Actor) -> None:
    if actor.type != "user":
        raise ConflictError("Only a person can approve or publish", code="approval.requires_owner")


def _lock(conn: Connection, artifact_id: UUID, destination: str) -> None:
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"publication:{artifact_id}:{destination}"},
    )


# An artifact whose quality check failed is quarantined and its production is held (D15, D30).
# The owner may still accept it: the remedy for a failed check is a recorded override, not a
# Video that can never be published (owner rule, 2026-12-16).
ACCEPTED_WITH_OVERRIDE = ("PROMOTED", "QUARANTINED")
INSTANCES_WITH_OVERRIDE = ("SUCCEEDED", "FAILED")


def reviewable(conn: Connection, artifact_id: UUID, *, override: bool = False) -> Any:
    """The promoted output of a workflow that succeeded, with the instance that made it.

    With ``override`` the owner's explicit acceptance stands in for a passing check, so a
    quarantined artifact of a held production is reviewable too; the caller still has to prove
    the check failed and carry a reason.
    """
    # A protected deliverable belongs to the production of its master, not to the protection run.
    made = protection.of_deliverable(conn, artifact_id)
    row = conn.execute(
        select(
            artifact.c.state,
            artifact.c.sha256,
            workflow_instance.c.id.label("instance_id"),
            workflow_instance.c.state.label("instance_state"),
        )
        .select_from(artifact)
        .join(task_attempt, task_attempt.c.id == artifact.c.produced_by_attempt_id)
        .join(task_instance, task_instance.c.id == task_attempt.c.task_id)
        .join(
            workflow_instance,
            workflow_instance.c.id
            == (
                task_instance.c.workflow_instance_id
                if made is None
                else made.production_instance_id
            ),
        )
        .where(artifact.c.id == artifact_id)
    ).one_or_none()
    if row is None:
        raise NotFoundError("No task output with this ID", code="artifact.not_found")
    states = ACCEPTED_WITH_OVERRIDE if override else ("PROMOTED",)
    instances = INSTANCES_WITH_OVERRIDE if override else ("SUCCEEDED",)
    if row.state not in states or row.instance_state not in instances:
        raise ConflictError(
            "Only an output of a workflow that succeeded can be reviewed",
            code="approval.not_reviewable",
            details={"artifact_state": row.state, "workflow_state": row.instance_state},
        )
    # What was published stays publishable elsewhere, even if a later revision was once accepted.
    if supersession.is_superseded(conn, row.instance_id) and not video_finality.is_final_bytes(
        conn, artifact_id
    ):
        raise ConflictError(
            "A later package revision of this Video is the active one",
            code="approval.superseded_revision",
            details={"workflow_instance_id": str(row.instance_id)},
        )
    return row


def _fixed(result: Any, made: Any) -> bool:
    """A master's codec-only failure that protection corrected: its copy's own check decides."""
    if made is None or result.subject_artifact_id != made.source_artifact_id:
        return False
    rules = {f["rule"] for f in result.findings if not f["passed"]}
    return bool(rules) and rules <= qc_policy.TRANSCODE_RULES


def _qc_evidence(
    conn: Connection, artifact_id: UUID, instance_id: UUID
) -> tuple[list[int], list[str]]:
    """Return every QC result and its failed checkers; require a check of these exact bytes.

    A protected deliverable also carries the findings on its master.
    """
    made = protection.of_deliverable(conn, artifact_id)
    subjects = [artifact_id] if made is None else [artifact_id, made.source_artifact_id]
    checked_by = instance_id if made is None else made.protection_instance_id
    results = conn.execute(
        select(
            qc_result.c.id,
            qc_result.c.checker,
            qc_result.c.verdict,
            qc_result.c.findings,
            qc_result.c.subject_artifact_id,
            task_instance.c.workflow_instance_id,
        )
        .join(task_instance, task_instance.c.id == qc_result.c.task_id)
        .where(qc_result.c.subject_artifact_id.in_(subjects))
        .order_by(qc_result.c.id)
    ).all()
    if not any(
        r.workflow_instance_id == checked_by and r.subject_artifact_id == artifact_id
        for r in results
    ):
        raise ConflictError("No QC result for this artifact", code="approval.qc_missing")
    failed = sorted({r.checker for r in results if r.verdict != "PASS" and not _fixed(r, made)})
    return [int(r.id) for r in results], failed


def passing_qc(conn: Connection, artifact_id: UUID, instance_id: UUID) -> list[int]:
    """Every QC result must pass; a later pass never hides an earlier failure."""
    evidence, failed = _qc_evidence(conn, artifact_id, instance_id)
    if failed:
        raise ConflictError(
            "QC did not pass", code="approval.qc_failed", details={"checkers": failed}
        )
    return evidence


def _qc_for_approval(conn: Connection, artifact_id: UUID, target: Any, governing: Any) -> list[int]:
    evidence, failed = _qc_evidence(conn, artifact_id, target.instance_id)
    if failed and not governing.qc_override:
        raise ConflictError(
            "QC did not pass", code="approval.qc_failed", details={"checkers": failed}
        )
    if failed and list(governing.qc_result_ids) != evidence:
        raise ConflictError(
            "QC changed after the owner override; review it again",
            code="approval.qc_override_stale",
            details={"checkers": failed},
        )
    return evidence


def _require_brand(
    conn: Connection, instance_id: UUID, destination: destinations.Destination
) -> None:
    """A package from editorial names its brand, and the destination must serve that brand.

    A production that did not come from an intake has no package, so there is nothing to
    compare. A package without ``brand_id`` has no destination: nothing falls back to a default.
    """
    package = conn.execute(
        select(intake_record.c.package).where(intake_record.c.workflow_instance_id == instance_id)
    ).scalar_one_or_none()
    if package is None:
        return
    brand = package.get("brand_id")
    if brand is None:
        raise ConflictError(
            "The package does not name its brand, so it has no destination",
            code="destination.brand_unknown",
            details={"destination": destination.id},
        )
    if not destinations.serves(destinations.list_all(conn), destination, brand):
        raise ConflictError(
            "The destination serves another brand than the package",
            code="destination.brand_mismatch",
            details={
                "destination": destination.id,
                "package_brand": brand,
                "destination_brand": destination.brand_id,
            },
        )


def _published(conn: Connection, artifact_id: UUID, destination: str) -> Any:
    return conn.execute(
        select(publication).where(
            publication.c.artifact_id == artifact_id, publication.c.destination == destination
        )
    ).one_or_none()


def _governing(conn: Connection, artifact_id: UUID, destination: str) -> Any:
    return conn.execute(
        select(approval)
        .where(approval.c.artifact_id == artifact_id, approval.c.destination == destination)
        .order_by(approval.c.id.desc())
        .limit(1)
    ).one_or_none()


def decide(
    conn: Connection,
    *,
    artifact_id: UUID,
    destination: str,
    decision: Decision,
    actor: audit.Actor,
    reason: str | None = None,
    qc_override: bool = False,
) -> int:
    """Record the owner's decision; failed QC needs an explicit, reasoned override."""
    _require_person(actor)
    _lock(conn, artifact_id, destination)
    target = reviewable(conn, artifact_id, override=qc_override)
    if _published(conn, artifact_id, destination) is not None:
        raise ConflictError(
            "The artifact was already handed off to this destination",
            code="approval.already_handed_off",
        )
    if qc_override and decision != "APPROVED":
        raise UnprocessableError(
            "A QC override can only be used when approving", code="approval.qc_override_invalid"
        )
    if decision == "APPROVED":
        video_finality.require_open(
            conn,
            target.instance_id,
            prefix="approval",
            destination=destination,
            artifact_id=artifact_id,
            exclusive=False,
        )
        protection.require_protected(conn, artifact_id)
        # The destination must exist and serve the package's brand to record the decision. Whether
        # it is enabled and holds a credential is checked when the artifact is handed off
        # (hand_off), because a QC override is the owner's decision about the artifact and must not
        # depend on a destination being ready to publish (RCV-01 R2, K-B3).
        try:
            known = destinations.get(conn, destination)
        except NotFoundError:
            raise ConflictError(
                "This destination is not configured",
                code="destination.unknown",
                details={"destination": destination},
            ) from None
        if known.platform == "tiktok" and not known.zernio_bound:
            raise ConflictError(
                "TikTok is not connected through Zernio yet; connect it in Settings first",
                code="tiktok.native_disabled",
                details={
                    "destination": destination,
                    "action": "Connect and bind the destination to Zernio before approving TikTok",
                },
            )
        _require_brand(conn, target.instance_id, known)
    evidence: list[int] = []
    if decision == "APPROVED":
        if qc_override:
            if not reason or not reason.strip():
                raise UnprocessableError(
                    "Give a reason for overriding failed QC",
                    code="approval.override_reason_required",
                )
            evidence, failed = _qc_evidence(conn, artifact_id, target.instance_id)
            if not failed:
                raise UnprocessableError(
                    "QC passes; an override is not needed", code="approval.qc_override_unneeded"
                )
        else:
            evidence = passing_qc(conn, artifact_id, target.instance_id)
    previous = _governing(conn, artifact_id, destination)
    approval_id: int = conn.execute(
        insert(approval)
        .values(
            workflow_instance_id=target.instance_id,
            artifact_id=artifact_id,
            artifact_sha256=target.sha256,
            destination=destination,
            decision=decision,
            qc_override=qc_override,
            decided_by=actor.id,
            reason=reason,
            qc_result_ids=evidence,
        )
        .returning(approval.c.id)
    ).scalar_one()
    audit.record(
        conn,
        actor=actor,
        action="approval.decided",
        entity_type="artifact",
        entity_id=artifact_id,
        before={"decision": previous.decision} if previous is not None else None,
        after={
            "approval_id": approval_id,
            "decision": decision,
            "qc_override": qc_override,
            "destination": destination,
            "sha256": target.sha256,
            "qc_result_ids": evidence,
        },
        reason=reason,
    )
    return approval_id


def _platform_of(conn: Connection, destination: str) -> str | None:
    row = conn.execute(
        text("SELECT platform FROM publishing_destination WHERE id = :d"), {"d": destination}
    ).one_or_none()
    return None if row is None else str(row.platform)


def created_expired(governing: Any) -> bool:
    """A TikTok approval is valid only for a bounded time after it was recorded."""
    created = getattr(governing, "created_at", None)
    if not isinstance(created, datetime) or created.tzinfo is None:
        return True
    return not timedelta(0) <= datetime.now(UTC) - created < APPROVAL_TTL


def tiktok_accounts_reject_native() -> None:
    from ve_orchestrator import tiktok_accounts

    tiktok_accounts.reject_native()


def hand_off(
    conn: Connection,
    *,
    artifact_id: UUID,
    destination: str,
    actor: audit.Actor,
    target_plan: Any | None = None,
    publish_at: Any | None = None,
) -> Handoff:
    """Hand an approved artifact to a destination. Repeating it returns the first handoff.

    A TikTok destination needs the reviewed target plan: its immutable snapshot is written in
    the same transaction as the publication, so an old request without a mode cannot enqueue it.
    """
    require_publishing()
    _require_person(actor)
    _lock(conn, artifact_id, destination)
    done = _published(conn, artifact_id, destination)
    if done is not None:
        return Handoff(done.id, done.approval_id, created=False)
    governing = _governing(conn, artifact_id, destination)
    if governing is None or governing.decision != "APPROVED":
        raise ConflictError(
            "The artifact is not approved for this destination", code="publication.not_approved"
        )
    # An approval may be recorded while the destination is still disabled or has no credential;
    # the handoff is where readiness is required. Zernio TikTok destinations are ready through
    # their explicit profile/account binding, without native credentials or a media origin.
    from ve_orchestrator import tiktok_export as _tiktok_export

    binding = (
        _tiktok_export.zernio_binding(conn, destination)
        if _platform_of(conn, destination) == "tiktok"
        else None
    )
    if binding is not None:
        ready = destinations.get(conn, destination)
        if ready.platform != "tiktok":
            raise UnprocessableError(
                f"Nothing can upload to {ready.platform} yet; choose a destination with an uploader",  # noqa: E501
                code="destination.platform_unsupported",
                details={"destination": destination, "platform": ready.platform},
            )
        if not ready.enabled:
            raise ConflictError(
                "This destination is not ready",
                code="destination.disabled",
                details={"destination": destination, "readiness": "disabled"},
            )
        if binding.brand_id != ready.brand_id:
            raise ConflictError(
                "The Zernio binding serves another brand than the destination",
                code="zernio.binding_brand_mismatch",
                details={
                    "destination": destination,
                    "binding_brand": binding.brand_id,
                    "destination_brand": ready.brand_id,
                },
            )
    else:
        ready = destinations.require_ready(conn, destination)
    if ready.platform not in UPLOAD_PLATFORMS:
        raise UnprocessableError(
            f"Nothing can upload to {ready.platform} yet; choose a destination with an uploader",
            code="destination.platform_unsupported",
            details={"destination": destination, "platform": ready.platform},
        )
    tiktok_export = None
    if ready.platform == "tiktok":
        if created_expired(governing):
            raise ConflictError(
                "This approval has expired; approve the artifact again",
                code="approval.expired",
                details={
                    "approval_id": governing.id,
                    "destination": destination,
                    "max_age_hours": int(APPROVAL_TTL.total_seconds() // 3600),
                },
            )
        if target_plan is None:
            raise UnprocessableError(
                "A TikTok target needs a reviewed plan with its mode and disclosure",
                code="tiktok.plan_required",
                details={
                    "field": "target_plans",
                    "action": "Review the TikTok target and choose public",
                },
            )
        tiktok_export = _tiktok_export
        reviewed = reviewable(conn, artifact_id, override=bool(governing.qc_override))
        if governing.artifact_sha256 != reviewed.sha256:
            raise ConflictError(
                "The artifact changed since this approval was recorded",
                code="approval.stale",
            )
        if binding is None:
            tiktok_accounts_reject_native()
        tiktok_export.verify_reviewed(
            conn,
            target_plan,
            artifact_id=artifact_id,
            destination_id=destination,
        )
    protection.require_protected(conn, artifact_id)
    target = reviewable(conn, artifact_id, override=bool(governing.qc_override))
    video_finality.require_open(
        conn,
        target.instance_id,
        prefix="publication",
        destination=destination,
        artifact_id=artifact_id,
    )
    # New QC evidence after an override requires a fresh owner review.
    _qc_for_approval(conn, artifact_id, target, governing)
    footer = description_footer.require(conn)
    publication_id: UUID = conn.execute(
        insert(publication)
        .values(
            approval_id=governing.id,
            artifact_id=artifact_id,
            destination=destination,
            created_by=actor.id,
        )
        .returning(publication.c.id)
    ).scalar_one()
    description_footer.pin(conn, publication_id, footer, actor)
    if tiktok_export is not None and target_plan is not None:
        snapshot = tiktok_export.write_snapshot(
            conn, publication_id, target_plan, publish_at=publish_at
        )
        from ve_orchestrator import publishing as _publishing

        _publishing.save_plan(
            conn,
            publication_id,
            overrides={},
            publish_at=publish_at,
            actor=actor,
            target_plan=snapshot,
            snapshot_version=target_plan.snapshot_version,
        )
    audit.record(
        conn,
        actor=actor,
        action="publication.handoff",
        entity_type="artifact",
        entity_id=artifact_id,
        after={
            "publication_id": str(publication_id),
            "approval_id": governing.id,
            "destination": destination,
        },
    )
    return Handoff(publication_id, governing.id, created=True)


# --- automatic private handoff ---------------------------------------------------------------

AUTO = audit.Actor("system", AUTO_ACTOR)
# The platforms the control plane has an adapter for. A destination on any other platform is
# recorded but never uploaded, so a handoff to it is refused with a reason the owner can act on.
UPLOAD_PLATFORMS = ("youtube", "instagram", "tiktok")
# Platforms with an upload that nobody else can see. Elsewhere the owner's approval stays.
PRIVATE_PLATFORMS = ("youtube",)
AUTO_BATCH = 50

# A Studio Video never goes out by itself: every publication, including a private upload, follows
# an explicit owner action (KEPUTUSAN D13). Kept in the candidate query too, so Videos that wait
# never fill a batch and hold back the others.
_STUDIO_WAITS_SQL = """EXISTS (
        SELECT 1 FROM studio_video s WHERE s.video_id = r.package_id AND s.owner = 'studio')"""
_STUDIO_OF_INSTANCE = text(
    """
    SELECT s.video_id FROM intake_record r JOIN studio_video s ON s.video_id = r.package_id
    WHERE r.workflow_instance_id = :i AND s.owner = 'studio'
    """
)

_AUTO_SELECT = """
    SELECT x.id AS artifact_id, d.id AS destination
    FROM artifact x
    JOIN task_attempt a ON a.id = x.produced_by_attempt_id
    JOIN task_instance t ON t.id = a.task_id
    LEFT JOIN media_protection mp ON mp.protected_artifact_id = x.id
    JOIN workflow_instance i
      ON i.id = coalesce(mp.production_instance_id, t.workflow_instance_id)
    JOIN intake_record r ON r.workflow_instance_id = i.id
    JOIN publishing_destination d
      ON (d.brand_id = r.package ->> 'brand_id'
          OR (d.brand_id = :every_brand AND r.package ->> 'brand_id' IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM publishing_destination own
                              WHERE own.platform = d.platform
                                AND own.brand_id = r.package ->> 'brand_id')))
     AND d.auto_private AND d.enabled AND d.platform = ANY(:platforms)
     AND d.platform IN (SELECT jsonb_array_elements_text(r.package -> 'target_platforms'))
    WHERE i.state = 'SUCCEEDED' AND x.state = 'PROMOTED' AND x.artifact_type = 'media.video'
      AND (NOT :protect OR mp.id IS NOT NULL)
      -- A decision on an earlier protected copy of the same master is a decision on this one.
      AND NOT EXISTS (SELECT 1 FROM media_protection other
                      JOIN approval p2 ON p2.artifact_id IN
                          (other.protected_artifact_id, other.source_artifact_id)
                      WHERE other.source_artifact_id = mp.source_artifact_id
                        AND p2.destination = d.id)
      AND jsonb_typeof(r.package -> 'target_platforms') = 'array'
      AND EXISTS (SELECT 1 FROM qc_result q WHERE q.subject_artifact_id = x.id)
      AND NOT EXISTS (SELECT 1 FROM approval p
                      WHERE p.artifact_id = x.id AND p.destination = d.id)
      AND NOT """
_AUTO_ORDER = """
    ORDER BY x.created_at, x.id
    LIMIT :limit
    """
_AUTO_CANDIDATES = text(
    _AUTO_SELECT + _STUDIO_WAITS_SQL + "\n      AND NOT " + video_finality.BLOCKED_SQL + _AUTO_ORDER
)


def _require_studio_publish(conn: Connection, instance_id: UUID) -> None:
    """A Studio Video waits for the owner: nothing of it goes out by itself."""
    studio = conn.execute(_STUDIO_OF_INSTANCE, {"i": instance_id}).one_or_none()
    if studio is None:
        return  # not a Studio Video: the destination's opt-in alone decides, as before
    raise ConflictError(
        "This Studio Video waits for the owner's publish approval",
        code="auto.studio_waits_for_owner",
    )


def auto_hand_off(conn: Connection, *, artifact_id: UUID, destination: str) -> Handoff:
    """Approve and hand off one artifact as a private upload, when every condition holds.

    Raises ``ConflictError`` with the code of the first condition that fails, and writes nothing.
    Any earlier decision, even a rejection, means the owner already acted: nothing is written.
    """
    require_publishing()
    _lock(conn, artifact_id, destination)
    protection.require_protected(conn, artifact_id)
    target = reviewable(conn, artifact_id)
    if _published(conn, artifact_id, destination) is not None or (
        _governing(conn, artifact_id, destination) is not None
    ):
        raise ConflictError(
            "A decision already exists for this destination", code="approval.already_decided"
        )
    video_finality.require_open(
        conn, target.instance_id, prefix="publication", destination=destination
    )
    try:
        known = destinations.get(conn, destination)
    except NotFoundError:
        raise ConflictError(
            "This destination is not configured",
            code="destination.unknown",
            details={"destination": destination},
        ) from None
    if known.platform not in PRIVATE_PLATFORMS:
        raise ConflictError("This platform has no private upload", code="auto.no_private_upload")
    ready = destinations.require_ready(conn, destination)
    if not ready.auto_private:
        raise ConflictError("Automatic private upload is off here", code="auto.not_enabled")
    _require_brand(conn, target.instance_id, ready)
    _require_studio_publish(conn, target.instance_id)
    evidence = passing_qc(conn, artifact_id, target.instance_id)
    # An automatic upload carries the footer of the moment, pinned like a person's approval.
    footer = description_footer.require(conn)
    record = conn.execute(
        select(
            intake_record.c.package_id,
            intake_record.c.package_revision,
            intake_record.c.decision_record,
        ).where(intake_record.c.workflow_instance_id == target.instance_id)
    ).one_or_none()
    if record is None:
        raise ConflictError(
            "Only an editorial package can go out automatically", code="auto.no_package"
        )
    policy = {
        "visibility": "private",
        "publish_at": None,
        "destination": destination,
        "platform": ready.platform,
        "brand_id": ready.brand_id,
        "package_id": record.package_id,
        "package_revision": record.package_revision,
        "decision_policy_version": (record.decision_record or {}).get("policy_version"),
        "qc_result_ids": evidence,
    }
    approval_id: int = conn.execute(
        insert(approval)
        .values(
            workflow_instance_id=target.instance_id,
            artifact_id=artifact_id,
            artifact_sha256=target.sha256,
            destination=destination,
            decision="AUTO_APPROVED",
            decided_by=AUTO.id,
            reason="Automatic private upload",
            qc_result_ids=evidence,
            policy=policy,
        )
        .returning(approval.c.id)
    ).scalar_one()
    audit.record(
        conn,
        actor=AUTO,
        action="approval.decided",
        entity_type="artifact",
        entity_id=artifact_id,
        after={
            "approval_id": approval_id,
            "decision": "AUTO_APPROVED",
            "destination": destination,
            "sha256": target.sha256,
            "policy": policy,
        },
    )
    publication_id: UUID = conn.execute(
        insert(publication)
        .values(
            approval_id=approval_id,
            artifact_id=artifact_id,
            destination=destination,
            created_by=AUTO.id,
        )
        .returning(publication.c.id)
    ).scalar_one()
    description_footer.pin(conn, publication_id, footer, AUTO)
    audit.record(
        conn,
        actor=AUTO,
        action="publication.handoff",
        entity_type="artifact",
        entity_id=artifact_id,
        after={
            "publication_id": str(publication_id),
            "approval_id": approval_id,
            "destination": destination,
            "visibility": "private",
        },
    )
    return Handoff(publication_id, approval_id, created=True)


def _note_skip(conn: Connection, artifact_id: UUID, destination: str, code: str) -> None:
    """Audit why an artifact did not go out, once per reason, not on every pass."""
    last = conn.execute(
        text(
            "SELECT after ->> 'code' FROM audit_event WHERE action = 'approval.auto_skipped' "
            "AND entity_id = :e AND after ->> 'destination' = :d ORDER BY id DESC LIMIT 1"
        ),
        {"e": str(artifact_id), "d": destination},
    ).scalar()
    if last != code:
        audit.record(
            conn,
            actor=AUTO,
            action="approval.auto_skipped",
            entity_type="artifact",
            entity_id=artifact_id,
            after={"destination": destination, "code": code},
        )


def auto_pass(engine: Engine) -> int:
    """Hand off every finished production that qualifies. Returns how many went out."""
    with engine.connect() as conn:
        candidates = conn.execute(
            _AUTO_CANDIDATES,
            {
                "every_brand": destinations.EVERY_BRAND,
                "platforms": list(PRIVATE_PLATFORMS),
                "limit": AUTO_BATCH,
                "protect": protection.enabled(),
            },
        ).all()
    done = 0
    for row in candidates:
        try:
            with engine.begin() as conn:
                auto_hand_off(conn, artifact_id=row.artifact_id, destination=row.destination)
            done += 1
        except (ConflictError, NotFoundError, UnprocessableError) as exc:
            with engine.begin() as conn:
                _note_skip(conn, row.artifact_id, row.destination, exc.code)
    return done
