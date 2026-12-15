"""The production workflows shipped in config/workflows can be published as they are."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ve_orchestrator.definitions.validation import validate_definition

WORKFLOWS = Path(__file__).resolve().parents[2] / "config" / "workflows"


@pytest.mark.parametrize(
    ("name", "roles"),
    [
        ("production-master", ["master"]),
        ("production-render", ["render-bundle", "narration-script"]),
        ("production-render-animation", ["render-bundle", "narration-script"]),
        ("production-render-3d", ["render-bundle", "narration-script"]),
    ],
)
def test_a_production_workflow_is_valid_and_reads_its_asset_role(
    name: str, roles: list[str]
) -> None:
    definition = json.loads((WORKFLOWS / f"{name}.json").read_text())
    assert validate_definition(definition) == []
    assert [i["asset"] for i in definition["instance_inputs"]] == [{"role": r} for r in roles]
    if name in {"production-render-3d", "production-render-animation"}:
        render = next(task for task in definition["tasks"] if task["id"] == "render")
        qc = next(task for task in definition["tasks"] if task["id"] == "check")
        is_animation = name == "production-render-animation"
        capability = "media.render.animation" if is_animation else "media.render.3d"
        assert render["requires"]["capabilities"] == [capability]
        assert render["parameters"]["max_seconds"] == 600
        assert (qc["parameters"]["width"], qc["parameters"]["height"]) == (
            (1080, 1920) if is_animation else (1920, 1080)
        )
