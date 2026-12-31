"""Map zoom: tile choice, camera path, scene choice and credits (no network, no imaging libraries)."""

from __future__ import annotations

from datetime import date

import pytest

from ve_worker_render import map_zoom as mz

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
        BROMO, date(2026, 12, 31), lister=_ids, probe=lambda sid, _s: results[sid]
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
    assert "Copernicus DEM GLO-30" in text
