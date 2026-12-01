"""Where the inputs of a task come from: predecessor outputs and pinned instance assets."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

# A predecessor supplies a slot only when its edge carries it: two predecessors may both
# produce an output of the same name while the successor reads just one of them.
_INPUTS = text(
    """
    SELECT s.name, a.id, a.artifact_type, a.state, a.sha256, a.storage_provider,
           a.object_key, a.size_bytes
    FROM (
        SELECT ta.name, ta.artifact_id
        FROM task_dependency d
        JOIN task_artifact ta ON ta.task_id = d.predecessor_task_id AND ta.role = 'output'
        WHERE d.successor_task_id = :t
          AND d.required_artifacts @> jsonb_build_array(jsonb_build_object('name', ta.name))
        UNION ALL
        SELECT name, artifact_id FROM task_artifact WHERE task_id = :t AND role = 'input'
    ) AS s
    JOIN artifact a ON a.id = s.artifact_id
    ORDER BY s.name
    """
)


def task_inputs(conn: Connection, task_id: UUID) -> list[Any]:
    """One row per supplied input slot, with the artifact behind it."""
    return list(conn.execute(_INPUTS, {"t": task_id}).all())
