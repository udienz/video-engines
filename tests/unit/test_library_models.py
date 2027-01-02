"""Registered GLB models in the scenes of a Studio Video, from the package to the render worker."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import struct
import sys
import threading
import zipfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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


def box(size: tuple[float, float, float], base: float = 0.0, rise: float = 0.0) -> bytes:
    """A GLB box spanning ``size`` at height ``base``; its clip lifts it by ``rise`` and back."""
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
    if rise:
        at = len(points)
        points += struct.pack("<3f", 0, 1, 2) + struct.pack("<9f", 0, 0, 0, 0, rise, 0, 0, 0, 0)
        document["buffers"] = [{"byteLength": len(points)}]
        document["bufferViews"] += [{"buffer": 0, "byteOffset": at, "byteLength": 48}]
        document["accessors"] += [
            {"bufferView": 1, "componentType": 5126, "count": 3, "type": "SCALAR"},
            {
                "bufferView": 1, "byteOffset": 12, "componentType": 5126, "count": 3,
                "type": "VEC3",
            },
        ]  # fmt: skip
        track = {"sampler": 0, "target": {"node": 0, "path": "translation"}}
        document["animations"] = [{"channels": [track], "samplers": [{"input": 1, "output": 2}]}]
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


SPIN = {
    "moves": "ring", "action": "spins slowly about its axis", "from": "still", "to": "turning",
    "purpose": "Show the ring from every side.", "cue": "Membuat benda kecil",
}  # fmt: skip
FAST_SPIN = {
    **SPIN, "moves": "ring again", "action": "berputar cepat", "cue": "terlihat jelas", "rpm": -2.0,
}  # fmt: skip


def spinning(
    root: Path, beats: list[dict[str, Any]], moving: list[dict[str, Any]] | None = None
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """The document and files of one scene that asks its still model to move as ``beats`` say."""
    scenes = {
        "scenes": [
            {"id": "S1", "narration": NARRATION, "visual": {"type": "model", "choreography": beats}}
        ]
    }
    document: dict[str, Any] = {
        "schema_version": 1, "title": "Cincin", "fps": 30, "width": 1080, "height": 1920,
        "scenes": [{"id": "S1", "narration": NARRATION, "images": ["assets/a.png"]}],
    }  # fmt: skip
    files = {"assets/a.png": picture()}
    library_models.show(root, scenes, document, files, moving)
    return document, files


@pytest.mark.parametrize(("size", "axis"), [((0.2, 3, 3), "x"), ((1, 3, 1), "y")])
def test_a_still_model_turns_about_its_thinnest_axis_with_a_fixed_camera(
    tmp_path: Path, size: tuple[float, float, float], axis: str
) -> None:
    package(tmp_path, box(size), ["S1"])
    moving: list[dict[str, Any]] = []
    document, files = spinning(tmp_path, [SPIN], moving)
    assert moving == [{"scene_id": "S1", "shown": True, "reason": None}]
    (shot,) = document["scenes"][0]["shots"]
    camera = shot["params"]["camera"]
    assert camera["move"] == "static" and "to" not in camera
    assert set(camera["from"]) == {"pos", "target", "fov"}
    pos = camera["from"]["pos"]
    if axis == "x":
        # Seen from the front the ring would turn edge-on: the camera looks along its axis.
        assert abs(pos[0]) > 4 * abs(pos[2])
        assert library_models.MOVES[0]["to"]["angle"] == pytest.approx(0.08)
    else:
        # A model that turns upright keeps the front view.
        assert pos[2] > abs(pos[0])
    (motion,) = shot["params"]["motions"]
    assert motion["type"] == "spin" and motion["target"] == "model"
    assert motion["axis"] == axis
    assert motion["turns_per_s"] == pytest.approx(5.6 / 60)
    assert motion["words"] == [3, 9]
    unpacked(tmp_path, document, files)


def test_each_rotation_beat_sets_its_own_speed_or_keeps_the_server_default(
    tmp_path: Path,
) -> None:
    package(tmp_path, box((0.2, 3, 3)), ["S1"])
    task = json.loads((tmp_path / ".studio/task.json").read_text())
    task["spin_rpm"] = 12.0
    (tmp_path / ".studio/task.json").write_text(json.dumps(task))
    document, files = spinning(tmp_path, [SPIN, FAST_SPIN])
    (shot,) = document["scenes"][0]["shots"]
    first, second = shot["params"]["motions"]
    assert (first["words"], first["turns_per_s"]) == ([3, 6], pytest.approx(12.0 / 60))
    assert (second["words"], second["turns_per_s"]) == ([6, 9], pytest.approx(-2.0 / 60))
    unpacked(tmp_path, document, files)


def test_a_still_model_that_asks_for_more_than_a_rigid_turn_is_not_moved(tmp_path: Path) -> None:
    other = {**SPIN, "moves": "ring", "action": "melompat", "cue": "terlihat jelas"}
    package(tmp_path, box((0.2, 3, 3)), ["S1"])
    document, files = spinning(tmp_path, [SPIN, other])
    (shot,) = document["scenes"][0]["shots"]
    assert shot["params"]["motions"] == []
    assert shot["params"]["camera"]["move"] == "orbit"
    unpacked(tmp_path, document, files)


def test_a_model_with_its_own_clip_keeps_its_clip_and_is_not_turned(tmp_path: Path) -> None:
    package(tmp_path, box((1, 3, 1), rise=2), ["S1"])
    document, files = spinning(tmp_path, [SPIN])
    (shot,) = document["scenes"][0]["shots"]
    assert shot["params"]["camera"]["move"] == "orbit"
    (motion,) = shot["params"]["motions"]
    assert motion["type"] == "clip" and motion["words"] == [3, 9]
    unpacked(tmp_path, document, files)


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
    # The camera closes in from far away and barely swings, so the model never seems to turn.
    for move in library_models.MOVES:
        assert move["from"]["dist"] > 1.5 * move["to"]["dist"]
        assert abs(move["to"]["angle"] - move["from"]["angle"]) < 0.3
    assert library_models._is_flat(points) == (size[1] < 0.35 * max(size[0], size[2]))


def test_a_part_that_moves_out_of_the_model_stays_in_the_frame() -> None:
    """The handle of a pump left the frame, which was made for the pump at rest."""
    rest, moving = (library_models.outline(box((1, 3, 1), rise=rise)) for rise in (0, 2))
    span = math.dist((0, 0, 0), (1, 3, 1))
    assert max(p[1] for p in moving) - max(p[1] for p in rest) == pytest.approx(2 / span)
    assert min(p[1] for p in moving) == pytest.approx(min(p[1] for p in rest))
    move = library_models.MOVES[0]
    size, _ = library_models.frame(rest, move, False)
    assert library_models.frame(moving, move, False)[0] < 0.75 * size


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
    # A shown scene names the bindings it rendered, so Studio can tell two needs of one scene apart.
    assert reported[0]["requirement_keys"] == ["scope"] and "requirement_keys" not in reported[1]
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


VIDEO = "batu-kekar_id_short_std"


def studio_video(root: Path, kinds: list[str], pictured: set[str], model_scenes: list[str]) -> Path:
    """The files a package task materializes for a Video, ready for ``studio_package.build``."""
    ids = [f"S{n + 1}" for n in range(len(kinds))]
    package(root, box((1, 3, 1)), model_scenes)
    folder = root / "videos" / VIDEO
    (folder / "assets").mkdir(parents=True)
    scenes = [
        {
            "id": scene_id, "narration": NARRATION, "screen_text": "KEKAR",
            "visual": {"type": kind, "picture": f"Gambar adegan {scene_id}."},
            **({"assets": [f"AST-{scene_id}"]} if scene_id in pictured else {}),
        }
        for scene_id, kind in zip(ids, kinds, strict=True)
    ]  # fmt: skip
    data = picture()
    rows = "".join(
        f"| AST-{i} | `p.png` | {len(data)} | `{hashlib.sha256(data).hexdigest()}` | uji |\n"
        for i in sorted(pictured)
    )
    (folder / "assets/p.png").write_bytes(data)
    (folder / "assets/ASSET-MANIFEST.md").write_text(
        "| Ref | File | Bytes | SHA-256 | Kredit |\n|---|---|---|---|---|\n" + rows
    )
    (folder / "scenes.json").write_text(
        json.dumps(
            {
                "title": "Batu", "language": "id-ID", "width": 1080, "height": 1920, "fps": 30,
                "handoff_id": VIDEO, "deliverable_id": "DEL-1", "scenes": scenes,
                "publish": {
                    "description": "Uji.", "tags": ["uji"], "license": "standard", "embeddable": True,
                    "public_stats_viewable": True, "contains_synthetic_media": True,
                },
            }
        )
    )  # fmt: skip
    (folder / "storyboard.md").write_text(
        "".join(f"| {i} | Batu berkekar. | KEKAR |\n" for i in ids)
    )

    def front(**fields: str) -> str:
        return "---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + "---\n"

    common = {"brand_id": "science", "language": "id-ID", "revision": "1.0", "status": "DRAFT"}
    said = "".join(f"| {i} | “{NARRATION}” |\n" for i in ids)
    documents = {
        "families/batu/FAMILY.md": front(
            family_id="fam_" + "0" * 26, family_slug="batu", title="Batu", topic_id="TOP-1"
        ),
        "topics/TOP-1-batu.md": front(
            id="TOP-1", revision='"1.0"', status="ACTIVE", title="Batu", brand_id="science",
            taxonomy="\n  primary_domain: SCI.PHYSICS\n  themes: [THEME.FORCES]\n  editorial_lenses: [LENS.EXPLAINER]",
        ),
        f"videos/{VIDEO}/VIDEO.md": front(
            video_id=VIDEO, family_id="fam_" + "0" * 26, language="id-ID", format="short",
            edition="std", video_revision="1", status="DRAFT",
        ),
        f"videos/{VIDEO}/deliverable.md": front(
            deliverable_id="DEL-1", title="Batu", topic_id="TOP-1", format="short", **common
        ) + said,
        f"videos/{VIDEO}/handoff.md": front(
            handoff_id=VIDEO, deliverable_id="DEL-1", topic_id="TOP-1",
            target_platforms="[youtube]", handoff_decision="AUTO_ACCEPT", **common
        ),
        f"videos/{VIDEO}/handoffs/reviews/{VIDEO}-r1.0.md": (
            f"- **Decision ID:** QA-{VIDEO}-r1.0\n- **Tanggal:** 2026-12-27\n- **QA:** PASS\n"
        ),
    }  # fmt: skip
    for name, body in documents.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(body)
    return folder


@pytest.fixture
def spent_provider(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[list[str]]:
    """An image provider on localhost that answers 402 to every picture."""
    asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            asked.append(self.path)
            self.send_response(402)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    key = tmp_path / "image-key"
    key.write_text("secret")
    monkeypatch.setenv("VE_IMAGE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("VE_IMAGE_MODEL", "image")
    monkeypatch.setenv("VE_IMAGE_KEY_FILE", str(key))
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield asked
    server.shutdown()


@pytest.mark.parametrize(
    ("kinds", "pictured", "models", "refused"),
    [
        pytest.param(["ai_image", "ai_image"], {"S1", "S2"}, [], None, id="images only"),
        pytest.param(["model", "model"], set(), ["S1", "S2"], None, id="models only"),
        pytest.param(["model", "ai_image"], {"S2"}, ["S1"], None, id="mixed"),
        pytest.param(["model", "ai_image"], set(), ["S1"], "S2", id="mixed, provider out"),
    ],
)
def test_each_scene_needs_its_own_visual(
    tmp_path: Path,
    spent_provider: list[str],
    kinds: list[str],
    pictured: set[str],
    models: list[str],
    refused: str | None,
) -> None:
    folder = studio_video(tmp_path, kinds, pictured, models)
    if refused:
        with pytest.raises(studio_package.build_bundle.BundleError) as error:
            studio_package.build(tmp_path, VIDEO)
        assert f"no visual for {refused}: primary: " in str(error.value)
        assert "HTTP 402" in str(error.value) and "S1:" not in str(error.value)
    else:
        assert studio_package.build(tmp_path, VIDEO)["outcome"] == "AUTO_ACCEPT"
        with zipfile.ZipFile(folder / "package/render-bundle.zip") as bundle:
            scenes = json.loads(bundle.read("bundle.json"))["scenes"]
        shown_models = [
            f"S{n + 1}"
            for n, scene in enumerate(scenes)
            if any("models" in shot for shot in scene.get("shots", []))
        ]
        assert shown_models == models
    # Only the scenes without a picture reach the provider, and it is asked once.
    assert len(spent_provider) == (0 if len(pictured) == len(kinds) else 1)


def test_an_approved_picture_of_the_scene_is_used_and_a_hidden_model_is_explained(
    tmp_path: Path,
) -> None:
    folder = studio_video(tmp_path, ["ai_image", "model"], set(), ["S2"])
    # S1 has a drawing Asset Studio approved for it; S2 a model no renderer can read.
    drawing, broken = picture(), b"glTF but broken"
    bindings = json.loads((tmp_path / ".studio/visual-bindings.json").read_text())["bindings"]
    bindings[0]["sha256"] = bindings[0]["files"][0]["sha256"] = hashlib.sha256(broken).hexdigest()
    (tmp_path / ".studio/visual-assets/scope/scope.glb").write_bytes(broken)
    (tmp_path / ".studio/visual-assets/art").mkdir()
    (tmp_path / ".studio/visual-assets/art/a.png").write_bytes(drawing)
    bindings.append(
        {
            "requirement_key": "art", "format": "png", "scene_ids": ["S1"],
            "files": [{"path": "a.png", "sha256": hashlib.sha256(drawing).hexdigest()}],
        }
    )  # fmt: skip
    (tmp_path / ".studio/visual-bindings.json").write_text(json.dumps({"bindings": bindings}))
    gates = studio_package.build(tmp_path, VIDEO)
    scenes = json.loads((folder / "scenes.json").read_text())["scenes"]
    assert scenes[0]["assets"] == ["AST-BOUND-S1"] and "assets" not in scenes[1]
    assert gates["outcome"] == "HOLD"
    (reason,) = [g["reason"] for g in gates["gates"] if g["result"] == "HOLD"]
    assert reason.startswith("S2: no picture, and its 3D model is not shown (models.unreadable)")
