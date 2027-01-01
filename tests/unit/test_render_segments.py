"""The scene segment cache: a content key, a corrupt entry as a miss, a bounded size, never fatal."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ve_worker_render import segments

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(
    FFMPEG is None or FFPROBE is None, reason="FFmpeg and ffprobe are not installed"
)


def project(root: Path, image: bytes = b"<svg/>") -> Path:
    folder = root / "project"
    (folder / "assets").mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text("<html>scene</html>", encoding="utf-8")
    (folder / "assets" / "image0.svg").write_bytes(image)
    return folder


def key_of(folder: Path, fps: int = 25, renderer_lock: str = "lock") -> str:
    return segments.key(folder, fps=fps, renderer_lock=renderer_lock)


def test_key_same_folder_same_key_and_one_changed_file_another(tmp_path: Path) -> None:
    folder = project(tmp_path)
    first = key_of(folder)
    assert key_of(folder) == first
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        original = path.read_bytes()
        path.write_bytes(original + b"!")
        assert key_of(folder) != first, path
        path.write_bytes(original)
        assert key_of(folder) == first
    # A changed image, an added file, a renamed file: anything in the project changes its key.
    (folder / "assets" / "image0.svg").write_bytes(b"<svg>different</svg>")
    assert key_of(folder) != first
    (folder / "assets" / "image0.svg").write_bytes(b"<svg/>")
    (folder / "scene-state.js").write_text("// added", encoding="utf-8")
    assert key_of(folder) != first
    (folder / "scene-state.js").unlink()
    (folder / "assets" / "image0.svg").rename(folder / "assets" / "other.svg")
    assert key_of(folder) != first


def test_key_includes_the_frame_rate_and_the_renderer_lock(tmp_path: Path) -> None:
    folder = project(tmp_path)
    first = key_of(folder)
    assert key_of(folder, fps=30) != first
    assert key_of(folder, renderer_lock="other") != first


def test_a_stored_segment_comes_back_with_the_same_bytes(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    source = tmp_path / "source.mp4"
    source.write_bytes(b"pictures" * 100)
    entry = "a" * 64
    segments.store(root, entry, source, max_bytes=1 << 20)
    assert segments.has(root, entry)
    target = tmp_path / "out" / "scene000.mp4"
    assert segments.fetch(root, entry, target)
    assert target.read_bytes() == source.read_bytes()


def test_corrupt_entry_is_a_miss(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    source = tmp_path / "source.mp4"
    source.write_bytes(b"pictures" * 100)
    entry = "b" * 64
    segments.store(root, entry, source, max_bytes=1 << 20)
    stored = next(root.rglob("*.mp4"))
    target = tmp_path / "scene000.mp4"

    # One changed byte in the video does not match the checksum: a miss, not a wrong picture.
    body = bytearray(stored.read_bytes())
    body[0] ^= 0xFF
    stored.write_bytes(bytes(body))
    assert not segments.has(root, entry)
    assert not segments.fetch(root, entry, target)
    assert not target.exists()

    # A truncated record is a miss too.
    stored.write_bytes(source.read_bytes()[:10])
    assert not segments.fetch(root, entry, target)
    for note in root.rglob("*.json"):
        note.write_text("{", encoding="utf-8")
    assert not segments.has(root, entry)
    assert not segments.fetch(root, entry, target)
    assert not segments.fetch(root, "c" * 64, target)


def test_store_evicts_oldest_over_limit(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    bodies = [bytes([n]) * 1000 for n in (1, 2, 3)]
    entries = ["d" * 64, "e" * 64, "f" * 64]
    sources = []
    for n, body in enumerate(bodies):
        path = tmp_path / f"source{n}.mp4"
        path.write_bytes(body)
        sources.append(path)
    segments.store(root, entries[0], sources[0], max_bytes=2500)
    segments.store(root, entries[1], sources[1], max_bytes=2500)
    stored = {path.read_bytes(): path for path in root.rglob("*.mp4")}
    for offset, body in enumerate(bodies[:2]):
        os.utime(stored[body], (1_000_000 + offset, 1_000_000 + offset))
    segments.store(root, entries[2], sources[2], max_bytes=2500)
    assert not segments.has(root, entries[0])
    assert segments.has(root, entries[1])
    assert segments.has(root, entries[2])
    target = tmp_path / "scene000.mp4"
    assert segments.fetch(root, entries[2], target)
    assert target.read_bytes() == bodies[2]


def test_store_survives_unwritable_root(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"pictures" * 100)
    not_a_directory = tmp_path / "not-a-directory"
    not_a_directory.write_text("", encoding="utf-8")
    # A cache that cannot be written is a miss, never a render failure.
    segments.store(not_a_directory, "g" * 64, source, max_bytes=1 << 20)
    assert not segments.fetch(not_a_directory, "g" * 64, tmp_path / "out.mp4")
    readonly = tmp_path / "readonly"
    readonly.mkdir()
    readonly.chmod(0o500)
    try:
        segments.store(readonly / "cache", "h" * 64, source, max_bytes=1 << 20)
    finally:
        readonly.chmod(0o700)
    assert not segments.has(readonly / "cache", "h" * 64)


@needs_ffmpeg
def test_frame_count_counts_the_packets_of_a_real_video(tmp_path: Path) -> None:
    assert FFMPEG is not None
    clip = tmp_path / "clip.mp4"
    subprocess.run(
        [
            FFMPEG,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=64x64:r=25",
            "-frames:v",
            "7",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(clip),
        ],
        check=True,
        capture_output=True,
    )
    assert segments.frame_count(clip) == 7
    with pytest.raises(segments.SegmentUnavailableError):
        segments.frame_count(tmp_path / "missing.mp4")


@needs_ffmpeg
def test_concat_joins_segments_in_order_without_re_encoding(tmp_path: Path) -> None:
    assert FFMPEG is not None
    clips: list[Path] = []
    for frames in (10, 7, 3):
        clip = tmp_path / f"clip{frames}.mp4"
        subprocess.run(
            [
                FFMPEG,
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=64x64:r=25",
                "-frames:v",
                str(frames),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-y",
                str(clip),
            ],
            check=True,
            capture_output=True,
        )
        clips.append(clip)
    target = tmp_path / "joined.mp4"
    argv = segments.concat(clips, target)
    assert argv[0] == "ffmpeg" and "concat" in argv and "-c" in argv
    assert argv[argv.index("-c") + 1] == "copy"
    result = subprocess.run(argv, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    assert segments.frame_count(target) == 20
