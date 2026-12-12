"""Background music (bundle version 4): one track per video, mixed under the narration.

The producer names a music file in the zip and its license. The worker checks the file, and after
the renderer has made the MP4 it mixes the track in with FFmpeg, leaving the picture as it is. That
makes it independent of the renderer: Remotion and HyperFrames both end in an MP4 with the
narration as its audio.

The file is untrusted, like a clip: FFmpeg reads it as the one format its suffix names, from a local
file only. The license is required, because the platform must be able to say why it may use a track;
it is recorded in the render's provenance. No library of music ships with the platform: the owner
supplies the track and its license (decision ST14, 2026-12-12).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

MAX_BYTES = 20 * 1024 * 1024
MAX_SECONDS = 600.0
MIN_SECONDS = 1.0
# The suffix decides the format FFmpeg may read; ``m4a`` is an MP4 container.
FORMATS = {".mp3": "mp3", ".wav": "wav", ".ogg": "ogg", ".m4a": "mov"}
DEFAULT_GAIN_DB = -20.0
GAIN_RANGE_DB = (-40.0, -6.0)
MAX_FIELD = 300
FADE_IN_SECONDS = 1.5
FADE_OUT_SECONDS = 2.0
PROBE_TIMEOUT_SECONDS = 30


class MusicError(ValueError):
    pass


def _short(value: Any, name: str, *, required: bool = False) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_FIELD:
        raise MusicError(f"music {name} must be text of 1 to {MAX_FIELD} characters")
    return value


def parse(raw: Any) -> dict[str, Any]:
    """Validate the ``music`` object of a bundle (untrusted data); return what the worker keeps."""
    if not isinstance(raw, dict):
        raise MusicError("music must be an object")
    path = _short(raw.get("file"), "file", required=True)
    assert path is not None  # noqa: S101 - required above
    if Path(path).suffix.lower() not in FORMATS:
        raise MusicError(f"unsupported music type: {path[:60]!r}")
    license_ = raw.get("license")
    if not isinstance(license_, dict):
        raise MusicError("music needs a license: the platform must know why it may use the track")
    keep = {
        "id": _short(license_.get("id"), "license id", required=True),
        "holder": _short(license_.get("holder"), "license holder"),
        "attribution": _short(license_.get("attribution"), "license attribution"),
    }
    url = _short(license_.get("source_url"), "license source_url")
    if url is not None and not url.startswith("https://"):
        raise MusicError("music license source_url must be an https address")
    keep["source_url"] = url
    gain = raw.get("gain_db", DEFAULT_GAIN_DB)
    if (
        isinstance(gain, bool)
        or not isinstance(gain, int | float)
        or not GAIN_RANGE_DB[0] <= gain <= GAIN_RANGE_DB[1]
    ):
        raise MusicError(f"music gain_db is a number from {GAIN_RANGE_DB[0]} to {GAIN_RANGE_DB[1]}")
    duck = raw.get("duck", True)
    if not isinstance(duck, bool):
        raise MusicError("music duck is true or false")
    return {
        "file": path,
        "gain_db": float(gain),
        "duck": duck,
        "license": {k: v for k, v in keep.items() if v is not None},
    }


def _guard(fmt: str) -> list[str]:
    return ["-f", fmt, "-format_whitelist", fmt, "-protocol_whitelist", "file"]


def check(path: Path, fmt: str) -> float:
    """Seconds of the track, after proving it holds audio and is not too long or too short."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise MusicError("ffprobe is not installed, so the music cannot be checked")
    try:
        done = subprocess.run(  # noqa: S603  fixed argv, no shell
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=codec_type:format=duration",
                "-of",
                "json",
                *_guard(fmt),
                str(path),
            ],
            capture_output=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
        )
        info = json.loads(done.stdout or b"{}")
        seconds = float(info["format"]["duration"])
    except (subprocess.TimeoutExpired, ValueError, KeyError):
        raise MusicError("the music file could not be read as audio") from None
    if done.returncode != 0 or not info.get("streams"):
        raise MusicError("the music file holds no audio")
    if not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise MusicError(f"the music is {MIN_SECONDS} to {MAX_SECONDS} seconds long")
    return seconds


def video_seconds(path: Path) -> float:
    """Length of the rendered MP4, so the mix is cut exactly where the picture ends."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise MusicError("ffprobe is not installed")
    done = subprocess.run(  # noqa: S603  fixed argv, no shell
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True,
        timeout=PROBE_TIMEOUT_SECONDS,
        check=False,
    )
    try:
        return float(json.loads(done.stdout)["format"]["duration"])
    except (ValueError, KeyError):
        raise MusicError("the rendered video has no length") from None


def mix(
    video: Path, track: Path, target: Path, *, seconds: float, meta: dict[str, Any]
) -> list[str]:
    """FFmpeg argv: keep the picture, mix the looped track under the narration.

    The track starts with a fade in, ends with a fade out, loops if it is shorter than the video,
    and is cut at the video's length. With ``duck`` it is lowered while the voice speaks. The
    narration keeps its level (``normalize=0``).
    """
    fmt = FORMATS[track.suffix.lower()]
    gain = f"{meta['gain_db']:g}dB"
    fade_out = max(0.0, seconds - FADE_OUT_SECONDS)
    shaped = (
        f"[1:a]volume={gain},afade=t=in:st=0:d={FADE_IN_SECONDS},"
        f"afade=t=out:st={fade_out:.3f}:d={FADE_OUT_SECONDS}[m]"
    )
    if meta["duck"]:
        graph = (
            f"{shaped};[0:a]asplit=2[v][sc];"
            "[m][sc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=500[d];"
            "[v][d]amix=inputs=2:duration=first:normalize=0[a]"
        )
    else:
        graph = f"{shaped};[0:a][m]amix=inputs=2:duration=first:normalize=0[a]"
    return [
        "ffmpeg", "-nostdin", "-v", "error",
        "-i", str(video),
        "-stream_loop", "-1", *_guard(fmt), "-i", str(track),
        "-filter_complex", graph,
        "-map", "0:v:0", "-map", "[a]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
        "-t", f"{seconds:.3f}", "-movflags", "+faststart", "-y", str(target),
    ]  # fmt: skip
