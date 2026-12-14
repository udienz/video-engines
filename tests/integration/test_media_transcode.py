"""The FFmpeg adapter against real FFmpeg.

The fixture is a one second clip FFmpeg generates from its own test sources, so it carries
no third-party rights and no media file lives in Git.
"""

from __future__ import annotations

import hashlib
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any

import pytest

from ve_artifacts import FilesystemStore, Measured, object_key
from ve_worker import TaskContext, TaskFailureError, WorkerSettings
from ve_worker.adapter import TaskCancelledError
from ve_worker.profile import Profiler
from ve_worker_media.transcode import TranscodeAdapter, probe_media

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]


def make_clip(path: Path, seconds: float = 1, size: str = "320x240") -> Path:
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc=duration={seconds}:size={size}:rate=10",
            "-f", "lavfi", "-i", f"sine=duration={seconds}",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
            "-f", "mp4", str(path),
        ],
        check=True,
    )  # fmt: skip
    return path


def video_stream(path: Path) -> str:
    done = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=codec_name,width,height,r_frame_rate",
            "-of", "csv=p=0", str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )  # fmt: skip
    return done.stdout.strip()


class Run:
    """One claimed attempt with a source already promoted in the store."""

    def __init__(self, root: Path, source: Path, parameters: dict[str, Any]) -> None:
        self.store = FilesystemStore(root / "store")
        self.store.initialize()
        upload = self.store.upload(10**9)
        upload.write(source.read_bytes())
        measured: Measured = upload.seal()
        key = object_key(uuid.uuid4())
        upload.commit(key)
        self.scratch = root / "scratch" / str(uuid.uuid4())
        self.scratch.mkdir(parents=True)
        self.cancel = threading.Event()
        self.phases: list[tuple[str, float | None]] = []
        self.ctx = TaskContext(
            task_id="t",
            attempt_id=str(uuid.uuid4()),
            generation=1,
            spec={
                "parameters": parameters,
                "outputs": [{"name": "video", "artifact_type": "media.video"}],
            },
            inputs=[
                {
                    "name": "source",
                    "artifact_id": "source-artifact",
                    "object_key": key,
                    "size_bytes": measured.size_bytes,
                    "sha256": measured.sha256,
                }
            ],
            scratch=self.scratch,
            _store=self.store,
            _progress=lambda phase, percent: self.phases.append((phase, percent)),
            _cancel=self.cancel,
            _fenced=threading.Event(),
        )


@pytest.fixture
def adapter(tmp_path: Path) -> TranscodeAdapter:
    settings = WorkerSettings(
        gateway_url="http://g", agent_url="http://a", worker_token="t", node_token="n",  # type: ignore[arg-type]
        storage_dir=tmp_path / "store",
        scratch_dir=tmp_path / "scratch",
    )  # fmt: skip
    return TranscodeAdapter(settings)


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    return make_clip(tmp_path / "clip.mp4")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_adapter_declares_its_capability_after_proving_the_encoder(
    adapter: TranscodeAdapter,
) -> None:
    reports = {c["capability"]: c for c in adapter.capabilities()}
    assert reports["media.transcode"]["status"] == "validated"
    assert reports["media.transcode"]["version"] == "1"
    assert reports["ffmpeg.software"]["status"] == "validated"
    assert adapter.runtime()["ffmpeg_version"] not in ("unknown", "unavailable")


def test_a_worker_that_cannot_encode_does_not_attract_transcodes(tmp_path: Path) -> None:
    def broken(argv: Any, timeout: float) -> Any:
        return subprocess.CompletedProcess(argv, 1, "", "")

    settings = WorkerSettings(
        gateway_url="http://g", agent_url="http://a", worker_token="t", node_token="n",  # type: ignore[arg-type]
    )  # fmt: skip
    adapter = TranscodeAdapter(settings, Profiler(tmp_path, run=broken))
    report = adapter.capabilities()[0]
    assert (report["capability"], report["status"]) == ("media.transcode", "failed")
    assert report["reason_code"] == "probe.encode_failed"


@pytest.mark.parametrize("wide", [False, True])
def test_a_clip_is_transcoded_to_the_requested_profile(
    adapter: TranscodeAdapter, clip: Path, tmp_path: Path, wide: bool
) -> None:
    if wide:
        clip = make_clip(tmp_path / "wide.mp4", seconds=0.4, size="1920x1080")
    run = Run(
        tmp_path,
        clip,
        {
            "width": 1080 if wide else 160,
            "height": 1920 if wide else 90,
            "allow_landscape": wide,
            "fps": 5,
            "preset": "ultrafast",
        },
    )
    output = adapter.execute(run.ctx)["video"]
    assert video_stream(output.path) == ("h264,1920,1080,5/1" if wide else "h264,160,90,5/1")
    assert output.path.parent == run.scratch
    assert (output.artifact_type, output.media_type) == ("media.video", "video/mp4")
    assert output.provenance["parameters"]["width"] == (1920 if wide else 160)
    assert output.provenance["inputs"] == ["source-artifact"]
    assert output.provenance["acceleration"] == "cpu"
    assert run.phases[0][0] == "stage" and run.phases[-1][0] == "verify"


def test_resolution_and_frame_rate_default_to_the_source(
    adapter: TranscodeAdapter, clip: Path, tmp_path: Path
) -> None:
    output = adapter.execute(Run(tmp_path, clip, {}).ctx)["video"]
    assert video_stream(output.path) == "h264,320,240,10/1"


def test_the_same_source_and_parameters_give_the_same_bytes(
    adapter: TranscodeAdapter, clip: Path, tmp_path: Path
) -> None:
    first = adapter.execute(Run(tmp_path / "a", clip, {}).ctx)["video"]
    second = adapter.execute(Run(tmp_path / "b", clip, {}).ctx)["video"]
    assert digest(first.path) == digest(second.path)


def test_cancellation_stops_ffmpeg_and_reports_progress_first(
    adapter: TranscodeAdapter, tmp_path: Path
) -> None:
    long = make_clip(tmp_path / "long.mp4", seconds=60, size="1280x720")
    run = Run(tmp_path, long, {"preset": "slower"})
    timer = threading.Timer(3, run.cancel.set)
    timer.start()
    try:
        with pytest.raises(TaskCancelledError):
            adapter.execute(run.ctx)
    finally:
        timer.cancel()
    assert "transcode" in [phase for phase, _ in run.phases]
    assert all(percent is None or 0 <= percent <= 99 for _, percent in run.phases)
    still_running = subprocess.run(
        ["pgrep", "-f", str(run.scratch / "[o]utput.mp4")], capture_output=True, check=False
    )
    assert still_running.returncode == 1


@pytest.mark.parametrize(
    "parameters",
    [{"width": 160}, {"width": 161, "height": 90}, {"crf": 99}, {"filter": "movie=x"}],
    ids=["half-a-size", "odd-width", "crf", "unknown"],
)
def test_parameters_outside_the_contract_are_fatal(
    adapter: TranscodeAdapter, clip: Path, tmp_path: Path, parameters: dict[str, Any]
) -> None:
    with pytest.raises(TaskFailureError) as failed:
        adapter.execute(Run(tmp_path, clip, parameters).ctx)
    assert (failed.value.reason_code, failed.value.failure_class) == (
        "ffmpeg.invalid_parameters",
        "fatal",
    )


def test_a_playlist_that_points_at_another_file_is_not_opened(
    adapter: TranscodeAdapter, clip: Path, tmp_path: Path
) -> None:
    segment = tmp_path / "segment.ts"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-i", str(clip), "-f", "mpegts", str(segment)],
        check=True,
    )
    playlist = tmp_path / "playlist.m3u8"
    playlist.write_text(
        f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:1,\n{segment}\n#EXT-X-ENDLIST\n"
    )
    assert probe_media(playlist) is None
    with pytest.raises(TaskFailureError) as failed:
        adapter.execute(Run(tmp_path, playlist, {}).ctx)
    assert failed.value.reason_code == "ffmpeg.input_unreadable"


def test_a_file_that_is_not_media_is_fatal(adapter: TranscodeAdapter, tmp_path: Path) -> None:
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video" * 100)
    with pytest.raises(TaskFailureError) as failed:
        adapter.execute(Run(tmp_path, junk, {}).ctx)
    assert failed.value.failure_class == "fatal"


def test_a_full_scratch_disk_is_a_transient_failure(
    adapter: TranscodeAdapter, clip: Path, tmp_path: Path
) -> None:
    run = Run(tmp_path, clip, {"preset": "ultrafast"})
    (run.scratch / "output.mp4").symlink_to("/dev/full")  # every write fails with ENOSPC
    with pytest.raises(TaskFailureError) as failed:
        adapter.execute(run.ctx)
    assert (failed.value.reason_code, failed.value.failure_class) == (
        "storage.scratch_full",
        "transient",
    )
