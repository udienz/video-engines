"""Fix what Studio can fix by itself on a held Video, so a hold is not a dead end.

One owner action applies every deterministic repair that has a verified source, then puts the work
back in the queue:

1. the storyboard follows from the scenes (``editorial.derive``);
2. a deliverable without ``deliverable_id`` takes the id its own handoff or scenes already name,
   else the Video id, which is stable and unique;
3. once no document is missing, a package gate hold (such as a bundle the renderer would refuse)
   is cleared and the package task is queued again, because the builder draws scenes without
   pictures from code; the scheduled recovery pass does the same for a hold whose builder refused
   the package, bounded by the same automatic recovery limit;
4. then held tasks of the Video go back to the queue with one more attempt.

What is left (a QA decision, an unsourced claim) is returned as ``remaining`` with its hint, so the
owner can use the AI suggestion for it. Nothing is published and no approval is recorded here.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.studio import editorial, recovery, workflow
from ve_api.studio.queue import SUPERSEDED_SQL
from ve_persistence import audit

SYSTEM = audit.Actor("system", "studio-recovery")


class Remaining(BaseModel):
    path: str
    label: str
    problem: str
    hint: str


class Outcome(BaseModel):
    video_id: str
    fixed: list[str]
    repackaged: bool
    requeued_tasks: int
    remaining: list[Remaining]


def _repackage(conn: Connection, video: Any, now: datetime) -> bool:
    """Clear a package gate hold and queue the package again. Skipped while one is open."""
    held = conn.execute(
        text(
            "SELECT 1 FROM studio_gate WHERE video_id = :v AND video_revision = :r "
            "AND gate = 'pre_handoff' AND status = 'rejected'"
        ),
        {"v": video.video_id, "r": video.video_revision},
    ).first()
    busy = conn.execute(
        text(
            "SELECT 1 FROM studio_task WHERE video_id = :v AND kind = 'package' "
            "AND status IN ('queued', 'claimed', 'hold')"
        ),
        {"v": video.video_id},
    ).first()
    if held is None or busy is not None or video.editorial_status != "on_hold":
        return False
    conn.execute(
        text(
            "DELETE FROM studio_gate WHERE video_id = :v AND video_revision = :r "
            "AND gate = 'pre_handoff' AND status IN ('rejected', 'pending')"
        ),
        {"v": video.video_id, "r": video.video_revision},
    )
    return workflow.enqueue_package(conn, video.video_id, now) is not None


def _requeue_held(conn: Connection, video_id: str, now: datetime) -> list[Any]:
    """Held, non-superseded tasks of this Video go back to the queue with one more attempt."""
    requeued = list(
        conn.execute(
            text(
                "UPDATE studio_task t SET status = 'queued', hold_reason = NULL, "  # noqa: S608 - static SQL only
                "not_before = NULL, max_attempts = GREATEST(max_attempts, attempts + 1), "
                "updated_at = :n WHERE video_id = :v AND status = 'hold' "
                f"AND NOT {SUPERSEDED_SQL} RETURNING task_id, kind"
            ),
            {"v": video_id, "n": now},
        )
    )
    for task in requeued:
        workflow.refresh_package(conn, task.task_id, now)
    return requeued


def _replay_key(task_id: Any, video_revision: int, reason_code: str, attempts: int) -> str:
    """One key per unchanged failure state: the same recovery request is recognised as a replay."""
    raw = f"{task_id}:{video_revision}:{reason_code}:{attempts}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _automatic_requeues(conn: Connection, task_id: Any) -> int:
    return int(
        conn.execute(
            text(
                "SELECT count(*) FROM audit_event WHERE action = 'studio.recovery.requeued' "
                "AND after ->> 'task_id' = :t AND after ->> 'automatic' = 'true'"
            ),
            {"t": str(task_id)},
        ).scalar_one()
    )


def _replayed(conn: Connection, key: str) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM audit_event WHERE action = 'studio.recovery.requeued' "
                "AND after ->> 'key' = :k LIMIT 1"
            ),
            {"k": key},
        ).first()
        is not None
    )


def _automatic_repackages(conn: Connection, video_id: str, video_revision: int) -> int:
    """How many times the scheduled pass already rebuilt the package of this revision."""
    return int(
        conn.execute(
            text(
                "SELECT count(*) FROM audit_event WHERE action = 'studio.autofix.applied' "
                "AND entity_id = :v AND after ->> 'automatic' = 'true' "
                "AND after ->> 'repackaged' = 'true' AND after ->> 'video_revision' = :r"
            ),
            {"v": video_id, "r": str(video_revision)},
        ).scalar_one()
    )


def _busy(conn: Connection, video_id: str, kind: str) -> bool:
    """An incompatible attempt of the same kind is executing: the repair waits for it."""
    return (
        conn.execute(
            text(
                "SELECT 1 FROM studio_task WHERE video_id = :v AND kind = :k "
                "AND status = 'claimed' LIMIT 1"
            ),
            {"v": video_id, "k": kind},
        ).first()
        is not None
    )


def _requeue_eligible(conn: Connection, video: Any, now: datetime, actor: audit.Actor) -> list[Any]:
    """Requeue only the held tasks whose recorded failure is explicitly eligible for automation.

    A held task is left alone when its reason is not repairable, its attempt budget is used up, the
    automatic budget ran out, the same failure state was already recovered, or the same kind is
    executing right now. Every requeue writes one audit event with the reason, the state key and
    whether it was automatic, so a replay is never applied twice.
    """
    rows = conn.execute(
        text(
            "SELECT t.task_id, t.kind, t.attempts, t.max_attempts, a.reason_code, a.failure_class "  # noqa: S608 - static SQL only
            "FROM studio_task t LEFT JOIN LATERAL (SELECT reason_code, failure_class "
            "FROM studio_task_attempt WHERE task_id = t.task_id "
            "ORDER BY generation DESC LIMIT 1) a ON true "
            "WHERE t.video_id = :v AND t.status = 'hold' "
            f"AND NOT {SUPERSEDED_SQL} ORDER BY t.created_at"
        ),
        {"v": video.video_id},
    ).all()
    requeued: list[Any] = []
    for row in rows:
        if not recovery.automatic_repair_allowed(row.reason_code):
            continue
        if row.attempts >= recovery.AUTOMATIC_ATTEMPT_CEILING:
            continue
        if _automatic_requeues(conn, row.task_id) >= recovery.AUTOMATIC_RECOVERY_LIMIT:
            continue
        if _busy(conn, video.video_id, row.kind):
            continue
        key = _replay_key(row.task_id, video.video_revision, row.reason_code or "", row.attempts)
        if _replayed(conn, key):
            continue
        task = conn.execute(
            text(
                "UPDATE studio_task SET status = 'queued', hold_reason = NULL, not_before = NULL, "
                "max_attempts = GREATEST(max_attempts, attempts + 1), updated_at = :n "
                "WHERE task_id = :t AND status = 'hold' RETURNING task_id, kind"
            ),
            {"t": row.task_id, "n": now},
        ).one_or_none()
        if task is None:
            continue
        workflow.refresh_package(conn, row.task_id, now)
        audit.record(
            conn,
            actor=actor,
            action="studio.recovery.requeued",
            entity_type="studio_task",
            entity_id=row.task_id,
            after={
                "task_id": str(row.task_id),
                "kind": row.kind,
                "reason_code": row.reason_code,
                "classification": recovery.assess(
                    row.failure_class, row.reason_code
                ).classification,
                "attempts": row.attempts,
                "video_revision": video.video_revision,
                "automatic": True,
                "key": key,
            },
        )
        requeued.append(task)
    return requeued


def apply(
    conn: Connection, video: Any, actor: audit.Actor, now: datetime, *, automatic: bool = False
) -> Outcome:
    """Apply every deterministic repair of one Studio-owned Video in the caller's transaction.

    ``automatic`` runs from the scheduled recovery path: it repairs and requeues only failures
    whose recorded reason is explicitly eligible, never the whole set of held tasks. The owner's
    one-click action keeps its wider semantics and can requeue any held task.
    """
    video_id = video.video_id
    if automatic and video.editorial_status != "on_hold":
        return Outcome(
            video_id=video_id, fixed=[], repackaged=False, requeued_tasks=0, remaining=[]
        )
    fixed: list[str] = []
    if (name := editorial.ensure_deliverable_id(conn, video_id, actor)) is not None:
        fixed.append(name)
    fixed += editorial.derive(conn, video_id, actor)
    # Work goes back to the queue only when no document is still missing: a package or a develop
    # task would fail on the same gap again, so those wait for the owner (or the AI suggestion).
    remaining = [
        Remaining(path=item.path, label=item.label, problem=item.problem or "", hint=item.hint)
        for item in editorial.missing(conn, video_id)
    ]
    within_limit = not automatic or (
        _automatic_repackages(conn, video_id, video.video_revision)
        < recovery.AUTOMATIC_RECOVERY_LIMIT
    )
    repackaged = False if remaining or not within_limit else _repackage(conn, video, now)
    if remaining:
        requeued = []
    elif automatic:
        requeued = _requeue_eligible(conn, video, now, actor)
    else:
        requeued = _requeue_held(conn, video_id, now)
    # A scheduled pass records only what it changed. Writing the row unconditionally made a Video
    # whose budget is spent append the same empty repair on every pass, which flooded the audit
    # log and the Video's own recovery history with rows that describe nothing.
    if fixed or repackaged or requeued or not automatic:
        audit.record(
            conn,
            actor=actor,
            action="studio.autofix.applied",
            entity_type="studio_video",
            entity_id=video_id,
            after={
                "fixed": fixed,
                "repackaged": repackaged,
                "requeued_tasks": [str(row.task_id) for row in requeued],
                "remaining": [item.path for item in remaining],
                "video_revision": video.video_revision,
                "automatic": automatic,
            },
        )
    return Outcome(
        video_id=video_id,
        fixed=fixed,
        repackaged=repackaged,
        requeued_tasks=len(requeued),
        remaining=remaining,
    )


def sweep(conn: Connection, now: datetime, *, limit: int = 5) -> int:
    """Automatic recovery pass over Videos with an eligible held task or a refused package.

    Called from the existing Studio claim path and the API lifecycle loop; it adds no service.
    Each candidate Video row is locked before it is touched, so two passes never repair the same
    Video at once. A package the builder refused while the documents are complete is rebuilt, so
    the owner does not press the repair button for a builder failure. Returns how many tasks were
    reequeued."""
    candidates = conn.execute(
        text(
            "SELECT DISTINCT t.video_id FROM studio_task t "
            "JOIN LATERAL (SELECT reason_code FROM studio_task_attempt a "
            "WHERE a.task_id = t.task_id ORDER BY generation DESC LIMIT 1) a ON true "
            "JOIN studio_video v ON v.video_id = t.video_id "
            "WHERE t.status = 'hold' AND v.editorial_status = 'on_hold' "
            "AND a.reason_code = ANY(:codes) "
            # A task whose attempt budget is spent can never be requeued again: leaving it in the
            # candidate set made every pass re-read the same Video and record nothing.
            "AND t.attempts < :ceiling "
            "ORDER BY t.video_id LIMIT :limit"
        ),
        {
            "codes": list(recovery.STUDIO_REPAIRABLE),
            "ceiling": recovery.AUTOMATIC_ATTEMPT_CEILING,
            "limit": limit,
        },
    ).all()
    refused = conn.execute(
        text(
            "SELECT v.video_id FROM studio_video v "
            "JOIN studio_gate g ON g.video_id = v.video_id "
            "AND g.video_revision = v.video_revision AND g.gate = 'pre_handoff' "
            "AND g.status = 'rejected' "
            "WHERE v.editorial_status = 'on_hold' "
            "AND g.report -> 'server' ->> 'package_built' = 'false' "
            "AND jsonb_array_length(COALESCE(g.report -> 'documents', '[]'::jsonb)) = 0 "
            "AND EXISTS (SELECT 1 FROM jsonb_array_elements("
            "COALESCE(g.report -> 'editorial' -> 'gates', '[]'::jsonb)) e "
            "WHERE e ->> 'gate' = 'completeness' AND e ->> 'result' = 'HOLD') "
            "AND NOT EXISTS (SELECT 1 FROM studio_task t WHERE t.video_id = v.video_id "
            "AND t.kind = 'package' AND t.status IN ('queued', 'claimed', 'hold')) "
            # A refused package is rebuilt a bounded number of times per revision: once that budget
            # is spent the Video is no longer a candidate, instead of being repaired every pass.
            "AND (SELECT count(*) FROM audit_event a WHERE a.action = 'studio.autofix.applied' "
            "AND a.entity_id = v.video_id AND a.after ->> 'automatic' = 'true' "
            "AND a.after ->> 'repackaged' = 'true' "
            "AND a.after ->> 'video_revision' = v.video_revision::text) < :repackages "
            "ORDER BY v.video_id LIMIT :limit"
        ),
        {"limit": limit, "repackages": recovery.AUTOMATIC_RECOVERY_LIMIT},
    ).all()
    total = 0
    for row in list(refused) + list(candidates):
        video = conn.execute(
            text(
                "SELECT video_id, editorial_status, video_revision FROM studio_video "
                "WHERE video_id = :v FOR UPDATE"
            ),
            {"v": row.video_id},
        ).one_or_none()
        if video is None:
            continue
        total += apply(conn, video, SYSTEM, now, automatic=True).requeued_tasks
    return total
