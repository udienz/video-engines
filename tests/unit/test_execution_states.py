from __future__ import annotations

import itertools
import re
from pathlib import Path

import pytest

from ve_orchestrator.execution.states import TERMINAL, TRANSITIONS, Event, State, next_state
from ve_persistence.schema import TASK_STATES

SOURCE = Path(__file__).resolve().parents[2] / "services" / "orchestrator" / "src"


def test_states_match_the_database_check_list() -> None:
    assert {s.value for s in State} == set(TASK_STATES)


@pytest.mark.parametrize(("state", "event"), list(itertools.product(State, Event)))
def test_every_pair_is_either_allowed_or_refused(state: State, event: Event) -> None:
    target = next_state(state, event)
    assert (target is not None) == ((state, event) in TRANSITIONS)
    if target is not None:
        assert isinstance(target, State)


def test_only_an_explicit_restart_or_qc_can_leave_a_terminal_state() -> None:
    # A person restarts a cancelled task; the quality check that runs after a task succeeded
    # sends it back for repair or quarantine (decisions D15 and D30).
    assert {key: dst for key, dst in TRANSITIONS.items() if key[0] in TERMINAL} == {
        (State.CANCELLED, Event.RESTART_CANCELLED): State.READY,
        (State.SUCCEEDED, Event.REPAIR): State.READY,
        (State.SUCCEEDED, Event.REPAIR_PENDING): State.PENDING,
        (State.SUCCEEDED, Event.QUARANTINE): State.HOLD,
    }


def test_nothing_transitions_into_failed() -> None:
    # No accepted decision says when a task is FAILED instead of HOLD (see states.py).
    assert State.FAILED not in TRANSITIONS.values()


def test_every_state_is_reachable_from_pending_except_failed() -> None:
    reached = {State.PENDING}
    grew = True
    while grew:
        grew = False
        for (src, _), dst in TRANSITIONS.items():
            if src in reached and dst not in reached:
                reached.add(dst)
                grew = True
    assert set(State) - reached == {State.FAILED}


def test_started_work_cannot_be_cancelled_without_the_worker() -> None:
    for state in (State.CLAIMED, State.RUNNING):
        assert next_state(state, Event.CANCEL) is None
        assert next_state(state, Event.REQUEST_CANCEL) is State.CANCEL_REQUESTED
    assert next_state(State.CANCEL_REQUESTED, Event.CANCEL_CONFIRMED) is State.CANCELLED


def test_a_valid_result_wins_the_cancellation_race() -> None:
    assert next_state(State.CANCEL_REQUESTED, Event.SUCCEED) is State.SUCCEEDED


def test_only_the_state_machine_module_writes_task_state() -> None:
    """A guard, not a proof: no other module may set ``state`` in an UPDATE of task_instance."""
    pattern = re.compile(r"update\(task_instance\)(?:(?!\n\n).){0,400}?\bstate\s*=", re.DOTALL)
    offenders = [
        str(p.relative_to(SOURCE))
        for p in SOURCE.rglob("*.py")
        if p.name != "transitions.py" and pattern.search(p.read_text())
    ]
    assert offenders == []
