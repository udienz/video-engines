"""The visual gate switches and the capability gap it reports, without a database.

The gate itself is covered against PostgreSQL in ``test_studio_visuals``. These tests cover the
two ``VE_VISUAL_*`` switches and the shape of the reason a blocked requirement carries.
"""

from __future__ import annotations

import pytest

from ve_api.studio import visuals


@pytest.fixture(autouse=True)
def clean_switches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VE_VISUAL_ASSETS_ENABLED", raising=False)
    monkeypatch.delenv("VE_VISUAL_ASSET_DEMANDS_ENABLED", raising=False)


def test_both_switches_are_off_by_default() -> None:
    assert visuals.flags() == (False, False)


def test_the_switches_follow_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_VISUAL_ASSETS_ENABLED", "1")
    assert visuals.flags() == (True, False)
    monkeypatch.setenv("VE_VISUAL_ASSET_DEMANDS_ENABLED", "true")
    assert visuals.flags() == (True, True)


def test_an_opted_out_deployment_is_never_blocked() -> None:
    """The gate answers before it reads the database, so an off deployment keeps its workflows."""
    assert visuals.gate(object(), "any-video", 1) == (True, [])  # type: ignore[arg-type]


def test_a_missing_action_names_the_action_and_the_recovery() -> None:
    gap = visuals.capability_gap("no compatible approved asset (actions:run)")
    assert gap is not None
    assert gap["channel"] == "actions" and gap["needed"] == ["run"]
    assert "action 'run'" in gap["recovery"]


def test_several_missing_features_are_all_named() -> None:
    gap = visuals.capability_gap("features:green dress,smile")
    assert gap is not None
    assert gap["needed"] == ["green dress", "smile"]
    assert "'green dress'" in gap["recovery"] and "'smile'" in gap["recovery"]


def test_an_unknown_reason_carries_no_gap() -> None:
    assert visuals.capability_gap("no compatible approved asset") is None
    assert visuals.capability_gap(None) is None


def test_the_block_reason_carries_the_recovery() -> None:
    blocked = [
        {
            "requirement_key": "kapal",
            "reason": "actions:run",
            "capability_gap": visuals.capability_gap("actions:run"),
        }
    ]
    assert "kapal: actions:run" in visuals.block_reason(blocked)
    assert "Visual Assets" in visuals.block_reason(blocked)
