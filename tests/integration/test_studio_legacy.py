"""The read-only import of Git Videos: what it keeps, what it skips and says why, and that it repeats safely."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from test_studio_requests import _write_presets

from ve_api.studio.legacy import import_repo
from ve_api.studio.presets import sync_presets
from ve_artifacts import FilesystemStore
from ve_orchestrator.artifacts import StorageSettings

pytestmark = [pytest.mark.integration, pytest.mark.maintenance]

PRESET = {
    "preset_key": "science-short",
    "title": "Science Short",
    "brand_id": "science",
    "format": "short",
    "defaults": {
        "gate_policy": "assisted",
        "fps": 30,
        "width": 1080,
        "height": 1920,
        "target_seconds": 120,
        "language": "id",
    },
}
FAM = "fam_01M9GTXTHB83RX91HJRX6FHVWZ"


def write(root: Path, rel: str, body: str | bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body if isinstance(body, bytes) else body.encode())


def video(
    root: Path, slug: str = "api-lilin", status: str = "READY_FOR_HANDOFF", brand: str = "science"
) -> str:
    vid = f"{slug}_id_short_std"
    write(
        root,
        "topics/TOP-A-001-a.md",
        f"---\ntopic_id: TOP-A-001\ntitle: Api lilin\nbrand_id: {brand}\n---\n",
    )
    write(
        root,
        f"families/{slug}/FAMILY.md",
        f"---\nfamily_id: {FAM}\nfamily_slug: {slug}\ntitle: Api lilin\ntopic_id: TOP-A-001\n---\n",
    )
    write(
        root,
        f"videos/{vid}/VIDEO.md",
        f"---\nvideo_id: {vid}\nfamily_id: {FAM}\nlanguage: id-ID\nformat: short\nedition: std\nvideo_revision: 2\nstatus: {status}\n---\n",
    )
    write(root, f"videos/{vid}/deliverable.md", "# Naskah\n")
    write(root, f"videos/{vid}/assets/frame.png", b"\x89PNG-one")
    write(root, f"videos/{vid}/handoffs/intake/receipt.json", "{}")
    return vid


@pytest.fixture
def env(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> Iterator[tuple[Engine, FilesystemStore, StorageSettings, Path]]:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    settings = StorageSettings(dir=store.root)
    with engine.begin() as conn:
        _write_presets(tmp_path / "presets", PRESET)
        sync_presets(conn, tmp_path / "presets", "a" * 40)
    repo = tmp_path / "repo"
    (repo / "videos").mkdir(parents=True)
    yield engine, store, settings, repo


def one(engine: Engine, sql: str) -> object:
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar_one_or_none()


def test_a_video_is_imported_with_its_files_and_repeating_changes_nothing(env: tuple) -> None:
    engine, store, settings, repo = env
    vid = video(repo)
    first = import_repo(engine, store, settings, repo, "a" * 40, dry_run=False).as_dict()
    assert first["imported"] == [vid] and first["skipped"] == {}
    assert (
        one(
            engine,
            "SELECT owner || ':' || editorial_status || ':' || preset_key || ':' || video_revision FROM studio_video",
        )
        == "git:approved_for_handoff:science-short:2"
    )
    assert one(engine, "SELECT owner FROM studio_family") == "git"
    assert one(engine, "SELECT count(*) FROM studio_asset WHERE scope_type = 'video'") == 1
    assert (
        one(engine, "SELECT count(*) FROM studio_document WHERE path LIKE '%receipt%'") == 0
    )  # intake receipts stay out
    again = import_repo(engine, store, settings, repo, "a" * 40, dry_run=False).as_dict()
    assert again["documents"] == 0 and again["assets"] == 0
    write(repo, f"videos/{vid}/deliverable.md", "# Naskah baru\n")
    changed = import_repo(engine, store, settings, repo, "b" * 40, dry_run=False).as_dict()
    assert changed["documents"] == 1
    assert (
        one(engine, "SELECT max(version) FROM studio_document WHERE path LIKE '%deliverable.md'")
        == 2
    )


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"status": "PUBLISHED_MAYBE"}, "no Studio equivalent"),
        ({"brand": "cooking"}, "no preset 'cooking-short'"),
    ],
)
def test_a_video_that_does_not_say_what_studio_needs_is_skipped_with_the_reason(
    env: tuple, kwargs: dict[str, str], reason: str
) -> None:
    engine, store, settings, repo = env
    vid = video(repo, **kwargs)
    report = import_repo(engine, store, settings, repo, "a" * 40, dry_run=False).as_dict()
    assert report["imported"] == [] and any(reason in r for r in report["skipped"][vid])
    assert one(engine, "SELECT count(*) FROM studio_video") == 0


def test_a_dry_run_writes_nothing_and_a_studio_owned_video_is_left_alone(env: tuple) -> None:
    engine, store, settings, repo = env
    vid = video(repo)
    import_repo(engine, store, settings, repo, "a" * 40, dry_run=True)
    assert one(engine, "SELECT count(*) FROM studio_video") == 0
    import_repo(engine, store, settings, repo, "a" * 40, dry_run=False)
    with engine.begin() as conn:
        conn.execute(text("UPDATE studio_video SET owner = 'studio'"))
    write(repo, f"videos/{vid}/deliverable.md", "# Diubah di Git\n")
    report = import_repo(engine, store, settings, repo, "b" * 40, dry_run=False).as_dict()
    assert report["skipped"][vid] == ["already owned by Studio"]
    assert (
        one(engine, "SELECT count(*) FROM studio_document WHERE body LIKE '%Diubah di Git%'") == 0
    )


def test_adopting_hands_the_video_to_studio_in_review_and_keeps_git_edits(env: tuple) -> None:
    from ve_api.studio.legacy import adopt

    engine, store, settings, repo = env
    vid = video(repo)
    import_repo(engine, store, settings, repo, "a" * 40, dry_run=False)
    write(
        repo, f"videos/{vid}/deliverable.md", "# Diubah di Git sebelum diadopsi\n"
    )  # after the import
    done = adopt(engine, store, settings, repo, "b" * 40, vid)
    assert done["owner"] == "studio"
    assert (
        one(engine, "SELECT owner || ':' || editorial_status || ':' || mode FROM studio_video")
        == "studio:in_review:assisted"
    )
    assert one(engine, "SELECT status FROM studio_gate WHERE gate = 'script_review'") == "pending"
    assert (
        one(engine, "SELECT count(*) FROM studio_document WHERE body LIKE '%sebelum diadopsi%'")
        == 1
    )
    with pytest.raises(Exception, match=r"already owned by Studio|not be imported"):
        adopt(engine, store, settings, repo, "c" * 40, vid)  # a second adoption is refused


def test_a_topic_file_that_names_itself_id_is_read_and_noted(env: tuple) -> None:
    engine, store, settings, repo = env
    vid = video(repo)
    write(
        repo,
        "topics/TOP-A-001-a.md",
        "---\nid: TOP-A-001\ntitle: Api lilin\nbrand_id: science\n---\n",
    )
    report = import_repo(engine, store, settings, repo, "a" * 40, dry_run=False).as_dict()
    assert report["imported"] == [vid]
    assert any("`id:`" in n for n in report["notes"][vid])


def test_an_import_reads_the_scenes_and_links_their_pictures(env: tuple) -> None:
    engine, store, settings, repo = env
    vid = video(repo)
    write(
        repo,
        f"videos/{vid}/scenes.json",
        '{"scenes": [{"id": "S1", "assets": ["AST-A-1"], "narration": "x"}]}',
    )
    sha = "a" * 64
    write(
        repo,
        f"videos/{vid}/assets/ASSET-MANIFEST.md",
        f"| AST-A-1 | `frame.png` | 8 | `{sha}` | Bingkai uji | x | S1 |\n",
    )
    report = import_repo(engine, store, settings, repo, "a" * 40, dry_run=False).as_dict()
    assert report["scenes"] == 1
    assert one(engine, "SELECT visual_brief FROM studio_scene") == "Bingkai uji"
    assert one(engine, "SELECT scene_id FROM studio_asset WHERE path LIKE '%frame.png'") == "S1"
