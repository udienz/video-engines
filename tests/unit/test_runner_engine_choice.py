"""The runner's engine choice: manual when configured, measured-cheapest when the day is tight."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "runner" / "run-session.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_session", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_session"] = module
    spec.loader.exec_module(module)
    return module


session = load()
BUDGET = {
    "daily_limit_usd": 10.0,
    "spent_today_usd": 9.0,
    "remaining_usd": 1.0,
    "engine_avg_usd": {"claude": 0.98, "codex": 0.4},
    "engine_samples": {"claude": 12, "codex": 5},
    "min_samples": 3,
    "measured_days": 30,
}


@pytest.fixture
def automatic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_AI_ENGINE", "auto")
    monkeypatch.setenv("VE_AI_PRIMARY", "claude")
    monkeypatch.setenv("VE_AI_FALLBACK", "codex")
    monkeypatch.setenv("VE_AI_MAX_FALLBACKS", "1")


def test_a_manual_engine_is_never_reordered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_AI_ENGINE", "claude")
    assert session.engines() == ["claude"]
    assert session.budget_order(["claude"], BUDGET) == ["claude"]


def test_plenty_of_allowance_keeps_the_configured_order(automatic: None) -> None:
    roomy = {**BUDGET, "remaining_usd": 8.0}
    assert session.budget_order(session.engines(), roomy) == ["claude", "codex"]


def test_a_tight_allowance_starts_with_the_measured_cheapest_engine(automatic: None) -> None:
    assert session.budget_order(session.engines(), BUDGET) == ["codex", "claude"]


def test_no_measurement_or_no_limit_leaves_the_order_alone(automatic: None) -> None:
    unmeasured = {**BUDGET, "engine_avg_usd": {}}
    assert session.budget_order(session.engines(), unmeasured) == ["claude", "codex"]
    unlimited = {**BUDGET, "daily_limit_usd": None, "remaining_usd": None}
    assert session.budget_order(session.engines(), unlimited) == ["claude", "codex"]
    assert session.budget_order(session.engines(), {}) == ["claude", "codex"]


def test_an_unmeasured_engine_stays_a_fallback_in_place(automatic: None) -> None:
    partial = {**BUDGET, "engine_avg_usd": {"codex": 0.4}}
    assert session.budget_order(session.engines(), partial) == ["codex", "claude"]


def test_the_budget_comes_from_the_claim_file(tmp_path: Path) -> None:
    assert session.budget_from(tmp_path) == {}
    (tmp_path / "claim.json").write_text('{"kind": "develop", "budget": {"remaining_usd": 1}}')
    assert session.budget_from(tmp_path) == {"remaining_usd": 1}
    (tmp_path / "claim.json").write_text('{"budget": "not a block"}')
    assert session.budget_from(tmp_path) == {}
