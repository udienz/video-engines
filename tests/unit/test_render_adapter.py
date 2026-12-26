"""The render adapter with a stand-in for Remotion and Piper: contract, failures, cancellation."""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from test_render_bundle import bundle, narration_zip

from ve_api.studio.animation import template_capability
from ve_artifacts import Measured
from ve_worker import TaskCancelledError, TaskContext, TaskFailureError, WorkerSettings
from ve_worker_render import output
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
) -> TaskContext:
    scratch = tmp_path / "attempt"
    scratch.mkdir()
    return TaskContext(
        task_id="t",
        attempt_id="a",
        generation=1,
        spec={"parameters": parameters, "outputs": [{"name": "video", "artifact_type": "media.video"}]},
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
