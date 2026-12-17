"""A task held for a missing renderer resumes once a worker that offers it is online (D09, D14).

A worker that cannot draw a bundle reports ``render.three_d_worker_required`` and the task waits
for a person. When the capability comes back — a worker upgraded, or re-registered — the hold is
no longer the truth, so the scheduler resumes the task itself. It does that once: a second
failure for the same reason is a decision for a person, not another attempt.
"""

from __future__ import annotations

from typing import Any

import pytest
from execsupport import (
    FakeWorker,
    at,
    chain_definition,
    publish,
    settings,
    start_instance,
    task,
    task_ids,
)
from sqlalchemy import Engine

from ve_orchestrator.execution.reconcile import reconcile
from ve_orchestrator.execution.states import Event, State
from ve_orchestrator.execution.transitions import SYSTEM, transition_task

pytestmark = pytest.mark.integration

CFG = settings(timeouts_seconds={"echo": 3600})
HELD = "render.three_d_worker_required"


def held_task(
    engine: Engine, definition: dict[str, Any] | None = None, reason_code: str = HELD
) -> Any:
    """One task, sent to HOLD for the reason a renderer gives when it meets a bundle it cannot draw."""
    publish(engine, "draw", definition or chain_definition(1, with_artifacts=False))
    instance = start_instance(engine, "draw")
    task_id = task_ids(engine, instance)["t0"]
    with engine.begin() as conn:
        transition_task(
            conn,
            task_id,
            Event.HOLD,
            actor=SYSTEM,
            now=at(10),
            reason_code=reason_code,
            detail={"failure_class": "fatal"},
        )
    return task(engine, task_id)


def test_a_capable_worker_resumes_the_held_task(engine: Engine) -> None:
    held = held_task(engine)
    FakeWorker.register(engine, CFG, capabilities=("test.echo", "media.render.3d"))
    assert reconcile(engine, CFG, now=at(20))["capability_resumed"] == 1
    resumed = task(engine, held.id)
    assert resumed.state == State.READY
    assert resumed.state_reason_code == "scheduler.capability_available"
    # The retry budget is fresh, so the resumed run is not one failure away from a hold.
    assert resumed.attempt_count == 0


@pytest.mark.parametrize(
    ("reason_code", "capability"),
    [
        ("render.three_d_worker_required", "media.render.3d"),
        ("render.animation_story_required", "media.render.3d"),
        ("render.three_d_required", "media.render.animation"),
    ],
)
def test_each_reason_waits_for_the_renderer_its_bundle_needs(
    engine: Engine, reason_code: str, capability: str
) -> None:
    held = held_task(engine, reason_code=reason_code)
    # The other renderer is online, and that is not enough.
    other = "media.render.animation" if capability == "media.render.3d" else "media.render.3d"
    FakeWorker.register(engine, CFG, name="other", capabilities=("test.echo", other))
    assert reconcile(engine, CFG, now=at(20)).get("capability_resumed", 0) == 0
    assert task(engine, held.id).state == State.HOLD
    FakeWorker.register(engine, CFG, name="needed", capabilities=("test.echo", capability))
    assert reconcile(engine, CFG, now=at(30))["capability_resumed"] == 1
    assert task(engine, held.id).state == State.READY


def test_the_resume_happens_once_per_held_task(engine: Engine) -> None:
    held = held_task(engine)
    FakeWorker.register(engine, CFG, capabilities=("test.echo", "media.render.3d"))
    assert reconcile(engine, CFG, now=at(20))["capability_resumed"] == 1
    with engine.begin() as conn:
        transition_task(
            conn,
            held.id,
            Event.HOLD,
            actor=SYSTEM,
            now=at(30),
            reason_code=HELD,
            detail={"failure_class": "fatal"},
        )
    assert reconcile(engine, CFG, now=at(40)).get("capability_resumed", 0) == 0
    assert task(engine, held.id).state == State.HOLD


def test_without_a_capable_worker_the_task_keeps_waiting(engine: Engine) -> None:
    held = held_task(engine)
    FakeWorker.register(engine, CFG, capabilities=("test.echo",))
    assert reconcile(engine, CFG, now=at(20)).get("capability_resumed", 0) == 0
    assert task(engine, held.id).state == State.HOLD


def test_a_worker_without_fresh_telemetry_does_not_resume_it(engine: Engine) -> None:
    held = held_task(engine)
    worker = FakeWorker.register(engine, CFG, capabilities=("test.echo", "media.render.3d"))
    worker.beat(at(0))
    # Far past the telemetry freshness window: the worker may already be gone.
    assert reconcile(engine, CFG, now=at(3600)).get("capability_resumed", 0) == 0
    assert task(engine, held.id).state == State.HOLD


def test_another_hold_reason_is_left_to_the_owner(engine: Engine) -> None:
    """Quarantine and owner-input holds are decisions, not a missing capability."""
    publish(engine, "draw", chain_definition(1, with_artifacts=False))
    instance = start_instance(engine, "draw")
    task_id = task_ids(engine, instance)["t0"]
    with engine.begin() as conn:
        transition_task(
            conn,
            task_id,
            Event.HOLD,
            actor=SYSTEM,
            now=at(10),
            reason_code="qc.quarantined",
            detail={"failure_class": "fatal"},
        )
    FakeWorker.register(engine, CFG, capabilities=("test.echo", "media.render.3d"))
    assert reconcile(engine, CFG, now=at(20)).get("capability_resumed", 0) == 0
    assert task(engine, task_id).state == State.HOLD
