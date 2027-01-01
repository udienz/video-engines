"""A content-keyed cache of rendered scene segments, so that editing one scene redraws one scene.

The HyperFrames page draws a frame from its own scene only (:mod:`ve_worker_render.hyperframes`),
so a scene can be recorded on its own and the scenes joined without re-encoding
(``docs/architecture/render-bundle.md``). The key of a segment is the content of the whole
HyperFrames project of that scene: the page, its scripts, the images, the clips and the models.
An edited narration, image or model changes the key of that scene alone, and a changed frame rate
or renderer lock changes every key. A cache problem is never a render problem: an entry that
cannot be read, fails its checksum, or cannot be written is a miss.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger("ve_worker_render")

# Bumped when the way a segment is recorded or joined changes, so old entries are never reused.
SEGMENT_VERSION = 1
# Full renders use segments only for videos of five minutes or longer. A shorter video uses them
# only when one of its segments is already in the cache (per-scene-render/DESIGN.md).
SEGMENT_MIN_SECONDS = 300


class SegmentUnavailableError(Exception):
    """A scene segment could not be rendered, counted or joined.

    ``reason`` is a short stable code for the provenance warning and the log.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def key(project_dir: Path, *, fps: int, renderer_lock: str) -> str:
    """Identity of one rendered scene: every file of its project plus the renderer that drew it.

    ``renderer_lock`` names the renderer build (the package lock of the HyperFrames tree). The file
    names and their bytes are both hashed, so adding, removing, renaming or editing any file of the
    project changes the key.
    """
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            {"version": SEGMENT_VERSION, "fps": fps, "renderer": renderer_lock},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    files = [path for path in project_dir.rglob("*") if path.is_file()]
    for path in sorted(files, key=lambda item: item.relative_to(project_dir).as_posix()):
        digest.update(b"\0")
        digest.update(path.relative_to(project_dir).as_posix().encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    return digest.hexdigest()


def _paths(root: Path, entry: str) -> tuple[Path, Path]:
    folder = root / entry[:2]
    return folder / f"{entry}.mp4", folder / f"{entry}.json"


def _valid(root: Path, entry: str) -> Path | None:
    """The stored video of a usable entry, or None when it is absent, odd or corrupt."""
    video, note = _paths(root, entry)
    try:
        recorded = json.loads(note.read_text(encoding="utf-8"))
        if not isinstance(recorded, dict) or recorded.get("sha256") != _sha256(video):
            log.warning("scene segment %s failed its checksum: a miss", entry[:12])
            return None
        return video
    except (OSError, ValueError):
        return None


def has(root: Path, entry: str) -> bool:
    """Whether the cache holds a usable segment under ``entry``."""
    return _valid(root, entry) is not None


def any_stored(root: Path) -> bool:
    """Whether the cache holds at least one usable segment.

    A short video is drawn scene by scene only when one of its scenes is cached, so a cache with
    nothing usable leaves it on the whole-video path without building its one-scene projects.
    """
    try:
        entries = list(root.glob("*/*.mp4"))
    except OSError:
        return False
    return any(_valid(root, entry.stem) is not None for entry in entries)


def fetch(root: Path, entry: str, target: Path) -> bool:
    """Copy the segment of ``entry`` to ``target``; False when the cache has no usable one."""
    video = _valid(root, entry)
    if video is None:
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(video, target)
        return True
    except OSError as exc:
        log.warning("scene segment %s could not be copied: %s", entry[:12], exc)
        return False


def store(root: Path, entry: str, source: Path, *, max_bytes: int) -> None:
    """Keep ``source`` under ``entry``, then evict the oldest entries over ``max_bytes``.

    The video is written under a temporary name and looked up before its checksum record is
    written, so a reader never sees a segment without its record. A cache that cannot be written
    is a miss, not a failure.
    """
    video, note = _paths(root, entry)
    try:
        video.parent.mkdir(parents=True, exist_ok=True)
        partial = video.with_name(f"{video.name}.{os.getpid()}.part")
        shutil.copyfile(source, partial)
        os.replace(partial, video)
        recording = note.with_name(f"{note.name}.{os.getpid()}.part")
        recording.write_text(
            json.dumps({"sha256": _sha256(video), "bytes": video.stat().st_size}),
            encoding="utf-8",
        )
        os.replace(recording, note)
    except OSError as exc:
        log.warning("scene segment %s could not be stored: %s", entry[:12], exc)
        return
    _evict(root, max_bytes, keep=entry)


def _evict(root: Path, max_bytes: int, *, keep: str) -> None:
    try:
        entries = [path for path in root.glob("*/*.mp4") if path.is_file()]
        sizes = {path: path.stat().st_size for path in entries}
        total = sum(sizes.values())
        if total <= max_bytes:
            return
        for path in sorted(entries, key=lambda item: item.stat().st_mtime):
            if total <= max_bytes:
                break
            if path.stem == keep:
                continue
            try:
                path.unlink()
            except OSError:
                continue
            total -= sizes[path]
            path.with_suffix(".json").unlink(missing_ok=True)
    except OSError as exc:
        log.warning("scene segments could not be trimmed: %s", exc)


def frame_count(video: Path) -> int:
    """Packets of the video stream, counted by ffprobe rather than taken from its duration."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise SegmentUnavailableError("frames")
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, paths we wrote
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-count_packets",
                "-show_entries",
                "stream=nb_read_packets",
                "-of",
                "csv=p=0",
                str(video),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SegmentUnavailableError("frames") from exc
    lines = result.stdout.strip().splitlines()
    if result.returncode != 0 or not lines:
        log.warning("ffprobe could not count the frames of %s: %s", video.name, result.stderr[:300])
        raise SegmentUnavailableError("frames")
    try:
        return int(lines[0].strip().split(",")[0])
    except ValueError as exc:
        log.warning("ffprobe returned %r for the frames of %s", lines[0][:80], video.name)
        raise SegmentUnavailableError("frames") from exc


def concat(parts: list[Path], target: Path) -> list[str]:
    """FFmpeg argv joining ``parts`` in order into ``target``, stream copies and no re-encode."""
    listing = target.with_name(f"{target.stem}.concat.txt")
    lines = []
    for part in parts:
        quoted = str(part).replace("'", "'\\''")
        lines.append(f"file '{quoted}'\n")
    try:
        listing.write_text("".join(lines), encoding="utf-8")
    except OSError as exc:
        raise SegmentUnavailableError("concat") from exc
    return [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(listing),
        "-c",
        "copy",
        "-y",
        str(target),
    ]
