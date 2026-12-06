"""Check a rendered file before it leaves the worker.

A render that exited cleanly can still leave a truncated or empty file, and an upload to the
control plane costs bandwidth and an artifact record. The worker therefore reads the file with
ffprobe first: one H.264 video stream, the size the bundle asked for, a positive duration.
The QC task checks the final delivery again; this stops a broken file from being uploaded at all.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

BASE_SIZE = (1080, 1920)  # the only size the bundle format allows; scale shrinks it
PROBE_SECONDS = 30
SIZE_TOLERANCE = 2  # pixels; an encoder may round a scaled size to an even number


class OutputError(Exception):
    """The rendered file is not usable. ``reason`` is a short stable word, never a path."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def inspect(path: Path, scale: float) -> dict[str, Any]:
    """Raise ``OutputError`` unless ``path`` is the video this render should have produced."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise OutputError("tool_missing")
    try:
        done = subprocess.run(  # noqa: S603  fixed argv, no shell
            [
                ffprobe, "-v", "error", "-select_streams", "v",
                "-show_entries", "stream=codec_name,width,height:format=duration",
                "-of", "json", str(path),
            ],
            capture_output=True,
            timeout=PROBE_SECONDS,
            check=False,
        )  # fmt: skip
        found = json.loads(done.stdout or b"{}")
        streams = found["streams"]
        duration = float(found["format"]["duration"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise OutputError("unreadable") from None
    if len(streams) != 1:
        raise OutputError("video_streams")
    stream = streams[0]
    if stream.get("codec_name") != "h264":
        raise OutputError("codec")
    expected = (BASE_SIZE[0] * scale, BASE_SIZE[1] * scale)
    width, height = int(stream["width"]), int(stream["height"])
    if abs(width - expected[0]) > SIZE_TOLERANCE or abs(height - expected[1]) > SIZE_TOLERANCE:
        raise OutputError("size")
    if not duration > 0:
        raise OutputError("duration")
    return {"width": width, "height": height, "duration": duration}
