"""The runner turns a Studio compose@2 storyboard into a bundle of verified images.

The bundle is what the renderer receives, so these tests check the boundary that matters: an alias
never survives into the document, a file that does not hash to its binding never enters the zip,
and the scene the contract validates is the one with real digests in it.
"""

from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/contract/fixtures/compose-scene-v2/valid"
sys.path.insert(0, str(ROOT / "runner" / "scripts"))

# The runner carries its own requirements (PyYAML, jsonschema); a host running the fast profile
# may not have them, and these tests are skipped there instead of failing the suite.
pytest.importorskip("yaml")
import build_bundle  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\nbound image"
DIGEST = hashlib.sha256(PNG).hexdigest()
GLB = b"glTF\x02\x00\x00\x00bound model"
MODEL_DIGEST = hashlib.sha256(GLB).hexdigest()


def package(root: Path, files: dict[str, bytes] | None = None, suffix: str = "png") -> Path:
    """A package as Studio materializes it: the bindings manifest and the frozen asset bytes."""
    (root / ".studio/visual-assets/organel").mkdir(parents=True)
    data = PNG if files is None else files.get("bytes", PNG)
    (root / ".studio/visual-assets/organel" / f"organel.{suffix}").write_bytes(data)
    (root / ".studio/visual-assets/kapal").mkdir(parents=True)
    (root / ".studio/visual-assets/kapal/kapal.glb").write_bytes(GLB)
    manifest = {
        "video_id": "lab_compose2",
        "bindings": [
            {
                "requirement_key": "organel",
                "version_id": "v1",
                "sha256": DIGEST,
                "format": suffix,
                "scene_ids": ["s1"],
                "files": [
                    {
                        "path": f"organel.{suffix}",
                        "sha256": DIGEST,
                        "bytes": len(PNG),
                        "artifact_id": "a",
                    }
                ],
            },
            {
                "requirement_key": "kapal",
                "version_id": "v2",
                "sha256": MODEL_DIGEST,
                "format": "glb",
                "scene_ids": ["s1"],
                "files": [
                    {
                        "path": "kapal.glb",
                        "sha256": MODEL_DIGEST,
                        "bytes": len(GLB),
                        "artifact_id": "b",
                    }
                ],
            },
        ],
    }
    (root / ".studio/visual-bindings.json").write_text(json.dumps(manifest))
    return root


def scene() -> dict[str, Any]:
    """The shared flat-sprite fixture, with aliases where the digests go."""
    raw = json.loads((FIXTURES / "flat-sprite.json").read_text())
    for obj in raw["objects"]:
        if obj["kind"] == "sprite":
            obj["asset"] = "organel"
    return raw


# The registry records a JPEG as "jpeg"; the workers read it as ".jpg".
@pytest.mark.parametrize(("suffix", "bundled"), [("png", "png"), ("jpeg", "jpg")])
def test_an_alias_becomes_the_digest_of_its_frozen_file(
    tmp_path: Path, suffix: str, bundled: str
) -> None:
    package(tmp_path, suffix=suffix)
    files: dict[str, bytes] = {}
    shot = build_bundle._compose2_shot(
        tmp_path,
        {"id": "s1", "narration": "Satu dua."},
        {"bindings": {"organel": "organel"}, "scene": scene()},
        "cartoon-2d",
        files,
    )
    assert shot["template"] == "compose@2"
    assert shot["assets"] == [DIGEST]
    sprites = [obj for obj in shot["params"]["objects"] if obj["kind"] == "sprite"]
    assert {obj["asset"] for obj in sprites} == {DIGEST}
    assert files == {f"assets/{DIGEST}.{bundled}": PNG}


def test_an_unbound_alias_is_refused(tmp_path: Path) -> None:
    package(tmp_path)
    with pytest.raises(build_bundle.BundleError, match="not bound"):
        build_bundle._compose2_shot(
            tmp_path,
            {"id": "s1", "narration": "Satu."},
            {"scene": scene()},
            "cartoon-2d",
            {},
        )


def test_a_file_that_changed_after_binding_is_refused(tmp_path: Path) -> None:
    package(tmp_path)
    (tmp_path / ".studio/visual-assets/organel/organel.png").write_bytes(b"tampered")
    with pytest.raises(build_bundle.BundleError, match="no longer matches its hash"):
        build_bundle._compose2_shot(
            tmp_path,
            {"id": "s1", "narration": "Satu."},
            {"bindings": {"organel": "organel"}, "scene": scene()},
            "cartoon-2d",
            {},
        )


def test_a_missing_bindings_manifest_is_named(tmp_path: Path) -> None:
    with pytest.raises(build_bundle.BundleError, match="visual-bindings"):
        build_bundle.bound_images(tmp_path)


def test_a_scene_that_wants_a_projection_its_style_cannot_give_is_refused(tmp_path: Path) -> None:
    package(tmp_path)
    with pytest.raises(build_bundle.BundleError, match="projection"):
        build_bundle._compose2_shot(
            tmp_path,
            {"id": "s1", "narration": "Satu."},
            {"bindings": {"organel": "organel"}, "scene": scene()},
            "full-3d",
            {},
        )


def test_a_model_alias_becomes_the_digest_of_its_frozen_glb(tmp_path: Path) -> None:
    package(tmp_path)
    files: dict[str, bytes] = {}
    raw = {
        "projection": "perspective",
        "background": "#ffffff",
        "objects": [
            {"id": "kapal", "kind": "model", "model": "kapal", "position": [0, 0, 0], "size": 1}
        ],
    }
    shot = build_bundle._compose2_shot(
        tmp_path,
        {"id": "s1", "narration": "Satu."},
        {"bindings": {"kapal": "kapal"}, "scene": raw},
        "full-3d",
        files,
    )
    assert shot["models"] == [MODEL_DIGEST]
    assert shot["params"]["objects"][0]["model"] == MODEL_DIGEST
    assert files == {f"models/{MODEL_DIGEST}.glb": GLB}


def test_a_repeated_template_key_is_accepted_and_a_different_one_refused(tmp_path: Path) -> None:
    """Older storyboards wrote the template they are inside; it changes no shot when it agrees."""
    package(tmp_path)
    shot = build_bundle._compose2_shot(
        tmp_path,
        {"id": "s1", "narration": "Satu."},
        {
            "template": "compose@2",
            "bindings": {"organel": "organel"},
            "scene": scene(),
        },
        "cartoon-2d",
        {},
    )
    assert shot["template"] == "compose@2"
    with pytest.raises(build_bundle.BundleError, match="compose@2"):
        build_bundle._compose2_shot(
            tmp_path,
            {"id": "s1", "narration": "Satu."},
            {
                "template": "compose@1",
                "bindings": {"organel": "organel"},
                "scene": scene(),
            },
            "cartoon-2d",
            {},
        )


def test_a_story_entry_may_repeat_its_scene_id_but_not_change_it() -> None:
    entry = {"id": "s1", "narration": "Satu.", "compose2": {}}
    assert build_bundle.story_kind(entry) == "compose2"
    assert build_bundle.story_kind({"narration": "Satu.", "compose2": {}}) == "compose2"
    assert build_bundle.story_kind({"id": "s1"}) is None


def test_a_binding_without_an_image_names_the_sprite_formats(tmp_path: Path) -> None:
    (tmp_path / ".studio/visual-assets/timun").mkdir(parents=True)
    (tmp_path / ".studio/visual-assets/timun/timun.glb").write_bytes(b"glTF")
    manifest = {
        "bindings": [
            {
                "requirement_key": "timun",
                "files": [{"path": "timun.glb", "sha256": DIGEST, "bytes": 4, "artifact_id": "a"}],
            }
        ]
    }
    (tmp_path / ".studio/visual-bindings.json").write_text(json.dumps(manifest))
    with pytest.raises(build_bundle.BundleError, match=r"\.png, \.jpg or \.webp"):
        build_bundle.bound_image(tmp_path, "timun", manifest["bindings"][0])


def test_values_reuse_the_same_template_with_another_input_set(tmp_path: Path) -> None:
    package(tmp_path)
    shot = build_bundle._compose2_shot(
        tmp_path,
        {"id": "s1", "narration": "Satu."},
        {"bindings": {"organel": "organel"}, "scene": scene(), "values": {"judul": "Mitokondria"}},
        "cartoon-2d",
        {},
    )
    (label,) = [obj for obj in shot["params"]["objects"] if obj["kind"] == "label"]
    assert label["text"] == "Mitokondria"


def test_an_auto_style_builds_a_compose2_story(tmp_path: Path) -> None:
    """A Video with no declared style still packages the compose@2 story its storyboard draws."""
    package(tmp_path)
    video_dir = tmp_path / "videos" / "lab_compose2"
    video_dir.mkdir(parents=True)
    (tmp_path / ".studio/task.json").write_text(
        json.dumps(
            {
                "input": {
                    "visual_style": "auto",
                    "visual_plan": {"width": 1080, "height": 1920, "fps": 30},
                }
            }
        )
    )
    (video_dir / "storyboard.json").write_text(
        json.dumps(
            [
                {
                    "narration": "Satu dua.",
                    "compose2": {"bindings": {"organel": "organel"}, "scene": scene()},
                }
            ]
        )
    )

    document = build_bundle.studio_story_document(
        tmp_path,
        video_dir,
        {
            "title": "Sel",
            "language": "id-ID",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "scenes": [{"id": "s1", "narration": "Satu dua."}],
        },
        "hyperframes",
        {},
    )

    assert document is not None
    assert document["renderer"] == "hyperframes"
    assert [scene["shots"][0]["template"] for scene in document["scenes"]] == ["compose@2"]


def test_the_studio_render_budget_travels_in_the_bundle(tmp_path: Path) -> None:
    """A raised face budget from the Studio task is written to bundle.json; the default is not."""
    document = {"schema_version": 1, "title": "Demo"}
    files = {"assets/a.svg": b"<svg/>"}
    (tmp_path / ".studio").mkdir()
    for task, expected in (
        ({}, None),
        ({"model_triangles": 50_000}, None),
        ({"model_triangles": 250_000}, 250_000),
    ):
        (tmp_path / ".studio/task.json").write_text(json.dumps(task))
        target = tmp_path / "bundle.zip"
        build_bundle._write_bundle(target, document, dict(files), tmp_path)
        with zipfile.ZipFile(target) as archive:
            bundled = json.loads(archive.read("bundle.json"))
        assert bundled.get("model_triangles") == expected
        if expected is None:
            assert "model_triangles" not in bundled
