"""What must be seen to move, from the session's words to the frames of the render worker."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import struct
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from ve_api.visual_assets import generation
from ve_contracts import choreography
from ve_worker_render import bundle as render

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner/scripts"))
import build_bundle
import library_models
import moving_drawings
import studio_check
from test_library_models import NARRATION, box, package, picture, unpacked

ROOT = Path(__file__).resolve().parents[2]
GROUND = {
    "moves": "right block", "action": "jumps up", "from": "level", "to": "a step higher",
    "purpose": "The ground moves up.", "cue": "membuat benda kecil",
}  # fmt: skip
WATER = {**GROUND, "moves": "water", "action": "is lifted", "cue": "terlihat jelas"}
STILL = {"dx": 0, "dy": 0, "turn": 0, "scale": 1, "opacity": 1}
SIZE = (1080, 1920)


def layer(name: str, **changed: Any) -> dict[str, Any]:
    return {"name": name, "depth": 0, "pivot": [540, 960], **STILL, **changed}


def motion(beat: int, target: str, **changed: Any) -> dict[str, Any]:
    return {"beat": beat, "layer": target, "ease": "out", "times": 0, **STILL, **changed}


def drawing(**changed: Any) -> dict[str, Any]:
    return {
        "layers": [layer("sky"), layer("block"), layer("water")],
        "motions": [motion(1, "block", dy=-200), motion(2, "water", dy=-150, times=2)],
        **changed,
    }


def check(raw: dict[str, Any]) -> dict[str, Any]:
    return choreography.check_drawing(raw, width=SIZE[0], height=SIZE[1], count=2)


def scene(beats: list[dict[str, str]], kind: str = "vector") -> dict[str, Any]:
    return {
        "id": "S1", "narration": NARRATION, "visual": {"type": kind, "choreography": beats},
    }  # fmt: skip


def test_the_runner_carries_the_same_contract() -> None:
    contract = ROOT / "packages/contracts/src/ve_contracts/choreography.py"
    assert (ROOT / "runner/scripts/choreography.py").read_bytes() == contract.read_bytes()


SPIN = {
    "moves": "cincin", "action": "berputar pada porosnya", "from": "diam", "to": "berputar",
    "purpose": "Menunjukkan bentuk cincin.", "cue": "Mikroskop tua",
}  # fmt: skip


@pytest.mark.parametrize(
    ("text", "rotates"),
    [
        ("ring spins", True),
        ("berputar pelan", True),
        ("Endurance rotates about its axis", True),
        ("cincin berputarnya pelan", True),
        ("turns red", False),  # "turn" is ambiguous: it can mean "becomes"
        ("the ground jumps up", False),
    ],
)
def test_a_rotation_beat_is_recognised_by_its_words(text: str, rotates: bool) -> None:
    assert choreography.is_rotation(text) is rotates


def test_a_rotation_beat_may_name_its_rate_or_leave_the_default() -> None:
    (plain,) = choreography.beats(scene([SPIN]))
    assert "rpm" not in plain
    (slow,) = choreography.beats(scene([{**SPIN, "rpm": 0.1}]))
    assert slow["rpm"] == 0.1
    (reverse,) = choreography.beats(scene([{**SPIN, "rpm": -12.5}]))
    assert reverse["rpm"] == -12.5
    assert choreography.RPM_DEFAULT == 5.6


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"rpm": 0}, "expected a number from 0.1 to 30"),
        ({"rpm": 31}, "expected a number from 0.1 to 30"),
        ({"rpm": -31}, "expected a number from 0.1 to 30"),
        ({"rpm": "fast"}, "expected a number from 0.1 to 30"),
        ({"rpm": True}, "expected a number from 0.1 to 30"),
    ],
)
def test_an_rpm_that_does_not_hold_is_refused(change: dict[str, Any], why: str) -> None:
    with pytest.raises(ValueError, match=why):
        choreography.beats(scene([{**SPIN, **change}]))


def test_an_rpm_belongs_only_to_a_beat_that_rotates_the_object() -> None:
    with pytest.raises(ValueError, match="rpm belongs to a beat that rotates"):
        choreography.beats(scene([{**GROUND, "rpm": 5.6}]))


def test_a_beat_lasts_from_its_cue_to_the_next_one_or_the_end_of_its_sentence() -> None:
    beats = choreography.beats(scene([GROUND, WATER]))
    assert choreography.windows(NARRATION, beats) == [(3, 6), (6, 9)]
    until = choreography.beats(scene([{**GROUND, "until": "benda"}]))
    assert choreography.windows(NARRATION, until) == [(3, 5)]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"cue": "tidak pernah diucapkan"}, "does not say its cue"),
        ({"until": "Mikroskop tua"}, "at or after the cue"),
        ({"purpose": ""}, "purpose needs"),
        ({"script": "x()"}, "unknown field"),
    ],
)
def test_a_choreography_that_does_not_hold_is_named_to_the_session(
    change: dict[str, str], why: str
) -> None:
    broken = scene([{**GROUND, **change}])
    (problem,), _ = studio_check.movement({"scenes": [broken]})
    assert problem.startswith("S1: scenes.json choreography") and why in problem
    found = studio_check.diagnostic(problem, Path("/x"), "v")
    assert (found["code"], found["field"]) == ("check.choreography", "S1")
    # The engine never loses a scene over it.
    assert choreography.readable_beats(broken) == []


def test_a_photo_has_no_parts_to_move_and_that_is_advice() -> None:
    problems, (advice,) = studio_check.movement({"scenes": [scene([GROUND], "photo")]})
    assert problems == [] and advice.startswith("look: S1")


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"motions": [motion(1, "block", dy=-200)]}, "beat 2 moves nothing"),
        (
            {"motions": [motion(1, "block", dy=-200), motion(2, "water", dy=-2)]},
            "beat 2 moves nothing",
        ),
        ({"motions": [motion(1, "sun", dy=9)]}, "unknown layer"),
        ({"motions": [motion(1, "block", dy=float("nan"))]}, "expected a number"),
        ({"motions": [motion(1, "block", dy=-99999)]}, "expected a number"),
        ({"layers": [layer("sky")]}, "2 to 8 layers"),
        ({"layers": [layer("sky"), layer("../sky")]}, "lower-case letters"),
    ],
)
def test_a_drawing_that_shows_too_little_or_too_much_is_refused(
    change: dict[str, Any], why: str
) -> None:
    with pytest.raises(ValueError, match=why):
        check(drawing(**change))


def layered(root: Path, *, depth: int = 0) -> tuple[dict[str, Any], dict[str, Any]]:
    """A Video whose first scene has an approved drawing in three layers."""
    raw = drawing()
    raw["layers"][0]["depth"] = depth
    beats = [GROUND, WATER]
    actions = [choreography.action_of(b) for b in beats]
    document = {
        "bleed": choreography.BLEED, "schema_version": 1, "width": 1080, "height": 1920, "background": "#203040",
        "actions": actions, **check(raw),
    }  # fmt: skip
    files = {"picture.png": picture(), "motion.json": json.dumps(document).encode()}
    for n, item in enumerate(raw["layers"]):
        out = io.BytesIO()
        Image.new("RGBA", (54, 96), (40 * n, 80, 120, 255 if n == 0 else 128)).save(out, "PNG")
        files[f"layers/{n:02}-{item['name']}.png"] = out.getvalue()
    folder = root / ".studio/visual-assets/vector-s1"
    (folder / "layers").mkdir(parents=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    binding = {
        "requirement_key": "vector-s1", "format": "png", "scene_ids": ["S1"],
        "files": [
            {"path": n, "sha256": hashlib.sha256(d).hexdigest(), "bytes": len(d)}
            for n, d in files.items()
        ],
    }  # fmt: skip
    (root / ".studio/visual-bindings.json").write_text(json.dumps({"bindings": [binding]}))
    scenes = {"scenes": [scene(beats), {"id": "S2", "narration": NARRATION}]}
    return scenes, {
        "schema_version": 1, "title": "Gempa", "fps": 30, "width": 1080, "height": 1920,
        "scenes": [
            {"id": s["id"], "narration": NARRATION, "images": ["assets/a.png"]}
            for s in scenes["scenes"]
        ],
    }  # fmt: skip


def test_the_spelling_of_a_drawing_costs_the_router_no_attempt() -> None:
    layer = {"depth": 0, "pivot": [50, 50], **choreography.STILL}
    motion = {"ease": "out", "path": "straight", "times": 0, **choreography.STILL}
    arrow = 'a = line((0,1), (9,1)) | stroke("#000000", arrow_end=true, arrow_start = false)'
    answer = generation.MovingDrawing.model_validate(
        {
            "suitable": True,
            "background": "#ffffff",
            "layers": [
                {"name": "Blok kiri", "script": arrow, **layer},
                {"name": "blok_kiri", "script": "", **layer},
                {"name": "2", "script": "", **layer},
            ],
            # Counted from 0, and the layer listed twice in a beat: neither costs an attempt.
            "motions": [
                {"beat": 0, "layer": "blok_kiri", **motion, "dy": -40},
                {"beat": 1, "layer": "blok_kiri", **motion, "dx": 30},
                {"beat": 1, "layer": "blok_kiri", **motion, "dy": 50},
            ],
        }
    )
    named = 'left-block = circle((1,1), 2)\nb = group(left-block) | fill("#left-block")'
    assert generation._tidy_script(named) == (
        'left_block = circle((1,1), 2)\nb = group(left_block) | fill("#left-block")'
    )
    assert generation._tidy_script('a = circle((1,1), 2) \\\n  | fill("#fff")') == (
        'a = circle((1,1), 2) | fill("#fff")'
    )
    tidy = generation._tidy(answer, 2)
    assert [found["name"] for found in tidy["layers"]] == ["blok-kiri", "blok-kiri-2", "layer-3"]
    assert 'arrow_end="triangle", arrow_start="none"' in tidy["layers"][0]["script"]
    checked = choreography.check_drawing(tidy, width=100, height=100, count=2)
    assert [(m["beat"], m["layer"], m["dy"]) for m in checked["motions"]] == [
        (1, "blok-kiri-2", -40),
        (2, "blok-kiri-2", 50),
    ]


@pytest.mark.parametrize("depth", [0, 2])
def test_the_layers_of_a_drawing_move_while_the_narrator_says_so(
    tmp_path: Path, depth: int
) -> None:
    scenes, document = layered(tmp_path, depth=depth)
    files = {"assets/a.png": picture()}
    report = moving_drawings.show(tmp_path, scenes, document, files)
    assert report == [{"scene_id": "S1", "shown": True, "reason": None}]
    (shot,) = document["scenes"][0]["shots"]
    assert {o["kind"] for o in shot["params"]["objects"]} == {"sprite"}  # no primitive
    assert ("camera" in shot["params"]) is bool(depth)
    drawn = unpacked(tmp_path, document, files)
    made = drawn["scenes"][0]
    made["frames"] = 270
    # Nine words, one every second: the ground moves in seconds 3 to 6, the water in 6 to 9.
    spoken = [{"text": w, "start": n * 30, "frames": 27} for n, w in enumerate(NARRATION.split())]
    render.place_shots(made, spoken, 30)
    block, water = made["shots"][0]["params"]["motions"]
    assert (block["target"], block["property"]) == ("block", "position")
    assert block["t"] == pytest.approx([3 / 9, 6 / 9], abs=0.02)
    assert block["keys"][1]["value"][1] > block["keys"][0]["value"][1]  # up
    assert water["t"][0] == pytest.approx(6 / 9, abs=0.02)
    assert [k["value"] for k in water["keys"]][0::2] == [water["keys"][0]["value"]] * 3
    moves = render._moves(made, 0, 30)
    assert [(m["target"], round(m["start_seconds"])) for m in moves] == [("block", 3), ("water", 6)]


def test_an_orbit_follows_its_ellipse_instead_of_cutting_the_corner() -> None:
    """The Earth came nearer to the Sun on its way, which the narration says it does not."""
    was, goal = [-4.0, 0.0, 0.0], [0.0, -1.5, 0.0]
    keys = moving_drawings._curve(was, goal, "y_first", "in")
    assert (keys[0]["value"], keys[-1]["value"]) == (was, goal)
    for key in keys:
        x, y, _ = key["value"]
        assert (x / 4) ** 2 + (y / 1.5) ** 2 == pytest.approx(1, abs=1e-3)
    assert check(drawing())["motions"][0]["path"] == "straight"
    with pytest.raises(ValueError, match="path: expected one of"):
        check(drawing(motions=[motion(1, "block", dy=-200, path="round")]))


def test_a_changed_layer_or_an_old_drawing_leaves_the_still(tmp_path: Path) -> None:
    scenes, document = layered(tmp_path)
    before = copy.deepcopy(document)
    (tmp_path / ".studio/visual-assets/vector-s1/layers/01-block.png").write_bytes(b"other")
    report = moving_drawings.show(tmp_path, scenes, document, {"assets/a.png": picture()})
    assert (report[0]["shown"], report[0]["reason"]) == (False, "motion.unreadable")
    assert document == before
    # The still of a layered drawing is the picture, never one of its layers.
    binding = json.loads((tmp_path / ".studio/visual-bindings.json").read_text())["bindings"][0]
    _, _, data = build_bundle.bound_image(tmp_path, "vector-s1", binding)
    assert data == picture()


def animated(moments: list[dict[str, Any]]) -> bytes:
    """``box`` with a clip that says what it shows when."""
    data = box((1, 2, 1))
    length = struct.unpack_from("<I", data, 12)[0]
    document = json.loads(data[20 : 20 + length])
    document["animations"] = [{"channels": [], "samplers": [], "extras": {"moments": moments}}]
    raw = json.dumps(document).encode()
    raw += b" " * (-len(raw) % 4)
    rest = data[20 + length :]
    return struct.pack("<4s4I", b"glTF", 2, 20 + len(raw) + len(rest), len(raw), 0x4E4F534A) + (
        raw + rest
    )


def test_a_model_plays_the_stretch_of_its_clip_that_the_words_explain() -> None:
    beats = [GROUND, WATER]
    down, up = (choreography.action_of(b) for b in beats)
    moments = [
        {"action": down, "start": 0.0, "end": 0.5, "repeats": False},
        {"action": up, "start": 0.5, "end": 1.0, "repeats": False},
    ]
    clip = library_models.clip_of(animated(moments))
    assert clip == moments
    played = library_models.clip_motions(scene(beats, "model"), [0, 9], clip)
    assert [(m["words"], m["from"], m["to"]) for m in played] == [
        ([3, 6], 0.0, 0.5),
        ([6, 9], 0.5, 1.0),
    ]
    # A clip without such marks still plays only while the movement is explained.
    plain = library_models.clip_motions(scene([GROUND], "model"), [0, 9], [])
    assert [m["words"] for m in plain] == [[3, 9]] and "from" not in plain[0]


def test_a_still_model_says_that_its_scene_does_not_move(tmp_path: Path) -> None:
    package(tmp_path, box((1, 2, 1)), ["S1"])
    document = {
        "schema_version": 1, "title": "x", "fps": 30, "width": 1080, "height": 1920,
        "scenes": [{"id": "S1", "narration": NARRATION, "images": ["assets/a.png"]}],
    }  # fmt: skip
    moving: list[dict[str, Any]] = []
    shown = library_models.show(
        tmp_path, {"scenes": [scene([GROUND], "model")]}, document,
        {"assets/a.png": picture()}, moving,
    )  # fmt: skip
    assert shown[0]["shown"] is True  # the model stays; only its movement is missing
    assert moving == [{"scene_id": "S1", "shown": False, "reason": "motion.not_made"}]


def test_each_beat_of_a_scene_with_two_models_goes_to_the_one_it_names() -> None:
    """A tide scene shows the Earth and the Moon; neither used to be told what moves."""
    from types import SimpleNamespace

    from ve_api.studio import visuals

    def beat(moves: str, action: str, cue: str) -> dict[str, str]:
        return {
            "moves": moves,
            "action": action,
            "from": "a",
            "to": "b",
            "purpose": "p",
            "cue": cue,
        }

    scene = {
        "id": "S3",
        "narration": "Ocean swells. Moon orbits. It all moves.",
        "visual": {
            "type": "model",
            "choreography": [
                beat("near-side ocean", "bulges out", "Ocean swells"),
                beat("Moon", "moves along orbit", "Moon orbits"),
                beat("everything", "turns", "It all moves"),
            ],
        },
    }

    def fact(key: str, concept: str) -> dict[str, Any]:
        return {
            "requirement_key": key, "concept": concept, "scene_ids": ["S3"], "features": [],
            "preferred_formats": ["glb"], "actions": [],
        }  # fmt: skip

    facts = [fact("earth", "Earth with ocean layer"), fact("moon-globe", "Moon globe")]
    document = SimpleNamespace(body=json.dumps({"scenes": [scene]}))
    earth, moon = visuals._choreographed(document, facts)
    assert earth["actions"] == ["near-side ocean bulges out"]
    assert moon["actions"] == ["Moon moves along orbit"]  # "everything" names neither: no one


@pytest.mark.parametrize(
    ("codes", "given_up"),
    [
        (["model.damaged"] * 2, False),
        (["model.damaged"] * 3, True),
        (
            ["clipen.invalid_recipe", "clipen.invalid_recipe", "model.damaged", "model.damaged"],
            False,
        ),
        (["clipen.invalid_recipe"] * 3 + ["model.damaged"], False),
        (["clipen.invalid_recipe"] * 4 + ["model.damaged"] * 2, True),
        (["bonedry.invalid_recipe"] * 3, True),  # a motion that does not parse is not free
    ],
)
def test_a_recipe_that_does_not_parse_is_written_again_before_an_attempt_is_used(
    codes: list[str], given_up: bool
) -> None:
    assert generation.exhausted([{"code": code} for code in codes]) is given_up
