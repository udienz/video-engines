"""The thumbnail of one Video: a scene picture with a few words written over it.

The words are drawn by ffmpeg, not asked of an image model, so they are spelled right. No boxes
or other shapes: the letters carry their own outline and shadow. ``publish.thumbnail_text`` and
``publish.thumbnail_scene`` (a scene id) choose the words and the picture; without them the title
and the first pictured scene are used.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import textwrap
from pathlib import Path
from typing import Any

import build_bundle

FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
MAX_BYTES = 2 * 1024 * 1024  # YouTube's limit for a thumbnail
MAX_LINES = 4


def pick_picture(root: Path, video_id: str, document: dict[str, Any]) -> Path | None:
    video_dir = root / "videos" / video_id
    manifest = build_bundle.asset_manifest(root, document, video_dir)
    rows = {row[0]: row[1] for row in build_bundle.ROW.findall(manifest.read_text())}
    wanted = (document.get("publish") or {}).get("thumbnail_scene")
    scenes = sorted(document["scenes"], key=lambda scene: scene.get("id") != wanted)
    for scene in scenes:
        for ref in scene.get("assets") or []:
            if ref in rows:
                path: Path = manifest.parent / str(rows[ref])
                if path.is_file() and root.resolve() in path.resolve().parents:
                    return path
    return None


def lines_of(text: str, width: int) -> list[str]:
    return textwrap.wrap(" ".join(text.split()).upper(), width=width)[:MAX_LINES]


def make(root: Path, video_id: str, target: Path) -> bool:
    """Write ``target`` (JPEG). False when this Video has no picture or no words to show."""
    document = json.loads((root / "videos" / video_id / "scenes.json").read_text(encoding="utf-8"))
    publish = document.get("publish") or {}
    words = str(publish.get("thumbnail_text") or document.get("title") or "")
    picture = pick_picture(root, video_id, document)
    portrait = int(document.get("height", 0)) > int(document.get("width", 0))
    width, height = (720, 1280) if portrait else (1280, 720)
    lines = lines_of(words, 12 if portrait else 18)
    if picture is None or not lines or not FONT.is_file():
        return False
    size = min(width // (8 if portrait else 12), int(width * 0.9 / (0.72 * max(map(len, lines)))))
    step = int(size * 1.2)
    top = int(height * (0.72 if portrait else 0.94)) - step * len(lines)
    filters = [f"scale={width}:{height}:force_original_aspect_ratio=increase", f"crop={width}:{height}"]
    with tempfile.TemporaryDirectory() as directory:
        for index, line in enumerate(lines):
            text = Path(directory) / f"{index}.txt"
            text.write_text(line, encoding="utf-8")
            filters.append(
                f"drawtext=fontfile={FONT}:textfile={text}:expansion=none:fontcolor=white:"
                f"fontsize={size}:borderw={max(size // 12, 3)}:bordercolor=black:"
                f"shadowx={size // 16}:shadowy={size // 16}:shadowcolor=black@0.6:"
                f"x=(w-text_w)/2:y={top + index * step}"
            )
        for quality in ("3", "8", "15"):
            subprocess.run(  # noqa: S603
                ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(picture),  # noqa: S607
                 "-vf", ",".join(filters), "-frames:v", "1", "-q:v", quality, str(target)],
                check=True,
                timeout=60,
            )
            if target.stat().st_size <= MAX_BYTES:
                return True
    target.unlink()
    return False
