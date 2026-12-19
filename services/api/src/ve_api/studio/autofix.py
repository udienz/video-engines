"""Fix what Studio can fix by itself on a held Video, so a hold is not a dead end.

One owner action applies every deterministic repair that has a verified source, then puts the work
back in the queue:

1. the storyboard follows from the scenes (``editorial.derive``);
2. a deliverable without ``deliverable_id`` takes the id its own handoff or scenes already name,
   else the Video id, which is stable and unique;
3. once no document is missing, a package gate hold (such as a bundle the renderer would refuse)
   is cleared and the package task is queued again, because the builder draws scenes without
   pictures from code;
4. then held tasks of the Video go back to the queue with one more attempt.

What is left (a QA decision, an unsourced claim) is returned as ``remaining`` with its hint, so the
owner can use the AI suggestion for it. Nothing is published and no approval is recorded here.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.studio import editorial, ingest, workflow
from ve_api.studio.queue import SUPERSEDED_SQL
from ve_persistence import audit


class Remaining(BaseModel):
    path: str
    label: str
    problem: str
    hint: str


class Outcome(BaseModel):
    video_id: str
    fixed: list[str]
    repackaged: bool
    requeued_tasks: int
    remaining: list[Remaining]


def _with_deliverable_id(body: str, deliverable_id: str) -> str:
    """Add ``deliverable_id`` to the front matter, creating the block when there is none."""
    lines = body.splitlines()
    if lines and lines[0].strip() == "---":
        for index, line in enumerate(lines[1:], start=1):
            if line.strip() == "---":
                lines.insert(index, f"deliverable_id: {deliverable_id}")
                return "\n".join(lines) + "\n"
    return f"---\ndeliverable_id: {deliverable_id}\n---\n\n{body}"


def _deliverable_id(source: editorial.Source, video_id: str) -> str:
    handoff = editorial.front_matter(source.body("handoff.md") or "").get("deliverable_id")
    if handoff:
        return handoff
    try:
        scenes = json.loads(source.body("scenes.json") or "")
    except ValueError:
        scenes = None
    named = scenes.get("deliverable_id") if isinstance(scenes, dict) else None
    return named if isinstance(named, str) and named.strip() else video_id


def _fix_deliverable(conn: Connection, video_id: str, actor: audit.Actor) -> str | None:
    source = editorial.sources(conn, video_id)
    body = source.body("deliverable.md")
    if body is None or not body.strip():
        return None
    if editorial.front_matter(body).get("deliverable_id"):
        return None
    version = ingest.write_document(
        conn,
        video_id,
        "deliverable.md",
        _with_deliverable_id(body, _deliverable_id(source, video_id)),
        actor,
    )
    return "deliverable.md" if version is not None else None


def _repackage(conn: Connection, video: Any, now: datetime) -> bool:
    """Clear a package gate hold and queue the package again. Skipped while one is open."""
    held = conn.execute(
        text(
            "SELECT 1 FROM studio_gate WHERE video_id = :v AND video_revision = :r "
            "AND gate = 'pre_handoff' AND status = 'rejected'"
        ),
        {"v": video.video_id, "r": video.video_revision},
    ).first()
    busy = conn.execute(
        text(
            "SELECT 1 FROM studio_task WHERE video_id = :v AND kind = 'package' "
            "AND status IN ('queued', 'claimed', 'hold')"
        ),
        {"v": video.video_id},
    ).first()
    if held is None or busy is not None or video.editorial_status != "on_hold":
        return False
    conn.execute(
        text(
            "DELETE FROM studio_gate WHERE video_id = :v AND video_revision = :r "
            "AND gate = 'pre_handoff' AND status IN ('rejected', 'pending')"
        ),
        {"v": video.video_id, "r": video.video_revision},
    )
    return workflow.enqueue_package(conn, video.video_id, now) is not None


def _requeue_held(conn: Connection, video_id: str, now: datetime) -> list[Any]:
    """Held, non-superseded tasks of this Video go back to the queue with one more attempt."""
    return list(
        conn.execute(
            text(
                "UPDATE studio_task t SET status = 'queued', hold_reason = NULL, "  # noqa: S608 - static SQL only
                "not_before = NULL, max_attempts = GREATEST(max_attempts, attempts + 1), "
                "updated_at = :n WHERE video_id = :v AND status = 'hold' "
                f"AND NOT {SUPERSEDED_SQL} RETURNING task_id, kind"
            ),
            {"v": video_id, "n": now},
        )
    )


def apply(conn: Connection, video: Any, actor: audit.Actor, now: datetime) -> Outcome:
    """Apply every deterministic repair of one Studio-owned Video in the caller's transaction."""
    video_id = video.video_id
    fixed: list[str] = []
    if (name := _fix_deliverable(conn, video_id, actor)) is not None:
        fixed.append(name)
    fixed += editorial.derive(conn, video_id, actor)
    # Work goes back to the queue only when no document is still missing: a package or a develop
    # task would fail on the same gap again, so those wait for the owner (or the AI suggestion).
    remaining = [
        Remaining(path=item.path, label=item.label, problem=item.problem or "", hint=item.hint)
        for item in editorial.missing(conn, video_id)
    ]
    repackaged = False if remaining else _repackage(conn, video, now)
    requeued = [] if remaining else _requeue_held(conn, video_id, now)
    audit.record(
        conn,
        actor=actor,
        action="studio.autofix.applied",
        entity_type="studio_video",
        entity_id=video_id,
        after={
            "fixed": fixed,
            "repackaged": repackaged,
            "requeued_tasks": [str(row.task_id) for row in requeued],
            "remaining": [item.path for item in remaining],
        },
    )
    return Outcome(
        video_id=video_id,
        fixed=fixed,
        repackaged=repackaged,
        requeued_tasks=len(requeued),
        remaining=remaining,
    )
