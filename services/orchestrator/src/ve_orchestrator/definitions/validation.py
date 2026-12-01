"""Strict publish-time validation of a workflow definition.

Returns every problem found, each with a stable code and a path such as
``tasks[1].id`` or ``edges[0].to``, so an editor can point at the field.
An empty list means the definition may be published.

The structural contract (``WorkflowDefinitionV2``, the current version) is checked first.
Graph and artifact rules run only on a structurally valid document.
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from ve_contracts.models import ArtifactSlot, InstanceInput, WorkflowDefinitionV2
from ve_orchestrator.definitions.task_types import TASK_TYPES, TaskType


@dataclass(frozen=True)
class GraphLimits:
    """Initial safety limits from the lifecycle decision, section 9."""

    max_tasks: int = 100
    max_edges: int = 500
    max_depth: int = 20


DEFAULT_LIMITS = GraphLimits()


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    path: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


def _path(loc: tuple[int | str, ...]) -> str:
    out = ""
    for part in loc:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out or "$"


def _slot_key(slot: ArtifactSlot) -> tuple[str, str, int]:
    return (slot.name, slot.artifact_type, slot.contract_version)


def validate_definition(
    payload: Mapping[str, Any],
    *,
    limits: GraphLimits = DEFAULT_LIMITS,
    task_types: Mapping[str, TaskType] = TASK_TYPES,
    allow_test_types: bool = False,
) -> list[ValidationIssue]:
    try:
        definition = WorkflowDefinitionV2.model_validate(dict(payload))
    except ValidationError as exc:
        return [
            ValidationIssue("definition.contract_invalid", _path(err["loc"]), err["msg"])
            for err in exc.errors(include_input=False, include_url=False)
        ]

    issues: list[ValidationIssue] = []
    add = issues.append
    tasks, edges = definition.tasks, definition.edges

    if len(tasks) > limits.max_tasks:
        add(
            ValidationIssue(
                "graph.too_many_tasks",
                "tasks",
                f"More than {limits.max_tasks} tasks",
                {"count": len(tasks), "limit": limits.max_tasks},
            )
        )
    if len(edges) > limits.max_edges:
        add(
            ValidationIssue(
                "graph.too_many_edges",
                "edges",
                f"More than {limits.max_edges} edges",
                {"count": len(edges), "limit": limits.max_edges},
            )
        )

    task_index: dict[str, int] = {}
    for i, task in enumerate(tasks):
        if task.id in task_index:
            add(
                ValidationIssue(
                    "graph.duplicate_task_id",
                    f"tasks[{i}].id",
                    f"Task id {task.id!r} is used twice",
                )
            )
        else:
            task_index[task.id] = i
        registered = task_types.get(task.task_type)
        if registered is None:
            add(
                ValidationIssue(
                    "task.unknown_type",
                    f"tasks[{i}].task_type",
                    f"Unknown task type {task.task_type!r}",
                )
            )
        else:
            if registered.test_only and not allow_test_types:
                add(
                    ValidationIssue(
                        "task.test_type_not_allowed",
                        f"tasks[{i}].task_type",
                        f"Task type {task.task_type!r} is for tests only",
                    )
                )
            if registered.task_class != task.task_class:
                add(
                    ValidationIssue(
                        "task.class_mismatch",
                        f"tasks[{i}].task_class",
                        f"Task type {task.task_type!r} has class {registered.task_class!r}",
                    )
                )
        for kind in ("inputs", "outputs"):
            seen: set[str] = set()
            for j, slot in enumerate(getattr(task, kind)):
                if slot.name in seen:
                    add(
                        ValidationIssue(
                            "artifact.duplicate_slot",
                            f"tasks[{i}].{kind}[{j}].name",
                            f"Slot {slot.name!r} is declared twice",
                        )
                    )
                seen.add(slot.name)

    edge_ids: set[str] = set()
    pairs: set[tuple[str, str]] = set()
    graph: dict[str, set[str]] = defaultdict(set)
    supplied: Counter[tuple[str, tuple[str, str, int]]] = Counter()
    for i, edge in enumerate(edges):
        if edge.id in edge_ids:
            add(
                ValidationIssue(
                    "graph.duplicate_edge_id",
                    f"edges[{i}].id",
                    f"Edge id {edge.id!r} is used twice",
                )
            )
        edge_ids.add(edge.id)
        known = True
        for end, node in (("from", edge.source), ("to", edge.target)):
            if node not in task_index:
                add(
                    ValidationIssue(
                        "graph.unknown_node", f"edges[{i}].{end}", f"No task with id {node!r}"
                    )
                )
                known = False
        if edge.source == edge.target:
            add(
                ValidationIssue(
                    "graph.self_loop", f"edges[{i}]", "An edge cannot connect a task to itself"
                )
            )
            continue
        if not known:
            continue
        if (edge.source, edge.target) in pairs:
            add(
                ValidationIssue(
                    "graph.duplicate_dependency",
                    f"edges[{i}]",
                    f"Dependency {edge.source!r} -> {edge.target!r} is declared twice",
                )
            )
        pairs.add((edge.source, edge.target))
        graph[edge.source].add(edge.target)
        source, target = tasks[task_index[edge.source]], tasks[task_index[edge.target]]
        outputs = {_slot_key(s) for s in source.outputs}
        inputs = {_slot_key(s) for s in target.inputs}
        for k, slot in enumerate(edge.artifacts):
            key = _slot_key(slot)
            if key not in outputs:
                add(
                    ValidationIssue(
                        "artifact.not_produced",
                        f"edges[{i}].artifacts[{k}]",
                        f"Task {edge.source!r} has no matching output {slot.name!r}",
                    )
                )
            if key not in inputs:
                add(
                    ValidationIssue(
                        "artifact.not_consumed",
                        f"edges[{i}].artifacts[{k}]",
                        f"Task {edge.target!r} has no matching input {slot.name!r}",
                    )
                )
            supplied[(edge.target, key)] += 1

    declared: dict[str, InstanceInput] = {}
    for i, declaration in enumerate(definition.instance_inputs):
        if declaration.id in declared:
            add(
                ValidationIssue(
                    "graph.duplicate_instance_input_id",
                    f"instance_inputs[{i}].id",
                    f"Instance input id {declaration.id!r} is used twice",
                )
            )
        declared.setdefault(declaration.id, declaration)

    used: set[str] = set()
    for i, task in enumerate(tasks):
        for j, slot in enumerate(task.inputs):
            count = supplied[(task.id, _slot_key(slot))]
            if slot.instance_input is not None:
                count += 1
                used.add(slot.instance_input)
                origin = declared.get(slot.instance_input)
                path = f"tasks[{i}].inputs[{j}].instance_input"
                if origin is None:
                    add(
                        ValidationIssue(
                            "artifact.instance_input_unknown",
                            path,
                            f"No instance input with id {slot.instance_input!r}",
                        )
                    )
                elif (origin.artifact_type, origin.contract_version) != (
                    slot.artifact_type,
                    slot.contract_version,
                ):
                    add(
                        ValidationIssue(
                            "artifact.instance_input_mismatch",
                            path,
                            f"Instance input {origin.id!r} has another type or contract version",
                        )
                    )
            if count == 0:
                add(
                    ValidationIssue(
                        "artifact.input_unsatisfied",
                        f"tasks[{i}].inputs[{j}]",
                        f"Nothing supplies input {slot.name!r}",
                    )
                )
            elif count > 1:
                add(
                    ValidationIssue(
                        "artifact.input_ambiguous",
                        f"tasks[{i}].inputs[{j}]",
                        f"{count} sources supply input {slot.name!r}",
                    )
                )
    for i, declaration in enumerate(definition.instance_inputs):
        if declaration.id not in used:
            add(
                ValidationIssue(
                    "artifact.instance_input_unused",
                    f"instance_inputs[{i}]",
                    f"No task reads instance input {declaration.id!r}",
                )
            )

    depth = _longest_path(list(task_index), graph)
    if depth is None:
        add(ValidationIssue("graph.cycle", "edges", "The dependency graph has a cycle"))
    elif depth > limits.max_depth:
        add(
            ValidationIssue(
                "graph.too_deep",
                "edges",
                f"Dependency depth {depth} exceeds {limits.max_depth}",
                {"depth": depth, "limit": limits.max_depth},
            )
        )
    return issues


def _longest_path(nodes: list[str], graph: Mapping[str, set[str]]) -> int | None:
    """Longest path in edges (Kahn's algorithm), or None when the graph has a cycle."""
    indegree = {n: 0 for n in nodes}
    for targets in graph.values():
        for t in targets:
            indegree[t] += 1
    queue = deque(n for n in nodes if indegree[n] == 0)
    depth = dict.fromkeys(nodes, 0)
    visited = 0
    while queue:
        node = queue.popleft()
        visited += 1
        for nxt in graph.get(node, ()):
            depth[nxt] = max(depth[nxt], depth[node] + 1)
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if visited < len(nodes):
        return None
    return max(depth.values(), default=0)
