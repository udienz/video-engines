"""The production workflows shipped in config/workflows can be published as they are."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ve_orchestrator.definitions.validation import validate_definition

WORKFLOWS = Path(__file__).resolve().parents[2] / "config" / "workflows"


@pytest.mark.parametrize(
    ("name", "role"),
    [("production-master", "master"), ("production-render", "render-bundle")],
)
def test_a_production_workflow_is_valid_and_reads_its_asset_role(name: str, role: str) -> None:
    definition = json.loads((WORKFLOWS / f"{name}.json").read_text())
    assert validate_definition(definition) == []
    assert [i["asset"] for i in definition["instance_inputs"]] == [{"role": role}]
