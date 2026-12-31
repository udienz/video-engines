"""Studio recovery classification: stable reason codes, conservative defaults."""

from __future__ import annotations

import pytest

from ve_api.studio import recovery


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
