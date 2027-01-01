"""The render adapter with a stand-in for Remotion and Piper: contract, failures, cancellation."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import wave
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from test_render_bundle import bundle, narration_zip

from ve_api.studio.animation import template_capability
from ve_artifacts import Measured
from ve_contracts.narration import text_sha256
from ve_worker import TaskCancelledError, TaskContext, TaskFailureError, WorkerSettings
from ve_worker_render import audio_archive, music, output, segments
from ve_worker_render import bundle as render_bundle
from ve_worker_render.adapter import RenderAdapter, RenderSettings

BASE: dict[str, Any] = {
    "gateway_url": "http://gateway",
    "agent_url": "http://agent",
    "worker_token": "x",
    "node_token": "x",
}


def adapter(
    tmp_path: Path,
    script: str,
    inspector: Callable[[Path, float, tuple[int, int]], Any] | None = None,
    *,
    chase_preview: bool = False,
    animation_worker: bool = False,
    universal: bool = False,
) -> RenderAdapter:
    """``script`` replaces the remotion program; the output path is its fourth argument."""
    program = tmp_path / "node_modules" / ".bin" / "remotion"
    program.parent.mkdir(parents=True)
    program.write_text(f"#!/bin/sh\n{script}\n")
    program.chmod(0o755)
    settings = WorkerSettings(storage_dir=tmp_path, scratch_dir=tmp_path, **BASE)
    return RenderAdapter(
        settings,
        RenderSettings(node_modules=tmp_path / "node_modules"),
        allow_chase_preview=chase_preview,
        animation_worker=animation_worker,
        universal=universal,
        inspector=inspector or (lambda *_: None),  # the stand-in writes text, not video
    )


def spoken(tmp_path: Path, source: Path) -> Path:
    """The narration of a bundle: silent scenes of one second each, as the TTS task would write."""
    with zipfile.ZipFile(source) as archive:
        scenes = json.loads(archive.read("bundle.json"))["scenes"]
    return narration_zip(tmp_path / "narration.zip", [x["narration"] for x in scenes])


class Store:
    def __init__(self, sources: dict[str, Path]) -> None:
        self.sources = sources

    def fetch(self, key: str, destination: Path, __: Measured) -> None:
        shutil.copy(self.sources[key], destination)


def context(
    tmp_path: Path,
    source: Path,
    parameters: dict[str, Any],
    cancel: threading.Event | None = None,
    narration: Path | None = None,
    outputs: list[dict[str, str]] | None = None,
) -> TaskContext:
    scratch = tmp_path / "attempt"
    scratch.mkdir()
    return TaskContext(
        task_id="t",
        attempt_id="a",
        generation=1,
        spec={
            "parameters": parameters,
            "outputs": outputs or [{"name": "video", "artifact_type": "media.video"}],
        },
        inputs=[
            {"name": "bundle", "artifact_id": "id", "object_key": "bundle", "size_bytes": 1, "sha256": "0"},
            {"name": "narration", "artifact_id": "nid", "object_key": "narration", "size_bytes": 1, "sha256": "0"},
        ],
        scratch=scratch,
        _store=Store({"bundle": source, "narration": narration or spoken(tmp_path, source)}),  # type: ignore[arg-type]
        _progress=lambda *_: None,
        _cancel=cancel or threading.Event(),
        _fenced=threading.Event(),
    )  # fmt: skip


def test_a_bundle_becomes_a_video_output(tmp_path: Path) -> None:
    render = adapter(tmp_path, 'printf video > "$4"')
    ctx = context(tmp_path, bundle(tmp_path), {"scale": 0.5})
    output = render.execute(ctx)["video"]
    assert output.path.read_text() == "video"
    assert output.provenance["duration_seconds"] == 1.6
    props = json.loads((ctx.scratch / "props.json").read_text())
    assert props["scenes"][0]["frames"] == 40
    assert "renderScale" not in props
    assert render.capabilities()[0]["status"] == "validated"
    scenes = output.provenance["timeline"]
    assert scenes[0]["start_seconds"] == 0.0 and scenes[0]["end_seconds"] == 1.6

    story_tmp = tmp_path / "story"
    story_tmp.mkdir()
    story_text = "Satu dua. Tiga empat."
    story = bundle(
        story_tmp,
        schema_version=5,
        fps=30,
        scenes=[
            {
                "narration": story_text,
                "shots": [
                    {
                        "id": "field",
                        "template": "story-run@1",
                        "words": [0, 4],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "environment": "rice-fields",
                        "actors": {"timun-mas": ["walk", "look-back"]},
                    }
                ],
            }
        ],
    )
    narration = narration_zip(story_tmp / "story-narration.zip", [story_text], spoken=[0.5, 0.5])
    story_context = context(story_tmp, story, {}, narration=narration)
    story_render = adapter(story_tmp, 'printf story > "$4"', animation_worker=True)
    assert story_render.execute(story_context)["video"].path.read_text() == "story"
    story_props = json.loads((story_context.scratch / "props.json").read_text())
    assert story_props["scenes"][0]["shots"][0]["template"] == "story-run@1"

    chase_25d_tmp = tmp_path / "story-25d"
    chase_25d_tmp.mkdir()
    chase_25d = bundle(
        chase_25d_tmp,
        schema_version=5,
        fps=30,
        scenes=[
            {
                "narration": story_text,
                "shots": [
                    {
                        "id": "field",
                        "template": "story-run-2.5d@1",
                        "words": [0, 4],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "params": {
                            "environment": "rice-fields",
                            "actors": {"timun-mas": ["walk", "look-back"]},
                        },
                    }
                ],
            }
        ],
    )
    chase_25d_narration = narration_zip(
        chase_25d_tmp / "narration.zip", [story_text], spoken=[0.5, 0.5]
    )
    chase_25d_context = context(chase_25d_tmp, chase_25d, {}, narration=chase_25d_narration)
    assert story_render.execute(chase_25d_context)["video"].path.read_text() == "story"
    chase_25d_props = json.loads((chase_25d_context.scratch / "props.json").read_text())
    assert chase_25d_props["scenes"][0]["shots"][0]["template"] == "story-run-2.5d@1"


@pytest.mark.parametrize("scale", [1 / 3, 2 / 3, 1.0])
def test_chase_buffer_uses_task_scale(tmp_path: Path, scale: float) -> None:
    text = "Lari. Menoleh. Dikejar. Mengambil."
    shot = {
        "id": "A",
        "template": "timun-mas-chase@1",
        "words": [0, 4],
        "transition_in": {"type": "cut", "duration_ms": 0},
    }
    source = bundle(
        tmp_path,
        schema_version=5,
        fps=30,
        scenes=[{"narration": text, "shots": [shot]}],
        renderScale=0.25,
    )
    audio = narration_zip(tmp_path / "voice.zip", [text], seconds=9, spoken=[3, 1, 2, 3])
    ctx = context(tmp_path, source, {"scale": scale}, narration=audio)
    adapter(tmp_path, 'printf video > "$4"', chase_preview=True).execute(ctx)
    props = json.loads((ctx.scratch / "props.json").read_text())
    assert props["renderScale"] == scale


def test_animation_worker_reports_story_required_for_chase_template(tmp_path: Path) -> None:
    text = "Lari. Menoleh."
    shot = {
        "id": "A",
        "template": "timun-mas-chase@1",
        "words": [0, len(text.split())],
        "transition_in": {"type": "cut", "duration_ms": 0},
    }
    source = bundle(
        tmp_path,
        schema_version=5,
        fps=30,
        scenes=[{"narration": text, "shots": [shot]}],
    )
    audio = narration_zip(tmp_path / "voice.zip", [text], seconds=2)
    ctx = context(tmp_path, source, {}, narration=audio)
    with pytest.raises(TaskFailureError) as failure:
        adapter(tmp_path, "exit 0", animation_worker=True).execute(ctx)
    assert failure.value.reason_code == "render.animation_story_required"


@pytest.mark.parametrize(
    ("script", "parameters", "changes", "reason"),
    [
        ("exit 3", {}, {}, "render.failed"),
        ("exit 0", {}, {}, "render.output_invalid"),
        ("kill -9 $$", {}, {}, "render.killed"),
        ("exit 0", {"scale": 4.0}, {}, "render.invalid_parameters"),
        ("exit 0", {"max_seconds": 1.0}, {}, "render.too_long"),
        ("exit 0", {"max_seconds": 3600}, {}, "render.output_invalid"),  # accepted, then drawn
        ("exit 0", {"max_seconds": 3601}, {}, "render.invalid_parameters"),
        ("exit 0", {"max_seconds": 1.0}, {"width": 1920, "height": 1080}, "render.too_long"),
        ("exit 0", {}, {"scenes": []}, "render.bundle_invalid"),
    ],
)
def test_failures_have_stable_reason_codes(
    tmp_path: Path, script: str, parameters: dict[str, Any], changes: dict[str, Any], reason: str
) -> None:
    ctx = context(tmp_path, bundle(tmp_path, **changes), parameters)
    with pytest.raises(TaskFailureError) as failure:
        adapter(tmp_path, script).execute(ctx)
    assert failure.value.reason_code == reason
    if reason == "render.too_long":
        assert (failure.value.detail or {})["max_seconds"] == 1.0


def test_cancelling_stops_the_renderer_and_its_children(tmp_path: Path) -> None:
    cancel = threading.Event()
    marker = tmp_path / "survived"
    render = adapter(tmp_path, f"(sleep 3; touch {marker}) &\nwait")
    ctx = context(tmp_path, bundle(tmp_path), {}, cancel)
    threading.Timer(0.5, cancel.set).start()
    with pytest.raises(TaskCancelledError):
        render.execute(ctx)
    threading.Event().wait(3.5)
    assert not marker.exists()


def test_without_the_tools_the_capability_fails(tmp_path: Path) -> None:
    settings = WorkerSettings(storage_dir=tmp_path, **BASE)
    render = RenderAdapter(settings, RenderSettings(node_modules=tmp_path))
    (report,) = render.capabilities()
    assert report["status"] == "failed" and "remotion" in report["details"]["missing"]
    assert report["capability"] == "media.render"
    three_d = RenderAdapter(settings, RenderSettings(node_modules=tmp_path), three_d_only=True)
    (report,) = three_d.capabilities()
    assert report["capability"] == "media.render.3d"
    assert report["details"]["templates"] == [
        "biological_cell@1",
        "city_blocks@1",
        "compose@1",
        "dna_helix@1",
        "earth_globe@1",
        "environment_diorama@1",
        "exploded_assembly@1",
        "fractal_growth@1",
        "mechanical_system@1",
        "model_showcase@1",
        "molecular_structure@1",
        "network_graph@1",
        "optics_lab@1",
        "orbit_object@1",
        "particle_flow@1",
        "phone_mockup@1",
        "phyllotaxis@1",
        "scale_comparison@1",
        "solar_system@1",
        "terrain_cross_section@1",
        "wave_field@1",
    ]
    assert report["status"] == "failed" and "three" in report["details"]["missing"]
    animation = RenderAdapter(
        settings, RenderSettings(node_modules=tmp_path), animation_worker=True
    )
    (report,) = animation.capabilities()
    assert report["capability"] == "media.render.animation"
    assert report["status"] == "failed" and report["reason_code"] == "render.animation_unavailable"
    assert "ChaseBundle" in report["details"]["missing"]

    modules = tmp_path / "ready" / "node_modules"
    (modules / ".bin").mkdir(parents=True)
    (modules / ".bin/remotion").touch()
    for dependency in ("three", "@remotion/three", "@react-three/fiber"):
        package = modules / dependency / "package.json"
        package.parent.mkdir(parents=True)
        package.touch()
    prototype = modules.parent / "src/prototype"
    prototype.mkdir(parents=True)
    for component in ("ChaseBundle", "ChaseScene", "Toba"):
        (prototype / f"{component}.tsx").touch()
    ready = RenderAdapter(
        WorkerSettings(storage_dir=tmp_path / "ready", **BASE),
        RenderSettings(node_modules=modules),
        animation_worker=True,
    )

    def reports() -> dict[str, dict[str, Any]]:
        return {item["capability"]: item for item in ready.capabilities()}

    def assert_template_capability_contract(
        capabilities: dict[str, dict[str, Any]],
    ) -> None:
        templates = capabilities["media.render.animation"]["details"]["templates"]
        advertised = {
            name for name in capabilities if name.startswith("media.render.animation.template.")
        }
        assert advertised == {template_capability(template) for template in templates}

    capabilities = reports()
    assert_template_capability_contract(capabilities)
    report = capabilities["media.render.animation"]
    assert report["capability"] == "media.render.animation"
    assert report["status"] == "validated"
    assert report["details"]["templates"] == ["story-run@1"]
    assert capabilities[template_capability("story-run@1")]["details"] == {
        "template": "story-run@1"
    }
    scene = prototype / "ChaseScene.tsx"
    composition = prototype / "ChaseBundle.tsx"
    checksums = {
        name: hashlib.sha256((prototype / name).read_bytes()).hexdigest()
        for name in ("ChaseScene.tsx", "ChaseBundle.tsx")
    }
    (prototype / "SHA256SUMS").write_text(
        "".join(f"{checksums[name]}  {name}\n" for name in checksums)
    )
    capabilities = reports()
    assert_template_capability_contract(capabilities)
    report = capabilities["media.render.animation"]
    assert report["details"]["templates"] == ["story-run@1", "story-run-2.5d@1"]
    assert template_capability("story-run-2.5d@1") in capabilities
    deck = prototype / "SceneDeck.tsx"
    deck.write_text("verified scene deck component")
    deck_checksum = hashlib.sha256(deck.read_bytes()).hexdigest()
    composition.write_text("verified animation composition")
    composition_checksum = hashlib.sha256(composition.read_bytes()).hexdigest()
    checksum = checksums["ChaseScene.tsx"]
    (prototype / "SHA256SUMS").write_text(
        f"{composition_checksum}  ChaseBundle.tsx\n"
        f"{checksum}  ChaseScene.tsx\n"
        f"{deck_checksum}  SceneDeck.tsx\n"
    )
    capabilities = reports()
    assert_template_capability_contract(capabilities)
    report = capabilities["media.render.animation"]
    assert report["details"]["templates"] == [
        "story-run@1",
        "story-run-2.5d@1",
        "scene-deck@1",
    ]
    assert template_capability("scene-deck@1") in capabilities
    (prototype / "SHA256SUMS").write_text(
        f"{composition_checksum}  ChaseBundle.tsx\n"
        f"{checksum}  ChaseScene.tsx\n"
        f"{'0' * 64}  SceneDeck.tsx\n"
    )
    capabilities = reports()
    assert_template_capability_contract(capabilities)
    report = capabilities["media.render.animation"]
    assert report["details"]["templates"] == ["story-run@1", "story-run-2.5d@1"]
    assert template_capability("scene-deck@1") not in capabilities
    (prototype / "SHA256SUMS").write_text(
        f"{composition_checksum}  ChaseBundle.tsx\n"
        f"{checksum}  ChaseScene.tsx\n"
        f"{deck_checksum}  SceneDeck.tsx\n"
    )
    for component in (scene, composition):
        original = component.read_bytes()
        component.write_bytes(original + b"tampered")
        capabilities = reports()
        assert_template_capability_contract(capabilities)
        report = capabilities["media.render.animation"]
        assert report["details"]["templates"] == ["story-run@1"]
        assert set(capabilities) == {
            "media.render.animation",
            template_capability("story-run@1"),
        }
        component.write_bytes(original)
        capabilities = reports()
        assert_template_capability_contract(capabilities)
        report = capabilities["media.render.animation"]
        assert report["details"]["templates"] == [
            "story-run@1",
            "story-run-2.5d@1",
            "scene-deck@1",
        ]
        assert template_capability("scene-deck@1") in capabilities
    (prototype / "SHA256SUMS").write_text(f"{'0' * 64}  ChaseScene.tsx\n")
    capabilities = reports()
    assert_template_capability_contract(capabilities)
    report = capabilities["media.render.animation"]
    assert report["details"]["templates"] == ["story-run@1"]
    assert template_capability("story-run-2.5d@1") not in capabilities
    assert template_capability("scene-deck@1") not in capabilities
    paths = (
        "../three/compose/ComposeScene.tsx",
        "../three/compose/figure.ts",
        "../three/compose/state.ts",
        "../three/templates/compose/template.json",
        "../shared/scene-3d.js",
        "../three/compose/Person.tsx",
        "../shared/scene-3d-rig.js",
        "../shared/scene-3d-stage.js",
    )
    for name in paths:
        component = prototype / name
        component.parent.mkdir(parents=True, exist_ok=True)
        component.write_text(name)
    (prototype / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256((prototype / name).read_bytes()).hexdigest()}  {name}\n"
            for name in ("ChaseBundle.tsx", *paths)
        )
    )
    capabilities = reports()
    assert_template_capability_contract(capabilities)
    compose = template_capability("compose@1")
    assert compose in capabilities
    # compose@2 is a separate runtime: the compose@1 components alone do not advertise it.
    assert template_capability("compose@2") not in capabilities
    compose2 = (
        "../three/compose2/parts.ts",
        "../three/compose2/texture.ts",
    )
    for name in compose2:
        component = prototype / name
        component.parent.mkdir(parents=True, exist_ok=True)
        component.write_text(name)
    (prototype / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256((prototype / name).read_bytes()).hexdigest()}  {name}\n"
            for name in ("ChaseBundle.tsx", *paths, *compose2)
        )
    )
    capabilities = reports()
    assert_template_capability_contract(capabilities)
    assert template_capability("compose@2") in capabilities
    (prototype / compose2[0]).write_text("tampered")
    capabilities = reports()
    assert_template_capability_contract(capabilities)
    assert compose in capabilities and template_capability("compose@2") not in capabilities
    (prototype / paths[0]).write_text("tampered")
    assert compose not in reports()
    chase = adapter(tmp_path, "exit 0", chase_preview=True)
    report = next(c for c in chase.capabilities() if c["capability"] == "media.render.chase")
    assert report["capability"] == "media.render.chase"
    assert report["status"] == "failed" and "three" in report["details"]["missing"]


def test_animation_worker_mode_requires_production(monkeypatch: pytest.MonkeyPatch) -> None:
    from ve_worker_render import __main__ as render_main

    monkeypatch.setenv("VE_RENDER_TASK", "render")
    monkeypatch.setenv("VE_RENDER_ANIMATION_ONLY", "1")
    monkeypatch.setenv("VE_ENVIRONMENT", "dev")
    monkeypatch.setenv("VE_TRANSPORT", "gateway")
    monkeypatch.setenv("VE_GATEWAY_URL", "http://gateway")
    monkeypatch.setenv("VE_WORKER_TOKEN", "test-token")
    with pytest.raises(SystemExit, match="isolated production worker"):
        render_main.main()

    seen: dict[str, Any] = {}

    class WorkerStub:
        def __init__(self, _settings: WorkerSettings, adapter: RenderAdapter) -> None:
            seen["adapter"] = adapter

        def run_forever(self, _stop: threading.Event) -> None:
            seen["started"] = True

    monkeypatch.setenv("VE_ENVIRONMENT", "production")
    monkeypatch.setattr(render_main, "Worker", WorkerStub)
    render_main.main()
    assert seen["started"] and seen["adapter"]._animation_worker


def test_production_3d_uses_the_bundle_composition_and_software_webgl(tmp_path: Path) -> None:
    from ve_worker_render import bundle as render_bundle

    props = tmp_path / "props.json"
    props.write_text(json.dumps({"scenes": [{"shots": [{"template": "orbit_object@1"}]}]}))
    argv = render_bundle.command(
        tmp_path / "node_modules", tmp_path, props, tmp_path / "out.mp4", 1, 1
    )
    assert argv[2].endswith("workers/render/remotion/src/index.tsx")
    assert "--gl=swangle" in argv


def test_a_rendered_file_that_fails_inspection_is_never_handed_on(tmp_path: Path) -> None:
    seen: list[tuple[Path, float]] = []

    def refuse(path: Path, scale: float, size: tuple[int, int]) -> None:
        assert size == (1080, 1920)
        seen.append((path, scale))
        raise output.OutputError("codec")

    ctx = context(tmp_path, bundle(tmp_path), {"scale": 0.5})
    with pytest.raises(TaskFailureError) as failure:
        adapter(tmp_path, 'printf video > "$4"', refuse).execute(ctx)
    assert failure.value.reason_code == "render.output_invalid"
    assert failure.value.failure_class == "fatal" and failure.value.detail == {"reason": "codec"}
    assert seen[0][1] == 0.5  # inspected at the scale the render used


def test_inspection_is_skipped_when_nothing_was_rendered(tmp_path: Path) -> None:
    def never(path: Path, scale: float, size: tuple[int, int]) -> None:
        raise AssertionError("an empty file is refused before it is inspected")

    ctx = context(tmp_path, bundle(tmp_path), {})
    with pytest.raises(TaskFailureError) as failure:
        adapter(tmp_path, "exit 0", never).execute(ctx)
    assert failure.value.detail is None


def test_audio_spoken_from_other_text_fails_the_render_for_good(tmp_path: Path) -> None:
    other = narration_zip(tmp_path / "other.zip", ["Teks lain."])
    ctx = context(tmp_path, bundle(tmp_path), {}, narration=other)
    with pytest.raises(TaskFailureError) as failure:
        adapter(tmp_path, 'printf video > "$4"').execute(ctx)
    assert failure.value.reason_code == "render.narration_mismatch"
    assert failure.value.failure_class == "fatal"


def test_the_render_worker_has_no_voice() -> None:
    """Speech is the TTS task's work; a render worker cannot be given a speaker or a voice."""
    assert "speaker" not in RenderAdapter.__init__.__code__.co_varnames
    assert not {"voice", "voice_engine", "f5_dir"} & set(RenderSettings.model_fields)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_a_version_4_bundle_gets_its_music_mixed_in_and_the_license_recorded(
    tmp_path: Path,
) -> None:
    from test_render_music import bundle_v4, good, mean_volume, tone

    # The stand-in renderer writes a real two-second MP4 with a silent audio track.
    script = (
        "ffmpeg -nostdin -v error -f lavfi -i color=c=black:s=64x64:d=2:r=25 "
        "-f lavfi -i anullsrc=r=8000:cl=mono -t 2 -c:v libx264 -pix_fmt yuv420p -c:a aac "
        '-shortest -y "$4"'
    )
    render = adapter(tmp_path, script)
    track = tone(tmp_path / "t.mp3", 3).read_bytes()
    source = bundle_v4(tmp_path, good(gain_db=-12), track=track)
    ctx = context(tmp_path, source, {"scale": 0.5})
    result = render.execute(ctx)["video"]
    assert result.provenance["music"]["license"]["id"] == "CC0-1.0"
    assert result.provenance["music"]["gain_db"] == -12.0
    assert "file" not in result.provenance["music"]  # the license and the levels, not a path
    assert mean_volume(result.path) > -45  # the source was silent, the mix is not


def story_bundle(at: Path) -> Path:
    """A version 5 animation bundle, drawn by the Chase composition."""
    text = "Satu dua. Tiga empat."
    return bundle(
        at,
        schema_version=5,
        fps=30,
        scenes=[
            {
                "narration": text,
                "shots": [
                    {
                        "id": "field",
                        "template": "story-run@1",
                        "words": [0, 4],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "environment": "rice-fields",
                        "actors": {"timun-mas": ["walk", "look-back"]},
                    }
                ],
            }
        ],
    )


def test_a_universal_worker_reports_every_style_it_can_draw(tmp_path: Path) -> None:
    reports = {
        report["capability"]: report
        for report in adapter(tmp_path, "exit 0", universal=True).capabilities()
    }
    assert reports["media.render"]["status"] == "validated"
    assert reports["media.render"]["details"]["missing"] == []
    # Neither the three.js packages nor the prototype components sit beside the stand-in,
    # so each style refuses on its own with its own reason; the 2D render still works.
    assert reports["media.render.3d"]["reason_code"] == "render.three_d_unavailable"
    assert reports["media.render.animation"]["reason_code"] == "render.animation_unavailable"
    assert "ChaseBundle" in reports["media.render.animation"]["details"]["missing"]


def test_a_universal_worker_draws_each_style_with_its_own_composition(tmp_path: Path) -> None:
    log = tmp_path / "composition"
    script = f'printf "%s %s\\n" "$2" "$3" > {log}\nprintf video > "$4"'

    flat_dir = tmp_path / "flat"
    flat_dir.mkdir()
    render = adapter(flat_dir, script, universal=True)
    flat = render.execute(context(flat_dir, bundle(flat_dir), {}))
    assert flat["video"].path.read_text() == "video"
    assert log.read_text().split()[-1] == "Bundle"
    assert log.read_text().split()[0].endswith("remotion/src/index.tsx")

    # The same container draws the animation bundle with the prototype composition.
    story_dir = tmp_path / "story"
    story_dir.mkdir()
    source = story_bundle(story_dir)
    narration = narration_zip(story_dir / "voice.zip", ["Satu dua. Tiga empat."], spoken=[0.5, 0.5])
    story = render.execute(context(story_dir, source, {}, narration=narration))
    assert story["video"].path.read_text() == "video"
    assert log.read_text().split()[-1] == "ChaseBundle"
    assert log.read_text().split()[0].endswith("src/prototype/ChaseBundle.tsx")


def test_a_universal_worker_takes_production_3d_work(tmp_path: Path) -> None:
    source_dir = tmp_path / "three-d"
    source_dir.mkdir()
    source = bundle(
        source_dir,
        schema_version=6,
        scenes=[
            {
                "narration": "Satu dua tiga empat.",
                "screen_text": "Spiral",
                "shots": [
                    {
                        "id": "spiral",
                        "words": [0, 4],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "template": "phyllotaxis@1",
                    }
                ],
            }
        ],
    )
    narration = narration_zip(source_dir / "voice.zip", ["Satu dua tiga empat."], spoken=[1.0])
    dedicated = tmp_path / "dedicated"
    dedicated.mkdir()
    with pytest.raises(TaskFailureError) as failure:
        adapter(dedicated, "exit 0").execute(context(dedicated, source, {}))
    assert failure.value.reason_code == "render.three_d_worker_required"

    universal = tmp_path / "universal"
    universal.mkdir()
    result = adapter(universal, 'printf video > "$4"', universal=True).execute(
        context(universal, source, {}, narration=narration)
    )
    assert result["video"].path.read_text() == "video"


def test_universal_worker_mode_requires_isolated_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ve_worker_render import __main__ as render_main

    monkeypatch.setenv("VE_RENDER_TASK", "render")
    monkeypatch.setenv("VE_RENDER_UNIVERSAL", "1")
    monkeypatch.setenv("VE_ENVIRONMENT", "dev")
    monkeypatch.setenv("VE_TRANSPORT", "gateway")
    monkeypatch.setenv("VE_GATEWAY_URL", "http://gateway")
    monkeypatch.setenv("VE_WORKER_TOKEN", "test-token")
    with pytest.raises(SystemExit, match="isolated production worker"):
        render_main.main()

    monkeypatch.setenv("VE_RENDER_ANIMATION_ONLY", "1")
    with pytest.raises(SystemExit, match="mutually exclusive"):
        render_main.main()
    monkeypatch.delenv("VE_RENDER_ANIMATION_ONLY")

    seen: dict[str, Any] = {}

    class WorkerStub:
        def __init__(self, _settings: WorkerSettings, adapter: RenderAdapter) -> None:
            seen["adapter"] = adapter

        def run_forever(self, _stop: threading.Event) -> None:
            seen["started"] = True

    monkeypatch.setenv("VE_ENVIRONMENT", "production")
    monkeypatch.setattr(render_main, "Worker", WorkerStub)
    render_main.main()
    assert seen["started"] and seen["adapter"]._render._universal


def test_the_pinned_compose_runtime_matches_both_remotion_trees() -> None:
    """The universal image pairs the prototype with the production tree, the older one with its own.

    A pin that matches only one of them silently withdraws the compose styles from the other.
    """
    render = Path(__file__).resolve().parents[2] / "workers" / "render"
    prototype = render / "local/remotion/src/prototype"
    for line in (prototype / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        trees = [prototype / name]
        if name.startswith("../"):
            trees.append(render / "remotion/src" / name.removeprefix("../"))
        for path in trees:
            assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, path


def hf_texts(count: int) -> list[str]:
    return [f"Scene {index} speaking." for index in range(count)]


def hf_bundle(where: Path, images: list[str]) -> Path:
    """A HyperFrames bundle whose scenes name the given images, one per scene."""
    where.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": 1,
        "title": "Segments",
        "fps": 25,
        "width": 1080,
        "height": 1920,
        "renderer": "hyperframes",
        "scenes": [
            {"id": f"S{index + 1}", "narration": text, "screen_text": text, "images": [image]}
            for index, (text, image) in enumerate(zip(hf_texts(len(images)), images, strict=True))
        ],
    }
    path = where / "bundle.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
        for image in sorted(set(images)):
            archive.writestr(image, f"<svg>{image}</svg>")
    return path


def varied_narration(where: Path, texts: list[str], seconds: list[float]) -> Path:
    """An ``audio.narration`` archive whose scenes have different lengths."""
    where.mkdir(parents=True, exist_ok=True)
    scenes = []
    for index, (text, length) in enumerate(zip(texts, seconds, strict=True)):
        wav_file = where / f"scene{index}.wav"
        with wave.open(str(wav_file), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\0\0" * round(8000 * length))
        scenes.append({"id": f"S{index}", "wav": wav_file, "text_sha256": text_sha256(text)})
    path = where / "narration.zip"
    audio_archive.write_archive(
        path, {"engine": "f5", "model": "test", "nfe": 8, "reuse_key": "k"}, scenes
    )
    return path


def hf_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path, Path]:
    """Stand-ins for the HyperFrames CLI and FFmpeg. Returns modules, renderer, ffmpeg, concat logs."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    modules = tmp_path / "hf-node_modules"
    (modules / ".bin").mkdir(parents=True)
    renderer_log = tmp_path / "renderer.log"
    ffmpeg_log = tmp_path / "ffmpeg.log"
    concat_log = tmp_path / "concat.txt"
    ffmpeg = bin_dir / "ffmpeg"
    ffmpeg.write_text(
        r"""#!/bin/sh
printf '%s\n' "$*" >> "__FF_LOG__"
if [ -f "__FAIL__" ]; then
  case "$*" in
    *concat*) exit 1 ;;
  esac
fi
prev=""
for arg in "$@"; do
  if [ "$prev" = "-i" ]; then
    case "$arg" in *.txt) cp "$arg" "__CONCAT__" ;; esac
  fi
  prev="$arg"
done
zlast=""
for zlast do :; done
case "$zlast" in
  *.mp4) printf 'video' > "$zlast" ;;
esac
""".replace("__FF_LOG__", str(ffmpeg_log))
        .replace("__FAIL__", str(tmp_path / "ffmpeg-fail"))
        .replace("__CONCAT__", str(concat_log))
    )
    ffmpeg.chmod(0o755)
    hyperframes_bin = modules / ".bin" / "hyperframes"
    hyperframes_bin.write_text(
        r"""#!/bin/sh
page=""; out=""; fps=""
while [ $# -gt 0 ]; do
  case "$1" in
    render) page="$2"; shift 2 ;;
    --fps) fps="$2"; shift 2 ;;
    -o) out="$2"; shift 2 ;;
    *) shift ;;
  esac
done
duration=$(sed -n 's/.*data-duration="\([^"]*\)".*/\1/p' "$page/index.html" | head -n 1)
frames=$(awk -v d="$duration" -v f="$fps" 'BEGIN { printf "%d", d * f + 0.5 }')
printf '%s %s\n' "$page" "$frames" >> "__LOG__"
printf 'picture' > "$out"
printf '%s\n' "$frames" > "$out.frames"
""".replace("__LOG__", str(renderer_log))
    )
    hyperframes_bin.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    return modules, renderer_log, ffmpeg_log, concat_log


def frame_counter(monkeypatch: pytest.MonkeyPatch, wrong: str | None = None) -> None:
    """Count the frames a stand-in renderer wrote, without needing ffprobe."""

    def count(path: Path) -> int:
        frames = int(Path(f"{path}.frames").read_text())
        return frames + 1 if path.name == wrong else frames

    monkeypatch.setattr(segments, "frame_count", count)


def hf_adapter(
    tmp_path: Path,
    modules: Path,
    *,
    cache: Path | None = None,
    cache_mb: int = 5120,
) -> RenderAdapter:
    settings = WorkerSettings(storage_dir=tmp_path, scratch_dir=tmp_path, **BASE)
    return RenderAdapter(
        settings,
        RenderSettings(
            node_modules=tmp_path / "node_modules",
            renderers="remotion,hyperframes",
            hyperframes_node_modules=modules,
            segment_cache_dir=cache,
            segment_cache_mb=cache_mb,
        ),
        inspector=lambda *_: None,
    )


def hf_context(where: Path, source: Path, narration: Path, **kwargs: Any) -> TaskContext:
    where.mkdir(parents=True, exist_ok=True)
    return context(where, source, {}, narration=narration, **kwargs)


def log_lines(log: Path) -> list[str]:
    return [line for line in log.read_text().splitlines() if line]


def draw_one_scene(
    render: RenderAdapter, where: Path, source: Path, narration: Path, index: int
) -> tuple[Path, str]:
    """Fill the cache with one scene through the adapter's own segment path."""
    public = where / "public"
    public.mkdir(parents=True)
    props = render_bundle.unpack(source, public)
    render_bundle.apply_narration(props, public, narration)
    ctx = context(where, source, {}, narration=narration)
    part, key, from_cache = render._segment(
        props, index, public, ctx, ctx.scratch / "prep.log", 1.0
    )
    assert not from_cache
    return part, key


def test_a_short_video_without_cached_scenes_renders_the_whole_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    cache = tmp_path / "cache"
    render = hf_adapter(tmp_path, modules, cache=cache)
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "a.svg", "a.svg"])
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3))
    ctx = hf_context(tmp_path / "run", source, narration)
    result = render.execute(ctx)["video"]
    lines = log_lines(log)
    assert len(lines) == 1
    assert lines[0].split()[0].endswith("hf-project")
    assert "segments" not in result.provenance
    assert not any(cache.glob("*/*.mp4"))
    assert not (ctx.scratch / "hf-segments").exists()


def test_a_short_video_with_one_cached_scene_is_drawn_scene_by_scene(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    cache = tmp_path / "cache"
    render = hf_adapter(tmp_path, modules, cache=cache)
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "a.svg", "a.svg"])
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3))
    draw_one_scene(render, tmp_path / "prep", source, narration, 0)
    log.write_text("")
    result = render.execute(hf_context(tmp_path / "run", source, narration))["video"]
    lines = log_lines(log)
    assert len(lines) == 2
    pages = [line.split()[0] for line in lines]
    assert pages[0].endswith("hf-segments/001") and pages[1].endswith("hf-segments/002")
    assert result.provenance["segments"] == {"total": 3, "reused": 1}
    assert len(list(cache.glob("*/*.mp4"))) == 3


def test_a_video_of_exactly_five_minutes_is_drawn_scene_by_scene(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, ffmpeg_log, concat_log = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    render = hf_adapter(tmp_path, modules, cache=tmp_path / "cache")
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "a.svg", "a.svg"])
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3), seconds=99.4)
    result = render.execute(hf_context(tmp_path / "run", source, narration))["video"]
    lines = log_lines(log)
    assert [line.split()[0].rsplit("/", 1)[1] for line in lines] == ["000", "001", "002"]
    assert [int(line.split()[1]) for line in lines] == [2500, 2500, 2500]
    assert result.provenance["segments"] == {"total": 3, "reused": 0}
    assert result.path.read_text() == "video"
    listing = concat_log.read_text().splitlines()
    assert [Path(line.split("'")[1]).name for line in listing] == [
        "scene000.mp4",
        "scene001.mp4",
        "scene002.mp4",
    ]
    assert any(
        "-f concat" in line and "-c copy" in line for line in ffmpeg_log.read_text().splitlines()
    )


def test_a_long_video_draws_only_the_scene_whose_image_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    cache = tmp_path / "cache"
    render = hf_adapter(tmp_path, modules, cache=cache)
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3), seconds=100.0)
    first = hf_bundle(tmp_path / "first", ["a.svg", "a.svg", "a.svg"])
    one = render.execute(hf_context(tmp_path / "run1", first, narration))["video"]
    assert len(log_lines(log)) == 3
    assert one.provenance["segments"] == {"total": 3, "reused": 0}
    log.write_text("")
    second = hf_bundle(tmp_path / "second", ["a.svg", "b.svg", "a.svg"])
    two = render.execute(hf_context(tmp_path / "run2", second, narration))["video"]
    lines = log_lines(log)
    assert len(lines) == 1
    assert lines[0].split()[0].endswith("hf-segments/001")
    assert two.provenance["segments"] == {"total": 3, "reused": 2}


def test_setting_the_segment_cache_to_zero_renders_the_whole_video(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    cache = tmp_path / "cache"
    render = hf_adapter(tmp_path, modules, cache=cache, cache_mb=0)
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "a.svg", "a.svg"])
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3), seconds=100.0)
    result = render.execute(hf_context(tmp_path / "run", source, narration))["video"]
    lines = log_lines(log)
    assert len(lines) == 1 and lines[0].split()[0].endswith("hf-project")
    assert "segments" not in result.provenance
    assert not any(cache.glob("*/*.mp4"))


def test_a_scene_with_the_wrong_frame_count_falls_back_to_the_whole_video(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch, wrong="scene001.mp4")
    cache = tmp_path / "cache"
    render = hf_adapter(tmp_path, modules, cache=cache)
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "a.svg", "a.svg"])
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3), seconds=100.0)
    result = render.execute(hf_context(tmp_path / "run", source, narration))["video"]
    lines = log_lines(log)
    assert [line.split()[0].rsplit("/", 1)[1] for line in lines] == [
        "000",
        "001",
        "hf-project",
    ]
    assert result.provenance["warnings"] == [
        {"code": "render.segments_unavailable", "reason": "frames"}
    ]
    assert "segments" not in result.provenance
    # The rejected segment is never stored; the scene before it was.
    assert len(list(cache.glob("*/*.mp4"))) == 1


def test_a_failed_join_falls_back_to_the_whole_video(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    (tmp_path / "ffmpeg-fail").write_text("")
    render = hf_adapter(tmp_path, modules, cache=tmp_path / "cache")
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "a.svg", "a.svg"])
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3), seconds=100.0)
    result = render.execute(hf_context(tmp_path / "run", source, narration))["video"]
    lines = log_lines(log)
    assert len(lines) == 4
    assert lines[-1].split()[0].endswith("hf-project")
    assert result.provenance["warnings"] == [
        {"code": "render.segments_unavailable", "reason": "concat"}
    ]
    assert "segments" not in result.provenance


def test_joined_segments_follow_scene_order_with_different_lengths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import math

    modules, log, _, concat_log = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    render = hf_adapter(tmp_path, modules, cache=tmp_path / "cache")
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "b.svg", "c.svg"])
    lengths = [60.0, 100.0, 141.0]
    narration = varied_narration(tmp_path / "voice", hf_texts(3), lengths)
    render.execute(hf_context(tmp_path / "run", source, narration))
    lines = log_lines(log)
    assert [line.split()[0].rsplit("/", 1)[1] for line in lines] == ["000", "001", "002"]
    frames = [int(line.split()[1]) for line in lines]
    expected = [math.ceil((0.25 + round(8000 * s) / 8000 + 0.35) * 25) for s in lengths]
    assert sum(expected) >= 300 * 25
    assert frames == expected
    listing = concat_log.read_text().splitlines()
    assert [Path(line.split("'")[1]).name for line in listing] == [
        "scene000.mp4",
        "scene001.mp4",
        "scene002.mp4",
    ]


def test_cancelling_during_the_segment_path_is_not_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    cache = tmp_path / "cache"
    render = hf_adapter(tmp_path, modules, cache=cache)
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "a.svg", "a.svg"])
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3))
    draw_one_scene(render, tmp_path / "prep", source, narration, 0)
    log.write_text("")
    cancel = threading.Event()
    real_fetch = segments.fetch

    def fetch_then_cancel(root: Path, entry: str, target: Path) -> bool:
        found = real_fetch(root, entry, target)
        cancel.set()
        return found

    monkeypatch.setattr(segments, "fetch", fetch_then_cancel)
    ctx = hf_context(tmp_path / "run", source, narration, cancel=cancel)
    with pytest.raises(TaskCancelledError):
        render.execute(ctx)
    assert log_lines(log) == []
    assert not (ctx.scratch / "output.mp4").exists()


SCENES_OUTPUT = [{"name": "scenes", "artifact_type": "render.scenes"}]


def with_hyperframes(source: Path) -> Path:
    """The same bundle, drawn by HyperFrames."""
    target = source.with_name(f"hf-{source.name}")
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "bundle.json":
                document = json.loads(data)
                document["renderer"] = "hyperframes"
                data = json.dumps(document).encode()
            dst.writestr(item.filename, data)
    return target


def test_a_scenes_request_returns_one_muxed_preview_per_scene_in_a_zip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    cache = tmp_path / "cache"
    render = hf_adapter(tmp_path, modules, cache=cache)
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "b.svg", "c.svg"])
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3), seconds=2.0)
    keys = [
        draw_one_scene(render, tmp_path / f"prep{index}", source, narration, index)[1]
        for index in range(3)
    ]
    log.write_text("")
    ctx = hf_context(tmp_path / "run", source, narration, outputs=SCENES_OUTPUT)
    result = render.execute(ctx)["scenes"]
    assert result.artifact_type == "render.scenes"
    assert result.media_type == "application/zip"
    assert log_lines(log) == []  # every scene came from the cache
    assert result.provenance["segments"] == {"total": 3, "reused": 3}
    assert result.provenance["scenes"] == 3
    with zipfile.ZipFile(result.path) as archive:
        assert archive.namelist() == [
            "manifest.json",
            "scene001.mp4",
            "scene002.mp4",
            "scene003.mp4",
        ]
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["version"] == 1
        assert manifest["fps"] == 25
        assert [scene["id"] for scene in manifest["scenes"]] == ["S1", "S2", "S3"]
        assert [scene["file"] for scene in manifest["scenes"]] == [
            "scene001.mp4",
            "scene002.mp4",
            "scene003.mp4",
        ]
        assert [scene["key"] for scene in manifest["scenes"]] == keys
        # ceil((0.25 + 2.0 + 0.35) * 25) = 65 frames per scene
        assert [scene["frames"] for scene in manifest["scenes"]] == [65, 65, 65]
        assert [scene["seconds"] for scene in manifest["scenes"]] == [2.6, 2.6, 2.6]
        assert archive.read("scene001.mp4") == b"video"


def test_a_scenes_preview_still_draws_each_scene_with_the_cache_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    cache = tmp_path / "cache"
    render = hf_adapter(tmp_path, modules, cache=cache, cache_mb=0)
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "b.svg", "c.svg"])
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3))
    ctx = hf_context(tmp_path / "run", source, narration, outputs=SCENES_OUTPUT)
    result = render.execute(ctx)["scenes"]
    assert result.provenance["segments"] == {"total": 3, "reused": 0}
    assert [line.split()[0].rsplit("/", 1)[1] for line in log_lines(log)] == [
        "000",
        "001",
        "002",
    ]
    assert not any(cache.glob("*/*.mp4"))
    with zipfile.ZipFile(result.path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert [scene["id"] for scene in manifest["scenes"]] == ["S1", "S2", "S3"]


def test_a_scenes_preview_never_mixes_the_music_track(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch)
    from test_render_music import bundle_v4, good

    # The probe needs a real decoder; the stand-in music file only has to pass as audio.
    monkeypatch.setattr(music, "check", lambda *_: 3.0)
    where = tmp_path / "v4"
    where.mkdir()
    source = with_hyperframes(bundle_v4(where, good(gain_db=-12)))
    narration = narration_zip(tmp_path / "voice.zip", ["Halo dunia."])

    def refuse(self: RenderAdapter, *_: Any) -> Path:
        raise AssertionError("a scenes preview mixes music")

    monkeypatch.setattr(RenderAdapter, "_mix_music", refuse)
    render = hf_adapter(tmp_path, modules, cache=tmp_path / "cache")
    ctx = hf_context(tmp_path / "run", source, narration, outputs=SCENES_OUTPUT)
    result = render.execute(ctx)["scenes"]
    assert result.provenance["music"] is None
    assert result.provenance["segments"] == {"total": 1, "reused": 0}
    assert len(log_lines(log)) == 1  # the scene alone, no whole-video render


def test_a_scenes_preview_of_a_non_hyperframes_bundle_fails_as_segments_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hf_tools(tmp_path, monkeypatch)
    render = hf_adapter(tmp_path, tmp_path / "hf-node_modules")
    program = tmp_path / "node_modules" / ".bin" / "remotion"
    program.parent.mkdir(parents=True)
    program.write_text('#!/bin/sh\nprintf video > "$4"\n')
    program.chmod(0o755)
    where = tmp_path / "bundle"
    where.mkdir()
    source = bundle(where)
    narration = spoken(tmp_path, source)
    # The same bundle still renders the whole video on the Remotion path.
    video = render.execute(hf_context(tmp_path / "video", source, narration))["video"]
    assert video.path.read_text() == "video"
    ctx = hf_context(tmp_path / "preview", source, narration, outputs=SCENES_OUTPUT)
    with pytest.raises(TaskFailureError) as failure:
        render.execute(ctx)
    assert failure.value.reason_code == "render.segments_unavailable"
    assert failure.value.failure_class == "fatal"
    assert failure.value.detail == {"reason": "renderer", "renderer": "remotion"}


def test_a_scenes_preview_with_a_wrong_frame_count_fails_instead_of_a_whole_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules, log, _, _ = hf_tools(tmp_path, monkeypatch)
    frame_counter(monkeypatch, wrong="scene001.mp4")
    render = hf_adapter(tmp_path, modules, cache=tmp_path / "cache")
    source = hf_bundle(tmp_path / "bundle", ["a.svg", "b.svg", "c.svg"])
    narration = narration_zip(tmp_path / "voice.zip", hf_texts(3))
    ctx = hf_context(tmp_path / "run", source, narration, outputs=SCENES_OUTPUT)
    with pytest.raises(TaskFailureError) as failure:
        render.execute(ctx)
    assert failure.value.reason_code == "render.segments_unavailable"
    assert failure.value.failure_class == "fatal"
    assert failure.value.detail == {"reason": "frames"}
    lines = log_lines(log)
    assert [line.split()[0].rsplit("/", 1)[1] for line in lines] == ["000", "001"]


def test_an_unknown_output_slot_is_still_a_contract_mismatch(tmp_path: Path) -> None:
    render = adapter(tmp_path, "exit 0")
    ctx = context(
        tmp_path,
        bundle(tmp_path),
        {},
        outputs=[{"name": "clip", "artifact_type": "media.video"}],
    )
    with pytest.raises(TaskFailureError) as failure:
        render.execute(ctx)
    assert failure.value.reason_code == "task.contract_mismatch"
    assert failure.value.detail == {
        "inputs": ["bundle", "narration"],
        "outputs": ["video", "scenes"],
    }
