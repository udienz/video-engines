"""The visual gate switches and the capability gap it reports, without a database.

The gate itself is covered against PostgreSQL in ``test_studio_visuals``. These tests cover the
two ``VE_VISUAL_*`` switches and the shape of the reason a blocked requirement carries.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

from ve_api.config import ApiSettings
from ve_api.studio import scene_models, visuals
from ve_api.visual_assets import jobs
from ve_api.visual_assets.settings import VisualAssetSettings


@pytest.fixture(autouse=True)
def clean_switches(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "VE_VISUAL_ASSETS_ENABLED",
        "VE_VISUAL_ASSET_DEMANDS_ENABLED",
        "VE_VISUAL_JOBS_ENABLED",
        "VE_VISUAL_ACQUIRE_ENABLED",
        "VE_STUDIO_3D_SELECTION",
    ):
        monkeypatch.delenv(name, raising=False)


def test_every_feature_is_on_by_default() -> None:
    assert visuals.flags() == (True, True)
    settings = VisualAssetSettings()
    assert settings.jobs_enabled is True and settings.acquire_enabled is True
    assert ApiSettings.model_fields["studio_animation_2d_enabled"].default is True
    assert scene_models.enabled() is True


def test_an_explicit_zero_switches_a_feature_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_VISUAL_ASSETS_ENABLED", "0")
    assert visuals.flags() == (False, True)
    monkeypatch.setenv("VE_VISUAL_ASSET_DEMANDS_ENABLED", "false")
    assert visuals.flags() == (False, False)
    for off in ("0", "false"):
        monkeypatch.setenv("VE_STUDIO_3D_SELECTION", off)
        assert scene_models.enabled() is False


def test_an_opted_out_deployment_is_never_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """The gate answers before it reads the database, so an off deployment keeps its workflows."""
    monkeypatch.setenv("VE_VISUAL_ASSETS_ENABLED", "0")
    assert visuals.gate(object(), "any-video", 1) == (True, [])  # type: ignore[arg-type]


def test_a_missing_action_names_the_action_and_the_recovery() -> None:
    gap = visuals.capability_gap("no compatible approved asset (actions:run)")
    assert gap is not None
    assert gap["channel"] == "actions" and gap["needed"] == ["run"]
    assert "action 'run'" in gap["recovery"]


def test_several_missing_features_are_all_named() -> None:
    gap = visuals.capability_gap("features:green dress,smile")
    assert gap is not None
    assert gap["needed"] == ["green dress", "smile"]
    assert "'green dress'" in gap["recovery"] and "'smile'" in gap["recovery"]


def test_an_unknown_reason_carries_no_gap() -> None:
    assert visuals.capability_gap("no compatible approved asset") is None
    assert visuals.capability_gap(None) is None


def test_the_block_reason_carries_the_recovery() -> None:
    blocked = [
        {
            "requirement_key": "kapal",
            "reason": "actions:run",
            "capability_gap": visuals.capability_gap("actions:run"),
        }
    ]
    assert "kapal: actions:run" in visuals.block_reason(blocked)
    assert "Visual Assets" in visuals.block_reason(blocked)


# --- what the engine lets a package wait for (VR2) ------------------------------------------------


def test_only_the_keys_a_shot_binds_count_as_consumed() -> None:
    storyboard = json.dumps(
        [
            {"narration": "a", "compose2": {"bindings": {"hero": "lampion"}, "scene": {}}},
            {"narration": "b", "compose": {"objects": [{"kind": "circle"}]}},
        ]
    )
    assert visuals._bound_keys([storyboard]) == {"lampion"}


@pytest.mark.parametrize(
    ("scenes", "total", "expected"),
    [
        (["S1"], 5, (["S1"], False)),  # exactly 20% is not yet a reason to watch first
        (["S1", "S2"], 5, (["S1", "S2"], True)),
        (["S1", "../x", 3], 5, (["S1"], False)),
        ([], 5, None),
        (["S1"], "5", None),
    ],
)
def test_borrowed_pictures_are_read_as_untrusted_data(
    scenes: list[Any], total: Any, expected: tuple[list[str], bool] | None
) -> None:
    raw = {"total": total, "scenes": [{"scene_id": s, "from_scene_id": "S9"} for s in scenes]}
    found = visuals.borrowed_pictures(raw)
    assert (found and (found.scene_ids, found.look_first)) == expected


def test_a_storyboard_without_bindings_binds_nothing() -> None:
    assert (
        visuals._bound_keys([json.dumps([{"narration": "a", "compose": {"objects": []}}])]) == set()
    )


def test_an_unreadable_scene_document_binds_nothing() -> None:
    assert visuals._bound_keys(["{not json"]) == set()


def test_bindings_of_every_storyboard_document_of_a_revision_count() -> None:
    """The session writes storyboard.json for the bundle and storyboard.md for a reader."""
    machine = json.dumps(
        [{"narration": "a", "compose2": {"bindings": {"lantai": "keramik-basah"}, "scene": {}}}]
    )
    reader = "| Scene | Isi | Template |\n|---|---|---|\n| S1 | lantai basah | compose@2 |\n"
    assert visuals._bound_keys([machine, reader]) == {"keramik-basah"}


# --- the resource gate trusts a fresh status only -------------------------------------------------


def _enforced(status_file: Path | None, **overrides: Any) -> VisualAssetSettings:
    return VisualAssetSettings(
        resource_gate="enforced",
        resource_status_file=status_file,
        min_available_memory_bytes=1,
        min_free_disk_bytes=1,
        **overrides,
    )


def test_a_fresh_status_that_says_production_is_idle_opens_the_gate(tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    status.write_text(json.dumps({"production_busy": False}))
    gate = jobs.check_gate(_enforced(status))
    assert gate.ok is True and gate.code == "resource.ok"
    assert gate.detail["status_age_seconds"] < 60


def test_a_status_file_that_stopped_updating_is_not_believed(tmp_path: Path) -> None:
    """A publisher that died is not evidence that production is idle."""
    status = tmp_path / "status.json"
    status.write_text(json.dumps({"production_busy": False}))
    stale = time.time() - 3600
    os.utime(status, (stale, stale))
    gate = jobs.check_gate(_enforced(status))
    assert gate.ok is False and gate.code == "resource.status_stale"
    assert gate.detail["status_age_seconds"] > 300


def test_without_a_configured_status_file_only_memory_and_disk_are_checked() -> None:
    assert jobs.check_gate(_enforced(None)).code == "resource.ok"
    full = _enforced(None).model_copy(update={"min_free_disk_bytes": 1 << 62})
    assert jobs.check_gate(full).code == "resource.disk_low"


@pytest.mark.parametrize(
    ("total_gib", "free_gib", "code"),
    [
        (8, 2.5, "resource.ok"),  # a small machine works with what it has
        (8, 1.5, "resource.memory_low"),
        (4, 1.4, "resource.memory_low"),  # never below what one build may take
        (31, 7, "resource.memory_low"),
        (128, 9, "resource.ok"),  # a large one does not keep 32 GiB idle
    ],
)
def test_the_memory_kept_free_follows_the_size_of_the_machine(
    monkeypatch: pytest.MonkeyPatch, total_gib: float, free_gib: float, code: str
) -> None:
    sizes = {"MemTotal": int(total_gib * 1024**3), "MemAvailable": int(free_gib * 1024**3)}
    monkeypatch.setattr(jobs, "_meminfo", sizes.get)
    settings = _enforced(None).model_copy(update={"min_available_memory_bytes": None})
    assert jobs.check_gate(settings).code == code


def test_a_configured_status_file_that_is_missing_or_broken_still_waits(tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    assert jobs.check_gate(_enforced(status)).code == "resource.unknown"
    status.write_text("{not json")
    assert jobs.check_gate(_enforced(status)).code == "resource.unknown"


def test_a_stale_status_can_be_waited_for_with_a_longer_bound(tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    status.write_text(json.dumps({"production_busy": False}))
    stale = time.time() - 600
    os.utime(status, (stale, stale))
    assert jobs.check_gate(_enforced(status, resource_status_max_age_seconds=3600)).ok is True
