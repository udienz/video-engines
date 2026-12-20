"""Recovery classification for Studio tasks: what a failure is, and what may happen next.

One place decides, from the stable failure class and reason code a task attempt recorded, whether
a failure is transient, a repairable invalid output, a missing dependency, a permanent failure, a
human decision or an intentional pause. Automatic recovery reads this; it never matches free text
such as ``hold_reason``. Unknown reasons stay conservative: no automatic retry and no repair.
"""

from __future__ import annotations

from dataclasses import dataclass

TRANSIENT = "transient"
REPAIRABLE = "repairable"
DEPENDENCY = "dependency"
PERMANENT = "permanent"
HUMAN = "human_decision"
PAUSED = "paused"

# Worker and execution reason codes that are not one of Studio's own ``retryable/`` or ``input/``
# classes. Keep this list short and justified by an observed failure.
WORKER_TRANSIENT = frozenset({"storage.scratch_full", "render.killed"})
WORKER_DEPENDENCY = frozenset(
    {"render.renderer_unavailable", "render.three_d_worker_required", "tts.engine_unavailable"}
)
# A deterministic repair exists for these: a missing deliverable_id is derived from verified work,
# a package gate is rebuilt from stored documents, and a bundle the renderer refused is rebuilt
# from the scenes. Each repair is bounded by ``AUTOMATIC_RECOVERY_LIMIT``.
STUDIO_REPAIRABLE = frozenset({"studio.documents_incomplete", "render.bundle_invalid"})
STUDIO_HUMAN = frozenset(
    {
        "needs_human",
        "studio.documents_incomplete_owner",
        "studio.scope_not_allowed",
        "qa.failed",
    }
)
STUDIO_PERMANENT = frozenset({"package.not_allowed", "scenes.invalid", "result.invalid"})

# Automatic recovery ceiling: a task may receive this many automatic requeues over its life, and
# its attempt counter never grows past the ceiling. A manual retry is tracked separately.
AUTOMATIC_RECOVERY_LIMIT = 2
AUTOMATIC_ATTEMPT_CEILING = 3


@dataclass(frozen=True)
class Assessment:
    classification: str
    retryable: bool
    automatic_repair: bool
    next_action: str


def assess(failure_class: str | None, reason_code: str | None) -> Assessment:
    """Classify one failed attempt from its recorded class and stable reason code."""
    reason = (reason_code or "").strip()
    klass = (failure_class or "").strip()
    if reason == "lease.expired":
        return Assessment(TRANSIENT, True, False, "retry")
    if reason in STUDIO_HUMAN or reason == "needs_human":
        return Assessment(HUMAN, False, False, "owner_decision")
    if reason in STUDIO_REPAIRABLE:
        return Assessment(REPAIRABLE, False, True, "automatic_repair")
    if reason in STUDIO_PERMANENT:
        return Assessment(PERMANENT, False, False, "owner_review")
    if reason in WORKER_TRANSIENT:
        return Assessment(TRANSIENT, True, False, "retry")
    if reason in WORKER_DEPENDENCY:
        return Assessment(DEPENDENCY, False, False, "wait_for_dependency")
    if klass == "retryable":
        return Assessment(TRANSIENT, True, False, "retry")
    if klass == "input":
        return Assessment(HUMAN, False, False, "owner_decision")
    # Unknown failures remain conservative until their recovery safety is established.
    return Assessment(PERMANENT, False, False, "owner_review")


def automatic_repair_allowed(reason_code: str | None) -> bool:
    return assess(None, reason_code).automatic_repair
