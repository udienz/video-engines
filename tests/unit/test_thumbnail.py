"""The thumbnail Studio writes from a scene picture."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner" / "scripts"))
import thumbnail


@pytest.mark.ffmpeg
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_a_thumbnail_is_a_small_jpeg_in_the_shape_of_the_video(
    tmp_path: Path, size: tuple[int, int]
) -> None:
    assets = tmp_path / "videos" / "v" / "assets"
    assets.mkdir(parents=True)
    picture = assets / "a.png"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=640x640",
            "-frames:v",
            "1",
            str(picture),
        ],
        check=True,
    )
    data = picture.read_bytes()
    (assets / "ASSET-MANIFEST.md").write_text(
        f"| AST-1 | `a.png` | {len(data)} | `{hashlib.sha256(data).hexdigest()}` | AI | image | S1 |\n"
    )
    (assets.parent / "scenes.json").write_text(
        json.dumps(
            {
                "title": "Kenapa: 100% balon 'udara' naik?",
                "width": size[0],
                "height": size[1],
                "scenes": [{"id": "S1", "assets": ["AST-1"]}],
            }
        )
    )
    target = tmp_path / "thumbnail.jpg"
    assert thumbnail.make(tmp_path, "v", target)
    shape = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0",
            str(target),
        ],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    assert shape == ("1280,720" if size[0] > size[1] else "720,1280")
    assert target.stat().st_size <= thumbnail.MAX_BYTES
