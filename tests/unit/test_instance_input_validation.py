"""Publish-time rules and the schema upgrade for instance inputs."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from ve_orchestrator.definitions import upgrade as up
from ve_orchestrator.definitions.upgrade import REGISTRY, DefinitionUpgradeError
from ve_orchestrator.definitions.validation import validate_definition

SLOT = {"artifact_type": "media.video", "contract_version": 1}


def definition() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "name": "assets",
        "instance_inputs": [dict(SLOT, id="master", asset={"role": "master"})],
        "tasks": [
            {
                "id": "transcode",
                "task_type": "media.transcode",
                "task_class": "ffmpeg",
                "requires": {"capabilities": ["media.transcode"]},
                "inputs": [dict(SLOT, name="source", instance_input="master")],
            }
        ],
    }


def codes(payload: dict[str, Any]) -> list[tuple[str, str]]:
    return [(i.code, i.path) for i in validate_definition(payload)]


def test_an_input_filled_from_the_instance_needs_no_edge() -> None:
    assert codes(definition()) == []


def test_one_declaration_may_fill_several_slots() -> None:
    payload = definition()
    payload["tasks"].append(dict(copy.deepcopy(payload["tasks"][0]), id="again"))
    assert codes(payload) == []


def test_every_declaration_problem_has_its_own_code() -> None:
    unknown = definition()
    unknown["tasks"][0]["inputs"][0]["instance_input"] = "nothing"
    assert codes(unknown) == [
        ("artifact.instance_input_unknown", "tasks[0].inputs[0].instance_input"),
        ("artifact.instance_input_unused", "instance_inputs[0]"),
    ]
    for change in ({"artifact_type": "media.audio"}, {"contract_version": 2}):
        mismatched = definition()
        mismatched["instance_inputs"][0].update(change)
        assert codes(mismatched) == [
            ("artifact.instance_input_mismatch", "tasks[0].inputs[0].instance_input")
        ]
    twice = definition()
    twice["instance_inputs"].append(dict(twice["instance_inputs"][0]))
    assert codes(twice) == [("graph.duplicate_instance_input_id", "instance_inputs[1].id")]


def test_a_slot_has_exactly_one_source() -> None:
    unsupplied = definition()
    del unsupplied["tasks"][0]["inputs"][0]["instance_input"]
    del unsupplied["instance_inputs"]
    assert codes(unsupplied) == [("artifact.input_unsatisfied", "tasks[0].inputs[0]")]
    doubled = definition()
    producer = {
        "id": "produce",
        "task_type": "media.transcode",
        "task_class": "ffmpeg",
        "requires": {"capabilities": []},
        "outputs": [dict(SLOT, name="source")],
    }
    doubled["tasks"].append(producer)
    doubled["edges"] = [
        {
            "id": "e",
            "from": "produce",
            "to": "transcode",
            "artifacts": [dict(SLOT, name="source")],
        }
    ]
    assert codes(doubled) == [("artifact.input_ambiguous", "tasks[0].inputs[0]")]


def test_version_1_upgrades_without_changing_its_meaning() -> None:
    old = {"schema_version": 1, "name": "demo", "tasks": definition()["tasks"]}
    del old["tasks"][0]["inputs"][0]["instance_input"]
    before = copy.deepcopy(old)
    result = REGISTRY.upgrade(old)
    assert old == before
    assert result.payload == {**before, "schema_version": 2, "instance_inputs": []}
    assert result.steps == ("workflow-definition-1-to-2",)


@pytest.mark.parametrize("where", ["declaration", "slot"])
def test_version_1_may_not_use_instance_inputs(where: str) -> None:
    payload = definition()
    payload["schema_version"] = 1
    if where == "slot":
        del payload["instance_inputs"]
    else:
        del payload["tasks"][0]["inputs"][0]["instance_input"]
    with pytest.raises(DefinitionUpgradeError) as refused:
        REGISTRY.upgrade(payload)
    assert refused.value.code == up.UPGRADE_INVALID
