"""Preparing a stock clip for the renderer, against real FFmpeg (issue #185)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ve_worker_render import bundle as render

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]


def make(path: Path, *, size: str = "1280x720", seconds: float = 3.0, audio: bool = True) -> Path:
    command = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i"]
    command += [f"testsrc2=size={size}:rate=30:duration={seconds}"]
    if audio:
        command += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    command += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    command += ["-c:a", "aac", "-shortest"] if audio else []
    subprocess.run([*command, "-y", str(path)], check=True)
    return path


def streams(path: Path) -> list[str]:
    done = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.split()


@pytest.mark.parametrize("area", [render.SHOT_AREA, (1920, 1080)])
def test_a_clip_is_cropped_to_the_shot_trimmed_and_loses_its_sound(
    tmp_path: Path, area: tuple[int, int]
) -> None:
    source, target = make(tmp_path / "in.mp4"), tmp_path / "out.mp4"
    frames = render.normalize_clip(source, target, 1000, 25, area)
    probe = render._probe(target)
    assert (probe["width"], probe["height"]) == area
    assert streams(target) == ["video"]  # the clip's own audio is gone
    assert abs(frames - 50) <= 2  # 3 s source, started at 1 s, 25 fps


def test_a_clip_longer_than_the_limit_is_cut_to_it(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(render, "MAX_CLIP_SECONDS", 1.0)
    frames = render.normalize_clip(make(tmp_path / "in.mp4"), tmp_path / "out.mp4", 0, 25)
    assert abs(frames - 25) <= 2


@pytest.mark.parametrize(
    ("limit", "value", "message"),
    [
        ("MAX_CLIP_SIDE", 1000, "pixels on a side"),
        ("MAX_CLIP_SOURCE_SECONDS", 1.0, "at most"),
    ],
)
def test_the_source_limits_are_enforced(
    tmp_path: Path,
    monkeypatch,
    limit: str,
    value: float,
    message: str,  # type: ignore[no-untyped-def]
) -> None:
    monkeypatch.setattr(render, limit, value)
    with pytest.raises(render.BundleError, match=message):
        render.normalize_clip(make(tmp_path / "in.mp4"), tmp_path / "out.mp4", 0, 25)


def test_a_start_after_the_end_and_a_file_that_is_not_video_are_refused(tmp_path: Path) -> None:
    source = make(tmp_path / "in.mp4", seconds=1.0)
    with pytest.raises(render.BundleError, match="clip_start_ms"):
        render.normalize_clip(source, tmp_path / "out.mp4", 5000, 25)
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video at all")
    with pytest.raises(render.BundleError, match="read as video"):
        render.normalize_clip(junk, tmp_path / "out2.mp4", 0, 25)


def test_a_playlist_a_second_video_stream_and_an_unlisted_codec_are_refused(
    tmp_path: Path,
) -> None:
    playlist = tmp_path / "list.mp4"
    playlist.write_text("ffconcat version 1.0\nfile /etc/hostname\n")
    with pytest.raises(render.BundleError, match="read as video"):
        render.normalize_clip(playlist, tmp_path / "a.mp4", 0, 25)
    one = make(tmp_path / "one.mp4", seconds=1.0, audio=False)
    two = tmp_path / "two.mp4"
    subprocess.run(
        [
            "ffmpeg",
            *["-nostdin", "-v", "error", "-i", str(one), "-i", str(one)],
            *["-map", "0:v", "-map", "1:v", "-c", "copy", "-y", str(two)],
        ],
        check=True,
    )
    with pytest.raises(render.BundleError, match="one video stream"):
        render.normalize_clip(two, tmp_path / "b.mp4", 0, 25)
    old = tmp_path / "old.mp4"
    subprocess.run(
        [
            "ffmpeg",
            *["-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25"],
            *["-t", "1", "-c:v", "mpeg4", "-y", str(old)],
        ],
        check=True,
    )
    with pytest.raises(render.BundleError, match="codec"):
        render.normalize_clip(old, tmp_path / "c.mp4", 0, 25)
