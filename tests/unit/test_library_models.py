"""Registered GLB models in the scenes of a Studio Video, from the package to the render worker."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import struct
import sys
import zipfile
from itertools import product
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from ve_worker_render import bundle as render

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner/scripts"))
import library_models
import studio_client
import studio_package

NARRATION = "Mikroskop tua ini membuat benda kecil terlihat jelas sekali."


def box(size: tuple[float, float, float], base: float = 0.0) -> bytes:
    """A GLB with one textured quad pair spanning ``size``, standing at height ``base``."""
    x, y, z = size
    corners = [
        ((a - 0.5) * x, base + b * y, (c - 0.5) * z) for a, b, c in product((0, 1), repeat=3)
    ]
    order = (0, 1, 2, 1, 3, 2, 4, 6, 5, 5, 6, 7, 0, 4, 1, 1, 4, 5, 2, 3, 6, 3, 7, 6)
    points = b"".join(struct.pack("<3f", *corners[i]) for i in order)
    document = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(points)}],
        "bufferViews": [{"buffer": 0, "byteLength": len(points)}],
        "accessors": [
            {
                "bufferView": 0, "componentType": 5126, "count": len(order), "type": "VEC3",
                "min": [-x / 2, base, -z / 2], "max": [x / 2, base + y, z / 2],
            }
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
    }  # fmt: skip
    raw = json.dumps(document).encode()
    raw += b" " * (-len(raw) % 4)
    head = struct.pack("<4s4I", b"glTF", 2, 28 + len(raw) + len(points), len(raw), 0x4E4F534A)
    return head + raw + struct.pack("<2I", len(points), 0x004E4942) + points


def picture() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 64), (90, 120, 160)).save(out, format="PNG")
    return out.getvalue()


def package(root: Path, model: bytes, scene_ids: list[str], style: str = "auto") -> None:
    folder = root / ".studio/visual-assets/scope"
    folder.mkdir(parents=True)
    (folder / "scope.glb").write_bytes(model)
    digest = hashlib.sha256(model).hexdigest()
    binding = {
        "requirement_key": "scope", "version_id": "v", "sha256": digest, "format": "glb",
        "scene_ids": scene_ids,
        "files": [{"path": "scope.glb", "sha256": digest, "bytes": len(model)}],
    }  # fmt: skip
    (root / ".studio/visual-bindings.json").write_text(json.dumps({"bindings": [binding]}))
    task = {"input": {"visual_plan": {"style": style}}}
    (root / ".studio/task.json").write_text(json.dumps(task))


def shown(root: Path, kinds: list[str]) -> tuple[dict[str, Any], dict[str, bytes]]:
    """The document and files of a Video whose scenes chose these kinds of visual."""
    scenes: dict[str, Any] = {
        "scenes": [
            {"id": f"S{n + 1}", "narration": NARRATION, "visual": {"type": kind}}
            for n, kind in enumerate(kinds)
        ]
    }
    document: dict[str, Any] = {
        "schema_version": 1, "title": "Mikroskop", "fps": 30, "width": 1080, "height": 1920,
        "scenes": [
            {"id": s["id"], "narration": NARRATION, "screen_text": "TUA", "images": ["assets/a.png"]}
            for s in scenes["scenes"]
        ],
    }  # fmt: skip
    files = {"assets/a.png": picture()}
    library_models.show(root, scenes, document, files)
    return document, files


def unpacked(tmp_path: Path, document: dict[str, Any], files: dict[str, bytes]) -> dict[str, Any]:
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
        for name, data in files.items():
            archive.writestr(name, data)
    public = tmp_path / "public"
    public.mkdir()
    return render.unpack(path, public)


def test_a_bound_model_takes_the_picture_s_place_and_keeps_it_behind(tmp_path: Path) -> None:
    model = box((1, 3, 1))
    package(tmp_path, model, ["S1", "S3"])
    document, files = shown(tmp_path, ["model", "ai_image", "photo"])
    first, second, third = (scene["shots"][0] for scene in document["scenes"])
    assert first["models"] == [hashlib.sha256(model).hexdigest()]
    # Nothing but the registered model is drawn: no box, no ball, no diagram.
    assert [item["kind"] for item in first["params"]["objects"]] == ["model"]
    assert first["params"]["stage"]["picture"] == hashlib.sha256(files["assets/a.png"]).hexdigest()
    # A scene that needs no model, and one whose photo is evidence, keep their pictures.
    assert "image" in second and "image" in third
    drawn = unpacked(tmp_path, document, files)
    assert drawn["scenes"][0]["shots"][0]["template"] == "compose@2"


@pytest.mark.parametrize("size", [(1, 3, 1), (8, 1, 2), (1, 1, 1), (2, 0.2, 9)])
@pytest.mark.parametrize("portrait", [True, False])
def test_the_whole_model_stays_clear_of_the_edges_and_the_caption(
    size: tuple[float, float, float], portrait: bool
) -> None:
    points = library_models.outline(box(size, base=5))
    for move in library_models.MOVES:
        assert library_models.frame(points, move, portrait)[0] > 2


def test_a_model_that_cannot_be_used_leaves_the_picture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    package(tmp_path, b"glTF but broken", ["S1"])
    document, files = shown(tmp_path, ["model"])
    assert document["schema_version"] == 1 and document["scenes"][0]["images"]
    assert "keeps its picture" in capsys.readouterr().out
    unpacked(tmp_path, document, files)


def test_a_long_video_shows_a_limited_amount_of_3d(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Drawing 3D is slow without a GPU: a render that runs out of time would hold the Video."""
    monkeypatch.setattr(library_models, "MAX_MODEL_WORDS", len(NARRATION.split()))
    package(tmp_path, box((1, 3, 1)), ["S1", "S2"])
    reported: list[Any] = []
    show = library_models.show
    monkeypatch.setattr(library_models, "show", lambda *args: reported.extend(show(*args)))
    document, files = shown(tmp_path, ["model", "model"])
    assert [(r["scene_id"], r["shown"], r["reason"]) for r in reported] == [
        ("S1", True, None),
        ("S2", False, "models.share_reached"),
    ]
    assert ["models" in s["shots"][0] for s in document["scenes"]] == [True, False]
    assert "S2: keeps its picture" in capsys.readouterr().out
    unpacked(tmp_path, document, files)


def test_the_cartoon_styles_show_no_model(tmp_path: Path) -> None:
    package(tmp_path, box((1, 1, 1)), ["S1"], style="cartoon-2d")
    assert shown(tmp_path, ["model"])[0]["schema_version"] == 1


def test_the_worker_shows_the_picture_when_the_model_is_broken(tmp_path: Path) -> None:
    package(tmp_path, box((1, 3, 1)), ["S1"])
    document, files = shown(tmp_path, ["model"])
    name = next(name for name in files if name.startswith("models/"))
    files[name] = base64.b64encode(files[name])
    (shot,) = unpacked(tmp_path, document, files)["scenes"][0]["shots"]
    assert shot["image"] and "models" not in shot and "template" not in shot


def test_a_render_scene_shows_the_still_and_a_drawing_takes_its_own_scene(tmp_path: Path) -> None:
    package(tmp_path, box((1, 2, 1)), ["S1", "S2"])
    still, drawing = picture(), picture()[:-12] + picture()[-12:]
    (tmp_path / ".studio/renders").mkdir()
    (tmp_path / ".studio/renders/scope.png").write_bytes(still)
    assert studio_client.safe_target(tmp_path, ".studio/renders/scope.png")  # the runner takes it
    folder = tmp_path / ".studio/visual-assets/vector-s3"
    folder.mkdir()
    (folder / "d.png").write_bytes(drawing)
    bindings = json.loads((tmp_path / ".studio/visual-bindings.json").read_text())["bindings"]
    digest = hashlib.sha256(drawing).hexdigest()
    bindings.append(
        {
            "requirement_key": "vector-s3", "format": "png", "scene_ids": ["S3"],
            "files": [{"path": "d.png", "sha256": digest, "bytes": len(drawing)}],
        }
    )  # fmt: skip
    (tmp_path / ".studio/visual-bindings.json").write_text(json.dumps({"bindings": bindings}))
    video = tmp_path / "videos/v"
    video.mkdir(parents=True)
    kinds = ["render", "model", "vector", "vector"]
    scenes = [
        {"id": f"S{n + 1}", "narration": NARRATION, "visual": {"type": kind}}
        for n, kind in enumerate(kinds)
    ]
    (video / "scenes.json").write_text(json.dumps({"width": 1080, "scenes": scenes}))
    studio_package.engine_pictures(tmp_path, "v")
    made = json.loads((video / "scenes.json").read_text())["scenes"]
    assert [s.get("assets") for s in made] == [["AST-ENGINE-S1"], None, ["AST-ENGINE-S3"], None]
    assert made[3]["visual"]["type"] == "ai_image"  # no drawing came, so a picture is asked for
    assert (video / "assets/engine-s3.png").read_bytes() == drawing
    # The still is the picture of S1; only S2 turns the model.
    assert list(library_models.wanted(tmp_path, made)) == ["S2"]
