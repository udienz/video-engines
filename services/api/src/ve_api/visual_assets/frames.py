"""Poster and contact sheet from a rendered preview.

The pictures are cut from the MP4 itself, so what the owner sees is what the renderer produced.
FFmpeg is an optional part of the API image: when it is absent the preview still succeeds, and the
job says the stills could not be made rather than inventing one from the source artwork.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

TIMEOUT_SECONDS = 120
MAX_FRAME_WIDTH = 720


def available() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def duration(video: Path) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video),
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
        return float(done.stdout.decode().strip())
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def extract(video: Path, target: Path, *, count: int, seconds: float) -> list[Path]:
    """``count`` evenly spaced frames, written as PNG files into ``target``."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return []
    length = duration(video) or seconds
    length = max(length, 0.4)
    frames: list[Path] = []
    for index in range(count):
        stamp = length * (index + 0.5) / count
        frame = target / f"frame{index:02d}.png"
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [
                ffmpeg,
                "-v",
                "error",
                "-ss",
                f"{stamp:.3f}",
                "-i",
                str(video),
                "-frames:v",
                "1",
                "-vf",
                f"scale={MAX_FRAME_WIDTH}:-2",
                "-y",
                str(frame),
            ],
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        if done.returncode == 0 and frame.is_file() and frame.stat().st_size:
            frames.append(frame)
    return frames


def poster(video: Path, target: Path) -> Path | None:
    frames = extract(video, target, count=1, seconds=1)
    return frames[0] if frames else None


def contact_sheet(
    frames: list[Path], target: Path, *, columns: int, width: int = 360
) -> Path | None:
    """One grid of the frames, with a caption strip per cell. Deterministic for the same frames."""
    if not frames:
        return None
    cells = []
    for frame in frames:
        with Image.open(frame) as image:
            picture = image.convert("RGB")
            height = max(1, round(picture.height * width / picture.width))
            cells.append(picture.resize((width, height), Image.Resampling.LANCZOS))
    columns = max(1, min(columns, len(cells)))
    rows = (len(cells) + columns - 1) // columns
    cell_height = max(cell.height for cell in cells)
    gap = 8
    sheet = Image.new(
        "RGB",
        (
            columns * width + (columns + 1) * gap,
            rows * cell_height + (rows + 1) * gap,
        ),
        (18, 20, 24),
    )
    for index, cell in enumerate(cells):
        column, row = index % columns, index // columns
        sheet.paste(cell, (gap + column * (width + gap), gap + row * (cell_height + gap)))
    sheet.save(target, format="PNG", optimize=True)
    return target


def stills(video: Path, out_dir: Path, *, count: int, columns: int) -> dict[str, Path]:
    """The poster and the contact sheet, written under ``out_dir``, which the caller owns."""
    made: dict[str, Path] = {}
    with tempfile.TemporaryDirectory(prefix="visual-preview-") as scratch:
        directory = Path(scratch)
        frames = extract(video, directory, count=count, seconds=1)
        if not frames:
            return made
        poster_path = directory / "poster.png"
        with Image.open(frames[0]) as image:
            image.convert("RGB").save(poster_path, format="PNG", optimize=True)
        made["poster"] = poster_path
        sheet_path = directory / "contact.png"
        if contact_sheet(frames, sheet_path, columns=columns) is not None:
            made["contact"] = sheet_path
        kept: dict[str, Path] = {}
        out_dir.mkdir(parents=True, exist_ok=True)
        for key, path in made.items():
            target = out_dir / f"{key}.png"
            target.write_bytes(path.read_bytes())
            kept[key] = target
        return kept
