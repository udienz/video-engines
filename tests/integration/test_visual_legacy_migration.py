# ruff: noqa: F811  (the imported fixtures are used by name)
"""The legacy runtime migration (JC06): what a skill names, what may be licensed, what is reused.

The runtime is a temporary directory that copies the shape the production one has: a skill folder
whose text names a few models, a CC0 grant beside one kit and none beside another, a glTF that
names a buffer and a texture, and a model no skill mentions. Nothing here touches the real
``/srv`` tree; the same rules are what the real run relies on.
"""

from __future__ import annotations

import json
import struct
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from test_visual_asset_work import Lab, glb, lab, png  # noqa: F401  (pytest fixtures)

from ve_api.visual_assets import legacy
from ve_persistence import audit

pytestmark = pytest.mark.integration

CC0_GRANT = (
    "Furniture Kit (2.0)\n\nLicense: (Creative Commons Zero, CC0)\n"
    "http://creativecommons.org/publicdomain/zero/1.0/\n"
)
CODE_LICENCE = "MIT License\n\nCopyright (c) 2026 Someone\n"


def _kit(root: Path, name: str, licence: str, models: dict[str, bytes]) -> Path:
    directory = root / "skill" / "engine" / "assets" / "props" / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"LICENSE-{name.title()}.txt").write_text(licence)
    for model, body in models.items():
        (directory / model).write_bytes(body)
    return directory


def _gltf(name: str, buffer: bytes, texture: bytes) -> dict[str, bytes]:
    """One triangle, one buffer and one 64 px texture, the shape Poly Haven publishes."""
    document = {
        "asset": {"version": "2.0"},
        "buffers": [{"uri": f"{name}.bin", "byteLength": len(buffer)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(buffer)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        "images": [{"uri": "texture.png"}],
        "textures": [{"source": 0, "sampler": 0}],
        "samplers": [{}],
        "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "material": 0}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
        "scene": 0,
    }
    return {
        f"{name}.gltf": json.dumps(document).encode(),
        f"{name}.bin": buffer,
        "texture.png": texture,
    }


def _triangle(shift: float = 0.0) -> bytes:
    """The smallest model the validator accepts, with distinct bytes per call site."""
    buffer = struct.pack("<9f", shift, 0, 0, 1 + shift, 0, 0, 0, 1, 0)
    document = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(buffer)}],
        "bufferViews": [{"buffer": 0, "byteLength": len(buffer)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
    }
    raw = json.dumps(document).encode()
    raw += b" " * (-len(raw) % 4)
    return (
        struct.pack("<4s4I", b"glTF", 2, 28 + len(raw) + len(buffer), len(raw), 0x4E4F534A)
        + raw
        + struct.pack("<2I", len(buffer), 0x004E4942)
        + buffer
    )


@pytest.fixture
def runtime(tmp_path: Path) -> Path:
    """Two kits, one licensed and one not, a polyhaven tree, a rig and a code LICENSE."""
    root = tmp_path / "runtime"
    skill = root / "skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "# Skill\n\nUses furniture/desk and furniture/chair. The horse is not used.\n"
    )
    (skill / "LICENSE").write_text(CODE_LICENCE)
    _kit(root, "furniture", CC0_GRANT, {"desk.glb": _triangle(), "chair.glb": _triangle(0.5)})
    _kit(root, "unlicensed", CODE_LICENCE, {"lamp.glb": glb()})
    poly = root / "skill" / "engine" / "assets" / "props" / "polyhaven" / "potted_plant_01"
    poly.mkdir(parents=True)
    triangle = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    for name, body in _gltf("potted_plant_01", triangle, png()).items():
        (poly / name).write_bytes(body)
    (skill / "engine" / "assets" / "rigs").mkdir(parents=True)
    (skill / "engine" / "assets" / "rigs" / "Xbot.glb").write_bytes(glb())
    return root


def _scan(runtime: Path) -> legacy.Inventory:
    return legacy.scan(runtime, {"demo-skill": runtime / "skill"})


def _unit(inventory: legacy.Inventory, suffix: str) -> legacy.Unit:
    return next(unit for unit in inventory.units if unit.path.endswith(suffix))


def _migrate(lab: Lab, inventory: legacy.Inventory, approve: bool = False) -> dict[str, Any]:
    return legacy.migrate(
        lab.deps,
        inventory,
        actor=audit.Actor("system", "test"),
        now=datetime.now(UTC),
        approve=approve,
    )


def _states(lab: Lab) -> list[tuple[str, str]]:
    with lab.deps.engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT v.status, s.verification_status FROM visual_asset_version v "
                "JOIN visual_asset_source s ON s.id = v.source_id"
            )
        )
        return [(row.status, row.verification_status) for row in rows]


def test_a_model_a_skill_never_names_is_not_imported(runtime: Path) -> None:
    inventory = _scan(runtime)
    named = {Path(unit.path).name for unit in inventory.selected()}
    assert {"desk.glb", "chair.glb"} <= named
    assert "Xbot.glb" not in named
    skipped = {Path(item["path"]).name: item for item in inventory.as_view()["skipped"]}
    assert skipped["Xbot.glb"]["reason"] == "no skill names this file"


def test_the_code_licence_grants_no_model_rights(runtime: Path) -> None:
    lamp = _unit(_scan(runtime), "lamp.glb")
    assert lamp.licence_id is None
    assert lamp.refusal == "visual.licence_unverified"
    assert lamp.recovery, "a refusal an owner cannot act on is not a refusal"


def test_a_cc0_grant_beside_a_kit_licenses_what_it_ships(runtime: Path) -> None:
    desk = _unit(_scan(runtime), "desk.glb")
    assert desk.licence_id == "CC0-1.0"
    assert desk.licence_source and "LICENSE-Furniture.txt" in desk.licence_source
    assert desk.referenced_by == ("demo-skill",)


def test_a_polyhaven_tree_names_where_the_licence_is_checked(runtime: Path) -> None:
    folder = next(runtime.rglob("potted_plant_01.gltf")).parent
    (folder / "other-model.bin").write_bytes(b"unrelated")
    plant = _unit(_scan(runtime), "potted_plant_01.gltf")
    assert plant.siblings == ("potted_plant_01.bin", "texture.png")
    assert plant.refusal == "visual.licence_unverified"
    assert plant.recovery and "polyhaven.com/a/potted_plant_01" in plant.recovery


def test_a_scan_writes_nothing_and_the_digest_survives_it(runtime: Path) -> None:
    before = sorted(
        (str(p.relative_to(runtime)), p.stat().st_size) for p in runtime.rglob("*") if p.is_file()
    )
    inventory = _scan(runtime)
    after = sorted(
        (str(p.relative_to(runtime)), p.stat().st_size) for p in runtime.rglob("*") if p.is_file()
    )
    assert before == after
    assert legacy.verify_unmodified(inventory) == "unchanged"


def test_a_migration_imports_once_per_content_and_keeps_the_tree(runtime: Path, lab: Lab) -> None:
    inventory = _scan(runtime)
    report = _migrate(lab, inventory)
    imported = [item for item in report["imported"] if item["ok"]]
    assert len(imported) == 2, report
    assert report["identity"] == "unchanged"
    assert len({item["packed_sha256"] for item in imported}) == 2
    for item in imported:
        assert item["skills"] == ["demo-skill"]
        assert item["licence_source"]
    again = _migrate(lab, inventory)
    assert [item["version_id"] for item in again["imported"]] == [
        item["version_id"] for item in imported
    ]
    assert all(item["reused"] for item in again["imported"])
    # A later --approve run never promotes a source an earlier import left unverified.
    _migrate(lab, inventory, approve=True)
    assert _states(lab) == [("draft", "unverified")] * 2


def test_an_approving_migration_leaves_usable_versions(runtime: Path, lab: Lab) -> None:
    inventory = _scan(runtime)
    _migrate(lab, inventory, approve=True)
    _migrate(lab, inventory, approve=True)
    assert _states(lab) == [("approved", "verified")] * 2


def test_identical_bytes_in_two_folders_are_imported_once(runtime: Path) -> None:
    _kit(runtime, "spare", CC0_GRANT, {"desk_copy.glb": glb()})
    (runtime / "skill" / "SKILL.md").write_text("Uses furniture/desk and spare/desk_copy.\n")
    plan = legacy.plan(_scan(runtime))
    digests = [unit.sha256 for unit in plan]
    assert len(digests) == len(set(digests)), "one digest must be imported once"


def test_an_unlicensed_model_never_reaches_the_plan(runtime: Path) -> None:
    (runtime / "skill" / "SKILL.md").write_text("Uses furniture/desk and unlicensed/lamp.\n")
    paths = {unit.path for unit in legacy.plan(_scan(runtime))}
    assert not any(path.endswith("lamp.glb") for path in paths)


def test_the_inventory_reports_the_runtime_and_the_referenced_share(runtime: Path) -> None:
    view = _scan(runtime).as_view()
    total = sum(p.stat().st_size for p in runtime.rglob("*") if p.is_file())
    assert view["runtime_bytes"] == total
    assert 0 < view["referenced_bytes"] < total
    assert view["selected_skills"] == ["demo-skill"]
    assert json.dumps(view, sort_keys=True)
