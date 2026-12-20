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
import zipfile
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/contract/fixtures/compose-scene/valid"
sys.path.insert(0, str(ROOT / "runner" / "scripts"))

pytest.importorskip("yaml")
import build_bundle  # noqa: E402

from ve_worker_render import bundle as render  # noqa: E402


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


@pytest.mark.parametrize(
    ("style", "fixture", "projection"),
    [
        ("cartoon-2d", "flat.json", "flat"),
        ("cartoon-2.5d", "layered.json", "layered"),
        ("full-3d", "s2.json", "perspective"),
    ],
)
def test_an_explicit_style_builds_the_compose_scene_it_declares(
    tmp_path: Path, style: str, fixture: str, projection: str
) -> None:
    """Each Studio style bounds the scene to its own projection; a bare string has no such bound."""
    root, video_dir = workdir(tmp_path, style)
    compose = json.loads((FIXTURES / fixture).read_text())
    (video_dir / "storyboard.json").write_text(
        json.dumps([{"narration": "Satu dua.", "compose": compose}])
    )

    document = build_bundle.studio_story_document(root, video_dir, scenes(), "hyperframes", {})

    assert document is not None
    shot = document["scenes"][0]["shots"][0]
    assert shot["template"] == "compose@1"
    assert shot["params"]["projection"] == projection


def test_an_explicit_style_refuses_a_scene_with_another_projection(tmp_path: Path) -> None:
    root, video_dir = workdir(tmp_path, "cartoon-2d")
    compose = json.loads((FIXTURES / "layered.json").read_text())
    (video_dir / "storyboard.json").write_text(
        json.dumps([{"narration": "Satu dua.", "compose": compose}])
    )

    with pytest.raises(build_bundle.BundleError, match="projection: expected one of flat"):
        build_bundle.studio_story_document(root, video_dir, scenes(), "hyperframes", {})


@pytest.mark.parametrize(
    ("style", "fixture"),
    [("cartoon-2d", "flat.json"), ("cartoon-2.5d", "layered.json"), ("full-3d", "s2.json")],
)
def test_each_style_packages_a_bundle_the_renderer_accepts(
    tmp_path: Path, style: str, fixture: str
) -> None:
    """The packaged scene of every style passes the render worker's own validation."""
    root, video_dir = workdir(tmp_path, style)
    compose = json.loads((FIXTURES / fixture).read_text())
    (video_dir / "storyboard.json").write_text(
        json.dumps([{"narration": "Satu dua.", "compose": compose}])
    )
    document = build_bundle.studio_story_document(root, video_dir, scenes(), None, {})
    assert document is not None
    source = tmp_path / "render-bundle.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
    public = tmp_path / "public"
    public.mkdir()

    props = render.unpack(source, public, animation_worker=document["schema_version"] == 5)

    shot = props["scenes"][0]["shots"][0]
    assert shot["template"] == "compose@1"
    assert shot["params"]["projection"] == compose["projection"]
