"""The render bundle is untrusted input: validation and narration timing, without Node or a voice."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import wave
import zipfile
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from ve_contracts.narration import text_sha256
from ve_worker_render import audio_archive
from ve_worker_render import bundle as render


def bundle(tmp_path: Path, **changes: Any) -> Path:
    document: dict[str, Any] = {
        "schema_version": 1,
        "title": "Demo",
        "fps": 25,
        "width": 1080,
        "height": 1920,
        "scenes": [{"narration": "Halo.", "screen_text": "Halo", "images": ["assets/../a.svg"]}],
    }
    document.update(changes)
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
        archive.writestr("assets/../a.svg", "<svg/>")
    return path


def narration_zip(
    path: Path,
    texts: list[str],
    *,
    seconds: float = 1.0,
    spoken: list[float] | None = None,
    rate: int = 8000,
) -> Path:
    """An ``audio.narration`` archive of silent scenes, one per text (the stand-in for F5)."""
    scenes = []
    for index, text in enumerate(texts):
        wav = path.parent / f"{path.stem}-scene{index}.wav"
        with wave.open(str(wav), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(b"\0\0" * round(rate * seconds))
        scenes.append(
            {
                "id": f"S{index}",
                "wav": wav,
                "text_sha256": text_sha256(text),
                "sentence_seconds": spoken,
            }
        )
    audio_archive.write_archive(
        path, {"engine": "f5", "model": "test", "nfe": 8, "reuse_key": "k"}, scenes
    )
    return path


def apply(
    props: dict[str, Any],
    tmp_path: Path,
    *,
    seconds: float = 1.0,
    spoken: list[float] | None = None,
) -> float:
    """Give ``props`` its audio from a narration of silent scenes of ``seconds`` each."""
    texts = [scene["narration"] for scene in props["scenes"]]
    archive = narration_zip(tmp_path / "narration.zip", texts, seconds=seconds, spoken=spoken)
    total, _ = render.apply_narration(props, tmp_path, archive)
    return total


def test_images_are_written_under_generated_names_only(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(bundle(tmp_path), public)
    assert props["scenes"][0]["images"] == ["image0.svg"]
    assert [p.name for p in public.iterdir()] == ["image0.svg"]
    assert not (tmp_path / "a.svg").exists()


@pytest.mark.parametrize(
    ("seconds", "words", "outside"),
    [(3.0, [[0, 2], [2, 8]], "shorter"), (25.0, [[0, 8]], "longer")],
)
def test_a_3d_shot_outside_the_template_range_is_still_rendered(
    tmp_path: Path, seconds: float, words: list[list[int]], outside: str
) -> None:
    """min_ms and max_ms of a 3D template are advice; the narration decides the shot length."""
    shots = [
        {
            "id": f"shot{index}",
            "words": span,
            "transition_in": {"type": "cut", "duration_ms": 0},
            "template": "solar_system@1" if index == 0 else "phyllotaxis@1",
        }
        for index, span in enumerate(words)
    ]
    source = bundle(
        tmp_path,
        schema_version=6,
        renderer="remotion",
        scenes=[
            {
                "narration": "satu dua tiga empat lima enam tujuh delapan",
                "screen_text": "Tata surya",
                "shots": shots,
            }
        ],
    )
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(source, public)
    apply(props, tmp_path, seconds=seconds, spoken=[seconds])
    manifest = json.loads(
        (render.THREE_TEMPLATES_DIR / "solar_system" / "template.json").read_text()
    )
    shot = props["scenes"][0]["shots"][0]
    duration_ms = shot["frames"] * 1000 / props["fps"]
    if outside == "shorter":
        assert duration_ms < manifest["min_ms"]
    else:
        assert duration_ms > manifest["max_ms"]


def test_version_6_validates_and_places_a_production_3d_shot(tmp_path: Path) -> None:
    source = bundle(
        tmp_path,
        schema_version=6,
        renderer="remotion",
        scenes=[
            {
                "narration": NARRATION,
                "screen_text": "Fibonacci spiral",
                "shots": [
                    {
                        "id": "phyllotaxis",
                        "words": [0, 7],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "template": "phyllotaxis@1",
                        "params": {"count": 80, "angle_deg": 137.5},
                    }
                ],
            }
        ],
    )
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(source, public)
    assert props["scenes"][0]["shots"][0]["template"] == "phyllotaxis@1"
    source2 = bundle(
        tmp_path,
        schema_version=6,
        scenes=[
            {
                "narration": "Original narration",
                "screen_text": "Follow the pictures",
                "images": ["assets/../a.svg", "assets/../a.svg"],
            },
        ],
    )
    assert render.unpack(source2, public)["scenes"][0]["images"] == ["image0.svg", "image0.svg"]
    assert props["scenes"][0]["shots"][0]["params"] == {
        "count": 80,
        "angle_deg": 137.5,
    }
    # Every shipped manifest must resolve in both adapters and reject invalid controls.
    root = render.THREE_TEMPLATES_DIR
    local = root.parents[3] / "local/remotion/src/three/templates"
    for path in root.glob("*/template.json"):
        assert path.read_bytes() == (local / path.parent.name / path.name).read_bytes()
        manifest = json.loads(path.read_bytes())
        name = manifest["id"]
        assert f"/{name}/template.json" in (root.parent / "registry.ts").read_text()
        if name == "compose":
            spec = {"template": "compose@1", "params": _compose_fixture("s2")}
            render._three_shot(spec, {}, {"type": "cut", "duration_ms": 0})
            continue
        spec = {"template": f"{name}@1"}
        count = {"scale_comparison": 2, "model_showcase": 1}.get(name, 0)
        if count:
            spec["models"] = ["a" * 64] * count
        cut = {"type": "cut", "duration_ms": 0}
        render._three_shot(spec, {}, cut)
        params = {
            key: rule["enum"][-1] if "enum" in rule else rule["max"]
            for key, rule in manifest["params"].items()
        }
        render._three_shot({**spec, "params": params}, {}, cut)
        with pytest.raises(render.BundleError, match="invalid parameter"):
            render._three_shot({**spec, "params": dict.fromkeys(params, None)}, {}, cut)
    apply(props, tmp_path, seconds=2.0, spoken=[1.0, 1.0])
    assert props["scenes"][0]["shots"][0]["frames"] == 65


def _compose_fixture(name: str) -> dict[str, Any]:
    path = Path(__file__).parents[1] / f"contract/fixtures/compose-scene/valid/{name}.json"
    result: dict[str, Any] = json.loads(path.read_text())
    return result


@pytest.mark.parametrize(
    ("version", "size", "fixture"),
    [(5, (1080, 1920), "flat"), (5, (1920, 1080), "layered"), (6, (1920, 1080), "s2")],
)
def test_compose_bundle(tmp_path: Path, version: int, size: tuple[int, int], fixture: str) -> None:
    source = bundle(
        tmp_path,
        schema_version=version,
        renderer="remotion",
        fps=30,
        width=size[0],
        height=size[1],
        scenes=[
            {
                "narration": "A scene.",
                "shots": [
                    {
                        "id": "s1",
                        "template": "compose@1",
                        "words": [0, 2],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "params": _compose_fixture(fixture),
                    }
                ],
            }
        ],
    )
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(source, public, animation_worker=version == 5)
    apply(props, tmp_path, seconds=2.0, spoken=[2.0])
    shot = props["scenes"][0]["shots"][0]
    assert shot["id"] == "s1"
    assert shot["params"]["projection"] == _compose_fixture(fixture)["projection"]
    assert (props["width"], props["height"]) == size


@pytest.mark.parametrize("schema_version", [5, 6])
def test_compose2_bundle_carries_verified_images_and_their_hashes(
    tmp_path: Path, schema_version: int
) -> None:
    """A compose@2 shot names images by content address; the bundle extracts and verifies them."""
    scene, images = _compose2_scene("flat-sprite")
    hashes = sorted(images)
    source = bundle(
        tmp_path,
        schema_version=schema_version,
        renderer="remotion",
        fps=30,
        scenes=[
            {
                "narration": "Kloroplas dan mitokondria.",
                "shots": [
                    {
                        "id": "s1",
                        "template": "compose@2",
                        "words": [0, 3],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "assets": hashes,
                        "params": scene,
                    }
                ],
            }
        ],
    )
    with zipfile.ZipFile(source, "a") as archive:
        for digest, data in images.items():
            archive.writestr(f"assets/{digest}.png", data)
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(source, public, animation_worker=schema_version == 5)
    shot = props["scenes"][0]["shots"][0]
    assert shot["template"] == "compose@2"
    # compose@2 is drawn by the production composition even in the animation profile.
    assert props["animation"] is False
    assert shot["assets"] == {digest: f"assets/{digest}.png" for digest in hashes}
    for digest, data in images.items():
        assert (public / f"assets/{digest}.png").read_bytes() == data
    assert shot["params"]["objects"][0]["kind"] == "sprite"
    # An image over the limit is named as such, not reported as absent.
    large = tmp_path / "large.zip"
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(large, "w", zipfile.ZIP_DEFLATED) as new:
        for name in old.namelist():
            grown = bytes(render.MAX_FILE_BYTES + 1) if name.startswith("assets/") else b""
            new.writestr(name, grown or old.read(name))
    with pytest.raises(render.BundleError, match=r"'assets/.*is larger than"):
        render.unpack(large, tmp_path / "public", animation_worker=schema_version == 5)


def test_a_multi_scene_compose2_story_keeps_one_template_and_is_drawn_by_production(
    tmp_path: Path,
) -> None:
    """Two compose@2 scenes are a story of frozen visuals, not a mix of templates."""
    scenes = []
    images: dict[str, bytes] = {}
    for index in range(2):
        scene, wanted = _compose2_scene("flat-sprite")
        images |= wanted
        scenes.append(
            {
                "narration": f"Adegan {index}.",
                "shots": [
                    {
                        "id": f"s{index}",
                        "template": "compose@2",
                        "words": [0, 2],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "assets": sorted(wanted),
                        "params": scene,
                    }
                ],
            }
        )
    source = bundle(tmp_path, schema_version=5, renderer="remotion", fps=30, scenes=scenes)
    with zipfile.ZipFile(source, "a") as archive:
        for digest, data in images.items():
            archive.writestr(f"assets/{digest}.png", data)
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(source, public, animation_worker=True)
    assert [scene["shots"][0]["template"] for scene in props["scenes"]] == [
        "compose@2",
        "compose@2",
    ]
    assert props["animation"] is False


@pytest.mark.parametrize(
    "change",
    [
        {"assets": ["b" * 64, "f" * 64]},  # hashes the scene does not name
        {"params": {"projection": "flat"}},  # no objects
    ],
)
def test_compose2_refuses_a_shot_that_does_not_match_its_images(
    tmp_path: Path, change: dict[str, Any]
) -> None:
    scene, images = _compose2_scene("flat-sprite")
    shot = {
        "id": "s1",
        "template": "compose@2",
        "words": [0, 2],
        "transition_in": {"type": "cut", "duration_ms": 0},
        "assets": sorted(images),
        "params": scene,
        **change,
    }
    source = bundle(
        tmp_path,
        schema_version=6,
        renderer="remotion",
        scenes=[{"narration": "Kloroplas.", "shots": [shot]}],
    )
    with zipfile.ZipFile(source, "a") as archive:
        for digest, data in images.items():
            archive.writestr(f"assets/{digest}.png", data)
    public = tmp_path / "public"
    public.mkdir()
    with pytest.raises(render.BundleError):
        render.unpack(source, public)


def test_a_compose2_asset_that_lies_about_its_hash_is_refused(tmp_path: Path) -> None:
    """The bundle is untrusted: bytes that do not hash to their name never reach the renderer."""
    scene, images = _compose2_scene("flat-sprite")
    source = bundle(
        tmp_path,
        schema_version=6,
        renderer="remotion",
        scenes=[
            {
                "narration": "Kloroplas.",
                "shots": [
                    {
                        "id": "s1",
                        "template": "compose@2",
                        "words": [0, 2],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "assets": sorted(images),
                        "params": scene,
                    }
                ],
            }
        ],
    )
    with zipfile.ZipFile(source, "a") as archive:
        for digest in images:
            archive.writestr(f"assets/{digest}.png", b"not the image")
    public = tmp_path / "public"
    public.mkdir()
    with pytest.raises(render.BundleError, match=r"asset\.integrity"):
        render.unpack(source, public)


def test_a_compose2_image_missing_from_the_bundle_is_named(tmp_path: Path) -> None:
    scene, images = _compose2_scene("flat-sprite")
    source = bundle(
        tmp_path,
        schema_version=6,
        renderer="remotion",
        scenes=[
            {
                "narration": "Kloroplas.",
                "shots": [
                    {
                        "id": "s1",
                        "template": "compose@2",
                        "words": [0, 2],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "assets": sorted(images),
                        "params": scene,
                    }
                ],
            }
        ],
    )
    public = tmp_path / "public"
    public.mkdir()
    with pytest.raises(render.BundleError, match=r"asset\.missing"):
        render.unpack(source, public)


def _compose_fixture2(name: str) -> dict[str, Any]:
    path = Path(__file__).parents[1] / f"contract/fixtures/compose-scene-v2/valid/{name}.json"
    result: dict[str, Any] = json.loads(path.read_text())
    return result


PNG_ONE = b"\x89PNG\r\n\x1a\nfirst image bytes"
PNG_TWO = b"\x89PNG\r\n\x1a\nsecond image bytes"


def _compose2_scene(name: str) -> tuple[dict[str, Any], dict[str, bytes]]:
    """A shared compose@2 fixture whose image hashes are the real ones, so the bundle can verify."""
    scene = _compose_fixture2(name)
    images = {
        hashlib.sha256(PNG_ONE).hexdigest(): PNG_ONE,
        hashlib.sha256(PNG_TWO).hexdigest(): PNG_TWO,
    }
    sprites = [obj for obj in scene["objects"] if obj["kind"] == "sprite"]
    for obj, digest in zip(sprites, sorted(images), strict=True):
        obj["asset"] = digest
    return scene, images


@pytest.mark.parametrize(
    "changes",
    [
        {"template": "unknown@1"},
        {"template": "../orbit_object@1"},
        {"template": "model_showcase@1"},
        {"template": "model_showcase@1", "models": ["https://example.org/model.glb"]},
        {"template": "model_showcase@1", "models": ["f" * 64]},
        {"template": "orbit_object@1", "models": ["f" * 64]},
        {"template": "orbit_object@1", "params": {"turns": 5}},
        {"template": "orbit_object@1", "params": {"shape": "unknown"}},
        {"template": "orbit_object@1", "area": "window"},
        {"template": "orbit_object@1", "camera": {"move": "orbit", "from": {"dist": float("inf")}}},
        {"template": "orbit_object@1", "seed": True},
    ],
)
def test_version_6_refuses_invalid_3d_shots(tmp_path: Path, changes: dict[str, Any]) -> None:
    shot = {
        "id": "3d",
        "words": [0, 7],
        "transition_in": {"type": "cut", "duration_ms": 0},
        "template": "orbit_object@1",
    } | changes
    with pytest.raises(render.BundleError):
        render.unpack(
            bundle(
                tmp_path,
                schema_version=6,
                scenes=[{"narration": NARRATION, "shots": [shot]}],
            ),
            tmp_path,
        )


@pytest.mark.parametrize("move", ["dolly", "fly", "static"])
def test_a_non_orbit_shot_accepts_the_orbit_camera_vocabulary(move: str) -> None:
    """angle/dist/height, orbit's own vocabulary, is also valid for dolly, fly, and static.

    Refusing it (the behavior before this fix) silently discarded camera motion the Studio
    develop step had written, instead of rendering it: converted to the pos the renderer reads
    (workers/render/local/remotion/src/three/common/camera.ts), with the same spherical formula
    the orbit camera itself uses.
    """
    item: dict[str, Any] = {}
    shot = {
        "id": "3d",
        "template": "orbit_object@1",
        "camera": {"move": move, "from": {"angle": 0.0, "dist": 10.0, "height": 2.0}},
    }
    render._three_shot(shot, item, {"type": "cut", "duration_ms": 0})
    assert item["camera"]["from"]["pos"] == pytest.approx([0.0, 2.0, 10.0])


def test_an_orbit_shot_still_rejects_an_unknown_camera_field() -> None:
    item: dict[str, Any] = {}
    shot = {
        "id": "3d",
        "template": "orbit_object@1",
        "camera": {"move": "orbit", "from": {"bearing": 1.0}},
    }
    with pytest.raises(render.BundleError, match="camera is invalid"):
        render._three_shot(shot, item, {"type": "cut", "duration_ms": 0})


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 4},
        {"fps": 500},
        {"scenes": []},
        {"scenes": [{"narration": "", "screen_text": "x", "images": ["assets/../a.svg"]}]},
        {"scenes": [{"narration": "x", "screen_text": "x", "images": ["missing.svg"]}]},
        {"scenes": [{"narration": "x", "screen_text": "x", "images": ["bundle.json"]}]},
    ],
)
def test_a_bad_bundle_is_refused(tmp_path: Path, changes: dict[str, Any]) -> None:
    with pytest.raises(render.BundleError):
        render.unpack(bundle(tmp_path, **changes), tmp_path)


IMAGE = "assets/../a.svg"  # the file that `bundle` puts in the zip


def scene(**changes: Any) -> dict[str, Any]:
    return {"narration": "x", "screen_text": "x", "images": [IMAGE]} | changes


@pytest.mark.parametrize(
    "changes",
    [
        {"width": 1920, "height": 1080},
        {"width": 2560, "height": 1440},
        {"fps": 24},
        {"fps": 30},
        {"title": "x" * render.MAX_TEXT},
        {"scenes": [scene() for _ in range(render.MAX_SCENES)]},
        {"scenes": [scene(images=[IMAGE] * render.MAX_IMAGES)]},
        {"scenes": [scene(narration="x" * render.MAX_TEXT, screen_text="x" * render.MAX_TEXT)]},
        {"scenes": [scene(images=[IMAGE, IMAGE])], "handoff_id": "PH-1", "revision": "1.0"},
    ],
)
def test_the_limits_of_contract_version_1_are_accepted(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(bundle(tmp_path, **({"scenes": [scene()]} | changes)), public)
    assert props["scenes"]
    assert render.duration_limit() == 600


@pytest.mark.parametrize(
    "changes",
    [
        {"width": 3840, "height": 2160},
        {"width": 1920, "height": 1200},
        {"width": 1936, "height": 1089},
        {"width": 0, "height": 0},
        {"fps": 60},
        {"title": ""},
        {"title": "x" * (render.MAX_TEXT + 1)},
        {"scenes": [scene() for _ in range(render.MAX_SCENES + 1)]},
        {"scenes": [scene(images=[])]},
        {"scenes": [scene(images=[IMAGE] * (render.MAX_IMAGES + 1))]},
        {"scenes": [scene(narration="x" * (render.MAX_TEXT + 1))]},
        {"scenes": [scene(screen_text=" ")]},
        {"scenes": [scene(images=["a.gif"])]},
        {"scenes": "not a list"},
    ],
)
def test_what_contract_version_1_refuses_is_refused(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    with pytest.raises(render.BundleError):
        render.unpack(bundle(tmp_path, **({"scenes": [scene()]} | changes)), tmp_path)


def test_a_file_over_the_size_limit_is_refused(tmp_path: Path) -> None:
    big = tmp_path / "big.zip"
    with zipfile.ZipFile(big, "w") as archive:
        archive.writestr("bundle.json", "x" * (render.MAX_FILE_BYTES + 1))
    with pytest.raises(render.BundleError, match="larger"):
        render.unpack(big, tmp_path)


def test_something_that_is_not_a_zip_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "bundle.zip"
    path.write_text("not a zip")
    with pytest.raises(render.BundleError, match="not a render bundle"):
        render.unpack(path, tmp_path)


def test_a_path_outside_the_folder_is_never_written_to(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "bundle.json",
            json.dumps(
                {
                    "schema_version": 1,
                    "title": "t",
                    "fps": 25,
                    "width": 1080,
                    "height": 1920,
                    "scenes": [scene(images=["../escape.svg"])],
                }
            ),
        )
        archive.writestr("../escape.svg", "<svg/>")
    props = render.unpack(path, public)
    assert props["scenes"][0]["images"] == ["image0.svg"]
    assert not (tmp_path / "escape.svg").exists()
    assert [p.name for p in public.iterdir()] == ["image0.svg"]


def test_the_voice_sets_the_length_of_each_scene(tmp_path: Path) -> None:
    props = {"fps": 25, "scenes": [{"id": "scene0", "narration": "x"}]}
    assert apply(props, tmp_path, seconds=2.0) == pytest.approx(65 / 25)
    assert props["scenes"][0]["frames"] == 65


def test_audio_spoken_from_other_text_is_refused(tmp_path: Path) -> None:
    archive = narration_zip(tmp_path / "narration.zip", ["Teks lain."])
    props = {"fps": 25, "scenes": [{"id": "scene0", "narration": "Teks ini."}]}
    with pytest.raises(audio_archive.NarrationMismatchError):
        render.apply_narration(props, tmp_path, archive)


def test_a_narration_with_another_number_of_scenes_is_refused(tmp_path: Path) -> None:
    archive = narration_zip(tmp_path / "narration.zip", ["a", "b"])
    props = {"fps": 25, "scenes": [{"id": "scene0", "narration": "a"}]}
    with pytest.raises(audio_archive.NarrationMismatchError):
        render.apply_narration(props, tmp_path, archive)


def test_a_narration_is_split_into_the_sentences_the_voice_speaks() -> None:
    assert render.sentences("Satu. Dua koma 3,5 sampai 5,2. Tiga?") == [
        "Satu.",
        "Dua koma 3,5 sampai 5,2.",
        "Tiga?",
    ]


def test_sentence_cues_follow_the_voice_after_the_lead_in() -> None:
    cues = render.cues("Satu. Dua.", [1.0, 2.0], 25)
    lead = round(render.LEAD_SECONDS * 25)
    assert cues == [
        {"text": "Satu.", "start": lead, "frames": 25},
        {"text": "Dua.", "start": round((render.LEAD_SECONDS + 1.0) * 25), "frames": 50},
    ]


@pytest.mark.parametrize("spoken", [None, [], [1.0], [1.0, 1.0, 1.0]])
def test_no_cues_when_the_voice_gives_no_matching_timing(spoken: list[float] | None) -> None:
    assert render.cues("Satu. Dua.", spoken, 25) is None


def test_narrate_adds_cues_only_when_the_voice_reports_its_sentences(tmp_path: Path) -> None:
    props = {"fps": 25, "scenes": [{"id": "scene0", "narration": "Satu. Dua."}]}
    apply(props, tmp_path, seconds=3.0, spoken=[1.0, 2.0])
    assert [c["text"] for c in props["scenes"][0]["cues"]] == ["Satu.", "Dua."]
    assert props["scenes"][0]["frames"] == 90  # 0.25 + 3 + 0.35 seconds at 25 fps


# ---- version 2: shots bound to narration words ----

NARRATION = "Satu dua tiga. Empat lima enam tujuh."  # 7 words, 2 sentences


def shot(shot_id: str, words: list[int], **changes: Any) -> dict[str, Any]:
    return {
        "id": shot_id,
        "kind": "still_image",
        "image": IMAGE,
        "words": words,
        "transition_in": {"type": "cut", "duration_ms": 0},
        "motion": "none",
    } | changes


def scene_v2(shots: list[dict[str, Any]] | None = None, **changes: Any) -> dict[str, Any]:
    if shots is None:
        shots = [
            shot("a", [0, 3]),
            shot("b", [3, 7], transition_in={"type": "crossfade", "duration_ms": 400}),
        ]
    return {"narration": NARRATION, "shots": shots} | changes


def v2(tmp_path: Path, *scenes: dict[str, Any]) -> dict[str, Any]:
    public = tmp_path / "public"
    public.mkdir(parents=True, exist_ok=True)
    return render.unpack(
        bundle(tmp_path, schema_version=2, scenes=list(scenes or [scene_v2()])), public
    )


def test_a_story_bundle_naming_hyperframes_is_read_rather_than_refused(tmp_path: Path) -> None:
    """The page draws the story shots it advertises: the bundle keeps the request, and the
    adapter names what the page cannot draw instead of the bundle refusing a backend outright."""
    public = tmp_path / "public"
    public.mkdir()
    shot = {
        "id": "field",
        "template": "story-run@1",
        "words": [0, 4],
        "transition_in": {"type": "cut", "duration_ms": 0},
        "environment": "rice-fields",
        "actors": {"timun-mas": ["walk", "run"]},
    }
    source = bundle(
        tmp_path,
        schema_version=5,
        renderer="hyperframes",
        fps=30,
        scenes=[scene_v2([shot], narration="Satu dua. Tiga empat.")],
    )
    props = render.unpack(source, public, universal=True)
    assert props["renderer"] == "hyperframes"
    assert props["animation"] is True
    assert props["scenes"][0]["shots"][0]["template"] == "story-run@1"


def test_chase_template_is_local_only_and_bound_to_narration(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    chase = {
        "id": "chase",
        "words": [0, 7],
        "template": "timun-mas-chase@1",
        "transition_in": {"type": "cut", "duration_ms": 0},
    }

    def fixture(**changes: Any) -> Path:
        return bundle(
            tmp_path,
            schema_version=5,
            fps=30,
            scenes=[
                scene_v2([chase | changes], narration="Satu dua. Tiga. Empat lima. Enam tujuh.")
            ],
        )

    with pytest.raises(render.BundleError, match="schema_version"):
        render.unpack(fixture(), public)
    with pytest.raises(render.BundleError, match="schema_version"):
        render.unpack(bundle(tmp_path), public, chase_preview=True)
    animation_props = render.unpack(fixture(), public, animation_worker=True)
    assert animation_props["scenes"][0]["shots"][0]["template"] == render.CHASE_TEMPLATE
    assert animation_props["animation"] is True
    for change in ({"image": IMAGE}, {"clip": "x.mp4"}, {"template": "unknown"}, {"script": "x"}):
        with pytest.raises(render.BundleError, match="isolated"):
            render.unpack(fixture(**change), public, chase_preview=True)
    props = render.unpack(fixture(), public, chase_preview=True)
    with pytest.raises(render.BundleError, match="timing"):
        apply(props, tmp_path, seconds=9)
    apply(props, tmp_path, seconds=9, spoken=[3, 1, 2, 3])
    assert render.timeline(props)[0]["template"] == chase["template"]
    assert props["scenes"][0]["shots"][0]["frames"] == 288


def test_story_actions_follow_each_scenes_sentence_clock(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    shot = {
        "id": "field",
        "template": "story-run@1",
        "words": [0, 4],
        "transition_in": {"type": "cut", "duration_ms": 0},
        "environment": "rice-fields",
        "actors": {"timun-mas": ["walk", "look-back"]},
    }
    cast = {"timun-mas": ["run", "reach"], "buto-ijo": ["run", "run"]}

    def story(**changes: Any) -> dict[str, Any]:
        second = shot | {"id": "trees", "environment": "forest", "actors": cast} | changes
        scenes = [scene_v2([s], narration="Satu dua. Tiga empat.") for s in (shot, second)]
        source = bundle(tmp_path, schema_version=5, fps=30, scenes=scenes)
        if not changes:
            production = render.unpack(source, public, animation_worker=True)
            assert all(
                scene["shots"][0]["template"] == "story-run@1" for scene in production["scenes"]
            )
        return render.unpack(source, public, chase_preview=True)

    for invalid in (
        {"environment": "unknown"},
        {"environment": "lake"},
        {"actors": {}},
        {"actors": {"unknown": ["walk", "walk"]}},
        {"actors": {"buto-ijo": ["run", "reach"]}},
        {"actors": {"timun-mas": ["run"]}},
        {"actors": {"timun-mas": ["run", "unknown"]}},
        {"script": "x"},
    ):
        with pytest.raises(render.BundleError):
            story(**invalid)
    with pytest.raises(render.BundleError, match="timing"):
        apply(story(), tmp_path, spoken=[0.1, 0.9])
    lake = story(environment="lake", actors={"samosir": ["watch", "watch"]})
    assert lake["scenes"][1]["shots"][0]["toba"] is True
    lake["scenes"] = [deepcopy(lake["scenes"][1]) for _ in range(10)]
    assert apply(lake, tmp_path, seconds=5, spoken=[2, 3]) == 60
    assert all(s["frames"] == s["shots"][0]["frames"] == 180 for s in lake["scenes"])
    props = story()
    apply(props, tmp_path, seconds=3, spoken=[1, 2])
    first, second = render.timeline(props)
    for duration in (0.69, 0.71):
        adjacent = story()
        apply(adjacent, tmp_path, seconds=2, spoken=[duration, 2 - duration])
        for scene in render.timeline(adjacent):
            left, right = scene["sentences"]
            assert left["end_seconds"] == right["start_seconds"]
    assert first["environment"] == "rice-fields"
    assert second["environment"] == "forest"
    assert first["end_seconds"] == second["start_seconds"]
    assert second["sentences"][1]["actions"] == {"timun-mas": "reach", "buto-ijo": "run"}
    assert (
        second["sentences"][1]["start_seconds"]
        == first["end_seconds"] + first["sentences"][1]["start_seconds"]
    )


def test_versioned_25d_story_uses_per_scene_params_and_narration_timing(tmp_path: Path) -> None:
    first_text = "Timun berlari. Ia menoleh."
    second_text = "Buto mengejar. Timun berlari. Hutan bergema."

    def story_scene(
        index: int, text: str, environment: str, actors: dict[str, list[str]]
    ) -> dict[str, Any]:
        return {
            "narration": text,
            "shots": [
                {
                    "id": f"story-{index}",
                    "template": render.STORY_25D_TEMPLATE,
                    "words": [0, len(text.split())],
                    "transition_in": {"type": "cut", "duration_ms": 0},
                    "params": {"environment": environment, "actors": actors},
                }
            ],
        }

    scenes = [
        story_scene(0, first_text, "forest", {"timun-mas": ["run", "look-back"]}),
        story_scene(
            1,
            second_text,
            "rice-fields",
            {"timun-mas": ["run", "run", "carry"], "buto-ijo": ["run", "run", "look-back"]},
        ),
    ]
    source = bundle(tmp_path, schema_version=5, fps=30, scenes=scenes)
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(source, public, animation_worker=True)
    assert [scene["shots"][0]["template"] for scene in props["scenes"]] == [
        render.STORY_25D_TEMPLATE,
        render.STORY_25D_TEMPLATE,
    ]
    mixed = deepcopy(scenes)
    first_shot = mixed[0]["shots"][0]
    first_shot["template"] = render.STORY_TEMPLATE
    first_shot.pop("params")
    first_shot.update(environment="forest", actors={"timun-mas": ["run", "look-back"]})
    with pytest.raises(render.BundleError, match="one story template throughout"):
        render.unpack(
            bundle(tmp_path, schema_version=5, fps=30, scenes=mixed),
            public,
            animation_worker=True,
        )

    timings = [[0.45, 0.75], [0.3, 0.6, 0.9]]
    audio_entries = []
    for index, (text, duration, sentence_seconds) in enumerate(
        zip((first_text, second_text), (1.2, 1.8), timings, strict=True)
    ):
        wav = tmp_path / f"story-{index}.wav"
        with wave.open(str(wav), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\0\0" * round(8000 * duration))
        audio_entries.append(
            {
                "id": f"S{index}",
                "wav": wav,
                "text_sha256": text_sha256(text),
                "sentence_seconds": sentence_seconds,
            }
        )
    narration = tmp_path / "story-narration.zip"
    audio_archive.write_archive(
        narration,
        {"engine": "libra", "model": "test", "voice": "nina", "reuse_key": "test"},
        audio_entries,
    )
    total, _ = render.apply_narration(props, public, narration)
    timeline = render.timeline(props)
    assert total == pytest.approx(4.2)
    assert [len(scene["sentences"]) for scene in timeline] == [2, 3]
    assert timeline[0]["sentences"][1]["actions"] == {"timun-mas": "look-back"}
    assert timeline[1]["sentences"][2]["actions"] == {
        "timun-mas": "carry",
        "buto-ijo": "look-back",
    }

    invalid = deepcopy(scenes)
    invalid[0]["shots"][0]["params"]["camera"] = "unknown"
    with pytest.raises(render.BundleError, match="params need environment and actors only"):
        render.unpack(
            bundle(tmp_path, schema_version=5, fps=30, scenes=invalid),
            public,
            animation_worker=True,
        )


def test_versioned_scene_deck_accepts_only_bounded_declarative_primitives(tmp_path: Path) -> None:
    narration = "Batuan mengendap. Lapisan terbentuk."
    plan = {
        "background": "#edf5f7",
        "camera": {"move": "pan-right"},
        "elements": [
            {
                "id": "sediment-layer",
                "type": "layer",
                "x": 40,
                "y": 300,
                "width": 280,
                "height": 64,
                "fill": "#c77952",
                "text": "Sedimen",
                "depth": 0,
                "tween": {
                    "property": "y",
                    "from": 420,
                    "to": 300,
                    "from_sentence": 0,
                    "to_sentence": 1,
                },
            },
            {
                "id": "flow-arrow",
                "type": "flow",
                "x": 180,
                "y": 230,
                "width": 0,
                "height": 60,
                "stroke": "#244b66",
                "stroke_width": 4,
                "depth": 1,
            },
        ],
    }
    shots = [
        {
            "id": f"deck-{index}",
            "template": render.SCENE_DECK_TEMPLATE,
            "words": [0, len(narration.split())],
            "transition_in": {"type": "cut", "duration_ms": 0},
            "params": plan,
        }
        for index in (1, 2)
    ]
    source = bundle(
        tmp_path,
        schema_version=5,
        fps=30,
        scenes=[scene_v2([shot], narration=narration) for shot in shots],
    )
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(source, public, animation_worker=True)
    assert [scene["shots"][0]["template"] for scene in props["scenes"]] == [
        render.SCENE_DECK_TEMPLATE,
        render.SCENE_DECK_TEMPLATE,
    ]
    assert props["scenes"][0]["shots"][0]["params"] == plan

    invalid = deepcopy(shots)
    invalid[0]["params"]["elements"][0]["fill"] = "url(https://example.invalid/paint)"
    with pytest.raises(render.BundleError, match="six-digit hex color"):
        render.unpack(
            bundle(
                tmp_path,
                schema_version=5,
                fps=30,
                scenes=[scene_v2([shot], narration=narration) for shot in invalid],
            ),
            public,
            animation_worker=True,
        )

    invalid_cases = [
        (
            "41 elements",
            lambda p: p["elements"].extend(
                [{**deepcopy(p["elements"][0]), "id": f"extra-{index}"} for index in range(39)]
            ),
        ),
        ("duplicate ids", lambda p: p["elements"][1].update(id=p["elements"][0]["id"])),
        ("outside canvas", lambda p: p["elements"][0].update(x=350, width=20)),
        ("bad tween range", lambda p: p["elements"][0]["tween"].update(to_sentence=0)),
        ("bad camera", lambda p: p["camera"].update(move="orbit")),
        ("depth outside range", lambda p: p["elements"][0].update(depth=1.1)),
        ("depth is not numeric", lambda p: p["elements"][1].update(depth="near")),
        ("NaN", lambda p: p["elements"][0].update(x=float("nan"))),
        ("Infinity", lambda p: p["elements"][0].update(y=float("inf"))),
        (
            "missing label text",
            lambda p: (p["elements"][0].update(type="label"), p["elements"][0].pop("text")),
        ),
        ("121 character label", lambda p: p["elements"][0].update(text="x" * 121)),
    ]
    for _case, change in invalid_cases:
        broken = deepcopy(plan)
        change(broken)
        broken_shots = deepcopy(shots)
        broken_shots[0]["params"] = broken
        with pytest.raises(render.BundleError):
            render.unpack(
                bundle(
                    tmp_path,
                    schema_version=5,
                    fps=30,
                    scenes=[scene_v2([shot], narration=narration) for shot in broken_shots],
                ),
                public,
                animation_worker=True,
            )


def test_a_version_2_bundle_gives_shots_bound_to_words_and_the_same_image_once(
    tmp_path: Path,
) -> None:
    props = v2(tmp_path)
    shots = props["scenes"][0]["shots"]
    assert [s["words"] for s in shots] == [[0, 3], [3, 7]]
    assert [s["image"] for s in shots] == ["image0.svg", "image0.svg"]
    assert shots[1]["transition"] == "crossfade" and shots[1]["fadeMs"] == 400
    assert props["scenes"][0]["screenText"] == ""  # optional in version 2
    assert len(list((tmp_path / "public").iterdir())) == 1


def test_a_shot_may_carry_its_own_screen_text(tmp_path: Path) -> None:
    props = v2(tmp_path, scene_v2([shot("a", [0, 7], screen_text="Judul")], screen_text="Adegan"))
    assert props["scenes"][0]["shots"][0]["screenText"] == "Judul"
    assert props["scenes"][0]["screenText"] == "Adegan"


@pytest.mark.parametrize(
    "scene_changes",
    [
        {"shots": []},
        {"shots": [shot("a", [0, 3])]},  # does not cover the 7 words
        {"shots": [shot("a", [0, 3]), shot("b", [4, 7])]},  # a gap
        {"shots": [shot("a", [0, 4]), shot("b", [3, 7])]},  # an overlap
        {"shots": [shot("a", [0, 8])]},  # past the last word
        {"shots": [shot("a", [0, 3]), shot("a", [3, 7])]},  # same id twice
        {"shots": [shot("a", [0, 7], transition_in={"type": "wipe", "duration_ms": 0})]},
        {"shots": [shot("a", [0, 7], transition_in={"type": "cut", "duration_ms": 1001})]},
        {"shots": [shot("a", [0, 7], transition_in={"type": "cut", "duration_ms": -1})]},
        {"shots": [shot("a", [0, 7], motion="spin")]},
        {"shots": [shot("a", [0, 7], image="a.gif")]},
        {"shots": [shot("a", [0, 7], image="missing.svg")]},
        {"shots": [shot("a", [0, 7], kind="x" * 65)]},
        {"shots": [shot("x" * 65, [0, 7])]},
        {"shots": [shot("a", [0, 7])], "images": [IMAGE]},  # a version 2 scene holds no images
    ],
)
def test_what_version_2_refuses_is_refused(tmp_path: Path, scene_changes: dict[str, Any]) -> None:
    with pytest.raises(render.BundleError):
        v2(tmp_path, scene_v2(**scene_changes))


def test_the_first_shot_of_a_bundle_must_start_with_a_cut(tmp_path: Path) -> None:
    fade = {"type": "crossfade", "duration_ms": 300}
    with pytest.raises(render.BundleError, match="cut"):
        v2(tmp_path, scene_v2([shot("a", [0, 7], transition_in=fade)]))
    props = v2(
        tmp_path, scene_v2(), scene_v2([shot("c", [0, 7], transition_in=fade)])
    )  # later scenes may fade
    assert len(props["scenes"]) == 2


def test_the_shot_and_image_limits_of_version_2(tmp_path: Path) -> None:
    many = [shot(f"s{i}", [i, i + 1]) for i in range(render.MAX_SHOTS_PER_SCENE)]
    props = v2(tmp_path, scene_v2(many, narration=" ".join(["w"] * render.MAX_SHOTS_PER_SCENE)))
    assert len(props["scenes"][0]["shots"]) == render.MAX_SHOTS_PER_SCENE
    over = [shot(f"s{i}", [i, i + 1]) for i in range(render.MAX_SHOTS_PER_SCENE + 1)]
    with pytest.raises(render.BundleError):
        v2(
            tmp_path / "x",
            scene_v2(over, narration=" ".join(["w"] * (render.MAX_SHOTS_PER_SCENE + 1))),
        )
    scenes = [
        scene_v2([shot(f"s{n}-{i}", [i, i + 1]) for i in range(40)], narration=" ".join(["w"] * 40))
        for n in range(render.MAX_SHOTS // 40 + 1)
    ]
    with pytest.raises(render.BundleError, match="shots"):
        v2(tmp_path / "y", *scenes[: render.MAX_SHOTS // 40 + 1])


def test_a_version_1_bundle_with_a_shots_field_still_renders_by_its_images(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    document = scene() | {"shots": "ignored"}
    props = render.unpack(bundle(tmp_path, scenes=[document]), public)
    assert "shots" not in props["scenes"][0]


def timed_scene(shots: list[dict[str, Any]], frames: int = 150) -> dict[str, Any]:
    return {"id": "scene0", "narration": NARRATION, "frames": frames, "shots": shots}


def test_shots_start_at_the_first_word_they_name_using_the_sentence_cues() -> None:
    cues = render.cues(NARRATION, [1.0, 2.0], 25)
    scene = timed_scene(
        [
            {"words": [0, 3], "transition": "cut", "fadeMs": 0, "motion": "none"},
            {"words": [3, 7], "transition": "crossfade", "fadeMs": 400, "motion": "none"},
        ]
    )
    render.place_shots(scene, cues, 25)
    first, second = scene["shots"]
    assert first["start"] == 0
    assert second["start"] == cues[1]["start"]  # word 3 opens the second sentence
    assert first["frames"] + second["frames"] == scene["frames"]
    assert first["start"] + first["frames"] == second["start"]
    assert second["fade"] == 10  # 400 ms at 25 fps


def test_without_sentence_cues_words_are_spread_over_the_spoken_part_of_the_scene() -> None:
    scene = timed_scene(
        [
            {"words": [0, 4], "transition": "cut", "fadeMs": 0, "motion": "none"},
            {"words": [4, 7], "transition": "cut", "fadeMs": 0, "motion": "none"},
        ]
    )
    render.place_shots(scene, None, 25)
    lead = round(render.LEAD_SECONDS * 25)
    assert lead < scene["shots"][1]["start"] < scene["frames"]
    assert sum(s["frames"] for s in scene["shots"]) == scene["frames"]


def test_a_fade_never_swallows_a_neighbouring_shot() -> None:
    cues = render.cues(NARRATION, [1.0, 2.0], 25)
    scene = timed_scene(
        [
            {"words": [0, 3], "transition": "cut", "fadeMs": 0, "motion": "none"},
            {"words": [3, 7], "transition": "dip", "fadeMs": 1000, "motion": "none"},
        ]
    )
    render.place_shots(scene, cues, 25)
    first, second = scene["shots"]
    assert second["fade"] == min(25, second["frames"] // 2, first["frames"] // 2)
    assert first["fade"] == 0


def test_a_shot_shorter_than_a_frame_is_refused() -> None:
    scene = timed_scene(
        [
            {"words": [0, 1], "transition": "cut", "fadeMs": 0, "motion": "none"},
            {"words": [1, 2], "transition": "cut", "fadeMs": 0, "motion": "none"},
            {"words": [2, 7], "transition": "cut", "fadeMs": 0, "motion": "none"},
        ],
        frames=3,
    )
    with pytest.raises(render.BundleError, match="less than one frame"):
        render.place_shots(scene, None, 25)


def test_narrate_places_the_shots_of_a_version_2_scene(tmp_path: Path) -> None:
    props = v2(tmp_path)
    props["scenes"][0]["narration"] = NARRATION
    apply(props, tmp_path, seconds=3.0, spoken=[1.0, 2.0])
    shots = props["scenes"][0]["shots"]
    assert [s["frames"] for s in shots] == [shots[1]["start"], 90 - shots[1]["start"]]
    assert all("fadeMs" not in s and "fade" in s for s in shots)


# ---- version 3: stock video clips as shots ----


def fake_transcode(
    calls: list[tuple[int, int]] | None = None, frames: int = 30
) -> render.Transcode:
    def run(source: Path, target: Path, start_ms: int, fps: int, area: tuple[int, int]) -> int:
        assert source.read_bytes().startswith(b"CLIP")
        if calls is not None:
            calls.append((start_ms, fps))
        target.write_bytes(b"normalized")
        return frames

    return run


def v3(
    tmp_path: Path,
    *scenes: dict[str, Any],
    transcode: render.Transcode | None = None,
    version: int = 3,
    clip_bytes: bytes = b"CLIP-data",
) -> dict[str, Any]:
    public = tmp_path / "public"
    public.mkdir(parents=True, exist_ok=True)
    path = bundle(tmp_path, schema_version=version, scenes=list(scenes))
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("clips/a.mp4", clip_bytes)
        archive.writestr("clips/b.mp4", clip_bytes)
        archive.writestr("clips/a.mov", clip_bytes)
    return render.unpack(path, public, transcode or fake_transcode())


def clip_scene(prefix: str = "", **shot_changes: Any) -> dict[str, Any]:
    clip = {"clip": "clips/a.mp4"} | shot_changes
    return scene_v2(
        [
            shot(f"{prefix}a", [0, 3]),
            {k: v for k, v in shot(f"{prefix}b", [3, 7]).items() if k != "image"} | clip,
        ]
    )


def test_a_clip_shot_is_normalized_once_and_carries_its_length(tmp_path: Path) -> None:
    calls: list[tuple[int, int]] = []
    props = v3(
        tmp_path,
        clip_scene(clip_start_ms=1500),
        clip_scene("x", clip_start_ms=1500),
        transcode=fake_transcode(calls, frames=42),
    )
    first, second = props["scenes"][0]["shots"][1], props["scenes"][1]["shots"][1]
    assert first["clip"] == second["clip"] == "clip0.mp4" and first["clipFrames"] == 42
    assert "image" not in first
    assert calls == [(1500, 25)]  # the same clip and start is prepared once
    assert (tmp_path / "public" / "clip0.mp4").read_bytes() == b"normalized"
    assert props["scenes"][0]["shots"][0]["image"] == "image0.svg"  # stills still work beside it


def test_a_different_start_is_a_different_clip(tmp_path: Path) -> None:
    calls: list[tuple[int, int]] = []
    v3(tmp_path, clip_scene(), clip_scene("x", clip_start_ms=2000), transcode=fake_transcode(calls))
    assert calls == [(0, 25), (2000, 25)]


@pytest.mark.parametrize(
    "changes",
    [
        {"clip": "clips/a.mov"},  # only .mp4
        {"clip": "clips/missing.mp4"},
        {"clip": "../a.mp4"},
        {"clip": 7},
        {"clip_start_ms": -1},
        {"clip_start_ms": render.MAX_CLIP_START_MS + 1},
        {"clip_start_ms": True},
        {"clip_start_ms": "1"},
        {"image": IMAGE},  # a shot holds a clip or an image, not both
    ],
)
def test_what_version_3_refuses_in_a_clip_shot_is_refused(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    with pytest.raises(render.BundleError):
        v3(tmp_path, clip_scene(**changes))


def test_version_2_refuses_clips_and_version_3_refuses_a_stray_start(tmp_path: Path) -> None:
    with pytest.raises(render.BundleError):
        v3(tmp_path, clip_scene(), version=2)
    stray = scene_v2([shot("a", [0, 3], clip_start_ms=5), shot("b", [3, 7])])
    with pytest.raises(render.BundleError, match="needs a clip"):
        v3(tmp_path, stray)


def test_the_clip_limits_are_enforced_before_the_file_is_prepared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(render.BundleError, match="larger than"):
        v3(tmp_path, clip_scene(), clip_bytes=b"C" * (render.MAX_CLIP_BYTES + 1))
    monkeypatch.setattr(render, "MAX_CLIPS", 1)
    two = scene_v2(
        [
            {k: v for k, v in shot(n, w).items() if k != "image"} | {"clip": f"clips/{c}.mp4"}
            for n, w, c in (("a", [0, 3], "a"), ("b", [3, 7], "b"))
        ]
    )
    with pytest.raises(render.BundleError, match="at most 1 clips"):
        v3(tmp_path, two)


def test_a_clip_the_transcoder_refuses_refuses_the_bundle(tmp_path: Path) -> None:
    def refuse(source: Path, target: Path, start_ms: int, fps: int, area: tuple[int, int]) -> int:
        raise render.BundleError("a clip could not be read as video")

    with pytest.raises(render.BundleError, match="read as video"):
        v3(tmp_path, clip_scene(), transcode=refuse)


def test_a_version_3_bundle_may_still_hold_only_stills(tmp_path: Path) -> None:
    props = v3(tmp_path, scene_v2())
    assert [s["image"] for s in props["scenes"][0]["shots"]] == ["image0.svg", "image0.svg"]
    assert not list((tmp_path / "public").glob("clip*"))


def test_check_runs_before_every_clip_and_a_cancel_stops_the_bundle(tmp_path: Path) -> None:
    seen: list[str] = []

    def cancel() -> None:
        seen.append("check")
        if len(seen) == 2:
            raise RuntimeError("cancelled")

    public = tmp_path / "public"
    public.mkdir()
    path = bundle(
        tmp_path,
        schema_version=3,
        scenes=[clip_scene(), clip_scene("x", clip_start_ms=500)],
    )
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("clips/a.mp4", b"CLIP-data")
    with pytest.raises(RuntimeError, match="cancelled"):
        render.unpack(path, public, fake_transcode(), cancel)
    assert seen == ["check", "check"]


def test_the_clips_of_one_bundle_share_one_time_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(render, "MAX_PREPARE_SECONDS", -1.0)
    with pytest.raises(render.BundleError, match="took over"):
        v3(tmp_path, clip_scene())


def test_the_fixture_shared_with_video_editorial_is_a_valid_version_3_bundle(
    tmp_path: Path,
) -> None:
    """The same file, byte for byte, is `tests/fixtures/render-bundle/v3-clip.json` in
    video-editorial, where the producer test pins its output to this shape."""
    fixture = Path(__file__).parents[1] / "contract/fixtures/render-bundle/v3-clip.json"
    document = json.loads(fixture.read_text(encoding="utf-8"))
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
        archive.writestr("assets/pexels-0123456789abcdef.mp4", b"CLIP-data")
        archive.writestr("assets/AST-1.png", b"\x89PNG")
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(path, public, fake_transcode())
    first, second = props["scenes"][0]["shots"]
    assert first["clip"] == "clip0.mp4" and "image" not in first
    assert second["image"] == "image0.png" and "clip" not in second
    assert render.MAX_CLIPS == 20 and render.MAX_CLIP_BYTES == 40 * 1024 * 1024


# ---- the optional renderer field ----


def test_a_bundle_without_a_renderer_asks_for_remotion_and_two_values_are_known(
    tmp_path: Path,
) -> None:
    public = tmp_path / "public"
    public.mkdir()
    assert render.unpack(bundle(tmp_path), public)["renderer"] == "remotion"
    for name in ("remotion", "hyperframes"):
        other = tmp_path / name
        other.mkdir()
        (other / "public").mkdir()
        assert render.unpack(bundle(other, renderer=name), other / "public")["renderer"] == name


@pytest.mark.parametrize("value", ["after-effects", "", None, 1, ["remotion"]])
def test_an_unknown_renderer_is_refused(tmp_path: Path, value: Any) -> None:
    public = tmp_path / "public"
    public.mkdir()
    with pytest.raises(render.BundleError, match="renderer"):
        render.unpack(bundle(tmp_path, renderer=value), public)


def test_the_timeline_gives_start_and_end_seconds_for_scenes_and_sentences() -> None:
    cues = render.cues("Satu. Dua.", [1.0, 2.0], 25)
    props = {
        "fps": 25,
        "scenes": [{"id": "a", "frames": 100, "cues": cues}, {"id": "b", "frames": 50}],
    }
    timeline = render.timeline(props)
    assert [(t["start_seconds"], t["end_seconds"]) for t in timeline] == [(0.0, 4.0), (4.0, 6.0)]
    assert [(s["start_seconds"], s["end_seconds"]) for s in timeline[0]["sentences"]] == [
        (0.24, 1.24),
        (1.24, 3.24),
    ]
    assert "sentences" not in timeline[1]


def test_model_asset_is_bound_to_content_and_offline(tmp_path: Path) -> None:
    from ve_contracts.model import validate

    buf = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [{"buffer": 0, "byteLength": len(buf)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
    }
    raw = json.dumps(doc).encode()
    raw += b" " * (-len(raw) % 4)
    glb = (
        struct.pack("<4s4I", b"glTF", 2, 28 + len(raw) + len(buf), len(raw), 0x4E4F534A)
        + raw
        + struct.pack("<2I", len(buf), 0x004E4942)
        + buf
    )
    assert validate(glb) == 1
    digest = hashlib.sha256(glb).hexdigest()
    shot = {
        "id": "object",
        "words": [0, 7],
        "transition_in": {"type": "cut", "duration_ms": 0},
        "template": "model_showcase@1",
        "models": [digest],
    }
    public = tmp_path / "public"
    public.mkdir()
    for data in (glb, b"wrong bytes"):
        path = bundle(
            tmp_path,
            schema_version=6,
            scenes=[{"narration": NARRATION, "screen_text": "Demo", "shots": [shot]}],
        )
        name = f"models/{digest}.glb"
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr(name, data)
        if data == glb:
            assert render.unpack(path, public)["scenes"][0]["shots"][0]["models"] == [digest]
            assert (public / name).read_bytes() == glb
        else:
            with pytest.raises(render.BundleError, match="integrity"):
                render.unpack(path, public)
    doc["buffers"][0]["uri"] = (
        "data:application/octet-stream;base64," + base64.b64encode(buf).decode()
    )
    assert validate(json.dumps(doc).encode()) == 1
    for change in (
        {"images": [{"uri": "https://example.org/a.png"}]},
        {"nodes": [{"children": [0]}]},
        {"materials": [{"pbrMetallicRoughness": {"metallicFactor": 2}}]},
        {"accessors": [{"count": 99999999}]},
    ):
        with pytest.raises(ValueError, match="invalid"):
            validate(json.dumps({**doc, **change}).encode())


def _face_glb(triangles: int) -> bytes:
    """A self-contained GLB with ``triangles`` triangles over three shared vertices."""
    points = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    indices = struct.pack("<3I", 0, 1, 2) * triangles
    buf = points + indices
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [
            {"buffer": 0, "byteLength": len(points)},
            {"buffer": 0, "byteOffset": len(points), "byteLength": len(indices)},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5125, "count": 3 * triangles, "type": "SCALAR"},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
    }
    raw = json.dumps(doc).encode()
    raw += b" " * (-len(raw) % 4)
    return (
        struct.pack("<4s4I", b"glTF", 2, 28 + len(raw) + len(buf), len(raw), 0x4E4F534A)
        + raw
        + struct.pack("<2I", len(buf), 0x004E4942)
        + buf
    )


def test_a_bundle_may_raise_the_model_face_budget(tmp_path: Path) -> None:
    """A 240,000-face model renders only under its raised budget; the default refuses it."""
    from ve_contracts.model import validate

    glb = _face_glb(240_000)
    assert validate(glb, max_triangles=250_000) == 240_000
    digest = hashlib.sha256(glb).hexdigest()
    shot = {
        "id": "object",
        "words": [0, 7],
        "transition_in": {"type": "cut", "duration_ms": 0},
        "template": "model_showcase@1",
        "models": [digest],
    }
    public = tmp_path / "public"
    public.mkdir()
    for extra, accepted in (({}, False), ({"model_triangles": 250_000}, True)):
        path = bundle(
            tmp_path,
            schema_version=6,
            scenes=[{"narration": NARRATION, "screen_text": "Demo", "shots": [shot]}],
            **extra,
        )
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr(f"models/{digest}.glb", glb)
        if accepted:
            props = render.unpack(path, public)
            assert props["scenes"][0]["shots"][0]["models"] == [digest]
            assert (public / f"models/{digest}.glb").read_bytes() == glb
        else:
            with pytest.raises(render.BundleError, match=r"model\.invalid"):
                render.unpack(path, public)


@pytest.mark.parametrize("budget", [49_999, 500_001, "250000", True, 250_000.0])
def test_a_bundle_with_an_invalid_model_face_budget_is_refused(tmp_path: Path, budget: Any) -> None:
    public = tmp_path / "public"
    public.mkdir()
    path = bundle(tmp_path, model_triangles=budget)
    with pytest.raises(render.BundleError, match="model_triangles"):
        render.unpack(path, public)


@pytest.mark.parametrize(
    "document, code",
    [
        ({"schema_version": 1, "scenes": [{"id": "S1", "images": []}]}, "bundle.scene_images"),
        (
            {"schema_version": 1, "scenes": [{"id": "S1", "images": ["a.svg"] * 13}]},
            "bundle.scene_images",
        ),
        ({"schema_version": 2, "scenes": [{"id": "S1", "shots": []}]}, "bundle.scene_shots"),
        ({"schema_version": 1, "scenes": []}, "bundle.scene_count"),
    ],
)
def test_the_shared_scene_contract_names_what_the_renderer_refuses(
    document: dict, code: str
) -> None:
    from ve_contracts.render_bundle import scene_issues

    assert [issue["code"] for issue in scene_issues(document)] == [code]
    assert scene_issues({"schema_version": 1, "scenes": [{"id": "S1", "images": ["a.svg"]}]}) == []


@pytest.mark.parametrize(("version", "template"), [(5, "compose@1"), (6, "compose@2")])
def test_a_rigged_figure_travels_as_a_verified_humanoid(
    tmp_path: Path, version: int, template: str
) -> None:
    """The skinned GLB a static model shot refuses is accepted where a figure names it as a rig."""
    from ve_contracts import humanoid

    root = Path(__file__).resolve().parents[2] / "assets" / "humanoid"
    glb = (root / "humanoid-boy-v1.glb").read_bytes()
    digest = hashlib.sha256(glb).hexdigest()
    figure = {
        "id": "adi",
        "kind": "figure",
        "body": "biped",
        "height": 3,
        "palette": dict.fromkeys(("primary", "secondary", "skin"), "#ffffff"),
        "character": "boy",
        "rig": digest,
    }
    shot = {
        "id": "s",
        "words": [0, 7],
        "transition_in": {"type": "cut", "duration_ms": 0},
        "template": template,
        "models": [digest],
        "params": {"projection": "flat", "background": "#ffffff", "objects": [figure]},
    }
    public = tmp_path / "public"
    public.mkdir()

    def unpacked(data: bytes) -> dict[str, Any]:
        path = bundle(
            tmp_path,
            schema_version=version,
            fps=30,
            scenes=[{"narration": NARRATION, "shots": [shot]}],
        )
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr(f"models/{digest}.glb", data)
        return render.unpack(path, public, animation_worker=version == 5)

    props = unpacked(glb)
    assert props["scenes"][0]["shots"][0]["params"]["objects"][0]["rig"] == digest
    assert (public / f"models/{digest}.glb").read_bytes() == glb
    assert humanoid.FEATURE in render.required_features(props)
    with pytest.raises(render.BundleError, match="integrity"):
        unpacked(glb + b" ")


def test_a_rigged_figure_keeps_its_detail_and_pictures_up_to_the_rigged_bounds() -> None:
    """A detailed person is drawn whole: 16 pictures and up to 60,000 triangles, not more."""
    from ve_contracts import humanoid

    root = Path(__file__).resolve().parents[2] / "assets" / "humanoid"
    raw = (root / "humanoid-boy-v1.glb").read_bytes()
    length = struct.unpack_from("<I", raw, 12)[0]
    document = json.loads(raw[20 : 20 + length])
    binary = raw[28 + length :]
    picture = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGPkEpFjYGBgYmBgYGBg"
        "AAAC5gBAXKUgWwAAAABJRU5ErkJggg=="
    )

    def variant(*, nodes: int = 0, images: int = 0) -> bytes:
        doc, body = deepcopy(document), bytearray(binary)
        if nodes:
            owner = next(i for i, node in enumerate(doc["nodes"]) if "mesh" in node)
            for _ in range(nodes):
                doc["nodes"].append(deepcopy(doc["nodes"][owner]))
                doc["scenes"][0]["nodes"].append(len(doc["nodes"]) - 1)
        if images:
            offset = len(body)
            body += picture + b"\0" * (-len(picture) % 4)
            doc["bufferViews"].append(
                {"buffer": 0, "byteOffset": offset, "byteLength": len(picture)}
            )
            doc["images"] = [
                {"bufferView": len(doc["bufferViews"]) - 1, "mimeType": "image/png"}
            ] * (images)
            doc["buffers"][0]["byteLength"] = len(body)
        encoded = json.dumps(doc).encode("utf-8")
        encoded += b" " * (-len(encoded) % 4)
        return (
            struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(encoded) + 8 + len(body))
            + struct.pack("<II", len(encoded), 0x4E4F534A)
            + encoded
            + struct.pack("<II", len(body), 0x004E4942)
            + bytes(body)
        )

    # The boy has 3,606 triangles: with 15 copies the scene draws 57,696, with 16 it draws 61,302.
    assert humanoid.inspect(variant(nodes=15)).triangles == 57_696
    with pytest.raises(ValueError, match=r"humanoid\.invalid"):
        humanoid.inspect(variant(nodes=16))
    assert humanoid.inspect(variant(images=16)).joints == 27
    with pytest.raises(ValueError, match=r"humanoid\.invalid"):
        humanoid.inspect(variant(images=17))
