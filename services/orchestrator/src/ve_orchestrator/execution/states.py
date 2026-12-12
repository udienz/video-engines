"""The task state machine's rules: states, events, and the allowed transitions.

This table is the single policy (Implementation Guide, section 6). Nothing but
``transitions.transition_task`` writes ``task_instance.state``; a test scans the
source to keep it that way.

``FAILED`` has no transition into it. The accepted decisions send every
unrecoverable outcome (fatal, unknown, exhausted retries, timeout) to HOLD for a
human, and none says when a task becomes FAILED instead. The state stays in the
schema so a later decision can use it.
"""

from __future__ import annotations

from enum import StrEnum


class State(StrEnum):
    PENDING = "PENDING"
    READY = "READY"
    DISPATCHED = "DISPATCHED"
    CLAIMED = "CLAIMED"
    RUNNING = "RUNNING"
    RETRY_WAIT = "RETRY_WAIT"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    HOLD = "HOLD"


class Event(StrEnum):
    DEPENDENCIES_SATISFIED = "dependencies_satisfied"
    DISPATCH = "dispatch"
    DISPATCH_EXPIRED = "dispatch_expired"
    CLAIM = "claim"
    START = "start"
    SUCCEED = "succeed"
    RETRY_LATER = "retry_later"
    HOLD = "hold"
    BACKOFF_ELAPSED = "backoff_elapsed"
    RETRY_HELD = "retry_held"
    RESTART_CANCELLED = "restart_cancelled"
    CANCEL = "cancel"
    REQUEST_CANCEL = "request_cancel"
    CANCEL_CONFIRMED = "cancel_confirmed"
    # An equal result already exists: the task takes it instead of running (narration_reuse).
    REUSE = "reuse"


S, E = State, Event

TRANSITIONS: dict[tuple[State, Event], State] = {
    (S.PENDING, E.DEPENDENCIES_SATISFIED): S.READY,
    (S.READY, E.DISPATCH): S.DISPATCHED,
    (S.READY, E.REUSE): S.SUCCEEDED,
    (S.READY, E.HOLD): S.HOLD,  # cannot be dispatched (for example no timeout for its class)
    (S.DISPATCHED, E.DISPATCH_EXPIRED): S.READY,  # nobody claimed it in time
    (S.DISPATCHED, E.CLAIM): S.CLAIMED,
    (S.CLAIMED, E.START): S.RUNNING,
    (S.CLAIMED, E.RETRY_LATER): S.RETRY_WAIT,
    (S.CLAIMED, E.HOLD): S.HOLD,
    (S.RUNNING, E.SUCCEED): S.SUCCEEDED,
    (S.RUNNING, E.RETRY_LATER): S.RETRY_WAIT,
    (S.RUNNING, E.HOLD): S.HOLD,
    (S.RETRY_WAIT, E.BACKOFF_ELAPSED): S.READY,
    (S.HOLD, E.RETRY_HELD): S.READY,
    (S.CANCELLED, E.RESTART_CANCELLED): S.READY,
    # Cancellation: work that has not started stops at once; started work asks the worker.
    (S.PENDING, E.CANCEL): S.CANCELLED,
    (S.READY, E.CANCEL): S.CANCELLED,
    (S.DISPATCHED, E.CANCEL): S.CANCELLED,
    (S.RETRY_WAIT, E.CANCEL): S.CANCELLED,
    (S.HOLD, E.CANCEL): S.CANCELLED,
    (S.CLAIMED, E.REQUEST_CANCEL): S.CANCEL_REQUESTED,
    (S.RUNNING, E.REQUEST_CANCEL): S.CANCEL_REQUESTED,
    (S.CANCEL_REQUESTED, E.CANCEL_CONFIRMED): S.CANCELLED,
    (S.CANCEL_REQUESTED, E.HOLD): S.HOLD,  # a timeout stop ends in HOLD, not CANCELLED
    # The worker finished before it saw the cancellation: keep the valid result.
    (S.CANCEL_REQUESTED, E.SUCCEED): S.SUCCEEDED,
}

TERMINAL = frozenset({S.SUCCEEDED, S.FAILED, S.CANCELLED})
# A worker holds the task, so an attempt is active.
EXECUTING = frozenset({S.CLAIMED, S.RUNNING, S.CANCEL_REQUESTED})
ACTIVE_ATTEMPT_STATES = ("DISPATCHED", "CLAIMED", "RUNNING")

REASON_CANCEL_OWNER = "cancel.owner"
REASON_TIMEOUT = "task.timeout"


def next_state(current: State, event: Event) -> State | None:
    return TRANSITIONS.get((current, event))
