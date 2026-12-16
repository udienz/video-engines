"""Exercise the shared Engines and Editorial scene contract fixtures."""

import json
from pathlib import Path

import pytest

from ve_contracts.compose_scene import validate

FIXTURES = Path(__file__).parents[1] / "contract/fixtures/compose-scene"
PROJECTIONS = {"flat", "layered", "perspective"}


@pytest.mark.parametrize("path", sorted((FIXTURES / "valid").glob("*.json")), ids=lambda p: p.stem)
def test_compose_accepts_shared_scenes(path: Path) -> None:
    scene = json.loads(path.read_text())
    result = validate(scene, projections=PROJECTIONS, sentence_count=2)
    assert validate(result, projections=PROJECTIONS, sentence_count=2) == result
    assert result["objects"][0]["scale"] == 1
    assert "scale" not in scene["objects"][0]


@pytest.mark.parametrize(
    "path", sorted((FIXTURES / "invalid").glob("*.json")), ids=lambda p: p.stem
)
def test_compose_refuses_invalid_scenes(path: Path) -> None:
    scene = json.loads(path.read_text())
    with pytest.raises(ValueError, match=r"compose@1 .*:"):
        validate(scene, projections=PROJECTIONS, sentence_count=2)
