"""The universal render worker: every style, plus media, on one identity."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ve_worker import WorkerSettings
from ve_worker_render.adapter import RenderSettings
from ve_worker_render.universal import UniversalAdapter

BASE: dict[str, Any] = {
    "gateway_url": "http://gateway",
    "agent_url": "http://agent",
    "worker_token": "x",
    "node_token": "x",
}


def universal(tmp_path: Path) -> UniversalAdapter:
    program = tmp_path / "node_modules" / ".bin" / "remotion"
    program.parent.mkdir(parents=True)
    program.write_text("#!/bin/sh\nexit 0\n")
    program.chmod(0o755)
    settings = WorkerSettings(storage_dir=tmp_path, scratch_dir=tmp_path, **BASE)
    return UniversalAdapter(settings, RenderSettings(node_modules=tmp_path / "node_modules"))


def test_one_identity_reports_every_style_and_the_media_capabilities(tmp_path: Path) -> None:
    names = [report["capability"] for report in universal(tmp_path).capabilities()]
    assert names.count("media.render") == 1
    assert {"media.render", "media.render.3d", "media.render.animation"} <= set(names)
    assert {"media.transcode", "media.qc"} <= set(names)
    assert len(names) == len(set(names))


def test_the_runtime_names_both_adapters(tmp_path: Path) -> None:
    runtime = universal(tmp_path).runtime()
    assert runtime["adapter"] == "remotion-bundle"
    assert runtime["media_adapter"] == "ffmpeg-transcode"
    assert runtime["ffmpeg_version"]


def test_a_media_task_goes_to_the_media_adapter(tmp_path: Path) -> None:
    called: list[str] = []
    worker = universal(tmp_path)
    worker._render = SimpleNamespace(  # type: ignore[assignment]
        execute=lambda _ctx: called.append("render") or {}
    )
    worker._media = SimpleNamespace(  # type: ignore[assignment]
        execute=lambda _ctx: called.append("media") or {}
    )
    for task_type in ("media.qc", "media.transcode", "media.render", "media.render.3d"):
        worker.execute(SimpleNamespace(spec={"task_type": task_type}))  # type: ignore[arg-type]
    assert called == ["media", "media", "render", "render"]


def test_the_settings_dispatch_by_task_type_not_by_prefix(tmp_path: Path) -> None:
    """``media.render`` is a render; only the two media tasks are the media adapter's."""
    ctx = SimpleNamespace(spec=json.loads('{"task_type": "media.render"}'))
    worker = universal(tmp_path)
    seen: list[str] = []
    worker._render = SimpleNamespace(  # type: ignore[assignment]
        execute=lambda _ctx: seen.append("render") or {}
    )
    worker._media = SimpleNamespace(  # type: ignore[assignment]
        execute=lambda _ctx: seen.append("media") or {}
    )
    worker.execute(ctx)  # type: ignore[arg-type]
    assert seen == ["render"]


def test_a_worker_that_also_offers_hyperframes_still_advertises_animation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The node offers both renderers for ordinary 2D work. The animation compositions exist only
    # in the Remotion project, so offering HyperFrames beside it must not revoke the capability.
    # ffmpeg muxes the narration of every style; the CI host does not ship it with this test.
    monkeypatch.setattr(
        shutil, "which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None
    )
    modules = tmp_path / "node_modules"
    (modules / ".bin").mkdir(parents=True)
    (modules / ".bin/remotion").touch()
    (modules / ".bin/hyperframes").touch()
    for dependency in ("three", "@remotion/three", "@react-three/fiber"):
        package = modules / dependency / "package.json"
        package.parent.mkdir(parents=True)
        package.touch()
    prototype = modules.parent / "src" / "prototype"
    prototype.mkdir(parents=True)
    for component in ("ChaseBundle", "ChaseScene", "Toba"):
        (prototype / f"{component}.tsx").touch()
    settings = WorkerSettings(storage_dir=tmp_path, scratch_dir=tmp_path, **BASE)
    worker = UniversalAdapter(
        settings,
        RenderSettings(
            node_modules=modules,
            hyperframes_node_modules=modules,
            renderers="remotion,hyperframes",
        ),
    )
    reports = {report["capability"]: report for report in worker.capabilities()}
    assert reports["media.render"]["details"]["renderers"] == ["remotion", "hyperframes"]
    assert reports["media.render.animation"]["status"] == "validated"
    assert reports["media.render.animation"]["details"]["templates"] == ["story-run@1"]


def test_animation_still_refuses_a_worker_without_remotion(tmp_path: Path) -> None:
    settings = WorkerSettings(storage_dir=tmp_path, scratch_dir=tmp_path, **BASE)
    worker = UniversalAdapter(
        settings,
        RenderSettings(node_modules=tmp_path / "node_modules", renderers="hyperframes"),
    )
    reports = {report["capability"]: report for report in worker.capabilities()}
    assert reports["media.render.animation"]["status"] == "failed"
    assert "remotion" in reports["media.render.animation"]["details"]["missing"]
