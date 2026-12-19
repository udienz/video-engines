"""A Video that declares no visual style still packages the story its storyboard draws.

A develop session can leave ``visual_style`` at ``auto`` while writing a run of compose@1
shots. Before this, ``studio_story_document`` returned None for ``auto`` and the builder fell
back to a version 1 bundle with no images in any scene, which the render worker refuses with
``render.bundle_invalid`` after the claim. The builder now reads the storyboard and builds the
story bundle from what it actually draws.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/contract/fixtures/compose-scene/valid"
sys.path.insert(0, str(ROOT / "runner" / "scripts"))

pytest.importorskip("yaml")
import build_bundle  # noqa: E402


def workdir(tmp_path: Path, style: str) -> tuple[Path, Path]:
    root = tmp_path
    video_dir = root / "videos" / "auto_compose"
    video_dir.mkdir(parents=True)
    (root / ".studio").mkdir()
    (root / ".studio/task.json").write_text(
        json.dumps(
            {
                "input": {
                    "visual_style": style,
                    "visual_plan": {"width": 1080, "height": 1920, "fps": 30},
                }
            }
        )
    )
    return root, video_dir


def scenes() -> dict[str, Any]:
    return {
        "title": "Sungai",
        "language": "id-ID",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "scenes": [{"id": "S1", "narration": "Satu dua.", "assets": []}],
    }


def test_auto_style_builds_the_compose_story_it_draws(tmp_path: Path) -> None:
    root, video_dir = workdir(tmp_path, "auto")
    compose = json.loads((FIXTURES / "flat.json").read_text())
    (video_dir / "storyboard.json").write_text(
        json.dumps([{"narration": "Satu dua.", "compose": compose}])
    )

    document = build_bundle.studio_story_document(root, video_dir, scenes(), "hyperframes", {})

    assert document is not None
    assert document["schema_version"] == 5
    assert document["renderer"] == "hyperframes"
    assert [scene["shots"][0]["template"] for scene in document["scenes"]] == ["compose@1"]


def test_auto_style_keeps_the_asset_path_when_the_storyboard_draws_nothing(tmp_path: Path) -> None:
    root, video_dir = workdir(tmp_path, "auto")
    (video_dir / "storyboard.json").write_text(json.dumps([{"narration": "Satu dua."}]))

    document = build_bundle.studio_story_document(root, video_dir, scenes(), "hyperframes", {})

    assert document is None
