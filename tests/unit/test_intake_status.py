"""Every status a submitter can see, derived from workflow facts."""

from __future__ import annotations

import pytest

from ve_api.intake_status import derive

T = tuple[str, str, str | None]


@pytest.mark.parametrize(
    ("instance", "reason", "tasks", "decision", "expected"),
    [
        ("PENDING", None, [("render", "PENDING", None)], None, ("accepted", None, None)),
        ("RUNNING", None, [("render", "READY", None)], None, ("accepted", None, None)),
        (
            "RUNNING",
            None,
            [("render", "RUNNING", None), ("qc", "PENDING", None)],
            None,
            ("in_progress", "rendering", None),
        ),
        (
            "RUNNING",
            None,
            [("render", "SUCCEEDED", None), ("qc", "READY", None)],
            None,
            ("in_progress", "checking", None),
        ),
        ("SUCCEEDED", None, [("qc", "SUCCEEDED", None)], None, ("awaiting_approval", None, None)),
        ("SUCCEEDED", None, [("qc", "SUCCEEDED", None)], "APPROVED", ("done", None, None)),
        (
            "SUCCEEDED",
            None,
            [("qc", "SUCCEEDED", None)],
            "REJECTED",
            ("failed", None, "approval.rejected"),
        ),
        (
            "FAILED",
            "task.failed",
            [("render", "FAILED", "task.failed")],
            None,
            ("failed", None, "task.failed"),
        ),
        (
            "FAILED",
            "x",
            [("render", "HOLD", "worker.no_eligible")],
            None,
            ("hold", None, "worker.no_eligible"),
        ),
        ("BLOCKED", None, [("render", "PENDING", None)], None, ("hold", None, "workflow.blocked")),
        ("CANCELLED", None, [("render", "CANCELLED", None)], None, ("cancelled", None, None)),
        (
            "CANCEL_REQUESTED",
            None,
            [("render", "CANCEL_REQUESTED", None)],
            None,
            ("in_progress", "rendering", None),
        ),
    ],
)
def test_status_follows_the_workflow(
    instance: str,
    reason: str | None,
    tasks: list[T],
    decision: str | None,
    expected: tuple[str, str | None, str | None],
) -> None:
    assert derive(instance, reason, tasks, decision) == expected


def test_a_reason_that_is_not_an_identifier_is_not_shown() -> None:
    tasks: list[T] = [("render", "HOLD", "Traceback at /srv/key=abc")]
    assert derive("FAILED", None, tasks, None) == ("hold", None, None)
