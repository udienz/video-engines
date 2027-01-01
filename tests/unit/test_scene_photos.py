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
    monkeypatch.setattr(scene_photos.time, "sleep", lambda _: None)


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


def test_a_choice_can_be_taken_back_or_replaced(tmp_path: Path) -> None:
    folder = video(tmp_path)
    photos = tmp_path / ".studio" / "photos"
    story, scenes = folder / "storyboard.json", folder / "scenes.json"
    before = json.loads(story.read_text()), json.loads(scenes.read_text())
    scene_photos.search(folder, photos, [Provider([item("wide"), item("other")])])
    scene_photos.choose(folder, photos, ["S1=1"])
    scene_photos.choose(folder, photos, ["S1=2"])
    document = json.loads(scenes.read_text())
    assert document["scenes"][0]["assets"] == ["AST-FAKE-OTHER"]
    assert document["publish"]["description"].count("Foto:") == 1
    assert "AST-FAKE-WIDE" not in (folder / "assets/ASSET-MANIFEST.md").read_text()
    # The session of 2026-12-25 answered none for a railway in Sweden, and the video kept it.
    assert scene_photos.choose(folder, photos, ["S1=none"]) == 0
    assert (json.loads(story.read_text()), json.loads(scenes.read_text())) == before
    assert [p.name for p in (folder / "assets").iterdir()] == ["ASSET-MANIFEST.md"]


def test_none_says_so_when_the_picture_was_not_chosen_here(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = video(tmp_path)
    assert scene_photos.choose(folder, tmp_path / ".studio" / "photos", ["S3=none"]) == 0
    assert "S3: STILL SHOWS AST-1" in capsys.readouterr().out


def test_the_session_reads_what_the_source_says_about_a_photo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    meta = {
        "ImageDescription": "<p>Frost on grass and railway track, Sweden.</p>",
        "Categories": "Frost in Sweden|Lysekilsbanan",
        "GPSLatitude": "58.35",
        "GPSLongitude": "11.43",
        "LicenseShortName": "CC BY-SA 4.0",
    }
    info = {
        "url": "https://photos.example/small.jpg",
        "thumburl": "https://photos.example/wide.jpg",
        "mime": "image/jpeg",
        "extmetadata": {key: {"value": value} for key, value in meta.items()},
    }
    reply = {"query": {"pages": {"1": {"title": "File:Frost fog.jpg", "imageinfo": [info]}}}}
    provider = fp.WikimediaCommons(lambda url, headers: reply)
    scene_photos.search(video(tmp_path), tmp_path / ".studio" / "photos", [provider])
    out = capsys.readouterr().out
    assert "shows: Frost on grass and railway track, Sweden." in out
    assert "place: 58.35, 11.43; Frost in Sweden, Lysekilsbanan | taken: -" in out


def test_a_busy_provider_is_asked_again_and_one_without_quota_is_left_out(tmp_path: Path) -> None:
    def refused(after: str) -> urllib.error.HTTPError:
        headers = Message()
        headers["Retry-After"] = after
        return urllib.error.HTTPError("https://x.example", 429, "Too many", headers, None)

    class Flaky(Provider):
        def __init__(self, name: str, *replies: Any) -> None:
            self.name, self.replies, self.asked = name, list(replies), 0

        def search(self, query: str, media_type: str | None = None) -> list[dict[str, Any]]:
            self.asked += 1
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return list(reply)

    waits: list[float] = []
    searches = scene_photos.Searches(tmp_path / "kept.json", waits.append)
    busy = Flaky("wikimedia", OSError("Wikimedia: cirrussearch-too-busy-error"), [{"id": "a"}])
    assert searches.ask(busy, "frost") == [{"id": "a"}]
    assert waits == [5, 0.5]
    still = Flaky("nasa", *[refused("")] * 3, [{"id": "b"}])
    with pytest.raises(OSError, match="again later"):
        searches.ask(still, "frost")
    assert searches.ask(still, "ice") == [{"id": "b"}]
    spent = Flaky("openverse", refused("8300"))
    with pytest.raises(OSError, match="left out"):
        searches.ask(spent, "frost")
    assert searches.ask(spent, "ice") == [] and spent.asked == 1
    again = scene_photos.Searches(tmp_path / "kept.json", waits.append)
    assert again.ask(busy, "Frost") == [{"id": "a"}] and busy.asked == 2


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


def test_library_needs_two_shared_tokens_unless_the_scene_names_one(tmp_path: Path) -> None:
    (tmp_path / "wide.jpg").write_bytes(b"/wide.jpg")

    def offered(name: str, keywords: list[str], sha: str) -> dict[str, Any]:
        return {
            "name": name, "keywords": keywords, "file": "wide.jpg", "sha256": sha,
            "source_url": "https://photos.example/wide", "holder": "Ana",
            "license": "CC-BY-4.0", "attribution": "wide by Ana",
        }  # fmt: skip

    task = {"input": {"library_pictures": [
        offered("station roof", ["roof"], "a" * 64),
        offered("railway station", ["railway", "station"], "b" * 64),
    ]}}  # fmt: skip
    (tmp_path / ".studio").mkdir()
    (tmp_path / ".studio" / "task.json").write_text(json.dumps(task))
    found = scene_photos.library(tmp_path, ["railway station"], (1080, 1920))
    assert [c["id"] for c in found] == [f"library-{'b' * 16}"]
    single = scene_photos.library(tmp_path, ["station"], (1080, 1920))
    assert {c["id"] for c in single} == {f"library-{'a' * 16}", f"library-{'b' * 16}"}


def test_an_undescribed_candidate_sorts_after_a_described_one_and_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = video(tmp_path)
    photos = tmp_path / ".studio" / "photos"
    offered = [item("plain", about={}), item("wide", about={"shows": "a gear on a bench"})]
    assert scene_photos.search(folder, photos, [Provider(offered)]) == 0
    assert [c["id"] for c in candidates(folder)] == ["fake-wide", "fake-plain"]
    out = capsys.readouterr().out
    warning = (
        "     WARNING: the source does not describe this photo; "
        "confirm its subject and setting by eye before choosing it."
    )
    assert out.count(warning) == 1
    lines = out.splitlines()
    shows = next(
        i for i, line in enumerate(lines) if line.strip() == "shows: the source does not say"
    )
    assert lines[shows + 1] == warning


def test_a_photo_of_another_year_carries_a_warning() -> None:
    """A 2005 photo of Banda Aceh was shown while the narration told of the 2012 earthquake."""
    scene = {"narration": "Contohnya gempa Sumatra, 11 April 2012."}
    warning = scene_photos.other_time(scene, {"shows": "COAST OF BANDA ACEH 2-12-05"})
    assert warning is not None and "2005" in warning and "2012" in warning
    assert scene_photos.other_time(scene, {"shows": "Aftermath", "taken": "2012-04-12"}) is None
    assert scene_photos.other_time(scene, {"shows": "Coast of Sumatra"}) is None
    assert scene_photos.other_time({"narration": "Laut."}, {"taken": "2005"}) is None
