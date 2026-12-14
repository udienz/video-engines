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
    with pytest.raises(BundleError, match="scale"):
        hf.check(props(), 0.5)
    with pytest.raises(BundleError, match="remotion"):
        hf.check(props([{"clip": "clip0.mp4", "start": 0, "frames": 50}]), 1.0)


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
    assert html.count("</script>") == 2  # the props and the module: the narration closes neither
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
    ("asked", "offered", "reason"),
    [
        ("hyperframes", "", "render.renderer_unavailable"),  # neither offered
        ("remotion", "hyperframes", "render.renderer_unavailable"),  # no fallback this way
        ("hyperframes", "remotion", None),  # falls back to Remotion
    ],
)
def test_a_renderer_this_worker_does_not_offer_fails_fatally_or_falls_back_to_remotion(
    tmp_path: Path, asked: str, offered: str, reason: str | None
) -> None:
    ctx = context(tmp_path, bundle(tmp_path, renderer=asked), {})
    render = adapter(tmp_path, 'printf video > "$4"')
    render._render = RenderSettings(node_modules=tmp_path / "node_modules", renderers=offered)
    if reason is None:
        provenance = render.execute(ctx)["video"].provenance
        assert provenance["renderer"] == "remotion"
        assert provenance["renderer_requested"] == "hyperframes"
        assert provenance["renderer_fallback"] == "unavailable"
        return
    with pytest.raises(TaskFailureError) as failure:
        render.execute(ctx)
    assert failure.value.reason_code == reason
    assert failure.value.failure_class == "fatal"


def test_a_smaller_picture_goes_to_remotion_or_is_refused_without_it(tmp_path: Path) -> None:
    ctx = context(tmp_path, bundle(tmp_path, renderer="hyperframes"), {"scale": 0.5})
    render = adapter(tmp_path, 'printf video > "$4"')
    render._render = RenderSettings(
        node_modules=tmp_path / "node_modules", renderers="remotion,hyperframes"
    )
    output = render.execute(ctx)["video"]
    assert (output.provenance["renderer"], output.provenance["renderer_fallback"]) == (
        "remotion",
        "scale",
    )
    (tmp_path / "only").mkdir()
    only = context(tmp_path / "only", bundle(tmp_path, renderer="hyperframes"), {"scale": 0.5})
    render._render = RenderSettings(node_modules=tmp_path / "node_modules", renderers="hyperframes")
    with pytest.raises(TaskFailureError) as failure:
        render.execute(only)
    assert failure.value.reason_code == "render.bundle_invalid"
    assert hf.unsupported(props(), 1.0) is None
    assert hf.unsupported(props([{"clip": "clip0.mp4", "start": 0, "frames": 50}]), 1.0) == "clips"


def test_the_capability_names_what_an_enabled_renderer_lacks(tmp_path: Path) -> None:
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
