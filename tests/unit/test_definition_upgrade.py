from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from ve_contracts.canonical import sha256_hex
from ve_orchestrator.definitions import upgrade as up
from ve_orchestrator.definitions.upgrade import (
    REGISTRY,
    DefinitionUpgradeError,
    UpgradeRegistry,
    UpgradeStep,
)

FIXTURES = (
    Path(__file__).resolve().parents[1] / "contract" / "fixtures" / "workflow-definition" / "valid"
)


# Synthetic schema history used only by these tests:
#   v1 -> v2 adds an empty "labels" list; v2 -> v3 renames "description" to "summary".
def v1_to_v2(payload: dict[str, Any]) -> dict[str, Any]:
    payload["labels"] = []
    payload["schema_version"] = 2
    return payload


def v2_to_v3(payload: dict[str, Any]) -> dict[str, Any]:
    if "description" in payload:
        payload["summary"] = payload.pop("description")
    payload["schema_version"] = 3
    return payload


def validate_v3(payload: dict[str, Any]) -> None:
    if payload.get("schema_version") != 3 or "labels" not in payload or "description" in payload:
        raise ValueError("not a v3 definition")


STEPS = [UpgradeStep("demo-1-to-2", 1, v1_to_v2), UpgradeStep("demo-2-to-3", 2, v2_to_v3)]


def registry(steps: list[UpgradeStep] = STEPS, current: int = 3) -> UpgradeRegistry:
    return UpgradeRegistry(steps, current=current, validate=validate_v3)


V1 = {"schema_version": 1, "name": "demo", "description": "x", "tasks": []}
V3_EXPECTED = {"schema_version": 3, "name": "demo", "summary": "x", "tasks": [], "labels": []}


def test_full_chain_from_oldest_supported_version() -> None:
    result = registry().upgrade(V1)
    assert result.payload == V3_EXPECTED
    assert result.steps == ("demo-1-to-2", "demo-2-to-3")
    assert (result.source_version, result.target_version) == (1, 3)
    assert result.source_sha256 == sha256_hex(V1)
    assert result.normalized_sha256 == sha256_hex(V3_EXPECTED)


def test_every_supported_version_reaches_the_same_result() -> None:
    v2 = v1_to_v2(copy.deepcopy(V1))
    assert registry().upgrade(v2).payload == V3_EXPECTED
    assert registry().upgrade(V3_EXPECTED).payload == V3_EXPECTED


def test_upgrade_is_deterministic_and_idempotent() -> None:
    first = registry().upgrade(V1)
    second = registry().upgrade(V1)
    assert first == second
    again = registry().upgrade(first.payload)
    assert again.payload == first.payload
    assert again.steps == ()
    assert again.normalized_sha256 == first.normalized_sha256


def test_original_payload_is_never_mutated() -> None:
    original = copy.deepcopy(V1)
    registry().upgrade(V1)
    assert original == V1


def test_versions_outside_the_window_are_rejected() -> None:
    reg = registry(
        [UpgradeStep("demo-2-to-3", 2, v2_to_v3), UpgradeStep("demo-3-to-4", 3, v2_to_v3)],
        current=4,
    )
    assert reg.oldest_supported == 2
    with pytest.raises(DefinitionUpgradeError) as too_old:
        reg.upgrade(V1)
    assert too_old.value.code == up.SCHEMA_UNSUPPORTED
    with pytest.raises(DefinitionUpgradeError) as too_new:
        registry().upgrade({"schema_version": 4})
    assert too_new.value.code == up.SCHEMA_UNSUPPORTED


@pytest.mark.parametrize("payload", [{}, {"schema_version": "1"}, {"schema_version": True}])
def test_missing_or_non_integer_schema_version(payload: dict[str, Any]) -> None:
    with pytest.raises(DefinitionUpgradeError) as caught:
        registry().upgrade(payload)
    assert caught.value.code == up.SCHEMA_VERSION_MISSING


def test_gap_in_the_chain_is_a_structured_error() -> None:
    gappy = registry([STEPS[1]])
    assert gappy.missing_steps() == [1]
    with pytest.raises(DefinitionUpgradeError) as caught:
        gappy.upgrade(V1)
    assert caught.value.code == up.UPGRADE_STEP_MISSING
    assert caught.value.details == {"from_version": 1}


def test_step_that_lands_on_the_wrong_version_is_rejected() -> None:
    def broken(payload: dict[str, Any]) -> dict[str, Any]:
        return payload

    with pytest.raises(DefinitionUpgradeError) as caught:
        registry([UpgradeStep("broken", 1, broken), STEPS[1]]).upgrade(V1)
    assert caught.value.code == up.UPGRADE_INVALID


def test_result_failing_the_current_contract_is_rejected() -> None:
    with pytest.raises(DefinitionUpgradeError) as caught:
        registry().upgrade({"schema_version": 3, "name": "demo"})
    assert caught.value.code == up.UPGRADE_INVALID


def test_fingerprint_tracks_step_code() -> None:
    def other_v1_to_v2(payload: dict[str, Any]) -> dict[str, Any]:
        payload["labels"] = ["changed"]
        payload["schema_version"] = 2
        return payload

    changed = registry([UpgradeStep("demo-1-to-2", 1, other_v1_to_v2), STEPS[1]])
    assert changed.chain_for(1)[0].checksum != STEPS[0].checksum
    assert up.chain_fingerprint(changed.chain_for(1)) != up.chain_fingerprint(
        registry().chain_for(1)
    )


def test_registry_rejects_ambiguous_or_overreaching_steps() -> None:
    with pytest.raises(ValueError, match="two upgrade steps"):
        registry([STEPS[0], UpgradeStep("dup", 1, v1_to_v2)])
    with pytest.raises(ValueError, match="past the current version"):
        registry([STEPS[0]], current=1)


def test_production_registry_covers_its_window() -> None:
    assert REGISTRY.current == up.CURRENT_SCHEMA_VERSION
    assert REGISTRY.missing_steps() == []


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("*.json")), ids=lambda p: p.stem)
def test_production_registry_upgrades_version_1_fixtures(path: Path) -> None:
    payload = json.loads(path.read_text())
    result = REGISTRY.upgrade(payload)
    assert result.payload == {**payload, "schema_version": 2, "instance_inputs": []}
    assert result.steps == ("workflow-definition-1-to-2",)
    assert len(result.fingerprint) == 64


@pytest.mark.parametrize(
    "path", sorted((FIXTURES.parent / "v2" / "valid").glob("*.json")), ids=lambda p: p.stem
)
def test_production_registry_accepts_current_fixtures(path: Path) -> None:
    payload = json.loads(path.read_text())
    result = REGISTRY.upgrade(payload)
    assert result.payload == payload
    assert result.steps == ()
