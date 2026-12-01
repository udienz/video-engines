"""The fault scenario map names tests that exist, and covers the Milestone 8 list."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAP = (ROOT / "docs" / "testing" / "fault-scenarios.md").read_text()
SCENARIOS = {
    "API restart",
    "Orchestrator restart",
    "Redis restart",
    "Worker crash",
    "Lease expiry",
    "Duplicate delivery",
    "Stale result",
    "NAS outage",
    "Disk pressure",
    "Unsupported capability",
    "Invalid artifact",
    "Timeout",
    "Cancellation race",
    "Retry exhaustion",
    "Projection drift",
    "Database restore",
}


def test_every_required_scenario_names_a_test_that_exists() -> None:
    rows = re.findall(r"^\| ([^|]+?) \|[^|]+\| `([^`:]+)::(test_\w+)` \|$", MAP, re.MULTILINE)
    assert {scenario for scenario, _, _ in rows} == SCENARIOS
    for _, path, name in rows:
        assert f"def {name}(" in (ROOT / path).read_text(), f"{path}::{name}"
