"""The render adapter with a stand-in for Remotion and Piper: contract, failures, cancellation."""

from __future__ import annotations

import json
import shutil
import threading
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from test_render_bundle import bundle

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


def speak(_: str, target: Path) -> None:
    with wave.open(str(target), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\0\0" * 8000)  # one second


def adapter(
    tmp_path: Path, script: str, inspector: Callable[[Path, float], Any] | None = None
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
        speaker=speak,
        inspector=inspector or (lambda *_: None),  # the stand-in writes text, not video
    )


class Store:
    def __init__(self, source: Path) -> None:
        self.source = source

    def fetch(self, _: str, destination: Path, __: Measured) -> None:
        shutil.copy(self.source, destination)


def context(
    tmp_path: Path, source: Path, parameters: dict[str, Any], cancel: threading.Event | None = None
) -> TaskContext:
    scratch = tmp_path / "attempt"
    scratch.mkdir()
    return TaskContext(
        task_id="t",
        attempt_id="a",
        generation=1,
        spec={"parameters": parameters, "outputs": [{"name": "video", "artifact_type": "media.video"}]},
        inputs=[{"name": "bundle", "artifact_id": "id", "object_key": "k", "size_bytes": 1, "sha256": "0"}],
        scratch=scratch,
        _store=Store(source),  # type: ignore[arg-type]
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
    assert json.loads((ctx.scratch / "props.json").read_text())["scenes"][0]["frames"] == 40
    assert render.capabilities()[0]["status"] == "validated"
    scenes = output.provenance["timeline"]
    assert scenes[0]["start_seconds"] == 0.0 and scenes[0]["end_seconds"] == 1.6


@pytest.mark.parametrize(
    ("script", "parameters", "changes", "reason"),
    [
        ("exit 3", {}, {}, "render.failed"),
        ("exit 0", {}, {}, "render.output_invalid"),
        ("kill -9 $$", {}, {}, "render.killed"),
        ("exit 0", {"scale": 4.0}, {}, "render.invalid_parameters"),
        ("exit 0", {"max_seconds": 1.0}, {}, "render.too_long"),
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
    render = RenderAdapter(settings, RenderSettings(node_modules=tmp_path, voice=tmp_path / "no"))
    (report,) = render.capabilities()
    assert report["status"] == "failed" and "remotion" in report["details"]["missing"]


def test_a_rendered_file_that_fails_inspection_is_never_handed_on(tmp_path: Path) -> None:
    seen: list[tuple[Path, float]] = []

    def refuse(path: Path, scale: float) -> None:
        seen.append((path, scale))
        raise output.OutputError("codec")

    ctx = context(tmp_path, bundle(tmp_path), {"scale": 0.5})
    with pytest.raises(TaskFailureError) as failure:
        adapter(tmp_path, 'printf video > "$4"', refuse).execute(ctx)
    assert failure.value.reason_code == "render.output_invalid"
    assert failure.value.failure_class == "fatal" and failure.value.detail == {"reason": "codec"}
    assert seen[0][1] == 0.5  # inspected at the scale the render used


def test_inspection_is_skipped_when_nothing_was_rendered(tmp_path: Path) -> None:
    def never(path: Path, scale: float) -> None:
        raise AssertionError("an empty file is refused before it is inspected")

    ctx = context(tmp_path, bundle(tmp_path), {})
    with pytest.raises(TaskFailureError) as failure:
        adapter(tmp_path, "exit 0", never).execute(ctx)
    assert failure.value.detail is None
