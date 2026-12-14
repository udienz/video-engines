"""Inspecting a rendered file, against real FFmpeg and ffprobe."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ve_worker_render import output

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]


def make(
    path: Path, *, size: str = "1080x1920", codec: str = "libx264", seconds: float = 1.0
) -> Path:
    command = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i"]
    command += [f"testsrc2=size={size}:rate=24:duration={seconds}"]
    command += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    command += ["-c:v", codec, "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", "-y", str(path)]
    subprocess.run(command, check=True)
    return path


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080), (2560, 1440)])
def test_a_full_size_h264_video_with_audio_passes(tmp_path: Path, size: tuple[int, int]) -> None:
    found = output.inspect(make(tmp_path / "a.mp4", size=f"{size[0]}x{size[1]}"), 1.0, size)
    assert (found["width"], found["height"]) == size and found["duration"] > 0.5


def test_a_scaled_render_is_checked_against_its_scale(tmp_path: Path) -> None:
    half = make(tmp_path / "half.mp4", size="540x960")
    assert output.inspect(half, 0.5)["width"] == 540
    with pytest.raises(output.OutputError) as wrong:
        output.inspect(half, 1.0)
    assert wrong.value.reason == "size"


def test_other_codecs_and_sizes_are_refused(tmp_path: Path) -> None:
    with pytest.raises(output.OutputError) as codec:
        output.inspect(make(tmp_path / "v.mkv", codec="libvpx-vp9"), 1.0)
    assert codec.value.reason == "codec"
    with pytest.raises(output.OutputError) as size:
        output.inspect(make(tmp_path / "wide.mp4", size="1920x1080"), 1.0)
    assert size.value.reason == "size"


def test_a_truncated_or_garbage_file_is_unreadable(tmp_path: Path) -> None:
    whole = make(tmp_path / "whole.mp4")
    cut = tmp_path / "cut.mp4"
    cut.write_bytes(whole.read_bytes()[:2000])  # an interrupted render: no index, no end
    garbage = tmp_path / "garbage.mp4"
    garbage.write_bytes(b"not a video" * 100)
    for broken in (cut, garbage):
        with pytest.raises(output.OutputError) as raised:
            output.inspect(broken, 1.0)
        assert raised.value.reason in ("unreadable", "video_streams")


def test_audio_only_is_not_a_video(tmp_path: Path) -> None:
    audio = tmp_path / "a.m4a"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=1",
            "-y",
            str(audio),
        ],
        check=True,
    )
    with pytest.raises(output.OutputError) as raised:
        output.inspect(audio, 1.0)
    assert raised.value.reason == "video_streams"
