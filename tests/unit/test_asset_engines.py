"""What the engine wrapper itself decides; the pinned binaries run only in the image."""

from __future__ import annotations

import io
import json
import struct
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from ve_api.studio.sculta import BuildError
from ve_api.visual_assets import engines
from ve_contracts import model as contract


def picture(colour: str, size: int = 8) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (size, size), colour).save(out, "PNG")
    return out.getvalue()


def ground(side: int, *, collapsed: bool = False, textured: bool = True) -> bytes:
    """A square of ``2 * side**2`` triangles with one texture over it."""
    row = side + 1
    corners = [(x, y) for y in range(row) for x in range(row)]
    points = b"".join(struct.pack("<3f", x, 0, y) for x, y in corners)
    uvs = b"".join(
        struct.pack("<2f", *((0, 0) if collapsed else (x / side, y / side))) for x, y in corners
    )
    index = [
        i
        for y in range(side)
        for x in range(side)
        for a in (y * row + x,)
        for i in (a, a + 1, a + row, a + 1, a + row + 1, a + row)
    ]
    chunks = [points, uvs, struct.pack(f"<{len(index)}I", *index), picture("green")]
    views, body = [], b""
    for chunk in chunks:
        views.append({"buffer": 0, "byteOffset": len(body), "byteLength": len(chunk)})
        body += chunk + b"\0" * (-len(chunk) % 4)
    colour: dict[str, Any] = {"baseColorTexture": {"index": 0}} if textured else {}
    return engines.pack(
        {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(body)}],
            "bufferViews": views,
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": len(corners), "type": "VEC3",
                 "min": [0, 0, 0], "max": [side, 0, side]},
                {"bufferView": 1, "componentType": 5126, "count": len(corners), "type": "VEC2"},
                {"bufferView": 2, "componentType": 5125, "count": len(index), "type": "SCALAR"},
            ],
            "images": [{"mimeType": "image/png", "bufferView": 3}] if textured else [],
            "textures": [{"source": 0}] if textured else [],
            "materials": [{"name": "rock", "pbrMetallicRoughness": colour}],
            "meshes": [{"primitives": [
                {"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}
            ]}],
            "nodes": [{"mesh": 0}],
            "scenes": [{"nodes": [0]}],
        },
        body,
    )  # fmt: skip


def shrinks_to(
    monkeypatch: pytest.MonkeyPatch, small: bytes, colours: tuple[str, str] = ("green", "green")
) -> list[str]:
    """Hullyeah answers ``small``; Jolteon shows the full model and then ``small``."""
    pipes: list[str] = []
    shown = iter(colours)

    def run(name: str, arguments: list[str], folder: str, _seconds: int, _nice: int = 0) -> str:
        if name == "hullyeah":
            pipes.append(arguments[arguments.index("-e") + 1])
            (Path(folder) / "out.glb").write_bytes(small)
        else:
            (Path(folder) / "out.png").write_bytes(picture(next(shown), 512))
        return ""

    monkeypatch.setattr(engines, "run", run)
    return pipes


def test_a_shrunk_model_keeps_its_texture(monkeypatch: pytest.MonkeyPatch) -> None:
    """Edge collapse alone left one texture coordinate: a mountain became a flat green shape."""
    full = ground(170)
    pipes = shrinks_to(monkeypatch, ground(20))
    model, facts = engines.within_contract(full)
    assert contract.validate(model) == 800
    assert facts == {"optimizer": "hullyeah", "triangles_before": 57_800, "appearance_change": 0.0}
    # One eval: decimate runs first, so uv_pack repacks the decimated mesh, and bake_maps keeps
    # the full textured model in the same process as its albedo source.
    assert pipes == [
        'm = load("in.glb") | decimate(tris=45000)'
        " | uv_pack(angle=45, margin=0.01) | bake_maps(res=1024)"
    ]


@pytest.mark.parametrize(
    ("collapsed", "colours", "code"),
    [
        (True, ("green", "green"), "hullyeah.texture_lost"),
        (False, ("green", "red"), "hullyeah.appearance_changed"),
    ],
)
def test_a_damaged_shrunk_model_is_refused(
    monkeypatch: pytest.MonkeyPatch, collapsed: bool, colours: tuple[str, str], code: str
) -> None:
    shrinks_to(monkeypatch, ground(20, collapsed=collapsed), colours)
    with pytest.raises(BuildError) as error:
        engines.within_contract(ground(170))
    assert error.value.code == code


def test_a_model_within_the_budget_and_a_plain_one_are_not_baked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipes = shrinks_to(monkeypatch, ground(20, textured=False), colours=("green",) * 4)
    small = ground(150)
    assert engines.within_contract(small) == (small, {}) and pipes == []
    full = ground(250, textured=False)
    engines.within_contract(full)
    assert pipes == ['m = load("in.glb") | decimate(tris=45000)']
    # A raised render budget shrinks to 90 percent of it and leaves a model under it untouched.
    assert engines.within_contract(full, max_triangles=150_000) == (full, {})
    engines.within_contract(full, max_triangles=70_000)
    assert pipes[-1] == 'm = load("in.glb") | decimate(tris=63000)'


def clip(turns: list[tuple[float, float, float, float]]) -> bytes:
    """The ground with a clip that gives its node these rotations, one a second."""
    doc, body = engines.parse(ground(2))
    times = struct.pack(f"<{len(turns)}f", *range(len(turns)))
    values = b"".join(struct.pack("<4f", *turn) for turn in turns)
    for payload, kind in ((times, "SCALAR"), (values, "VEC4")):
        doc["bufferViews"].append(
            {"buffer": 0, "byteOffset": len(body), "byteLength": len(payload)}
        )
        doc["accessors"].append(
            {"bufferView": len(doc["bufferViews"]) - 1, "componentType": 5126,
             "count": len(turns), "type": kind}
        )  # fmt: skip
        body += payload
    doc["buffers"][0]["byteLength"] = len(body)
    doc["animations"] = [
        {
            "samplers": [{"input": 3, "output": 4}],
            "channels": [{"sampler": 0, "target": {"node": 0, "path": "rotation"}}],
        }
    ]
    return engines.pack(doc, body)


def test_only_parts_that_move_against_each_other_collide() -> None:
    """What rests on or turns inside another part overlaps all the time: that is no collision."""
    doc, chunk = engines.parse(clip([(0, 0, 0, 1), (0, 1, 0, 0)]))
    names = ["beam", "pestle", "post", "base", "bearing"]
    doc["nodes"] = [{"mesh": 0, "name": name} for name in names]
    channel = doc["animations"][0]["channels"][0]
    doc["animations"][0]["channels"] = [
        {**channel, "target": {"node": n, "path": "rotation"}} for n in (0, 1)
    ]
    frames = {("beam", "pestle"): 4, ("post", "base"): 10, ("beam", "bearing"): 10}
    issues = [
        {
            "code": "SWEPT_INTERPENETRATION",
            "links": list(pair),
            "time_range": [n / 10, n / 10 + 0.1],
        }
        for pair, count in {**frames, ("beam", "post"): 3}.items()
        for n in range(count)
    ]
    printed = json.dumps({"lint": {"issues": issues}}) + "\nwarnings"
    assert engines._overlaps(printed, doc, chunk) == ["beam and post"]
    assert engines._overlaps("no report", doc, chunk) == []


def test_the_author_is_told_where_the_parts_are_in_the_recipe_coordinates() -> None:
    doc, chunk = engines.parse(ground(2))
    doc["nodes"][0]["name"] = "cam"
    spot = doc["accessors"][doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    spot |= {"min": [1, 2, -3], "max": [4, 5, 6.004]}
    assert engines.places(engines.pack(doc, chunk)) == {"cam": [[1, -6, 2], [4, 3, 5]]}


def test_a_clip_is_looked_at_moment_by_moment(monkeypatch: pytest.MonkeyPatch) -> None:
    moving = clip([(0, 0, 0, 1), (0, 1, 0, 0), (1, 0, 0, 0)])
    doc, _ = engines.parse(engines.pose(moving, 0.5))
    assert doc["nodes"][0]["rotation"] == [0, 1, 0, 0] and "animations" not in doc
    seen: list[Any] = []

    def render(still: bytes, *, azimuth: int, **_: Any) -> bytes:
        seen.append((azimuth, engines.parse(still)[0]["nodes"][0]["rotation"]))
        return picture("grey", 512)

    monkeypatch.setattr(engines, "render", render)
    with Image.open(io.BytesIO(engines.motion_sheet(moving))) as sheet:
        assert sheet.size == (2048, 1024)
    assert len(seen) == 2 * engines.POSES and seen[0][1] != seen[2][1]


@pytest.mark.parametrize(
    ("turns", "moves"),
    [([(0, 0, 0, 1), (0, 1, 0, 0)], True), ([(0, 0, 0, 1), (0, 0, 0, 1)], False)],
)
def test_a_clip_in_which_nothing_moves_is_refused(
    monkeypatch: pytest.MonkeyPatch, turns: list[tuple[float, float, float, float]], moves: bool
) -> None:
    def run(_name: str, _arguments: list[str], folder: str, _seconds: int) -> str:
        (Path(folder) / "out.glb").write_bytes(clip(turns))
        return ""

    monkeypatch.setattr(engines, "run", run)
    if moves:
        assert contract.validate(engines.animate(ground(2), "swing")[0]) == 8
        return
    with pytest.raises(BuildError, match="nothing moves"):
        engines.animate(ground(2), "swing")


def test_a_drawing_is_small_enough_for_a_render_bundle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clipen writes the pixels uncompressed: a layer of a portrait frame was 14 MB."""

    def stored(_engine: str, _args: list[str], folder: str, _timeout: int) -> None:
        image = Image.new("RGBA", (1404, 2496), "#203040")
        image.save(Path(folder) / "out.png", "PNG", compress_level=0)

    monkeypatch.setattr(engines, "run", stored)
    data = engines.illustrate("sky = 1", width=1404, height=2496)
    assert len(data) < 1024 * 1024
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (1404, 2496) and image.getpixel((0, 0)) == (32, 48, 64, 255)


@pytest.mark.parametrize(
    ("boxes", "found"),
    [
        ({"a": [100, 244, 280, 300], "b": [130, 264, 540, 320]}, 1),
        ({"a": [100, 244, 280, 300], "b": [100, 400, 280, 456]}, 0),
        ({"a": [10, 244, 280, 300]}, 1),
    ],
)
def test_labels_that_overlap_or_run_off_the_side_are_found(
    monkeypatch: pytest.MonkeyPatch, boxes: dict[str, list[float]], found: int
) -> None:
    """Clipen reports where each label lies; crowded ones are refused before an AI look."""
    report = {
        "artboard": {"width": 800},
        "shapes": [{"name": n, "bbox": b} for n, b in boxes.items()],
    }
    monkeypatch.setattr(engines, "run", lambda *_a, **_k: json.dumps(report))
    script = "".join(f'{n} = text("x", size=56, at=(1,1), fill="#000")\n' for n in boxes)
    assert len(engines.label_problems(script)) == found


_STILL = {"dx": 0.0, "dy": 0.0, "turn": 0.0, "scale": 1.0, "opacity": 1.0}


@pytest.mark.parametrize(
    ("script", "states", "moved", "named"),
    [
        # A label resting in the caption band (78% of 1920) goes up into the safe zone.
        ('a = text("Putih padat", size=56, at=(540,1500), align="center")', None, True, False),
        # A layer that grows carries a label past the left margin: it is pulled back at rest.
        (
            'a = text("Rantai protein", size=56, at=(400,800), align="center")',
            [{**_STILL, "scale": 1.6}],
            True,
            False,
        ),
        # Already inside the safe zone in every state: nothing changes.
        ('a = text("Air", size=56, at=(540,900), align="center")', [_STILL], False, False),
        # align comes after at=(...): a left-aligned label at 105 px is inside the margin already.
        ('a = text("Rantai", size=56, at=(105,500), align="left")', None, False, False),
        # Far outside the zone: named for a new drawing instead of moved across the frame.
        ('a = text("Bawah", size=56, at=(540,1850), align="center")', None, False, True),
    ],
)
def test_labels_are_kept_in_the_safe_zone_in_every_state(
    script: str, states: list[dict[str, float]] | None, moved: bool, named: bool
) -> None:
    """The caption and the headline cover the frame's ends, and a moving layer carries its labels."""
    fixed, problems = engines.keep_labels_safe(
        script, width=1080, height=1920, states=states, pivot=[540, 960]
    )
    assert (fixed != script) is moved
    assert bool(problems) is named
    if moved:
        again, left = engines.keep_labels_safe(
            fixed, width=1080, height=1920, states=states, pivot=[540, 960]
        )
        assert again == fixed and not left  # what was moved now stands in the zone


def test_a_guide_line_follows_the_label_it_touches() -> None:
    """Scene 8 of the egg video: each arrow keeps pointing at its label after the label moves."""
    script = "\n".join(
        [
            'rantai = text("Rantai", size=56, at=(105,370), align="left")',
            "garis_rantai = line((105,430),(245,535)) | no_fill()",
            'air = text("Air", size=56, at=(950,750), align="right")',
            "garis_air = line((950,810),(825,855)) | no_fill()",
            'putih = text("Putih padat", size=52, at=(115,1460), align="left")',
            "garis_putih = line((115,1390),(320,1220)) | no_fill()",
        ]
    )
    fixed, problems = engines.keep_labels_safe(script, width=1080, height=1920)
    lines = dict(row.split(" = ", 1) for row in fixed.splitlines())
    assert not problems
    assert lines["garis_air"].startswith("line((950,810),(825,855))")  # Air did not move
    assert lines["garis_rantai"].startswith(
        "line((105,516),(245,535))"
    )  # label down, far end stays
    assert "(115,1390)" not in lines["garis_putih"] and "(320,1220)" in lines["garis_putih"]


def test_a_label_is_set_in_the_bundled_font_on_a_chip(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clipen's line font broke on every curve; a label is now dark text on a white rounded chip."""
    report = {"artboard": {"width": 800}, "shapes": [{"name": "a", "bbox": [100, 200, 300, 250]}]}
    monkeypatch.setattr(engines, "run", lambda *_a, **_k: json.dumps(report))
    script = (
        'artboard(w=800, h=1200, bg="#000")\n'
        'a = text("Oksigen", size=56, at=(100,250)) | no_fill() | stroke("#fff", width=6)\n'
    )
    made = engines.chipped(script)
    assert made.index("font(") == made.index("\n") + 1  # right after the artboard
    assert made.index("a_chip = rect(248.0, 78.0") < made.index("a = text(")
    assert 'fill("#1e3a4c") | no_stroke()' in made and "no_fill" not in made


def test_chips_are_kept_inside_the_sides_apart_and_off_line_ends() -> None:
    """A chip moves only as far as it must: off the side, off a chip before it, off a line end."""
    boxes = {
        "cut": [10.0, 400.0, 250.0, 470.0],  # runs past the left margin
        "first": [300.0, 600.0, 540.0, 670.0],
        "second": [320.0, 620.0, 560.0, 690.0],  # stands on "first"
        "tip": [600.0, 800.0, 800.0, 870.0],  # an arrow ends inside it
    }
    shift = engines._place_chips(boxes, set(boxes), 1080.0, [(700.0, 835.0)])
    placed = {n: [b[0] + shift[n][0], b[1] + shift[n][1], b[2] + shift[n][0], b[3] + shift[n][1]]
              for n, b in boxes.items()}  # fmt: skip
    assert placed["cut"][0] >= engines.SIDE_MARGIN
    a, b = placed["first"], placed["second"]
    assert min(a[2], b[2]) - max(a[0], b[0]) <= 0 or min(a[3], b[3]) - max(a[1], b[1]) <= 0
    x0, y0, x1, y1 = placed["tip"]
    assert not (x0 < 700 < x1 and y0 < 835 < y1)
