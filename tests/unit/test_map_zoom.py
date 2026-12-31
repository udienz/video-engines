"""Map zoom: tile choice, camera path, scene choice and credits (no network, no imaging libraries)."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner/scripts"))
import map_zoom as mz
import scene_maps
import studio_client

BROMO = mz.Site(112.953, -7.942, start_lon=118, start_lat=-3)


def test_tile_of_bromo_matches_the_public_bucket_layout() -> None:
    # 49MGM was listed in the sentinel-cogs bucket for this place (checked 2026-12-31).
    assert mz.mgrs_tile(BROMO.lon, BROMO.lat) == (49, "M", "GM")


def test_camera_starts_wide_and_ends_on_the_place() -> None:
    camera = mz.Camera(BROMO, mz.Look(seconds=2))
    cx0, _, w0 = camera.at(0)
    cx1, cy1, w1 = camera.at(camera.frames - 1)
    assert w0 > 100 * w1
    assert cx0 == pytest.approx(mz.world_xy(118, -3)[0])
    assert (cx1, cy1) == pytest.approx(mz.world_xy(BROMO.lon, BROMO.lat), abs=5e-5)
    widths = [camera.at(i)[2] for i in range(camera.frames)]
    assert widths == sorted(widths, reverse=True)
    # every level used has a region, and a view never needs a level outside the table
    assert set(camera.regions()) <= set(mz.LEVELS)


def _ids(tile: tuple[int, str, str], year: int, month: int) -> list[str]:
    return {
        (2026, 12): ["S2A_49MGM_20261201_0_L2A"],
        (2026, 11): ["S2A_49MGM_20261110_0_L2A", "S2B_49MGM_20261120_0_L2A"],
    }.get((year, month), [])


def test_pick_scene_skips_partial_and_cloudy_scenes_and_takes_the_clearest() -> None:
    results = {
        "S2A_49MGM_20261201_0_L2A": (0.0, 1.0),  # swath does not cover the place
        "S2A_49MGM_20261110_0_L2A": (1.0, 0.30),  # cloudy
        "S2B_49MGM_20261120_0_L2A": (1.0, 0.001),
    }
    scene = mz.pick_scene(
        BROMO, date(2026, 12, 31), lister=_ids, probe=lambda _t, sid, _s: results[sid]
    )
    assert scene.scene_id == "S2B_49MGM_20261120_0_L2A"
    assert scene.on == date(2026, 11, 20)
    assert scene.tci_url.endswith("/49/M/GM/2026/11/S2B_49MGM_20261120_0_L2A/TCI.tif")


def test_pick_scene_without_coverage_fails_with_a_stable_reason() -> None:
    with pytest.raises(mz.MapZoomError) as raised:
        mz.pick_scene(
            BROMO, date(2026, 12, 31), lister=lambda *_a: [], probe=lambda *_a: (0.0, 1.0)
        )
    assert raised.value.reason == "map.no_scene"


def test_credits_name_the_sources() -> None:
    text = " ".join(mz.credits(mz.Scene("S2A_49MGM_20260812_0_L2A", "", 0.0, date(2026, 8, 12))))
    assert "Copernicus Sentinel data 2026" in text
    # The clip is modified data, so the DEM licence asks for this wording and its disclaimer.
    assert "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014" in text
    assert "do not incur any liability for any use of the Copernicus WorldDEM-30" in text
    assert "courtesy of the U.S. Geological Survey" in text and "ETOPO1" in text


SPEC = {"lat": -7.942, "lon": 112.953, "labels": ["Jawa Timur", "Gunung Bromo"]}


def _document() -> tuple[dict[str, Any], dict[str, Any], dict[str, bytes]]:
    words = " ".join(["kata"] * 30)
    scenes = {
        "scenes": [
            {"id": "S1", "narration": words, "visual": {"type": "photo", "map": SPEC}},
            {"id": "S2", "narration": words},
        ]
    }
    document = {
        "schema_version": 1,
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "scenes": [
            {"id": "S1", "narration": words, "images": ["assets/a.png"]},
            {"id": "S2", "narration": words, "images": ["assets/b.png"]},
        ],
    }
    return scenes, document, {"assets/a.png": b"a", "assets/b.png": b"b"}


def test_map_scene_becomes_a_clip_shot_and_credits_follow(tmp_path: Path) -> None:
    scenes, document, files = _document()
    made: list[Path] = []

    def render(site: mz.Site, out: Path, **kwargs: Any) -> mz.Scene:
        out.write_bytes(b"clip")
        made.append(out)
        assert kwargs["look"].seconds == 12.5 and site.labels == ("", "Jawa Timur", "Gunung Bromo")
        return mz.Scene("S2A_49MGM_20250923_0_L2A", "", 0.0, date(2025, 9, 23))

    report, credits = scene_maps.show(scenes, document, files, tmp_path, render)
    assert report == [{"scene_id": "S1", "shown": True, "reason": ""}]
    assert document["schema_version"] == 6
    first, second = document["scenes"]
    assert list(first["shots"][0]) == ["id", "words", "transition_in", "clip"]
    assert files[first["shots"][0]["clip"]] == b"clip" and "assets/a.png" not in files
    assert second["shots"][0]["image"] == "assets/b.png"
    assert "Contains modified Copernicus Sentinel data 2025." in credits
    scene_maps.show(scenes, _document()[1], dict(files), tmp_path, render)  # same map again
    assert len(made) == 1  # the clip made before is reused


def test_map_clip_cache_is_not_collected(tmp_path: Path) -> None:
    """The clip is already in the render bundle; Studio refuses its cache as a document."""
    workdir = tmp_path / "work"
    scenes, document, files = _document()

    def render(site: mz.Site, out: Path, **kwargs: Any) -> mz.Scene:
        out.write_bytes(b"\x00\xff clip")
        return mz.Scene("S2A_49MGM_20250923_0_L2A", "", 0.0, date(2025, 9, 23))

    scene_maps.show(scenes, document, files, workdir / "videos/v1/package/maps", render)
    (workdir / "videos/v1/package/gates.json").write_text("{}")
    snapshot = tmp_path / "materialized.json"
    snapshot.write_text("{}")

    found = [
        p.relative_to(workdir).as_posix() for p, _ in studio_client.changed_files(workdir, snapshot)
    ]

    assert found == ["videos/v1/package/gates.json"]


def test_failed_map_keeps_the_picture_and_says_why(tmp_path: Path) -> None:
    scenes, document, files = _document()

    def refuse(*_a: Any, **_k: Any) -> mz.Scene:
        raise mz.MapZoomError("map.no_scene")

    report, credits = scene_maps.show(scenes, document, files, tmp_path, refuse)
    assert report == [{"scene_id": "S1", "shown": False, "reason": "map.no_scene"}]
    assert credits == [] and document["schema_version"] == 1 and files["assets/a.png"] == b"a"


@pytest.mark.parametrize(
    "bad",
    [
        {"lat": 91, "lon": 0},
        {"lat": 0},
        {"lat": 0, "lon": 0, "start_lat": 1},
        {"lat": 0, "lon": 0, "x": 1},
        {"lat": 0, "lon": 0, "start_km": 5, "end_km": 9},
        {"lat": 0, "lon": 0, "labels": ["a", "b", "c", "d"]},
    ],
)
def test_map_description_is_validated(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        scene_maps.clean(bad)


def test_credits_are_written_once(tmp_path: Path) -> None:
    path = tmp_path / "scenes.json"
    path.write_text('{"publish": {"description": "Intro"}}', encoding="utf-8")
    for _ in range(2):
        scene_maps.add_credits(path, ["Contains modified Copernicus Sentinel data 2025."])
    assert path.read_text().count("Copernicus Sentinel data") == 1


def test_place_on_a_tile_edge_takes_the_neighbour_that_holds_the_whole_window() -> None:
    fundy = mz.Site(-66.0, 45.3)  # the UTM zone border of the Bay of Fundy
    tiles = mz.candidate_tiles(fundy)
    assert tiles[0] == mz.mgrs_tile(fundy.lon, fundy.lat) and len(tiles) > 1
    whole = tiles[1]

    def probe(tile: tuple[int, str, str], _sid: str, _site: mz.Site) -> tuple[float, float]:
        return (1.0, 0.0) if tile == whole else (0.4, 0.0)

    scene = mz.pick_scene(
        fundy, date(2026, 8, 31), lister=lambda t, *_a: ["S2A_X_20260810_0_L2A"], probe=probe
    )
    assert f"/{whole[0]}/{whole[1]}/{whole[2]}/" in scene.tci_url


def test_unreadable_data_is_not_reported_as_a_place_without_imagery() -> None:
    def broken(*_a: object) -> tuple[float, float]:
        raise mz.MapZoomError("map.data_unavailable", "offline")

    with pytest.raises(mz.MapZoomError) as raised:
        mz.pick_scene(
            BROMO, date(2026, 12, 31), lister=lambda *_a: ["S2A_X_20261201_0_L2A"], probe=broken
        )
    assert raised.value.reason == "map.data_unavailable"


def test_credits_without_a_satellite_scene_leave_out_the_sentinel_line() -> None:
    assert not any("Sentinel" in line for line in mz.credits(None))
    assert "Sentinel" not in mz.short_credit(None)
