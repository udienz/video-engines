# ruff: noqa: F811  (the imported fixtures are used by name)
"""Automatic recovery over the existing queue: eligible only, bounded, and replay-safe."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import Engine, text
from test_studio_handoff import (
    VIDEO,
    api,  # noqa: F401  (the imported fixture is used by name)
)
from test_studio_owner import create, flow, owner_post  # noqa: F401

from ve_api.studio import recovery
from ve_orchestrator import app_settings, digests
from ve_orchestrator.execution.transitions import utcnow

pytestmark = pytest.mark.integration


def hold(engine: Engine, kind: str, reason: str, attempts: int = 1) -> str:
    """A held task with one recorded attempt, the state a failed runner leaves behind."""
    with engine.begin() as conn:
        task_id = conn.execute(
            text(
                "INSERT INTO studio_task (video_id, kind, status, attempts, max_attempts, "
                "hold_reason, input) VALUES (:v, :k, 'hold', :a, :m, :r, '{}'::jsonb) "
                "RETURNING task_id"
            ),
            {"v": VIDEO, "k": kind, "a": attempts, "m": attempts, "r": reason},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO studio_task_attempt (task_id, generation, runner, lease_expires_at, "
                "outcome, failure_class, reason_code) VALUES (:t, :g, 'r1', now(), 'failed', "
                "'input', :r)"
            ),
            {"t": task_id, "g": attempts, "r": reason},
        )
    return str(task_id)


def status_of(engine: Engine, task_id: str) -> str:
    with engine.connect() as conn:
        return str(
            conn.execute(
                text("SELECT status FROM studio_task WHERE task_id = :t"), {"t": task_id}
            ).scalar_one()
        )


def requeue(engine: Engine, task_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task SET status = 'hold' WHERE task_id = :t"), {"t": task_id}
        )


def on_hold(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE studio_video SET editorial_status = 'on_hold'"))


def test_sweep_recovers_only_an_explicitly_repairable_failure(engine: Engine, flow: object) -> None:
    create(flow, "manual")  # type: ignore[arg-type]
    on_hold(engine)
    repairable = hold(engine, "develop", "studio.documents_incomplete")
    human = hold(engine, "revise", "needs_human")
    unknown = hold(engine, "develop", "future.unclassified")

    assert recovery.automatic_repair_allowed("studio.documents_incomplete") is True
    queue_recovery(engine)

    assert status_of(engine, repairable) == "queued"
    assert status_of(engine, human) == "hold"
    assert status_of(engine, unknown) == "hold"
    with engine.connect() as conn:
        report = digests.summary(
            conn, utcnow() - timedelta(days=7), utcnow(), app_settings.NOTIFY_DEFAULTS, True
        )
        assert "Antre ulang otomatis: 1" in report and "gagal/HOLD: 1" in report
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM audit_event WHERE action = 'studio.recovery.requeued'")
            ).scalar_one()
            == 1
        )


def test_the_same_failure_state_is_never_recovered_twice(engine: Engine, flow: object) -> None:
    create(flow, "manual")  # type: ignore[arg-type]
    on_hold(engine)
    task = hold(engine, "develop", "studio.documents_incomplete")
    queue_recovery(engine)
    assert status_of(engine, task) == "queued"

    requeue(engine, task)  # unchanged state, as if the requeue had not moved it
    queue_recovery(engine)
    assert status_of(engine, task) == "hold"

    # A new failed attempt is a different state: it earns one more bounded recovery.
    with engine.begin() as conn:
        conn.execute(text("UPDATE studio_task SET attempts = 2 WHERE task_id = :t"), {"t": task})
    queue_recovery(engine)
    assert status_of(engine, task) == "queued"

    # The attempt ceiling stops automatic recovery for good; the owner can still retry by hand.
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task SET status = 'hold', attempts = :a WHERE task_id = :t"),
            {"t": task, "a": recovery.AUTOMATIC_ATTEMPT_CEILING},
        )
    queue_recovery(engine)
    assert status_of(engine, task) == "hold"


def test_a_video_that_is_not_on_hold_is_left_alone(engine: Engine, flow: object) -> None:
    create(flow, "manual")  # type: ignore[arg-type]
    task = hold(engine, "develop", "studio.documents_incomplete")
    queue_recovery(engine)
    assert status_of(engine, task) == "hold"


def queue_recovery(engine: Engine) -> None:
    from ve_api.studio import queue

    queue.recovery_pass(engine, utcnow())


def test_a_recovery_pass_settles_an_expired_attempt_and_refuses_the_late_completion(
    engine: Engine, flow: object
) -> None:
    """Replay safety: the old generation cannot finish after the lease is settled."""
    create(flow, "manual")  # type: ignore[arg-type]
    owner_post(flow, f"/videos/{VIDEO}/gates/script_review", {"decision": "approve"})
    claim = flow.claim("package")  # type: ignore[attr-defined]
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_task_attempt SET lease_expires_at = now() - interval '1 hour'")
        )
    queue_recovery(engine)
    with engine.connect() as conn:
        task = conn.execute(
            text("SELECT status, attempts FROM studio_task WHERE kind = 'package'")
        ).one()
    assert (task.status, task.attempts) == ("queued", 1)
    late = flow.complete(claim, [], reports={"gates": {"ok": True}})  # type: ignore[attr-defined]
    assert late.status_code == 409 and late.json()["error"]["code"] == "attempt.stale"
    # The task is queued once, behind its backoff, and keeps its single attempt history.
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT count(*) FROM studio_task WHERE kind = 'package' AND status = 'queued'")
        ).scalar_one()
        attempts = conn.execute(
            text(
                "SELECT count(*) FROM studio_task_attempt a JOIN studio_task t USING (task_id) "
                "WHERE t.kind = 'package'"
            )
        ).scalar_one()
    assert (row, attempts) == (1, 1)


def refused_package(engine: Engine, *, documents: list[str] | None = None) -> None:
    """The gate a package task leaves when the builder refuses the bundle it was asked for."""
    report = {
        "editorial": {
            "outcome": "HOLD",
            "gates": [
                {"gate": "contract", "result": "PASS", "reason": "berkas lengkap"},
                {
                    "gate": "completeness",
                    "result": "HOLD",
                    "reason": "S1: compose@1 projection: expected one of flat",
                },
            ],
        },
        "server": {
            "problems": ["no package was built: editorial gates HOLD"],
            "package_built": False,
        },
        "documents": documents or [],
    }
    with engine.begin() as conn:
        revision = conn.execute(
            text("SELECT video_revision FROM studio_video WHERE video_id = :v"), {"v": VIDEO}
        ).scalar_one()
        conn.execute(
            text("UPDATE studio_video SET editorial_status = 'on_hold' WHERE video_id = :v"),
            {"v": VIDEO},
        )
        conn.execute(
            text(
                "INSERT INTO studio_gate (video_id, video_revision, gate, status, decided_by, "
                "reason, report) VALUES (:v, :r, 'pre_handoff', 'rejected', 'studio-policy', "
                "'gate.pre_handoff_failed', CAST(:rep AS jsonb)) "
                "ON CONFLICT (video_id, video_revision, gate) DO UPDATE SET status = 'rejected', "
                "report = CAST(:rep AS jsonb)"
            ),
            {"v": VIDEO, "r": revision, "rep": json.dumps(report)},
        )


def packages(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text(
                    "SELECT count(*) FROM studio_task WHERE kind = 'package' "
                    "AND status IN ('queued', 'claimed', 'hold')"
                )
            ).scalar_one()
        )


def clear_package(engine: Engine) -> None:
    """The builder refused the package again: the queued task is gone and the gate is back."""
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM studio_task WHERE kind = 'package'"))


def test_a_package_the_builder_refused_is_rebuilt_without_the_owner(
    engine: Engine, flow: object
) -> None:
    """No manual repair for a builder failure: the scheduled pass clears the gate and repackages."""
    create(flow, "manual")  # type: ignore[arg-type]
    on_hold(engine)
    refused_package(engine)

    queue_recovery(engine)

    assert packages(engine) == 1
    with engine.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM studio_gate WHERE gate = 'pre_handoff' "
                    "AND status = 'rejected'"
                )
            ).scalar_one()
            == 0
        )
        applied = conn.execute(
            text(
                "SELECT after FROM audit_event WHERE action = 'studio.autofix.applied' "
                "ORDER BY id DESC LIMIT 1"
            )
        ).scalar_one()
    assert applied["automatic"] is True and applied["repackaged"] is True


def test_a_package_refused_for_missing_documents_waits_for_the_owner(
    engine: Engine, flow: object
) -> None:
    """A document gap is the owner's or the AI's repair, not a rebuild of the same gap."""
    create(flow, "manual")  # type: ignore[arg-type]
    on_hold(engine)
    refused_package(engine, documents=["videos/x/scenes.json"])

    queue_recovery(engine)

    assert packages(engine) == 0


def test_a_builder_refusal_is_rebuilt_at_most_the_recovery_limit(
    engine: Engine, flow: object
) -> None:
    create(flow, "manual")  # type: ignore[arg-type]
    on_hold(engine)
    for _ in range(2):
        refused_package(engine)
        queue_recovery(engine)
        assert packages(engine) == 1
        clear_package(engine)

    refused_package(engine)
    queue_recovery(engine)
    assert packages(engine) == 0


def test_a_spent_rebuild_budget_stops_the_pass_writing_empty_repairs(
    engine: Engine, flow: object
) -> None:
    """A Video whose rebuilds are spent leaves the candidate set instead of being repaired again.

    The refused-package query had no budget condition, so the pass kept selecting the same Video
    after its rebuilds were used up and appended one ``studio.autofix.applied`` row per cycle that
    described nothing. Production accumulated about 1,800 such rows an hour.
    """
    create(flow, "manual")  # type: ignore[arg-type]
    on_hold(engine)
    for _ in range(recovery.AUTOMATIC_RECOVERY_LIMIT):
        refused_package(engine)
        queue_recovery(engine)
        clear_package(engine)

    refused_package(engine)
    for _ in range(3):
        queue_recovery(engine)

    assert packages(engine) == 0
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM audit_event WHERE action = 'studio.autofix.applied'")
            ).scalar_one()
            == recovery.AUTOMATIC_RECOVERY_LIMIT
        )
