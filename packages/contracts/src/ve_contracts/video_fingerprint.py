"""A perceptual fingerprint of a video, to recognise a re-encoded, resized or trimmed copy.

One frame per second is reduced to a 17x16 grey picture and each pixel is compared with its
right neighbour, giving 256 bits (a difference hash). Only the middle band of the frame is read:
our titles sit above it and captions below, and they look alike from one video to the next.

A match says two videos look alike. It is not proof of who made or owns them, and it does not
survive mirroring, rotation, heavy cropping or a picture-in-picture layout.
"""

from __future__ import annotations

import subprocess
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ALGORITHM = "dhash256-center-1fps"
VERSION = 1

_WIDTH, _HEIGHT = 17, 16
_FRAME = _WIDTH * _HEIGHT
# The rows of the frame that carry the picture, as parts of its height.
_TOP, _BAND = 0.17, 0.58
# A frame whose grey levels span less than this is flat: it would match every other flat frame.
_FLAT = 12
# Bits that may differ between a frame and its re-encoded copy.
MAX_DISTANCE = 40
# Below this share of matching frames, or this many of them, the videos are not alike.
MIN_SCORE = 0.6
MIN_FRAMES = 5
MAX_FRAMES = 3 * 3600


class FingerprintError(Exception):
    """FFmpeg could not read the video."""


def command(path: Path) -> list[str]:
    band = f"crop=iw:trunc(ih*{_BAND}/2)*2:0:trunc(ih*{_TOP}/2)*2"
    return [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,avi,mpegts",
        "-i", str(path), "-map", "0:v:0", "-an",
        "-vf", f"fps=1,{band},scale={_WIDTH}:{_HEIGHT}:flags=area,format=gray",
        "-frames:v", str(MAX_FRAMES), "-f", "rawvideo", "pipe:1",
    ]  # fmt: skip


def _hash(frame: bytes) -> str | None:
    if max(frame) - min(frame) < _FLAT:
        return None
    bits = 0
    for row in range(_HEIGHT):
        start = row * _WIDTH
        for x in range(start, start + _WIDTH - 1):
            bits = (bits << 1) | (frame[x] < frame[x + 1])
    return f"{bits:064x}"


def of_file(path: Path, timeout: float = 600) -> list[str | None]:
    """One hash per second of ``path``, ``None`` for a flat frame."""
    try:
        done = subprocess.run(  # noqa: S603  fixed argv, no shell
            command(path), capture_output=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FingerprintError(type(exc).__name__) from None
    raw = done.stdout
    if done.returncode != 0 or len(raw) < _FRAME:
        raise FingerprintError("unreadable")
    return [_hash(raw[i : i + _FRAME]) for i in range(0, len(raw) - _FRAME + 1, _FRAME)]


@dataclass(frozen=True)
class Match:
    score: float  # share of the suspect's informative frames found at one time offset
    frames: int  # how many matched
    offset_seconds: int  # where in the original the suspect starts


def compare(suspect: Sequence[str | None], original: Sequence[str | None]) -> Match | None:
    """The best alignment of ``suspect`` inside ``original``, or ``None`` when nothing matches."""
    wanted = [(j, int(h, 16)) for j, h in enumerate(suspect) if h is not None]
    known = [(i, int(h, 16)) for i, h in enumerate(original) if h is not None]
    if not wanted or not known:
        return None
    matched: dict[int, set[int]] = {}
    for j, mine in wanted:
        for i, theirs in known:
            if (mine ^ theirs).bit_count() <= MAX_DISTANCE:
                matched.setdefault(i - j, set()).add(j)
    if not matched:
        return None
    # One second of drift either way: sampling a trimmed or re-timed copy lands between frames.
    totals: Counter[int] = Counter()
    for offset in matched:
        near = matched.get(offset - 1, set()) | matched[offset] | matched.get(offset + 1, set())
        totals[offset] = len(near)
    best, frames = max(totals.items(), key=lambda kv: (kv[1], len(matched[kv[0]]), -abs(kv[0])))
    return Match(score=frames / len(wanted), frames=frames, offset_seconds=best)


def similar(match: Match | None) -> bool:
    return match is not None and match.frames >= MIN_FRAMES and match.score >= MIN_SCORE
