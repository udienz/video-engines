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


def test_what_this_renderer_does_not_draw_is_refused_before_any_time_is_spent() -> None:
    hf.check(props(), 1.0)
    hf.check(props(), 0.5)  # a smaller picture is the same page, zoomed
    template = {"template": "story-run@1", "start": 0, "frames": 50, "params": {}}
    with pytest.raises(BundleError, match="story-run@1"):
        hf.check(props([template]), 1.0)
    with pytest.raises(BundleError, match="clips"):
        hf.check(props([{"clip": "clip0.mp4", "start": 0, "frames": 50}]), 1.0)
    assert hf.gaps(props(), 1.0) == ()
    assert hf.gaps(props([template]), 1.0) == ("story-run@1",)


def test_a_compose_shot_is_a_gap_only_when_the_page_has_no_three(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The declarative 3D shots are the page's own; without three in the image they are named."""
    template = {"template": "compose@2", "start": 0, "frames": 50, "params": {"objects": []}}
    assert hf.gaps(props([template]), 1.0) == ()  # this checkout carries three and the page
    monkeypatch.setattr(hf, "THREE_BUILD", tmp_path / "none")
    assert hf.gaps(props([template]), 1.0) == ("compose@2",)
    with pytest.raises(BundleError, match="compose@2"):
        hf.check(props([template]), 1.0)


def test_a_compose_shot_that_needs_a_glb_is_named() -> None:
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
    assert hf.gaps(props([template]), 1.0) == ("glb",)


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


def test_a_feature_hyperframes_does_not_draw_fails_by_name_instead_of_by_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E2: an explicit HyperFrames request is never drawn by Remotion behind the producer's back."""
    drawn = props([{"template": "story-run-2.5d@1", "start": 0, "frames": 50, "params": {}}])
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
    assert failure.value.detail == {"renderer": "hyperframes", "gaps": ["story-run-2.5d@1"]}


def test_a_compose_project_carries_the_page_its_three_and_its_verified_images(
    tmp_path: Path,
) -> None:
    """A compose shot is drawn by the page, from the page's own copy of three and the bundle bytes."""
    if not hf.three_available():
        pytest.skip("this checkout has no three build for the page")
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
    assert '{"imports": {"three": "./vendor/three.module.js"}}' in html


def test_a_scaled_render_is_the_same_page_zoomed(tmp_path: Path) -> None:
    """Remotion gets `renderScale`; HyperFrames gets the same picture as a zoomed page."""
    public = tmp_path / "public"
    public.mkdir()
    (public / "image0.svg").write_text("<svg/>")
    page = hf.project(props(), public, tmp_path / "hf", 0.5)
    html = (page / "index.html").read_text()
    assert "zoom: 0.5;" in html
    assert 'data-width="1080" data-height="1920"' in html  # the page keeps the bundle size
    assert hf.gaps(props(), 0.5) == ()  # scale is a drawn feature, not a gap
    assert hf.unsupported(props(), 0.5) is None
    assert hf.unsupported(props([{"clip": "clip0.mp4", "start": 0, "frames": 50}]), 1.0) == "clips"


def test_the_capability_names_what_an_enabled_renderer_lacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The checkout may or may not carry three; the advertisement is the same question either way.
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
            "landscape",
            "scale",
            "compose@1",
            "compose@2",
            "animation-templates",
            "3d-templates",
        ],
        "hyperframes": ["2d", "captions", "transitions", "landscape", "scale"],
    }
    # With three and the shared scene modules in the image, the declarative 3D shots are drawn.
    monkeypatch.undo()
    if hf.three_available():
        report = next(
            item
            for item in RenderAdapter(settings, both).capabilities()
            if item["capability"] == "media.render"
        )
        assert {"compose@1", "compose@2"} <= set(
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
