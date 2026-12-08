"""Reuse of a narration that was already spoken (docs/architecture/narration-lifecycle.md).

Speaking the narration is the one slow, costly step, so it happens once per distinct input.
When an instance is created, a ``media.tts`` task whose script and parameters match an earlier
promoted narration is not run: it takes that artifact as its output and succeeds at once. Anything
that reaches the audio (the script bytes, engine, model, step count) is part of the key, so a
change of narration, voice configuration, or model speaks again, while a change of pictures,
layout, or caption style never does.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from ve_contracts.narration import AUDIO_TYPE, TASK_TYPE, reuse_key
from ve_persistence import audit
from ve_persistence.schema import task_artifact

REASON_REUSED = "tts.reused"

_FIND = text(
    """
    SELECT id FROM artifact
    WHERE artifact_type = :type AND state = 'PROMOTED' AND storage_provider = :provider
      AND provenance ->> 'reuse_key' = :key
    ORDER BY promoted_at DESC NULLS LAST
    LIMIT 1
    """
)
_SHA = text("SELECT sha256, storage_provider FROM artifact WHERE id = :id")


def reuse_spoken_narrations(
    conn: Connection,
    payload: Mapping[str, Any],
    task_ids: Mapping[str, UUID],
    pinned: Mapping[str, UUID],
    *,
    actor: audit.Actor,
) -> list[UUID]:
    """Fill every ``media.tts`` task that has an equal earlier result; return the tasks reused."""
    from ve_orchestrator.execution.states import Event
    from ve_orchestrator.execution.transitions import transition_task

    reused: list[UUID] = []
    for task in payload["tasks"]:
        if task["task_type"] != TASK_TYPE:
            continue
        slots = [s for s in task.get("inputs", []) if "instance_input" in s]
        if len(slots) != 1 or len(task.get("inputs", [])) != 1 or len(task["outputs"]) != 1:
            continue  # not the shape this reuse knows: run it
        script = conn.execute(_SHA, {"id": pinned[slots[0]["instance_input"]]}).one()
        key = reuse_key(script.sha256, task.get("parameters", {}))
        found = conn.execute(
            _FIND, {"type": AUDIO_TYPE, "provider": script.storage_provider, "key": key}
        ).scalar_one_or_none()
        if found is None:
            continue
        task_id = task_ids[task["id"]]
        conn.execute(
            task_artifact.insert().values(
                task_id=task_id, role="output", name=task["outputs"][0]["name"], artifact_id=found
            )
        )
        transition_task(
            conn,
            task_id,
            Event.REUSE,
            actor=actor,
            reason_code=REASON_REUSED,
            detail={"reuse_key": key, "artifact_id": str(found)},
        )
        reused.append(task_id)
    return reused
