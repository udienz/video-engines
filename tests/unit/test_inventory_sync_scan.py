"""What the inventory scanner reads from a Video Editorial checkout."""

from __future__ import annotations

from pathlib import Path

import pytest

from ve_inventory_sync.scan import DEFAULT_REVISION, front_matter, scan


def write(root: Path, path: str, front: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"---\n{front}\n---\n\n# Body\nkey: not front matter\n")


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    write(
        tmp_path,
        "topics/TOP-A-001-x.md",
        'topic_id: TOP-A-001\ntitle: "Judul topik"\nstatus: DRAFT',
    )
    write(
        tmp_path,
        "research/packages/RES-A-001-x.md",
        "research_id: RES-A-001\ntopic_id: TOP-A-001\ntitle: Riset",
    )
    write(
        tmp_path,
        "concepts/CON-A-001-x.md",
        'concept_id: CON-A-001\ntopic_id: TOP-A-001\nworking_title: "Konsep"\nrevision: "2"',
    )
    write(
        tmp_path,
        "deliverables/DEL-A-001-001-X.md",
        "deliverable_id: DEL-A-001-001\ntopic_id: TOP-A-001\nrevision: '1.1'\ntitle: Deliv",
    )
    write(
        tmp_path,
        "production-handoffs/PH-A-001-001.md",
        'handoff_id: PH-A-001-001\ndeliverable_id: DEL-A-001-001\nrevision: "1.1"',
    )
    return tmp_path


def test_front_matter_reads_top_level_keys_only() -> None:
    text = "a: 1\n---\n"
    assert front_matter(text) == {}
    assert front_matter('---\na: "x y"\nb:\n  nested: 1\nc: z\n---\nd: 9\n') == {
        "a": "x y",
        "b": "",
        "c": "z",
    }
    assert front_matter("---\na: 1\n") == {}  # never closed


def test_every_folder_maps_to_its_artifact_type(checkout: Path) -> None:
    found = {f.package_id: f for f in scan(checkout, max_files=100, max_file_bytes=10_000)}
    assert {i: f.artifact_type for i, f in found.items()} == {
        "TOP-A-001": "topic",
        "RES-A-001": "research",
        "CON-A-001": "concept",
        "DEL-A-001-001": "deliverable",
        "PH-A-001-001": "handoff",
    }


def test_revision_comes_from_the_file_or_defaults(checkout: Path) -> None:
    found = {f.package_id: f for f in scan(checkout, max_files=100, max_file_bytes=10_000)}
    assert found["TOP-A-001"].package_revision == DEFAULT_REVISION
    assert found["CON-A-001"].package_revision == "2"
    assert found["DEL-A-001-001"].package_revision == "1.1"


def test_topic_and_the_handoff_topic_through_its_deliverable(checkout: Path) -> None:
    found = {f.package_id: f for f in scan(checkout, max_files=100, max_file_bytes=10_000)}
    assert found["TOP-A-001"].topic_id is None  # a Topic does not link to itself
    assert found["RES-A-001"].topic_id == "TOP-A-001"
    assert found["PH-A-001-001"].topic_id == "TOP-A-001"


def test_files_without_an_id_symlinks_and_oversized_files_are_skipped(
    checkout: Path, tmp_path: Path
) -> None:
    (checkout / "topics" / "TOP-B-001-empty.md").write_text("no front matter")
    (checkout / "topics" / "TOP-B-002-link.md").symlink_to(checkout / "topics" / "TOP-A-001-x.md")
    big = checkout / "topics" / "TOP-B-003-big.md"
    big.write_text("---\ntopic_id: TOP-B-003\n---\n" + "x" * 5000)
    ids = {f.package_id for f in scan(checkout, max_files=100, max_file_bytes=1000)}
    assert "TOP-B-001" not in ids and "TOP-B-002" not in ids and "TOP-B-003" not in ids
    assert "TOP-A-001" in ids


def test_too_many_files_stop_the_scan(checkout: Path) -> None:
    with pytest.raises(ValueError, match="more than 3"):
        scan(checkout, max_files=3, max_file_bytes=10_000)
