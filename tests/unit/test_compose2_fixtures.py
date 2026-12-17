"""The compose@2 render fixtures stay buildable, declared and asset-exact.

Rendering them needs Chrome, so this file does not render: it builds the plan the renderer would
read and checks the parts that must be right before a frame can mean anything — every alias resolves
to the digest of a real file, the contract accepts the scene, one template serves two value sets,
and an approved Visual Lab asset is among the images.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "workers/render/local/fixtures/compose2"
sys.path.insert(0, str(FIXTURES))

pytest.importorskip("PIL", reason="the fixtures render images with Pillow")
import make_plan  # noqa: E402

LAB = {
    "lampion": "f6335373c6a5c9355ad96e0d01b7890d86af4e55982de580df7877878a8a72fb",
    "kapal": "eea16421323a9ec10f3c10a4b775a922d9ed938b264228f560eebca9c2afe4e8",
}


@pytest.fixture(scope="module")
def plan(tmp_path_factory: pytest.TempPathFactory) -> dict:
    out = tmp_path_factory.mktemp("d02")
    return make_plan.main_with(["--out", str(out)])


def test_the_plan_writes_the_bytes_its_digests_name(plan: dict, tmp_path: Path) -> None:
    out = tmp_path / "plan"
    make_plan.main(["--out", str(out)])
    for scene in plan["scenes"]:
        for shot in scene["shots"]:
            for digest, name in shot["assets"].items():
                data = (out / name).read_bytes()
                assert hashlib.sha256(data).hexdigest() == digest, name


def test_an_approved_lab_asset_is_in_the_rendered_scenes(plan: dict) -> None:
    digests = {
        digest for scene in plan["scenes"] for shot in scene["shots"] for digest in shot["assets"]
    }
    assert LAB["lampion"] in digests, "a Wave C approved asset must reach the frames"


def test_one_template_serves_two_value_sets(plan: dict) -> None:
    science = [scene for scene in plan["scenes"] if scene["id"].startswith("d02-2d-science-")]
    assert len(science) == 2
    labels = [
        next(obj for obj in scene["shots"][0]["params"]["objects"] if obj["kind"] == "label")[
            "text"
        ]
        for scene in science
    ]
    assert sorted(labels) == ["Kloroplas", "Mitokondria"]
    parameters = [scene["shots"][0]["params"]["parameters"] for scene in science]
    assert parameters[0] == parameters[1], "the same template, different values"


def test_the_scenes_cover_the_three_projections_and_the_compose1_baseline(plan: dict) -> None:
    projections = {scene["shots"][0]["params"]["projection"] for scene in plan["scenes"]}
    assert {"flat", "layered", "perspective"} <= projections
    assert {"compose@1", "compose@2"} == {scene["shots"][0]["template"] for scene in plan["scenes"]}


def test_a_scene_names_no_path_or_url_outside_the_bundle(plan: dict) -> None:
    rendered = json.dumps([scene["shots"][0]["params"] for scene in plan["scenes"]])
    assert "http" not in rendered
    assert "assets/" not in rendered and ".png" not in rendered
