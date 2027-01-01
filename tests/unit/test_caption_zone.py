"""caption_zone names the drawn objects that the caption covers, and never fails a task."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runner" / "scripts"))
import caption_zone  # noqa: E402

PORTRAIT, LANDSCAPE = (1080, 1920), (1920, 1080)


def dot(y: float, **changes: Any) -> dict[str, Any]:
    return {"id": "dot", "kind": "circle", "radius": 0.2, "position": [0, y, 0], **changes}


def drawing(*objects: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {"projection": "flat", "background": "#000000", "objects": list(objects), **changes}


@pytest.mark.parametrize(
    ("scene", "size", "names"),
    [
        (drawing(dot(0)), PORTRAIT, []),
        (drawing(dot(-3)), PORTRAIT, ["dot"]),
        (drawing(dot(-3)), LANDSCAPE, []),  # the landscape caption sits lower
        (drawing(dot(-4)), LANDSCAPE, ["dot"]),
        # Scenery may pass behind the caption; a label as wide may not.
        (drawing({"id": "sea", "kind": "rect", "size": [20, 4], "position": [0, -4, 0]}), LANDSCAPE, []),
        (
            drawing({"id": "text", "kind": "label", "text": "x" * 60, "font_size": 0.5, "position": [0, -4, 0]}),
            LANDSCAPE,
            ["text"],
        ),
        # A line from above that ends in the band, and an object that only moves into it.
        (drawing({"id": "ray", "kind": "line", "from": [0, 3, 0], "to": [0, -4, 0], "width": 0.1}), LANDSCAPE, ["ray"]),
        (
            drawing(
                dot(0),
                motions=[
                    {
                        "type": "keyframes",
                        "target": "dot",
                        "property": "position",
                        "keys": [{"t": 0, "value": [0, 0, 0]}, {"t": 1, "value": [0, -4, 0]}],
                    }
                ],
            ),
            LANDSCAPE,
            ["dot"],
        ),
        # A parent's position counts, and so does an authored camera.
        (drawing({"id": "base", "kind": "circle", "radius": 0.1, "position": [0, 2, 0]}, dot(-6, parent="base")), LANDSCAPE, ["dot"]),
        (drawing(dot(-4), camera={"move": "static", "from": {"zoom": 0.7}}), LANDSCAPE, []),
        (drawing(dot(-4), projection="layered"), LANDSCAPE, ["dot"]),
        (drawing(dot(-4), projection="perspective"), LANDSCAPE, None),
    ],
)  # fmt: skip
def test_names_what_the_caption_covers(
    scene: dict, size: tuple[int, int], names: list | None
) -> None:
    assert caption_zone.covered(scene, *size) == names


def test_a_subject_with_a_model_elsewhere_is_not_a_plain_shape() -> None:
    """Io and Jupiter were globes in one scene and circles in the next, under other ids."""
    globe = {"compose": drawing(dot(0, id="io")), "model_sizes": {"io": 1.0, "jupiter": 2.0}}
    circle = {"id": "bulge", "kind": "circle", "radius": 0.6, "position": [0, 2, 0]}
    label = {"id": "n", "kind": "label", "text": "Io", "font_size": 0.4, "position": [1, 2, 0]}
    scenes = [{"id": "S1"}, {"id": "S2"}, {"id": "S3"}]
    plain = {"compose": drawing(circle, label)}
    other = {"compose": drawing(circle)}
    assert caption_zone.redrawn(scenes, [globe, plain, other]) == {"S2": ["io"]}
    assert caption_zone.redrawn(scenes, [globe, globe, None]) == {}


def test_bands_match_the_renderers() -> None:
    """The caption box is drawn by two renderers; the numbers here must follow them."""
    remotion = (ROOT / "workers/render/remotion/src/index.tsx").read_text()
    page = (ROOT / "workers/render/hyperframes/template.html").read_text()
    portrait, landscape = (caption_zone.BANDS[key][0] for key in ("portrait", "landscape"))
    assert f"wide ? height * {landscape} : height * {portrait}" in remotion
    assert f"#caption {{ position: absolute; top: {portrait:.0%};" in page
    assert f'#root[data-wide="true"] #caption {{ top: {landscape:.0%};' in page


def test_reports_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    scenes = [{"id": f"S{n}", "narration": "Satu."} for n in (1, 2, 3)]
    (tmp_path / "scenes.json").write_text(
        json.dumps({"width": 1080, "height": 1920, "scenes": scenes})
    )
    entries = [
        {"compose": drawing(dot(-3))},
        {"narration": "Satu."},
        {"compose2": {"scene": {"projection": "flat"}}},
    ]
    ball = {"id": "ball", "kind": "sphere", "radius": 2.0, "position": [0, 2, 0]}
    words = {"kind": "label", "text": "PUTAR PELAN", "font_size": 0.3}
    camera = {"from": {"pos": [0, 3.2, 10.5], "target": [0, 1.8, 0], "fov": 40}}
    crowded = [
        ball,
        {**words, "id": "a", "position": [0, 2, -1]},
        {**words, "id": "b", "position": [0, 4.2, 1]},
        {**words, "id": "c", "position": [0.1, 4.25, 1]},
        {**words, "id": "f", "position": [0, 0.3, 2.5]},
        {**words, "id": "low", "position": [0, 0.1, 4]},
        {"id": "through", "kind": "arrow", "from": [-1.5, 0.3, 2.5], "to": [1.5, 0.35, 2.5]},
    ]
    crossing = drawing(
        {**words, "id": "d", "position": [0, 1, 0]},
        {"id": "cut", "kind": "arrow", "from": [-2, 1, 0], "to": [2, 1.05, 0]},
        {**words, "id": "e", "position": [0, 3, 0]},
        {"id": "clear", "kind": "line", "from": [-2, 3.5, 0], "to": [2, 3.5, 0]},
    )
    # Fine at rest and wrong during the shot: the star falls on "g" and the crack outgrows its scale.
    moving = drawing(
        {**words, "id": "g", "position": [0, 1, 0]},
        {**words, "id": "tiny", "font_size": 0.2, "position": [0, -1, 0]},
        {**words, "id": "high", "position": [0, 5, 0]},
        {"id": "star", "kind": "circle", "radius": 0.2, "position": [0, 4, 0]},
        {"id": "crack", "kind": "circle", "radius": 0.3, "position": [2, 3, 0], "scale": 0.5},
        {"id": "lost", "kind": "arrow", "from": [-2, 3, 0], "to": [-1, 3, 0], "width": 0.05},
        {"id": "aimed", "kind": "arrow", "from": [1, 3, 0], "to": [1.8, 3, 0], "width": 0.05},
        motions=[
            {
                "type": "keyframes",
                "target": target,
                "property": prop,
                "keys": [{"t": 0, "value": first}, {"t": 1, "value": last}],
            }
            for target, prop, first, last in (
                ("star", "position", [0, 4, 0], [0, 1.2, 0]),
                ("crack", "scale", 0.2, 1),
            )
        ],
    )
    scenes += [{"id": f"S{n}", "narration": "Satu."} for n in (4, 5, 6)]
    entries.append({"compose": crossing})
    entries.append(
        {
            "compose": drawing(
                *crowded, projection="perspective", camera=camera, ground={"color": "#7e7157"}
            )
        }
    )
    entries.append({"compose": moving})
    (tmp_path / "scenes.json").write_text(
        json.dumps({"width": 1080, "height": 1920, "scenes": scenes})
    )
    (tmp_path / "storyboard.json").write_text(json.dumps(entries))
    monkeypatch.setattr(sys, "argv", ["caption_zone.py", str(tmp_path)])
    assert caption_zone.main() == 0
    out = capsys.readouterr().out
    assert "S1: tertutup caption: dot. Pindahkan ke atas y = -2.8" in out
    assert "S3: tidak bisa diperiksa" in out
    assert "S4: label dilintasi garis atau bentuk: d + cut." in out
    assert "S5: tertutup objek: a." in out
    assert "S5: label bertumpuk: b + c." in out
    assert "S5: label dilintasi garis atau bentuk: f + through." in out
    assert "S5: label tenggelam di tanah: low." in out
    assert "S6: label tersentuh tepi bentuk: g + star." in out
    assert "S6: label lebih kecil dari caption: tiny." in out
    assert "S6: label terpotong tepi atas: high." in out
    assert "S6: panah tidak menyentuh objek: lost." in out
    assert "S6: kunci scale menggantikan scale objek: crack." in out


@pytest.mark.parametrize(("x", "names"), [(0, []), (-1.6, ["text"])])
def test_a_portrait_perspective_label_cut_by_the_frame_edge_is_named(
    x: float, names: list[str]
) -> None:
    text = {
        "id": "text",
        "kind": "label",
        "text": "SIANG: PANAS",
        "font_size": 0.42,
        "position": [x, 3.9, 1.5],
    }
    camera = {"move": "static", "from": {"pos": [0, 3.2, 10.5], "target": [0, 1.8, 0], "fov": 40}}
    scene = drawing(text, projection="perspective", camera=camera)
    assert caption_zone.cut_off(scene, *PORTRAIT) == names


def test_a_perspective_arrow_behind_a_sphere_or_outside_the_frame_is_named() -> None:
    camera = {"move": "static", "from": {"pos": [0, 3.2, 10.5], "target": [0, 1.8, 0], "fov": 40}}
    ball = {"id": "ball", "kind": "sphere", "radius": 2.0, "position": [0, 2, 0]}
    behind = {"id": "behind", "kind": "arrow", "from": [-1, 2, -1], "to": [1, 2, -1]}
    front = {"id": "front", "kind": "arrow", "from": [-1, 2, 2.5], "to": [1, 2, 2.5]}
    outside = {"id": "outside", "kind": "arrow", "from": [2.2, 2.4, 0.6], "to": [3.6, 2.4, 0.6]}
    scene = drawing(ball, behind, front, outside, projection="perspective", camera=camera)
    assert caption_zone.hidden(scene) == ["behind"]
    assert caption_zone.cut_off(scene, *PORTRAIT) == ["outside"]


def test_an_orbit_camera_is_checked_like_the_place_it_names() -> None:
    """An orbit gives an angle and a distance, no ``pos``; the check used to stop on that."""
    ball = {"id": "ball", "kind": "sphere", "radius": 2.0, "position": [0, 2, 0]}
    behind = {"id": "behind", "kind": "arrow", "from": [-1, 2, -2.5], "to": [1, 2, -2.5]}
    pose = {"dist": 10.5, "height": 1.4, "target": [0, 1.8, 0], "fov": 40}
    camera = {"move": "orbit", "from": {**pose, "angle": 0}, "to": {**pose, "angle": 3.1416}}
    scene = drawing(ball, behind, projection="perspective", camera=camera)
    assert caption_zone.hidden(scene) == ["behind"]
    assert caption_zone.cut_off(scene, *PORTRAIT) == []


@pytest.mark.parametrize(("y", "names"), [(5.5, []), (-0.3, ["text"])])
def test_a_perspective_label_in_the_caption_band_is_named_along_the_shot(
    y: float, names: list[str]
) -> None:
    """covered() cannot model a perspective camera; the label is placed with the camera instead."""
    text = {
        "id": "text",
        "kind": "label",
        "text": "PUTIH PADAT",
        "font_size": 0.5,
        "position": [0, y, 0],
    }
    camera = {"move": "static", "from": {"pos": [0, 2, 10], "target": [0, 2, 0], "fov": 40}}
    scene = drawing(text, projection="perspective", camera=camera)
    assert caption_zone.along(scene, "", *PORTRAIT)["captioned"] == names
