"""scene_photos finds, registers and credits real photographs for the scenes that chose one."""

from __future__ import annotations

import json
import sys
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runner" / "scripts"))
import footage_providers as fp  # noqa: E402
import scene_photos  # noqa: E402


class Provider:
    name = "fake"

    def __init__(self, items: list[dict[str, Any]] | Exception) -> None:
        self.items = items

    def search(self, query: str, media_type: str | None = None) -> list[dict[str, Any]]:
        if isinstance(self.items, Exception):
            raise self.items
        return self.items


def item(name: str, **changes: Any) -> dict[str, Any]:
    made = fp._candidate(
        "fake", name, "photo", "gear", name, f"https://photos.example/{name}.jpg",
        f"https://photos.example/page/{name}", "Ana", "CC-BY-4.0", f"{name} by Ana", "",
    )  # fmt: skip
    return {**made, **changes}


def video(tmp_path: Path) -> Path:
    folder = tmp_path / "videos" / "demo_id_short_std"
    folder.mkdir(parents=True)
    photo = {"type": "photo", "search_terms": ["gear"]}
    scenes = [
        {"id": "S1", "narration": "Satu.", "visual": photo},
        {"id": "S2", "narration": "Dua.", "visual": {"type": "drawing"}},
        {"id": "S3", "narration": "Tiga.", "visual": photo, "assets": ["AST-1"]},
    ]
    (folder / "scenes.json").write_text(
        json.dumps(
            {
                "width": 1080,
                "height": 1920,
                "scenes": scenes,
                "publish": {"description": "Tentang roda gigi."},
            }
        )
    )
    (folder / "storyboard.json").write_text(
        json.dumps([{"narration": s["narration"], "compose": {}} for s in scenes])
    )
    return folder


@pytest.fixture(autouse=True)
def network(monkeypatch: pytest.MonkeyPatch) -> None:
    sizes = {"wide": (1500, 1000), "small": (300, 300), "banner": (4000, 700)}

    def download(url: str, limit: int, **_: Any) -> tuple[bytes, str]:
        return url.encode(), "image/jpeg"

    def probe(path: Path) -> tuple[int, int, float]:
        name = path.read_bytes().decode().rsplit("/", 1)[1].removesuffix(".jpg")
        return (*sizes.get(name, (1000, 1000)), 0.0)

    monkeypatch.setattr(fp, "download", download)
    monkeypatch.setattr(scene_photos, "probe_candidate", probe)


def candidates(folder: Path, scene: str = "S1") -> list[dict[str, Any]]:
    path = folder.parents[1] / ".studio/photos" / scene / "candidates.json"
    found: list[dict[str, Any]] = json.loads(path.read_text())
    return found


def test_search_keeps_usable_photos_and_puts_clear_rights_first(tmp_path: Path) -> None:
    folder = video(tmp_path)
    photos = tmp_path / ".studio" / "photos"
    offered = [
        item("unclear", license="", holder=""),
        item("forbidden", flags=["pembatasan: trademarked"]),
        item("small"),
        item("banner"),
        item("wide"),
    ]
    broken = Provider(OSError("too busy"))
    assert scene_photos.search(folder, photos, [broken, Provider(offered)]) == 0
    kept = candidates(folder)
    assert [c["id"] for c in kept] == ["fake-wide", "fake-unclear"]
    assert kept[0]["rights_notes"] == [] and kept[1]["rights_notes"]
    assert sorted(p.name for p in photos.iterdir()) == ["S1"]  # no drawing, no filled scene


def test_a_throttled_provider_leaves_the_tries_to_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = video(tmp_path)
    real = fp.download

    def download(url: str, limit: int, **options: Any) -> tuple[bytes, str]:
        if "busy" in url:
            raise urllib.error.HTTPError(url, 429, "Too many requests", Message(), None)
        return real(url, limit, **options)

    monkeypatch.setattr(fp, "download", download)
    busy = [item(f"busy{n}", provider="throttled") for n in range(scene_photos.TRIES)]
    drawing = item("vector", mime="image/svg+xml")
    offered = [*busy, drawing, item("wide")]
    scene_photos.search(folder, tmp_path / ".studio" / "photos", [Provider(offered)])
    assert [c["id"] for c in candidates(folder)] == ["fake-wide"]


def test_choose_registers_the_photo_its_source_and_its_credit(tmp_path: Path) -> None:
    folder = video(tmp_path)
    photos = tmp_path / ".studio" / "photos"
    scene_photos.search(folder, photos, [Provider([item("wide")])])
    for _ in range(2):  # a repeat changes nothing
        assert scene_photos.choose(folder, photos, ["S1=1"]) == 0
    document = json.loads((folder / "scenes.json").read_text())
    assert document["scenes"][0]["assets"] == ["AST-FAKE-WIDE"]
    text = document["publish"]["description"]
    assert text.startswith("Tentang roda gigi.\nFoto: wide by Ana (CC-BY-4.0), https://")
    assert text.count("Foto:") == 1
    assert (folder / "assets/ASSET-MANIFEST.md").read_text().count("AST-FAKE-WIDE") == 1
    (source,) = (folder / "assets").glob("*.source.json")
    assert json.loads(source.read_text())["source_url"] == "https://photos.example/page/wide"
    story = json.loads((folder / "storyboard.json").read_text())
    assert "compose" not in story[0] and "compose" in story[1]


def test_no_suitable_photo_keeps_the_drawing(tmp_path: Path) -> None:
    folder = video(tmp_path)
    before = {p: p.read_bytes() for p in folder.iterdir()}
    photos = tmp_path / ".studio" / "photos"
    assert scene_photos.search(folder, photos, [Provider([])]) == 0
    assert scene_photos.choose(folder, photos, ["S1=none"]) == 0
    assert scene_photos.choose(folder, photos, ["S1=1"]) == 1  # not a listed candidate
    assert {p: p.read_bytes() for p in folder.iterdir()} == before
    # A valid answer beside a refused one writes nothing either.
    scene_photos.search(folder, photos, [Provider([item("wide")])])
    assert scene_photos.choose(folder, photos, ["S1=1", "S3=1"]) == 1
    assert {p: p.read_bytes() for p in folder.iterdir()} == before


def test_a_busy_wikimedia_is_a_failure_and_not_an_empty_result() -> None:
    reply = {"error": {"code": "cirrussearch-too-busy-error"}}
    with pytest.raises(OSError, match="too-busy"):
        fp.WikimediaCommons(lambda url, headers: reply).search("gear", "photo")
