"""The quality checker against real FFmpeg (issue #46)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from test_media_transcode import Run, adapter, clip, make_clip  # noqa: F401  fixtures

from ve_contracts.models import QcReportV1
from ve_worker import TaskContext, TaskFailureError, WorkerSettings
from ve_worker_media.adapter import MediaAdapter
from ve_worker_media.qc import QcAdapter

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]


def context(root: Path, source: Path, parameters: dict[str, Any]) -> TaskContext:
    ctx = Run(root, source, parameters).ctx
    ctx.spec = {
        "task_type": "media.qc",
        "parameters": parameters,
        "outputs": [{"name": "report", "artifact_type": "qc.report"}],
    }
    ctx.inputs[0]["name"] = "video"
    ctx.inputs[0]["artifact_id"] = "11111111-1111-1111-1111-111111111111"
    return ctx


def check(ctx: TaskContext) -> dict[str, Any]:
    output = QcAdapter().execute(ctx)["report"]
    assert (output.artifact_type, output.media_type) == ("qc.report", "application/json")
    document: dict[str, Any] = json.loads(output.path.read_text())
    QcReportV1.model_validate(document)
    return document


def results(report: dict[str, Any]) -> dict[str, bool]:
    return {f["rule"]: f["passed"] for f in report["findings"]}


@pytest.mark.parametrize("wide", [False, True])
def test_a_good_video_passes_and_names_what_it_checked(
    clip: Path,  # noqa: F811
    tmp_path: Path,
    wide: bool,
) -> None:
    parameters = {
        "width": 320,
        "height": 240,
        "video_codec": "h264",
        "audio_codec": "aac",
        "require_audio": True,
        "min_duration_seconds": 0.5,
        "max_duration_seconds": 5,
    }
    if wide:
        clip = make_clip(tmp_path / "wide.mp4", seconds=0.7, size="2560x1440")
        parameters.update(width=1080, height=1920, allow_landscape=True)
    ctx = context(tmp_path, clip, parameters)
    report = check(ctx)
    assert report["verdict"] == "PASS" and all(results(report).values())
    assert report["subject"]["sha256"] == ctx.inputs[0]["sha256"]
    assert {
        "media.decodes",
        "media.landscape" if wide else "media.width",
        "media.max_duration",
    } <= set(results(report))


def test_each_broken_rule_is_named(clip: Path, tmp_path: Path) -> None:  # noqa: F811
    parameters = {"width": 1080, "video_codec": "vp9", "min_duration_seconds": 60}
    report = check(context(tmp_path, clip, parameters))
    failed = {rule for rule, passed in results(report).items() if not passed}
    assert report["verdict"] == "FAIL"
    assert failed == {"media.width", "media.video_codec", "media.min_duration"}


def test_a_damaged_video_fails_the_decode_check(tmp_path: Path) -> None:
    whole = make_clip(tmp_path / "whole.mkv.mp4", seconds=2)
    damaged = tmp_path / "damaged.mp4"
    data = bytearray(whole.read_bytes())
    start = data.index(b"mdat") + 200
    data[start : start + 4000] = bytes(4000)
    damaged.write_bytes(data)
    report = check(context(tmp_path, damaged, {}))
    assert report["verdict"] == "FAIL" and results(report)["media.decodes"] is False


def test_a_file_that_is_not_media_is_a_failed_check_not_a_failed_task(tmp_path: Path) -> None:
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video" * 100)
    report = check(context(tmp_path, junk, {}))
    assert report["verdict"] == "FAIL" and results(report) == {"media.readable": False}


def test_unknown_parameters_are_fatal(clip: Path, tmp_path: Path) -> None:  # noqa: F811
    with pytest.raises(TaskFailureError) as failed:
        QcAdapter().execute(context(tmp_path, clip, {"loudness": -14}))
    assert (failed.value.reason_code, failed.value.failure_class) == (
        "qc.invalid_parameters",
        "fatal",
    )


def test_the_media_worker_advertises_and_routes_both_task_types(
    clip: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    settings = WorkerSettings(
        gateway_url="http://g", agent_url="http://a", worker_token="t", node_token="n",  # type: ignore[arg-type]
        storage_dir=tmp_path / "store", scratch_dir=tmp_path / "scratch",
    )  # fmt: skip
    media = MediaAdapter(settings)
    reports = {c["capability"]: c["status"] for c in media.capabilities()}
    assert reports["media.transcode"] == reports["media.qc"] == "validated"
    assert set(media.execute(context(tmp_path, clip, {}))) == {"report"}


def test_sustained_black_is_a_warning_and_a_fade_is_not(tmp_path: Path) -> None:
    def made(name: str, black: float) -> Path:
        path = tmp_path / name
        graph = f"testsrc=s=320x240:r=30:d=2[a];color=black:s=320x240:r=30:d={black}[b]"
        argv = ["ffmpeg", "-loglevel", "error", "-filter_complex", f"{graph};[a][b]concat=n=2"]
        subprocess.run([*argv, "-pix_fmt", "yuv420p", str(path)], check=True)
        return path

    report = check(context(tmp_path / "a", made("long.mp4", 3), {}))
    (black,) = [f for f in report["findings"] if f["rule"] == "media.black_segments"]
    assert not black["passed"] and black["severity"] == "warning"
    assert black["actual"].startswith("2")
    assert report["verdict"] == "PASS"  # QC reports it and never holds the Video for it
    assert results(check(context(tmp_path / "b", made("fade.mp4", 0.5), {})))[
        "media.black_segments"
    ]
