"""Where a Studio Video stands between the request and publication.

One answer for the Studio list, the Video page, and the overview, derived from recorded rows
only: the editorial task or gate while Studio works, then the engine's production of the latest
package. It names a step, never a percentage, because no worker measures one for these steps.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.intake_status import RENDER_CLASSES
from ve_api.inventory_query import engine_statuses
from ve_api.studio.queue import RUNNER_SERVICE, SUPERSEDED_SQL

Step = Literal["script", "visual", "package", "render", "qc", "publish"]
State = Literal["queued", "working", "waiting_owner", "held", "failed", "rejected"]

OVERVIEW_LIMIT = 20
_STEP_OF_KIND: dict[str, Step] = {
    "discover": "script",
    "develop": "script",
    "revise": "script",
    "translate": "script",
    "scene_visual": "visual",
    "package": "package",
}
_STATE_OF_TASK: dict[str, State] = {
    "queued": "queued",
    "claimed": "working",
    "hold": "held",
    "failed": "failed",
}
_OPEN = "('queued', 'claimed', 'hold')"
_MODELLING = (
    "v.editorial_status = 'in_review' AND g.gate = 'script_review' "
    "AND g.status IN ('auto', 'approved') AND COALESCE(g.report, '{}'::jsonb) ? 'model_wait'"
)


class Progress(BaseModel):
    step: Step
    state: State
    # The worker's phase (``speak``, ``render``...), only while it narrates or renders.
    phase: str | None = None
    # Seconds since this state began, by the server's clock.
    elapsed_seconds: int


class InProgressRow(BaseModel):
    # Null until the first script task has made the Video.
    video_id: str | None
    request_id: UUID | None
    title: str
    progress: Progress
    # The task behind a request without a Video, so the owner can cancel it from the list.
    task_id: UUID | None = None


def _progress(step: Step, state: State, seconds: float, phase: str | None = None) -> Progress:
    return Progress(step=step, state=state, phase=phase, elapsed_seconds=max(0, int(seconds)))


def _since(column: str) -> str:
    return f"EXTRACT(EPOCH FROM now() - {column}) AS seconds"


_TASK_SINCE = _since(
    "CASE WHEN t.status = 'claimed' THEN COALESCE((SELECT max(a.created_at) "
    "FROM studio_task_attempt a WHERE a.task_id = t.task_id), t.updated_at) "
    "ELSE t.updated_at END"
)


def _from_engine(
    status: str, stages: dict[str, str], seconds: float, phase: str | None
) -> Progress | None:
    """The production of an accepted package; ``None`` once nothing is left to wait for."""
    checking = stages["render"] == "done" or stages["qc"] in ("running", "failed", "held")
    step: Step = "qc" if checking else "render"
    match status:
        case "accepted":
            return _progress("render", "queued", seconds)
        case "in_progress":
            return _progress(step, "working", seconds, phase if step == "render" else None)
        case "hold":
            return _progress(step, "held", seconds)
        case "failed" if stages["approval"] == "rejected":
            return _progress("publish", "rejected", seconds)
        case "failed":
            return _progress(step, "failed", seconds)
        case "awaiting_approval":
            return _progress("publish", "waiting_owner", seconds)
        case "done":
            upload = stages["publication"]
            if upload == "published":
                return None
            if upload == "none":
                return _progress("publish", "waiting_owner", seconds)
            return _progress("publish", "failed" if upload == "failed" else "working", seconds)
        case _:
            return None


def read(conn: Connection, video_ids: list[str]) -> dict[str, Progress]:
    """The progress of each of these Videos; a finished or closed Video has none."""
    if not video_ids:
        return {}
    params: dict[str, Any] = {"ids": video_ids}
    videos = conn.execute(
        text(
            "SELECT video_id, editorial_status, video_revision, "  # noqa: S608 - static SQL only
            f"{_since('updated_at')} FROM studio_video "
            "WHERE video_id = ANY(CAST(:ids AS text[])) "
            "AND editorial_status NOT IN ('rejected', 'superseded')"
        ),
        params,
    ).all()
    tasks = {
        row.video_id: row
        for row in conn.execute(
            text(
                "SELECT DISTINCT ON (t.video_id) t.video_id, t.kind, t.status, "  # noqa: S608
                f"{_TASK_SINCE} FROM studio_task t WHERE t.video_id = ANY(CAST(:ids AS text[])) "
                f"AND (t.status IN {_OPEN} OR t.status = 'failed') AND NOT {SUPERSEDED_SQL} "
                "ORDER BY t.video_id, t.status = 'failed', t.created_at DESC"
            ),
            params,
        )
    }
    gates = {
        row.video_id: row
        for row in conn.execute(
            text(
                "SELECT DISTINCT ON (g.video_id) g.video_id, g.gate, "  # noqa: S608
                f"{_since('g.created_at')} FROM studio_gate g JOIN studio_video v "
                "ON v.video_id = g.video_id AND v.video_revision = g.video_revision "
                "WHERE g.video_id = ANY(CAST(:ids AS text[])) AND g.status = 'pending' "
                "ORDER BY g.video_id, g.created_at"
            ),
            params,
        )
    }
    # A passed script whose package waits for models (visuals.hold_for_models).
    modelling = {
        row.video_id: row
        for row in conn.execute(
            text(
                f"SELECT g.video_id, {_since('g.created_at')} FROM studio_gate g "  # noqa: S608
                "JOIN studio_video v ON v.video_id = g.video_id "
                "AND v.video_revision = g.video_revision "
                f"WHERE g.video_id = ANY(CAST(:ids AS text[])) AND {_MODELLING}"
            ),
            params,
        )
    }
    packages = {
        row.video_id: row.wid
        for row in conn.execute(
            text(
                "SELECT DISTINCT ON (p.video_id) p.video_id, r.workflow_instance_id AS wid "
                "FROM video_package p JOIN intake_record r ON r.package_id = p.package_id "
                "AND r.package_revision = p.package_revision "
                "WHERE p.video_id = ANY(CAST(:ids AS text[])) "
                "ORDER BY p.video_id, p.created_at DESC, p.package_revision DESC"
            ),
            params,
        )
    }
    sent = [
        packages[v.video_id]
        for v in videos
        if v.editorial_status == "approved_for_handoff" and v.video_id in packages
    ]
    engines = engine_statuses(conn, sent)
    facts = {
        row.wid: row
        for row in conn.execute(
            text(
                "SELECT workflow_instance_id AS wid, "  # noqa: S608 - static SQL only
                f"{_since('max(greatest(state_changed_at, progress_updated_at))')}, "
                "max(phase) FILTER (WHERE state = 'RUNNING' "
                "AND task_class = ANY(CAST(:classes AS text[]))) AS phase "
                "FROM task_instance WHERE workflow_instance_id = ANY(CAST(:w AS uuid[])) "
                "GROUP BY workflow_instance_id"
            ),
            {"w": sent, "classes": ["tts", *RENDER_CLASSES]},
        )
    }

    found: dict[str, Progress] = {}
    for video in videos:
        vid = video.video_id
        task, gate, wid = tasks.get(vid), gates.get(vid), packages.get(vid)
        item: Progress | None = None
        if task is not None and task.status != "failed":
            item = _progress(_STEP_OF_KIND[task.kind], _STATE_OF_TASK[task.status], task.seconds)
        elif gate is not None:
            step: Step = "script" if gate.gate == "script_review" else "package"
            item = _progress(step, "waiting_owner", gate.seconds)
        elif video.editorial_status == "approved_for_handoff":
            engine = None if wid is None else engines.get(wid)
            if engine is None:
                item = _progress("package", "queued", video.seconds)
            else:
                fact = facts.get(wid)
                item = _from_engine(
                    engine.status,
                    engine.stages,
                    video.seconds if fact is None or fact.seconds is None else fact.seconds,
                    None if fact is None else fact.phase,
                )
        elif task is not None:
            item = _progress(_STEP_OF_KIND[task.kind], "failed", task.seconds)
        elif video.editorial_status == "on_hold":
            item = _progress("package", "held", video.seconds)
        elif vid in modelling:
            item = _progress("visual", "working", modelling[vid].seconds)
        if item is not None:
            found[vid] = item
    return found


# A runner asks for work about once a minute and renews a lease every 30 seconds.
RUNNER_SILENT_SECONDS = 600


class RunnerStatus(BaseModel):
    # Null when no runner has ever asked for work.
    last_seen_at: datetime | None
    silent: bool


def runner_status(conn: Connection) -> RunnerStatus:
    row = conn.execute(
        text(
            "SELECT beat_at, beat_at < now() - make_interval(secs => :s) AS silent "
            "FROM service_heartbeat WHERE service = :name"
        ),
        {"s": RUNNER_SILENT_SECONDS, "name": RUNNER_SERVICE},
    ).one_or_none()
    if row is None:
        return RunnerStatus(last_seen_at=None, silent=True)
    return RunnerStatus(last_seen_at=row.beat_at, silent=row.silent)


def overview(conn: Connection) -> list[InProgressRow]:
    """What Studio still works on, or waits for, before the engine has it as a job."""
    requests = conn.execute(
        text(
            "SELECT r.request_id, left(r.input_text, 120) AS title, t.task_id, t.kind, t.status, "  # noqa: S608
            f"{_TASK_SINCE} FROM studio_task t JOIN studio_request r USING (request_id) "
            "WHERE t.video_id IS NULL AND r.video_id IS NULL "
            f"AND t.status IN {_OPEN} ORDER BY t.created_at DESC LIMIT :limit"
        ),
        {"limit": OVERVIEW_LIMIT},
    ).all()
    rows = [
        InProgressRow(
            video_id=None,
            request_id=r.request_id,
            task_id=r.task_id,
            title=r.title,
            progress=_progress(_STEP_OF_KIND[r.kind], _STATE_OF_TASK[r.status], r.seconds),
        )
        for r in requests
    ]
    videos = conn.execute(
        text(
            "SELECT v.video_id, f.title FROM studio_video v "  # noqa: S608 - static SQL only
            "JOIN studio_family f USING (family_id) WHERE v.owner = 'studio' "
            "AND v.editorial_status NOT IN ('approved_for_handoff', 'rejected', 'superseded') "
            "AND (EXISTS (SELECT 1 FROM studio_task t WHERE t.video_id = v.video_id "
            f"AND t.status IN {_OPEN} AND NOT {SUPERSEDED_SQL}) "
            "OR EXISTS (SELECT 1 FROM studio_gate g WHERE g.video_id = v.video_id "
            "AND g.video_revision = v.video_revision "
            f"AND (g.status = 'pending' OR {_MODELLING}))) "
            "ORDER BY v.updated_at DESC LIMIT :limit"
        ),
        {"limit": OVERVIEW_LIMIT},
    ).all()
    progress = read(conn, [v.video_id for v in videos])
    rows += [
        InProgressRow(
            video_id=v.video_id, request_id=None, title=v.title, progress=progress[v.video_id]
        )
        for v in videos
        if v.video_id in progress
    ]
    return rows[:OVERVIEW_LIMIT]
