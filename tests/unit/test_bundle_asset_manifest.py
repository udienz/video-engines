"""How a render bundle finds the manifest of its pictures (issue #422).

A Studio Video keeps its manifest beside its own assets, so a handoff that does not name one is
packaged from that file. A handoff that wires no picture at all is refused with what is missing,
instead of a bare ``KeyError('asset_manifest')`` that names nothing.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runner" / "scripts"))

import build_bundle  # noqa: E402
import video_manifest  # noqa: E402

VIDEO = "api-lilin_id_short_std"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "videos" / VIDEO / "assets").mkdir(parents=True)
    (tmp_path / "videos" / VIDEO / "VIDEO.md").write_text(
        f"---\nvideo_id: {VIDEO}\nfamily_id: fam_1\nlanguage: id-ID\n"
        "format: short\nedition: std\nvideo_revision: 1\n---\n"
    )
    (tmp_path / "families" / "api-lilin").mkdir(parents=True)
    (tmp_path / "families" / "api-lilin" / "FAMILY.md").write_text(
        "---\nfamily_id: fam_1\nfamily_slug: api-lilin\ntitle: Api lilin\n"
        "topic_id: TOP-API-001\n---\n"
    )
    return tmp_path


def where_of(root: Path) -> video_manifest.Layout:
    return video_manifest.resolve(root, VIDEO)


def test_a_named_manifest_is_used(root: Path) -> None:
    named = root / "topics" / "MANIFEST.md"
    named.parent.mkdir()
    named.write_text("| AST-A | `a.png` | 1 | `" + "a" * 64 + "` | own |\n")
    scenes = {"asset_manifest": "topics/MANIFEST.md", "scenes": [{"id": "S1"}]}
    assert build_bundle.asset_manifest(root, scenes, where_of(root)) == named


def test_the_manifest_beside_the_assets_is_the_default(root: Path) -> None:
    beside = root / "videos" / VIDEO / "assets" / "ASSET-MANIFEST.md"
    beside.write_text("# Manifest aset\n")
    assert build_bundle.asset_manifest(root, {"scenes": [{"id": "S1"}]}, where_of(root)) == beside


def test_a_named_manifest_that_is_absent_says_which_file(root: Path) -> None:
    with pytest.raises(build_bundle.BundleError, match=r"asset_manifest: topics/MISSING\.md"):
        build_bundle.asset_manifest(
            root, {"asset_manifest": "topics/MISSING.md", "scenes": []}, where_of(root)
        )


def test_a_handoff_without_any_picture_says_what_to_add(root: Path) -> None:
    with pytest.raises(build_bundle.BundleError, match="rencana visual"):
        build_bundle.asset_manifest(root, {"scenes": [{"id": "S1"}]}, where_of(root))
