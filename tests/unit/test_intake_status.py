"""Every status a submitter can see, derived from workflow facts."""

from __future__ import annotations

import pytest

from ve_api.intake_status import Stages, derive, derive_stages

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
        ("SUCCEEDED", None, [("qc", "SUCCEEDED", None)], "AUTO_APPROVED", ("done", None, None)),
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


R = "render"


@pytest.mark.parametrize(
    ("tasks", "verdict", "decision", "publication", "expected"),
    [
        ([(R, "PENDING", None), ("qc", "PENDING", None)], None, None, None,
         ("pending", "pending", "pending", "none")),
        ([(R, "RUNNING", None), ("qc", "PENDING", None)], None, None, None,
         ("running", "pending", "pending", "none")),
        ([(R, "RETRY_WAIT", None), ("qc", "PENDING", None)], None, None, None,
         ("running", "pending", "pending", "none")),
        ([(R, "SUCCEEDED", None), ("qc", "RUNNING", None)], None, None, None,
         ("done", "running", "pending", "none")),
        ([(R, "FAILED", "task.failed"), ("qc", "PENDING", None)], None, None, None,
         ("failed", "pending", "pending", "none")),
        ([(R, "HOLD", "x.y"), ("qc", "PENDING", None)], None, None, None,
         ("held", "pending", "pending", "none")),
        ([("ffmpeg", "SUCCEEDED", None), ("qc", "HOLD", "x")], None, None, None,
         ("done", "held", "pending", "none")),
        ([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], "PASS", None, None,
         ("done", "passed", "pending", "none")),
        ([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], "FAIL", None, None,
         ("done", "failed", "pending", "none")),
        ([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], "PASS", "APPROVED", None,
         ("done", "passed", "approved", "none")),
        ([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], "PASS", "AUTO_APPROVED", (None,),
         ("done", "passed", "auto_approved", "queued")),
        ([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], "FAIL", "REJECTED", None,
         ("done", "failed", "rejected", "none")),
        ([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], "PASS", "APPROVED", ("UPLOADING",),
         ("done", "passed", "approved", "uploading")),
        ([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], "PASS", "APPROVED", ("RETRY_WAIT",),
         ("done", "passed", "approved", "retrying")),
        ([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], "PASS", "APPROVED", ("PUBLISHED",),
         ("done", "passed", "approved", "published")),
        # The bytes may be on the platform: the sender must not send the video again.
        ([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], "PASS", "APPROVED", ("UNCERTAIN",),
         ("done", "passed", "approved", "uploading")),
        ([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], "PASS", "APPROVED", ("FAILED",),
         ("done", "passed", "approved", "failed")),
    ],
)  # fmt: skip
def test_the_four_steps_stay_apart(
    tasks: list[T],
    verdict: str | None,
    decision: str | None,
    publication: tuple[str | None] | None,
    expected: tuple[str, str, str, str],
) -> None:
    got = derive_stages(tasks, verdict, decision, publication)
    assert (got.render, got.qc, got.approval, got.publication) == expected


def test_a_finished_check_without_a_verdict_is_not_a_pass() -> None:
    got = derive_stages([(R, "SUCCEEDED", None), ("qc", "SUCCEEDED", None)], None, None, None)
    assert got == Stages(render="done", qc="pending", approval="pending", publication="none")
