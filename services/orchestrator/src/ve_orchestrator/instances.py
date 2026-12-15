"""Workflow instance materialization and aggregate status (lifecycle decision, sections 7 and 8).

An instance is pinned to the workflow's active version at creation, together
with the normalized schema version and upgrade-chain fingerprint. Its task and
dependency rows are copied from the version's projection. All functions run
inside the caller's transaction.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, func, insert, select, update

from ve_orchestrator.definitions.authoring import ensure_normalization
from ve_orchestrator.definitions.projection import check_projection, lock_version
from ve_orchestrator.definitions.upgrade import REGISTRY, DefinitionUpgradeError
from ve_orchestrator.errors import NotFoundError, UnavailableError
from ve_orchestrator.instance_inputs import InstanceAsset, resolve
from ve_orchestrator.narration_reuse import reuse_spoken_narrations
from ve_persistence import audit
from ve_persistence.schema import (
    task_artifact,
    task_dependency,
    task_instance,
    workflow_definition,
    workflow_definition_version,
    workflow_instance,
    workflow_version_edge,
    workflow_version_node,
)

TERMINAL = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
# Tasks that are executing or can execute without human action.
PROGRESSING = frozenset(
    {"READY", "DISPATCHED", "CLAIMED", "RUNNING", "RETRY_WAIT", "CANCEL_REQUESTED"}
)


def derive_workflow_state(task_states: Iterable[str], *, cancel_requested: bool = False) -> str:
    """Workflow state from its task states; never set independently.

    - SUCCEEDED: every task succeeded.
    - Cancellation requested: CANCELLED once every task is terminal, else CANCEL_REQUESTED.
    - RUNNING: some task is executing or can execute (including retry backoff).
    - FAILED: nothing can progress and a task failed terminally or is on HOLD.
      The lifecycle decision (section 8) lists HOLD with unrecoverable failure.
    - BLOCKED: nothing can progress and nothing failed or is held: cancelled
      tasks, or tasks waiting on them.
    """
    states = list(task_states)
    if states and all(s == "SUCCEEDED" for s in states):
        return "SUCCEEDED"
    if cancel_requested:
        return "CANCELLED" if all(s in TERMINAL for s in states) else "CANCEL_REQUESTED"
    if any(s in PROGRESSING for s in states):
        return "RUNNING"
    if any(s in ("FAILED", "HOLD") for s in states):
        return "FAILED"
    return "BLOCKED"


def create_instance(
    conn: Connection,
    workflow_key: str,
    *,
    actor: audit.Actor,
    request: Mapping[str, Any] | None = None,
    priority: int = 50,
    assets: Sequence[InstanceAsset] = (),
    storage_provider: str | None = None,
    required_render_capability: str | None = None,
) -> UUID:
    """Create an instance of the workflow's active version with its tasks and dependencies.

    ``request`` records why the instance exists (editorial intake stores the package it came
    from). ``priority`` is the numeric value of a priority level; 50 is NORMAL in the
    execution defaults. ``assets`` are the verified assets that the definition's instance
    inputs select from; a declaration that cannot be filled refuses the instance.
    ``required_render_capability`` constrains the pinned version's render tasks
    for intake paths already bound to a specific bundle profile.
    """
    # Shared row locks: publish, rollback, and projection rebuild take exclusive
    # locks on the same rows, so the version read here cannot change underneath.
    workflow = conn.execute(
        select(workflow_definition)
        .where(workflow_definition.c.key == workflow_key)
        .with_for_update(read=True)
    ).one_or_none()
    if workflow is None:
        raise NotFoundError("Workflow not found", code="workflow.not_found")
    version_id = workflow.active_version_id
    if version_id is None:
        raise UnavailableError(
            "Workflow has no published version", code="workflow.no_active_version"
        )
    lock_version(conn, version_id, exclusive=False)

    status = check_projection(conn, version_id)
    if not status.ok:
        raise UnavailableError(
            "Definition is not available for new instances",
            code="definition.projection_unavailable",
            details={"reason_code": status.reason_code},
        )
    payload = conn.execute(
        select(workflow_definition_version.c.payload).where(
            workflow_definition_version.c.id == version_id
        )
    ).scalar_one()
    try:
        upgraded = REGISTRY.upgrade(payload)
    except DefinitionUpgradeError as exc:
        raise UnavailableError(
            "Definition schema is not supported", code=exc.code, details=exc.details
        ) from None
    if required_render_capability is not None:
        renders = [
            task
            for task in upgraded.payload["tasks"]
            if task["task_class"] == "render" or task["task_type"] == "media.render"
        ]
        if not renders or any(
            task.get("requires", {}).get("capabilities") != [required_render_capability]
            for task in renders
        ):
            raise UnavailableError(
                "Workflow render tasks require a different worker capability",
                code="workflow.render_capability_mismatch",
            )
    ensure_normalization(conn, version_id, upgraded)
    pinned = resolve(conn, upgraded.payload.get("instance_inputs", []), assets, storage_provider)

    instance_id: UUID = conn.execute(
        insert(workflow_instance)
        .values(
            workflow_id=workflow.id,
            definition_version_id=version_id,
            normalized_schema_version=upgraded.target_version,
            chain_fingerprint=upgraded.fingerprint,
            request=dict(request or {}),
            created_by=actor.id,
            priority=priority,
        )
        .returning(workflow_instance.c.id)
    ).scalar_one()

    nodes = conn.execute(
        select(workflow_version_node.c.node_id, workflow_version_node.c.task_class)
        .where(workflow_version_node.c.definition_version_id == version_id)
        .order_by(workflow_version_node.c.node_id)
    ).all()
    edges = conn.execute(
        select(workflow_version_edge).where(
            workflow_version_edge.c.definition_version_id == version_id
        )
    ).all()
    has_predecessor = {e.target_node_id for e in edges}
    task_ids: dict[str, UUID] = {}
    states: list[str] = []
    for node in nodes:
        ready = node.node_id not in has_predecessor
        state = "READY" if ready else "PENDING"
        states.append(state)
        task_ids[node.node_id] = conn.execute(
            insert(task_instance)
            .values(
                workflow_instance_id=instance_id,
                definition_version_id=version_id,
                node_id=node.node_id,
                task_class=node.task_class,
                state=state,
                priority=priority,
                ready_at=func.now() if ready else None,
            )
            .returning(task_instance.c.id)
        ).scalar_one()
    if edges:
        conn.execute(
            insert(task_dependency),
            [
                {
                    "workflow_instance_id": instance_id,
                    "predecessor_task_id": task_ids[e.source_node_id],
                    "successor_task_id": task_ids[e.target_node_id],
                    "edge_id": e.edge_id,
                    "required_artifacts": e.artifact_contracts,
                }
                for e in edges
            ],
        )
    inputs = [
        {
            "task_id": task_ids[t["id"]],
            "role": "input",
            "name": slot["name"],
            "artifact_id": pinned[slot["instance_input"]],
        }
        for t in upgraded.payload["tasks"]
        for slot in t.get("inputs", [])
        if "instance_input" in slot
    ]
    if inputs:
        conn.execute(insert(task_artifact), inputs)
    state = derive_workflow_state(states)
    conn.execute(
        update(workflow_instance).where(workflow_instance.c.id == instance_id).values(state=state)
    )
    audit.record(
        conn,
        actor=actor,
        action="workflow_instance.create",
        entity_type="workflow_instance",
        entity_id=instance_id,
        after={
            "definition_version_id": str(version_id),
            "chain_fingerprint": upgraded.fingerprint,
            "tasks": len(nodes),
            "instance_inputs": {name: str(found) for name, found in pinned.items()},
            "state": state,
        },
    )
    # After the instance row is final: reusing a result moves tasks and refreshes the state.
    reuse_spoken_narrations(conn, upgraded.payload, task_ids, pinned, actor=actor)
    return instance_id
