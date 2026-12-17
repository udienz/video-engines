"""The compose@2 contract: layered images, named part tracks, and parameterized scenes.

The valid fixtures are shared with Editorial (``tests/contract/fixtures/compose-scene-v2``);
the invalid ones each name one rule the renderer depends on: no path outside the bundle, no
cycle, no action a character does not declare, no parameter outside its bounds.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from ve_contracts.compose_scene_v2 import validate

FIXTURES = Path(__file__).parents[1] / "contract/fixtures/compose-scene-v2"
PROJECTIONS = {"flat", "layered", "perspective"}
HASH = "a" * 64


def used_hashes(value: Any) -> list[str]:
    found: set[str] = set()

    def walk(item: Any) -> None:
        if isinstance(item, dict):
            if isinstance(item.get("image"), str):
                found.add(item["image"])
            if item.get("kind") == "sprite":
                found.add(item["asset"])
            for inner in item.values():
                walk(inner)
        elif isinstance(item, list):
            for inner in item:
                walk(inner)

    walk(value)
    return sorted(found)


@pytest.mark.parametrize("path", sorted((FIXTURES / "valid").glob("*.json")), ids=lambda p: p.stem)
def test_compose2_accepts_shared_scenes(path: Path) -> None:
    scene = json.loads(path.read_text())
    result = validate(scene, projections=PROJECTIONS, sentence_count=2, assets=used_hashes(scene))
    assert (
        validate(result, projections=PROJECTIONS, sentence_count=2, assets=used_hashes(scene))
        == result
    )
    assert result["objects"][1 if len(result["objects"]) > 1 else 0]["kind"] in {
        "character",
        "sprite",
        "label",
        "rect",
    }


@pytest.mark.parametrize(
    "path", sorted((FIXTURES / "invalid").glob("*.json")), ids=lambda p: p.stem
)
def test_compose2_refuses_invalid_scenes(path: Path) -> None:
    scene = json.loads(path.read_text())
    with pytest.raises(ValueError, match=r"compose@2 .*:"):
        validate(scene, projections=PROJECTIONS, sentence_count=2, assets=used_hashes(scene))


def test_a_parameter_changes_the_scene_without_changing_the_template() -> None:
    """One template, two input sets: the values only move the keys."""
    scene = json.loads((FIXTURES / "valid/flat-sprite.json").read_text())

    def title(values: dict[str, Any] | None) -> str:
        out = validate(
            scene,
            projections=PROJECTIONS,
            sentence_count=2,
            assets=used_hashes(scene),
            values=values,
        )
        (label,) = [obj for obj in out["objects"] if obj["kind"] == "label"]
        return label["text"]

    assert title(None) == "Kloroplas"
    assert title({"judul": "Mitokondria"}) == "Mitokondria"
    assert title({"judul": "Kloroplas"}) == title(None)


def test_the_assets_must_be_exactly_the_hashes_used() -> None:
    scene = json.loads((FIXTURES / "valid/flat-sprite.json").read_text())
    hashes = used_hashes(scene)
    validate(scene, projections=PROJECTIONS, sentence_count=2, assets=hashes)
    with pytest.raises(ValueError, match="expected exactly the unique image hashes"):
        validate(scene, projections=PROJECTIONS, sentence_count=2, assets=hashes[:-1])
    with pytest.raises(ValueError, match="expected exactly the unique image hashes"):
        validate(scene, projections=PROJECTIONS, sentence_count=2, assets=[*hashes, "b" * 64])


def test_a_parent_must_appear_before_its_child() -> None:
    scene = {
        "projection": "flat",
        "background": "#000000",
        "objects": [
            {
                "id": "anak",
                "kind": "character",
                "parent": "induk",
                "parts": [{"id": "badan", "image": HASH, "size": [1, 1]}],
            },
        ],
    }
    with pytest.raises(ValueError, match="unknown id 'induk'"):
        validate(scene, projections=PROJECTIONS, sentence_count=1, assets=[HASH])


def test_a_cycle_through_motions_is_refused() -> None:
    scene = {
        "projection": "flat",
        "background": "#000000",
        "objects": [
            {"id": "a", "kind": "rect", "size": [1, 1], "color": "#ffffff"},
            {"id": "b", "kind": "rect", "size": [1, 1], "color": "#ffffff"},
        ],
        "motions": [
            {"type": "follow", "target": "a", "leader": "b", "t": [0, 1]},
            {"type": "follow", "target": "b", "leader": "a", "t": [0.1, 1]},
        ],
    }
    with pytest.raises(ValueError, match="cyclic"):
        validate(scene, projections=PROJECTIONS, sentence_count=1)


def test_a_part_needs_a_bare_hash_not_a_location() -> None:
    for asset in ("https://example.invalid/a.png", "/var/lib/a.png", "assets/a.png"):
        scene = {
            "projection": "flat",
            "background": "#000000",
            "objects": [{"id": "foto", "kind": "sprite", "asset": asset, "size": [1, 1]}],
        }
        with pytest.raises(ValueError, match="compose@2"):
            validate(scene, projections=PROJECTIONS, sentence_count=1, assets=[])


def test_a_character_track_is_a_keyed_curve_between_its_ends() -> None:
    scene = {
        "projection": "flat",
        "background": "#000000",
        "objects": [
            {
                "id": "hero",
                "kind": "character",
                "parts": [{"id": "badan", "image": HASH, "size": [1, 2]}],
                "actions": {
                    "wave": {
                        "badan": {
                            "property": "rotation",
                            "keys": [{"t": 0, "value": 0}, {"t": 1, "value": 45}],
                            "ease": "smooth",
                        }
                    }
                },
            },
        ],
    }
    out = validate(scene, projections=PROJECTIONS, sentence_count=1, assets=[HASH])
    track = out["objects"][0]["actions"]["wave"]["badan"]
    assert track["property"] == "rotation" and track["ease"] == "smooth"
    assert [key["t"] for key in track["keys"]] == [0.0, 1.0]
    with pytest.raises(ValueError, match="must increase"):
        validate(
            {
                **scene,
                "objects": [
                    {
                        **scene["objects"][0],
                        "actions": {
                            "wave": {
                                "badan": {
                                    "property": "rotation",
                                    "keys": [{"t": 0.5, "value": 0}, {"t": 0.2, "value": 45}],
                                }
                            }
                        },
                    }
                ],
            },
            projections=PROJECTIONS,
            sentence_count=1,
            assets=[HASH],
        )


def test_an_unsupported_track_property_is_refused() -> None:
    scene = {
        "projection": "flat",
        "background": "#000000",
        "objects": [
            {
                "id": "hero",
                "kind": "character",
                "parts": [{"id": "badan", "image": HASH, "size": [1, 2]}],
                "actions": {
                    "wave": {
                        "badan": {
                            "property": "skeleton",
                            "keys": [{"t": 0, "value": 0}, {"t": 1, "value": 1}],
                        }
                    }
                },
            },
        ],
    }
    with pytest.raises(ValueError, match="rotation, position, scale"):
        validate(scene, projections=PROJECTIONS, sentence_count=1, assets=[HASH])


def test_the_runner_carries_the_same_contract() -> None:
    """The runner validates a scene before the bundle exists; it must not drift from the contract."""
    root = Path(__file__).parents[2]
    contract = root / "packages/contracts/src/ve_contracts/compose_scene_v2.py"
    runner = root / "runner/scripts/compose_scene_v2.py"
    assert runner.read_bytes() == contract.read_bytes()


def test_two_position_constraints_may_not_draw_the_same_span() -> None:
    """A target follows one path or leader at a time; two over the same span is refused."""
    scene = {
        "projection": "flat",
        "background": "#000000",
        "objects": [
            {"id": "kapal", "kind": "sprite", "asset": HASH, "size": [1, 1]},
            {"id": "bintang", "kind": "sprite", "asset": HASH, "size": [1, 1]},
        ],
        "motions": [
            {
                "type": "follow",
                "target": "bintang",
                "leader": "kapal",
                "t": [0.0, 0.6],
            },
            {
                "type": "follow",
                "target": "bintang",
                "leader": "kapal",
                "t": [0.4, 1.0],
            },
        ],
    }
    with pytest.raises(ValueError, match="overlapping position constraint"):
        validate(scene, projections=PROJECTIONS, sentence_count=1, assets=[HASH])


def test_two_position_constraints_may_follow_each_other_in_turn() -> None:
    """Back-to-back spans are not an overlap: a shot may change its leader halfway."""
    scene = {
        "projection": "flat",
        "background": "#000000",
        "objects": [
            {"id": "kapal", "kind": "sprite", "asset": HASH, "size": [1, 1]},
            {"id": "bintang", "kind": "sprite", "asset": HASH, "size": [1, 1]},
        ],
        "motions": [
            {"type": "follow", "target": "bintang", "leader": "kapal", "t": [0.0, 0.5]},
            {"type": "follow", "target": "bintang", "leader": "kapal", "t": [0.5, 1.0]},
        ],
    }
    out = validate(scene, projections=PROJECTIONS, sentence_count=1, assets=[HASH])
    assert len(out["motions"]) == 2
