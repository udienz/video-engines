"""Studio recovery classification: stable reason codes, conservative defaults."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ve_api.studio import hold_reasons, recovery

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("failure_class", "reason", "expected"),
    [
        ("retryable", "lease.expired", recovery.TRANSIENT),
        ("retryable", "claude.exit_1", recovery.TRANSIENT),
        ("input", "documents_incomplete", recovery.HUMAN),
        ("input", "studio.documents_incomplete", recovery.REPAIRABLE),
        ("input", "needs_human", recovery.HUMAN),
        ("input", "package.not_allowed", recovery.PERMANENT),
        ("retryable", "package.timeout", recovery.TRANSIENT),
        ("input", "package.picture_missing", recovery.HUMAN),
        (None, "render.renderer_unavailable", recovery.DEPENDENCY),
        (None, "render.bundle_invalid", recovery.REPAIRABLE),
        (None, "storage.scratch_full", recovery.TRANSIENT),
        (None, "unknown.future.reason", recovery.PERMANENT),
    ],
)
def test_classification(failure_class: str | None, reason: str, expected: str) -> None:
    assert recovery.assess(failure_class, reason).classification == expected


def test_only_explicit_repairable_reasons_may_run_automatically() -> None:
    assert recovery.automatic_repair_allowed("studio.documents_incomplete") is True
    assert recovery.automatic_repair_allowed("render.bundle_invalid") is True
    for reason in ("needs_human", "claude.exit_1", "", None):
        assert recovery.automatic_repair_allowed(reason) is False


def test_every_code_that_can_hold_a_task_says_what_to_do() -> None:
    """A new failure code in the runner is refused here until it has a meaning and an action."""
    shell = (ROOT / "runner/run-runner.sh").read_text("utf-8")
    client = (ROOT / "runner/scripts/studio_client.py").read_text("utf-8")
    session = (ROOT / "runner/run-session.py").read_text("utf-8")
    server = (ROOT / "services/api/src/ve_api/studio/runner.py").read_text("utf-8")
    codes = set(re.findall(r"\bfail (?:input|retryable|fatal) ([a-z_]+\.[a-z_]+)", shell))
    codes |= set(re.findall(r"--reason ([a-z_]+\.[a-z_]+)", shell))
    codes |= set(re.findall(r'"((?:result|scenes|claim|studio)\.[a-z_]+)"', client))
    codes |= {f"opencode.{name}" for name in re.findall(r'reason, report = "([a-z_]+)"', session)}
    codes |= {f"opencode.{name}" for name in re.findall(r'return "([a-z_]+)", report', session)}
    codes |= set(re.findall(r'reason_code="([a-z_.]+)"', server))
    codes = {code for code in codes if not code.endswith(".json")} - {"opencode.completed"}
    assert {
        "package.error",
        "opencode.timeout",
        "scenes.invalid",
        "studio.duplicate_topic",
    } <= codes
    assert sorted(codes - set(hold_reasons.REASONS)) == []


def test_a_held_task_always_gets_an_action() -> None:
    known = hold_reasons.help_for("opencode.budget_exhausted")
    assert known.code == "opencode.budget_exhausted" and known.link == "#/pengaturan/ai"
    unknown = hold_reasons.help_for("opencode.exit_137")
    assert unknown.code == "opencode.exit_137" and unknown.meaning and unknown.action
    assert hold_reasons.help_for(None).action
