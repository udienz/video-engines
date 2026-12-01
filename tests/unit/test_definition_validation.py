from __future__ import annotations

import copy
from typing import Any

from ve_orchestrator.definitions.validation import GraphLimits, validate_definition

SLOT = {"name": "data", "artifact_type": "test.echo", "contract_version": 1}


def task(task_id: str, *, inputs: int = 0, outputs: bool = True) -> dict[str, Any]:
    return {
        "id": task_id,
        "task_type": "test.echo",
        "task_class": "echo",
        "requires": {"capabilities": ["test.echo"]},
        "inputs": [dict(SLOT, name=f"in{n}") for n in range(inputs)],
        "outputs": [dict(SLOT)] if outputs else [],
    }


def wire(edge_id: str, source: str, target: str, slot: str) -> dict[str, Any]:
    """Edge carrying artifact ``slot``: an output of ``source`` and an input of ``target``."""
    return {"id": edge_id, "from": source, "to": target, "artifacts": [dict(SLOT, name=slot)]}


def make_valid() -> dict[str, Any]:
    """Diamond: a -> b, a -> c, b -> d, c -> d (parallel branches and a join)."""
    a, b, c, d = task("a"), task("b", inputs=1), task("c", inputs=1), task("d", inputs=2)
    a["outputs"] = [dict(SLOT, name="in0")]
    b["outputs"] = [dict(SLOT, name="in0")]
    c["outputs"] = [dict(SLOT, name="in1")]
    return {
        "schema_version": 1,
        "name": "diamond",
        "tasks": [a, b, c, d],
        "edges": [
            wire("a-b", "a", "b", "in0"),
            wire("a-c", "a", "c", "in0"),
            wire("b-d", "b", "d", "in0"),
            wire("c-d", "c", "d", "in1"),
        ],
    }


def codes(payload: dict[str, Any], **kwargs: Any) -> list[str]:
    kwargs.setdefault("allow_test_types", True)
    return [issue.code for issue in validate_definition(payload, **kwargs)]


def issues_by_code(payload: dict[str, Any], **kwargs: Any) -> dict[str, list[str]]:
    kwargs.setdefault("allow_test_types", True)
    out: dict[str, list[str]] = {}
    for issue in validate_definition(payload, **kwargs):
        out.setdefault(issue.code, []).append(issue.path)
    return out


def test_valid_diamond_passes() -> None:
    assert codes(make_valid()) == []


def test_contract_errors_carry_field_paths() -> None:
    d = make_valid()
    d["tasks"][1]["id"] = "Bad Id"
    del d["edges"][0]["to"]
    found = issues_by_code(d)
    assert set(found) == {"definition.contract_invalid"}
    assert "tasks[1].id" in found["definition.contract_invalid"]
    assert "edges[0].to" in found["definition.contract_invalid"]


def test_duplicate_ids() -> None:
    d = make_valid()
    d["tasks"][2]["id"] = "b"
    d["edges"][1]["id"] = "a-b"
    found = issues_by_code(d)
    assert found["graph.duplicate_task_id"] == ["tasks[2].id"]
    assert found["graph.duplicate_edge_id"] == ["edges[1].id"]


def test_dangling_edge_and_self_loop() -> None:
    d = make_valid()
    d["edges"].append({"id": "x", "from": "a", "to": "ghost"})
    d["edges"].append({"id": "loop", "from": "b", "to": "b"})
    found = issues_by_code(d)
    assert found["graph.unknown_node"] == ["edges[4].to"]
    assert found["graph.self_loop"] == ["edges[5]"]


def test_duplicate_dependency() -> None:
    d = make_valid()
    d["edges"].append({"id": "a-b-again", "from": "a", "to": "b"})
    assert issues_by_code(d)["graph.duplicate_dependency"] == ["edges[4]"]


def test_cycle_is_rejected() -> None:
    d = make_valid()
    d["edges"].append({"id": "d-a", "from": "d", "to": "a"})
    assert "graph.cycle" in codes(d)


def test_graph_limits_are_configurable() -> None:
    d = make_valid()
    assert codes(d, limits=GraphLimits(max_tasks=3, max_edges=3, max_depth=1)) == [
        "graph.too_many_tasks",
        "graph.too_many_edges",
        "graph.too_deep",
    ]
    assert codes(d, limits=GraphLimits(max_depth=2)) == []


def test_depth_counts_edges_on_the_longest_path() -> None:
    chain = {
        "schema_version": 1,
        "name": "chain",
        "tasks": [task("t0")] + [task(f"t{i}", inputs=0) for i in range(1, 22)],
        "edges": [{"id": f"e{i}", "from": f"t{i}", "to": f"t{i + 1}"} for i in range(21)],
    }
    assert codes(chain) == ["graph.too_deep"]
    chain["tasks"] = chain["tasks"][:21]
    chain["edges"] = chain["edges"][:20]
    assert codes(chain) == []


def test_unknown_type_class_mismatch_and_test_only_type() -> None:
    d = make_valid()
    d["tasks"][0]["task_type"] = "render.remotion"
    d["tasks"][1]["task_class"] = "render"
    found = issues_by_code(d)
    assert found["task.unknown_type"] == ["tasks[0].task_type"]
    assert found["task.class_mismatch"] == ["tasks[1].task_class"]
    assert "task.test_type_not_allowed" in codes(make_valid(), allow_test_types=False)


def test_artifact_wiring_rules() -> None:
    d = make_valid()
    d["edges"][0]["artifacts"] = [dict(SLOT, name="missing")]  # neither produced nor consumed
    d["tasks"][3]["inputs"].append(dict(SLOT, name="in0"))  # duplicate slot on d
    d["tasks"][2]["outputs"].append(dict(SLOT, name="in0"))
    d["edges"][3]["artifacts"].append(dict(SLOT, name="in0"))  # c also feeds d.in0
    found = issues_by_code(d)
    assert found["artifact.not_produced"] == ["edges[0].artifacts[0]"]
    assert found["artifact.not_consumed"] == ["edges[0].artifacts[0]"]
    assert found["artifact.input_unsatisfied"] == ["tasks[1].inputs[0]"]
    assert found["artifact.duplicate_slot"] == ["tasks[3].inputs[2].name"]
    assert found["artifact.input_ambiguous"] == ["tasks[3].inputs[0]", "tasks[3].inputs[2]"]


def test_version_mismatch_is_not_a_match() -> None:
    d = make_valid()
    d["edges"][0]["artifacts"][0]["contract_version"] = 2
    found = issues_by_code(d)
    assert found["artifact.not_produced"] == ["edges[0].artifacts[0]"]
    assert found["artifact.input_unsatisfied"] == ["tasks[1].inputs[0]"]


def test_input_is_not_mutated() -> None:
    d = make_valid()
    before = copy.deepcopy(d)
    validate_definition(d, allow_test_types=True)
    assert d == before
