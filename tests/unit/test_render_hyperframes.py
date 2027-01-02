"""The HyperFrames renderer around the worker: what it refuses, the page it builds, the narration it
joins, and the worker's choice between renderers. The browser itself is not run here."""

from __future__ import annotations

import json
import wave
from pathlib import Path
from typing import Any

import pytest
from test_render_adapter import BASE, adapter, context
from test_render_bundle import bundle

from ve_orchestrator import app_settings
from ve_worker import TaskFailureError, WorkerSettings
from ve_worker_render import hyperframes as hf
from ve_worker_render.adapter import RenderAdapter, RenderSettings
from ve_worker_render.bundle import BundleError


def props(
    shots: list[dict[str, Any]] | None = None, narration: str = "Halo dunia."
) -> dict[str, Any]:
    scene: dict[str, Any] = {
        "id": "scene0", "narration": narration, "screenText": "Judul", "images": ["image0.svg"],
        "audio": "scene0.wav", "frames": 50,
    }  # fmt: skip
    if shots is not None:
        scene["shots"] = shots
    return {"title": "T", "width": 1080, "height": 1920, "fps": 25, "scenes": [scene]}


def wav(path: Path, seconds: float, rate: int = 8000, channels: int = 1) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b"\x01\x00" * channels * int(seconds * rate))


def install_page_three(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Put the page's three build and shared modules where the worker expects them.

    Whether this checkout happens to carry a `three` install must not decide what the worker
    advertises or what it refuses, so the tests build the image's layout themselves.
    """
    build = tmp_path / "three" / "build"
    build.mkdir(parents=True, exist_ok=True)
    for name in hf.THREE_FILES:
        (build / name).write_text("// three\n")
    shared = tmp_path / "shared"
    shared.mkdir()
    for name in hf.SHARED_FILES:
        (shared / name).write_text("// scene\n")
    (shared / "scene-deck.js").write_text("// deck\n")
    for name in hf.STORY_FILES:
        (shared / name).write_text("// story\n")
    for name in hf.CATALOGUE_FILES:
        (shared / name).write_text("// catalogue\n")
    addons = tmp_path / "addons"
    for name in (*hf.ADDON_FILES, hf.CATALOGUE_ADDON):
        (addons / name).parent.mkdir(parents=True, exist_ok=True)
        (addons / name).write_text("// addon\n")
    monkeypatch.setattr(hf, "THREE_BUILD", build)
    monkeypatch.setattr(hf, "SHARED_DIR", shared)
    monkeypatch.setattr(hf, "ADDON_DIR", addons)


def test_what_this_renderer_does_not_draw_is_refused_before_any_time_is_spent() -> None:
    hf.check(props(), 1.0)
    hf.check(props(), 0.5)  # a smaller picture is the same page, zoomed
    template = {"template": "unknown-template@1", "start": 0, "frames": 50, "params": {}}
    with pytest.raises(BundleError, match="unknown-template@1"):
        hf.check(props([template]), 1.0)
    hf.check(props([{"clip": "clip0.mp4", "clipFrames": 50, "start": 0, "frames": 50}]), 1.0)
    assert hf.gaps(props(), 1.0) == ()
    assert (
        hf.gaps(props([{"clip": "clip0.mp4", "clipFrames": 50, "start": 0, "frames": 50}]), 1.0)
        == ()
    )
    assert hf.gaps(props([template]), 1.0) == ("unknown-template@1",)


def test_a_compose_shot_is_a_gap_only_when_the_page_has_no_three(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The declarative 3D shots are the page's own; without three in the image they are named."""
    template = {"template": "compose@2", "start": 0, "frames": 50, "params": {"objects": []}}
    install_page_three(monkeypatch, tmp_path)
    assert hf.gaps(props([template]), 1.0) == ()
    monkeypatch.setattr(hf, "THREE_BUILD", tmp_path / "none")
    assert hf.gaps(props([template]), 1.0) == ("compose@2",)
    with pytest.raises(BundleError, match="compose@2"):
        hf.check(props([template]), 1.0)


def test_a_compose_shot_that_needs_a_glb_is_named(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    install_page_three(monkeypatch, tmp_path)
    template = {
        "template": "compose@1",
        "start": 0,
        "frames": 50,
        "params": {
            "objects": [{"id": "m", "kind": "model", "model": "molymod", "position": [0, 0, 0],
                "rotation": [0, 0, 0], "scale": 1, "opacity": 1, "edges": False}],
            "motions": [],
        },
    }  # fmt: skip
    # The loader decides: with it the shot is drawn, without it the gap is named.
    assert hf.gaps(props([template]), 1.0) == ()
    monkeypatch.setattr(hf, "ADDON_DIR", tmp_path / "none")
    assert hf.gaps(props([template]), 1.0) == ("glb",)
    assert hf.features()[-1] != "glb"


@pytest.mark.parametrize(("width", "height"), [(1080, 1920), (2560, 1440)])
def test_the_page_holds_the_props_as_data_and_a_script_end_tag_cannot_break_out(
    tmp_path: Path,
    width: int,
    height: int,
) -> None:
    public = tmp_path / "public"
    public.mkdir()
    (public / "image0.svg").write_text("<svg/>")
    (public / "image1.svg").write_text("<svg/>")
    narration = 'Awas </script><script>alert(1)</script> "kutip"'
    shots = [{"image": "image1.svg", "start": 0, "frames": 50}]
    page = hf.project(
        props(shots, narration) | dict(width=width, height=height), public, tmp_path / "hf"
    )
    html = (page / "index.html").read_text()
    assert (
        f'data-width="{width}" data-height="{height}" data-wide="{str(width > height).lower()}"'
        in html
    )
    # The props, the import map that points three at the page's own copy, and the module: the
    # narration closes none of them.
    assert html.count("</script>") == 3
    start = html.index('id="props">') + len('id="props">')
    data = json.loads(html[start : html.index("</script>", start)].replace("<\\/", "</"))
    assert data["scenes"][0]["narration"] == narration
    assert "audio" not in data["scenes"][0]
    assert sorted(p.name for p in (page / "assets").iterdir()) == ["image0.svg", "image1.svg"]
    assert (page / "scene-state.js").is_file()
    assert 'data-duration="2.0"' in html and 'data-fps="25"' in html


def test_the_narration_puts_each_scene_at_its_start_and_pads_it_to_the_scene(
    tmp_path: Path,
) -> None:
    wav(tmp_path / "a.wav", 1.0)
    wav(tmp_path / "b.wav", 3.0)  # longer than its scene: cut to it
    two = props()
    two["scenes"] = [
        {**two["scenes"][0], "audio": "a.wav", "frames": 50},  # 2 s for 1 s of voice
        {
            **two["scenes"][0],
            "id": "scene1",
            "audio": "b.wav",
            "frames": 25,
        },  # 1 s for 3 s of voice
    ]
    seconds = hf.narration(two, tmp_path, tmp_path / "all.wav")
    assert seconds == pytest.approx(3.0)
    with wave.open(str(tmp_path / "all.wav")) as out:
        assert out.getnframes() == 3 * 8000
        data = out.readframes(out.getnframes())
    assert data[: 8000 * 2] == b"\x01\x00" * 8000  # the voice
    assert set(data[8000 * 2 : 16000 * 2]) == {0}  # then silence to the end of the scene
    assert data[16000 * 2 :] == b"\x01\x00" * 8000  # the next scene starts on time


def test_scenes_spoken_in_different_formats_are_refused(tmp_path: Path) -> None:
    wav(tmp_path / "a.wav", 1.0, rate=8000)
    wav(tmp_path / "b.wav", 1.0, rate=16000)
    two = props()
    two["scenes"] = [
        {**two["scenes"][0], "audio": "a.wav"},
        {**two["scenes"][0], "id": "scene1", "audio": "b.wav"},
    ]
    with pytest.raises(BundleError, match="audio format"):
        hf.narration(two, tmp_path, tmp_path / "all.wav")


def test_the_commands_are_fixed_argument_lists(tmp_path: Path) -> None:
    argv = hf.command(tmp_path / "nm", tmp_path / "page", tmp_path / "v.mp4", 25, 2)
    assert argv[0] == str(tmp_path / "nm" / ".bin" / "hyperframes")
    assert argv[1:3] == ["render", str(tmp_path / "page")]
    assert argv[argv.index("--workers") + 1] == "2" and "--low-memory-mode" in argv
    assert argv[-2:] == ["-o", str(tmp_path / "v.mp4")]
    ffmpeg = hf.mux(tmp_path / "v.mp4", tmp_path / "n.wav", tmp_path / "o.mp4")
    assert ffmpeg[0] == "ffmpeg" and ffmpeg[ffmpeg.index("-c:v") + 1] == "copy"
    # The same track Remotion writes, so a published video does not depend on which backend drew it.
    assert ffmpeg[ffmpeg.index("-ar") + 1] == "48000"
    assert ffmpeg[ffmpeg.index("-ac") + 1] == "2"


@pytest.mark.parametrize(
    ("asked", "offered"),
    [
        ("hyperframes", ""),  # neither offered
        ("remotion", "hyperframes"),  # no fallback this way
        ("hyperframes", "remotion"),  # nor that way: an explicit request is never swapped
    ],
)
def test_a_renderer_this_worker_does_not_offer_fails_fatally(
    tmp_path: Path, asked: str, offered: str
) -> None:
    ctx = context(tmp_path, bundle(tmp_path, renderer=asked), {})
    render = adapter(tmp_path, 'printf video > "$4"')
    render._render = RenderSettings(node_modules=tmp_path / "node_modules", renderers=offered)
    with pytest.raises(TaskFailureError) as failure:
        render.execute(ctx)
    assert failure.value.reason_code == "render.renderer_unavailable"
    assert failure.value.failure_class == "fatal"


def test_the_default_request_renders_on_a_worker_that_offers_only_remotion(tmp_path: Path) -> None:
    """The stock Compose worker carries no HyperFrames, and Studio asks with its default."""
    ctx = context(tmp_path, bundle(tmp_path, renderer=app_settings.RENDERER_DEFAULT), {})
    render = adapter(tmp_path, 'printf video > "$4"')
    render._render = RenderSettings(node_modules=tmp_path / "node_modules", renderers="remotion")
    provenance = render.execute(ctx)["video"].provenance
    assert (provenance["renderer"], provenance["renderer_requested"]) == ("remotion", "auto")


def test_a_feature_hyperframes_does_not_draw_fails_by_name_instead_of_by_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E2: an explicit HyperFrames request is never drawn by Remotion behind the producer's back."""
    # A template the page does not draw is still a named gap: the story scenes, the deck and the
    # compose shots are drawn now, so this uses one that has no drawing rule at all.
    drawn = props([{"template": "unknown-template@1", "start": 0, "frames": 50, "params": {}}])
    monkeypatch.setattr(
        "ve_worker_render.adapter.bundle.unpack",
        lambda *_, **__: {
            **drawn,
            "renderer": "hyperframes",
            "renderer_reason": None,
            "animation": False,
            "music": None,
        },
    )
    ctx = context(tmp_path, bundle(tmp_path, renderer="hyperframes"), {})
    render = adapter(tmp_path, 'printf video > "$4"')
    render._render = RenderSettings(
        node_modules=tmp_path / "node_modules", renderers="remotion,hyperframes"
    )
    with pytest.raises(TaskFailureError) as failure:
        render.execute(ctx)
    assert failure.value.reason_code == "render.capability_gap"
    assert failure.value.failure_class == "fatal"
    assert failure.value.detail == {"renderer": "hyperframes", "gaps": ["unknown-template@1"]}


def test_a_compose_project_carries_the_page_its_three_and_its_verified_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A compose shot is drawn by the page, from the page's own copy of three and the bundle bytes."""
    install_page_three(monkeypatch, tmp_path)
    digest = "ab" * 32
    template = {
        "template": "compose@2",
        "start": 0,
        "frames": 50,
        "params": {
            "projection": "flat",
            "background": "#101820",
            "objects": [{"id": "kartu", "kind": "sprite", "asset": digest, "size": [1, 1],
                "position": [0, 0, 0], "rotation": [0, 0, 0], "scale": 1, "opacity": 1}],
            "motions": [],
        },
        "assets": {digest: f"assets/{digest}.png"},
    }  # fmt: skip
    public = tmp_path / "public"
    (public / "assets").mkdir(parents=True)
    (public / "image0.svg").write_text("<svg/>")
    (public / "assets" / f"{digest}.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    page = hf.project(props([template]), public, tmp_path / "hf")
    for name in (*hf.SHARED_FILES, "scene-state.js"):
        assert (page / name).is_file()
    for name in hf.THREE_FILES:
        assert (page / "vendor" / name).read_bytes() == (hf.THREE_BUILD / name).read_bytes()
    assert (page / "assets" / f"{digest}.png").read_bytes() == b"\x89PNG\r\n\x1a\n"
    html = (page / "index.html").read_text()
    assert '<canvas id="three"' in html
    assert '"three": "./vendor/three.module.js"' in html
    assert '"three/addons/": "./vendor/addons/"' in html
    # The canvas lies over the pictures: left on, a photo scene kept the drawing before it.
    assert "canvas.style.display = shot && !deckShot && !storyShot ? 'block' : 'none';" in html
    assert html.count("canvas.style.display") == 1


def test_a_clip_shot_carries_its_mp4_and_a_layer_to_seek(tmp_path: Path) -> None:
    """A version 3 clip is drawn from the worker's own MP4, seeked per frame, last frame held."""
    public = tmp_path / "public"
    public.mkdir()
    (public / "image0.svg").write_text("<svg/>")
    (public / "clip0.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    clip = {"clip": "clip0.mp4", "clipFrames": 50, "start": 0, "frames": 50}
    assert hf.gaps(props([clip]), 1.0) == ()
    page = hf.project(props([clip]), public, tmp_path / "hf")
    assert (page / "assets" / "clip0.mp4").read_bytes() == (public / "clip0.mp4").read_bytes()
    html = (page / "index.html").read_text()
    assert "video.src = 'assets/' + src" in html and "seekClip" in html


def test_a_compose_shot_with_a_glb_is_drawn_when_the_page_can_load_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A model object is a content addressed GLB: named a gap only when no loader travels with it."""
    install_page_three(monkeypatch, tmp_path)
    digest = "a" * 64
    template = {
        "template": "compose@1",
        "start": 0,
        "frames": 50,
        "params": {
            "projection": "perspective",
            "background": "#101820",
            "objects": [{"id": "kapal", "kind": "model", "model": digest, "size": [1, 1, 1],
                "position": [0, 0, 0], "rotation": [0, 0, 0], "scale": 1, "opacity": 1}],
            "motions": [],
        },
    }  # fmt: skip
    public = tmp_path / "public"
    (public / "models").mkdir(parents=True)
    (public / "image0.svg").write_text("<svg/>")
    (public / "models" / f"{digest}.glb").write_bytes(b"glTF")
    assert hf.gaps(props([template]), 1.0) == ()
    page = hf.project(props([template]), public, tmp_path / "hf")
    assert (page / "models" / f"{digest}.glb").read_bytes() == b"glTF"
    for name in hf.ADDON_FILES:
        assert (page / "vendor" / "addons" / name).is_file()
    html = (page / "index.html").read_text()
    assert '"three/addons/": "./vendor/addons/"' in html
    # Without the loader the same shot is the named gap again, not a hole where the model is.
    monkeypatch.setattr(hf, "ADDON_DIR", tmp_path / "none")
    assert hf.gaps(props([template]), 1.0) == ("glb",)
    # A figure's rigged model needs the rig module as well, and is named under its own feature.
    figure = {"id": "budi", "kind": "figure", "body": "biped", "rig": digest}
    template["params"] = {"objects": [figure], "motions": []}
    template["models"] = [digest]
    assert hf.gaps(props([template]), 1.0) == ("humanoid-rig",)


def test_a_deck_shot_is_drawn_as_svg_from_the_shared_deck_module(tmp_path: Path) -> None:
    """scene-deck@1 needs no three: it is SVG on the stage, moved by the module Remotion's own copy uses."""
    deck = {
        "template": "scene-deck@1",
        "start": 0,
        "frames": 50,
        "params": {
            "background": "#0b1020",
            "camera": {"move": "zoom-in"},
            "elements": [
                {"id": "peta", "type": "rect", "x": 20, "y": 40, "width": 120, "height": 80,
                 "fill": "#22d3ee"},
                {"id": "judul", "type": "label", "x": 20, "y": 140, "width": 0, "height": 0,
                 "text": "Peta", "fill": "#ffffff"},
            ],
        },
    }  # fmt: skip
    public = tmp_path / "public"
    public.mkdir()
    (public / "image0.svg").write_text("<svg/>")
    assert hf.gaps(props([deck]), 1.0) == ()
    assert "scene-deck@1" in hf.features()
    page = hf.project(props([deck]), public, tmp_path / "hf")
    assert (page / "scene-deck.js").is_file()
    html = (page / "index.html").read_text()
    assert "import { deckFrame } from './scene-deck.js';" in html
    assert 'id="stage"' in html and "drawDeck" in html


def test_a_story_shot_is_drawn_from_the_shared_story_modules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """story-run@1 and story-run-2.5d@1 are the page's own: their rules, their layer, and three."""
    install_page_three(monkeypatch, tmp_path)
    chase = {
        "template": "story-run@1",
        "start": 0,
        "frames": 50,
        "environment": "forest",
        "actors": {"timun-mas": ["walk"]},
    }
    toba = {
        "template": "story-run-2.5d@1",
        "start": 0,
        "frames": 50,
        "params": {"toba": True, "environment": "lake", "actors": {"toba": ["fish"]}},
    }
    public = tmp_path / "public"
    public.mkdir()
    (public / "image0.svg").write_text("<svg/>")
    for i, shot in enumerate((chase, toba)):
        assert hf.gaps(props([shot]), 1.0) == ()
        page = hf.project(props([shot]), public, tmp_path / f"hf-{i}")
        for name in hf.STORY_FILES:
            assert (page / name).is_file()
        html = (page / "index.html").read_text()
        assert "scene-story-page.js" in html and "paintChase" in html and "paintToba" in html
        assert 'id="story-canvas"' in html and 'id="story-overlay"' in html
    assert {"story-run@1", "story-run-2.5d@1", "animation-templates"} <= set(hf.features())
    # Without three the landscape cannot be drawn, so both story templates stay named gaps.
    monkeypatch.setattr(hf, "THREE_BUILD", tmp_path / "none")
    assert hf.gaps(props([chase]), 1.0) == ("story-run@1",)
    assert hf.gaps(props([toba]), 1.0) == ("story-run-2.5d@1",)


def test_a_catalogue_template_is_drawn_from_the_shared_catalogue_modules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The 21 template manifests and the picture each one draws travel with the page."""
    install_page_three(monkeypatch, tmp_path)
    public = tmp_path / "public"
    public.mkdir()
    (public / "image0.svg").write_text("<svg/>")
    shot = {"template": "orbit_object@1", "start": 0, "frames": 50, "params": {"color": "amber"}}
    assert hf.gaps(props([shot]), 1.0) == ()
    page = hf.project(props([shot]), public, tmp_path / "hf")
    for name in hf.CATALOGUE_FILES:
        assert (page / name).is_file()
    assert (page / "vendor" / "addons" / hf.CATALOGUE_ADDON).is_file()
    # The advertisement stays coarse, the gap check is per template: both name what is drawn.
    assert "3d-templates" in hf.features()
    assert set(hf.drawn_templates()) == set(hf.CATALOGUE_IDS)
    # A template built around a GLB is still drawn only with three's loader in the image.
    model = {"template": "model_showcase@1", "start": 0, "frames": 50, "params": {}}
    # three's loader is not in the image, so the model templates are drawn only without their GLB.
    addon = tmp_path / "addons-only" / "addons" / hf.CATALOGUE_ADDON
    addon.parent.mkdir(parents=True)
    addon.write_text("// addon\n")
    monkeypatch.setattr(hf, "ADDON_DIR", tmp_path / "addons-only" / "addons")
    assert hf.gaps(props([model]), 1.0) == ("glb",)
    assert hf.gaps(props([shot]), 1.0) == ()
    assert "glb" not in hf.features()
    # Without the catalogue modules the templates are named gaps again, not drawn as something else.
    monkeypatch.setattr(hf, "SHARED_DIR", tmp_path / "none")
    assert hf.gaps(props([shot]), 1.0) == ("orbit_object@1",)


def test_the_page_draws_a_node_with_no_attributes_and_a_light_with_no_args(
    tmp_path: Path,
) -> None:
    """A deck's groups and a story's light have no props of their own.

    Both are built with the empty defaults instead of failing inside ``Object.entries`` or a spread,
    which reached the browser as a page error and left the stage blank while the renderer reported
    success (acceptance E2-03, 2026-12-19).
    """
    public = tmp_path / "public"
    public.mkdir()
    (public / "image0.svg").write_text("<svg/>")
    page = hf.project(props(), public, tmp_path / "hf")
    html = (page / "index.html").read_text()
    assert "const svg = (name, attributes = {})" in html
    assert "svg('g')" in html
    story = (hf.SHARED_DIR / "scene-story-page.js").read_text()
    assert "new HemisphereLight(...(args ?? props.args ?? []))" in story
    # The stage is the composition's, top left and 3x, so the frame clips it exactly as Remotion does.
    assert "#template { position: absolute; top: 0; left: 0;" in html
    assert "#template { position: absolute; top: 300px" not in html


def test_a_scaled_render_is_the_same_page_zoomed(tmp_path: Path) -> None:
    """Remotion gets `renderScale`; HyperFrames gets the same picture as a zoomed page."""
    public = tmp_path / "public"
    public.mkdir()
    (public / "image0.svg").write_text("<svg/>")
    page = hf.project(props(), public, tmp_path / "hf", 0.5)
    html = (page / "index.html").read_text()
    assert "zoom: 0.5;" in html
    # The composition declares the picture's size, so the capture is 540x960 and the inspector
    # accepts it; the layout inside is still the bundle size, zoomed.
    assert 'data-width="540" data-height="960"' in html
    assert "width: 1080px; height: 1920px" in html
    assert hf.gaps(props(), 0.5) == ()  # scale is a drawn feature, not a gap
    assert hf.unsupported(props(), 0.5) is None
    assert hf.unsupported(props(), 1.0) is None


def test_the_capability_names_what_an_enabled_renderer_lacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The advertisement follows what the image carries, not what this checkout has installed.
    monkeypatch.setattr(hf, "THREE_BUILD", tmp_path / "none")
    settings = WorkerSettings(storage_dir=tmp_path, **BASE)
    both = RenderSettings(
        node_modules=tmp_path,
        renderers="remotion,hyperframes",
        hyperframes_node_modules=tmp_path / "none",
    )
    report = next(
        item
        for item in RenderAdapter(settings, both).capabilities()
        if item["capability"] == "media.render"
    )
    assert report["status"] == "failed" and "hyperframes" in report["details"]["missing"]
    assert report["details"]["renderers"] == ["remotion", "hyperframes"]
    # The advertisement names what each backend draws; the server derives its gate from this.
    assert report["details"]["renderer_features"] == {
        "remotion": [
            "2d",
            "captions",
            "transitions",
            "clips",
            "scene-deck@1",
            "story-run@1",
            "story-run-2.5d@1",
            "landscape",
            "scale",
            "compose@1",
            "compose@2",
            "glb",
            "animation-templates",
            "3d-templates",
            "humanoid-rig",
        ],
        # The deck needs no three, so it is advertised by every image; compose and glb are not.
        "hyperframes": [
            "2d",
            "captions",
            "transitions",
            "clips",
            "landscape",
            "scale",
            "scene-deck@1",
        ],
    }
    # With three, the shared scene modules and three's loader in the image, the 3D shots are drawn.
    install_page_three(monkeypatch, tmp_path)
    report = next(
        item
        for item in RenderAdapter(settings, both).capabilities()
        if item["capability"] == "media.render"
    )
    assert {"compose@1", "compose@2", "glb", "humanoid-rig", "animation-templates"} <= set(
        report["details"]["renderer_features"]["hyperframes"]
    )
    only = RenderSettings(node_modules=tmp_path, renderers="hyperframes")
    report = next(
        item
        for item in RenderAdapter(settings, only).capabilities()
        if item["capability"] == "media.render"
    )
    assert "remotion" not in report["details"]["missing"]
    typo = RenderSettings(node_modules=tmp_path, renderers="remotion,hyperframe")
    report = next(
        item
        for item in RenderAdapter(settings, typo).capabilities()
        if item["capability"] == "media.render"
    )
    assert "renderers" in report["details"]["missing"]


def test_a_one_scene_project_declares_only_that_scenes_duration(tmp_path: Path) -> None:
    """A scene segment is the same page with one scene, so its page stops at that scene's end."""
    public = tmp_path / "public"
    public.mkdir()
    (public / "image0.svg").write_text("<svg>0</svg>")
    (public / "image1.svg").write_text("<svg>1</svg>")
    both = props()
    both["scenes"] = [
        {**both["scenes"][0], "frames": 2500},
        {**both["scenes"][0], "frames": 300, "images": ["image1.svg"]},
    ]
    single = {**both, "scenes": [both["scenes"][1]]}
    page = hf.project(single, public, tmp_path / "hf-scene")
    html = (page / "index.html").read_text()
    assert 'data-duration="12.0"' in html
    assert sorted(p.name for p in (page / "assets").iterdir()) == ["image1.svg"]
    start = html.index('id="props">') + len('id="props">')
    data = json.loads(html[start : html.index("</script>", start)].replace("<\\/", "</"))
    assert [scene["frames"] for scene in data["scenes"]] == [300]


def test_every_shared_file_the_page_imports_is_shipped_with_it() -> None:
    """A shared module imported by a shipped one but missing from the list is a 404 at render time."""
    import re

    shipped = {*hf.SHARED_FILES, *hf.STORY_FILES, *hf.CATALOGUE_FILES}
    for name in hf.SHARED_FILES:
        source = (hf.SHARED_DIR / name).read_text(encoding="utf-8")
        for target in re.findall(r"""from\s+["']\./([\w.-]+\.js)["']""", source):
            assert target in shipped, f"{name} imports {target}, which the page does not get"
