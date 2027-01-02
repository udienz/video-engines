"""The owner's operational views and actions: instances, tasks, workers, artifacts, audit,
QC review, approval, and publishing handoff.

Every route needs the owner session, writes also need Origin and CSRF (``CurrentOwner``).
Reads are bounded pages. Actions call the service layer, which enforces the state rules and
writes the audit events; this module decides nothing on its own.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from ve_api import sorting
from ve_api.owner_auth import CurrentOwner
from ve_api.sorting import SortOrder
from ve_api.studio.visuals import BorrowedPictures
from ve_artifacts import StorageError
from ve_orchestrator import (
    app_settings,
    artifacts,
    destinations,
    footage_credits,
    protection,
    protection_rules,
    publication,
    publish_metadata,
    publishing,
    supersession,
    video_finality,
)
from ve_orchestrator.errors import NotFoundError
from ve_orchestrator.execution import control
from ve_orchestrator.execution.states import TERMINAL, State
from ve_persistence.schema import TASK_STATES, WORKFLOW_INSTANCE_STATES

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/owner", tags=["owner-operations"])

MAX_PAGE = 100
MAX_WORKERS = 500
PageSize = Annotated[int, Query(ge=1, le=MAX_PAGE)]
InstanceState = Literal[WORKFLOW_INSTANCE_STATES]  # type: ignore[valid-type]
TaskState = Literal[TASK_STATES]  # type: ignore[valid-type]
Destination = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]
# Types a browser may show in place. Everything else downloads: the stored media type comes
# from a worker or a submitter, and must never make the browser run a document here.
INLINE_TYPES = frozenset(
    {"video/mp4", "video/webm", "audio/mpeg", "audio/mp4", "audio/wav", "image/png", "image/jpeg"}
)


# --- responses -------------------------------------------------------------------------------


class Workflow(BaseModel):
    id: UUID
    key: str
    display_name: str
    active_version_id: UUID | None
    active_version_number: int | None
    draft_revision: int | None


class CurrentTask(BaseModel):
    """The task that says where a production stands: a held one first, then a running one."""

    id: UUID
    node_id: str
    task_type: str
    state: str
    state_reason_code: str | None
    phase: str | None
    progress_percent: float | None


class InstanceSummary(BaseModel):
    id: UUID
    workflow_key: str
    workflow_name: str
    title: str
    updated_at: datetime
    width: int | None
    height: int | None
    awaiting_review: bool
    # True when a later accepted package revision of the same Video is the active one.
    superseded: bool = False
    current_task: CurrentTask | None
    state: str
    state_reason_code: str | None
    priority: int
    created_at: datetime
    completed_at: datetime | None
    package_id: str | None
    package_revision: str | None
    task_counts: dict[str, int]


class InstancePage(BaseModel):
    items: list[InstanceSummary]
    next: UUID | None


class Task(BaseModel):
    id: UUID
    workflow_instance_id: UUID
    workflow_key: str
    node_id: str
    task_type: str
    task_class: str
    state: str
    state_reason_code: str | None
    state_changed_at: datetime
    phase: str | None
    progress_percent: float | None
    progress_updated_at: datetime | None
    last_heartbeat_at: datetime | None
    depends_on: list[str]
    actions: list[Literal["retry", "cancel"]]
    destination_blocker: destinations.Blocker | None = None


class TaskPage(BaseModel):
    items: list[Task]
    next: UUID | None
    server_time: datetime


class InstanceDetail(BaseModel):
    instance: InstanceSummary
    version_number: int
    tasks: list[Task]
    can_cancel: bool
    server_time: datetime


class Attempt(BaseModel):
    attempt_number: int
    state: str
    worker_name: str | None
    node_name: str | None
    claimed_at: datetime | None
    started_at: datetime | None
    last_heartbeat_at: datetime | None
    lease_expires_at: datetime | None
    deadline_at: datetime | None
    finished_at: datetime | None
    failure_class: str | None
    failure_reason_code: str | None


class Artifact(BaseModel):
    id: UUID
    artifact_type: str
    media_type: str | None
    state: str
    size_bytes: int | None
    sha256: str | None
    created_at: datetime
    produced_by_task_id: UUID | None


class NamedArtifact(BaseModel):
    name: str
    artifact: Artifact


class TaskDetail(BaseModel):
    task: Task
    attempts: list[Attempt]
    inputs: list[NamedArtifact]
    outputs: list[NamedArtifact]
    server_time: datetime


class ArtifactPage(BaseModel):
    items: list[Artifact]
    next: UUID | None


class Capability(BaseModel):
    capability: str
    status: str


class Worker(BaseModel):
    id: UUID
    name: str
    node_name: str
    state: str
    online: bool
    cpu_cores_total: float | None
    cpu_cores_free: float | None
    memory_mb_total: float | None
    memory_mb_free: float | None
    max_concurrency: int
    active_attempts: int
    last_heartbeat_at: datetime | None
    telemetry_at: datetime | None
    capabilities: list[Capability]


class WorkerList(BaseModel):
    items: list[Worker]
    server_time: datetime


class AuditEvent(BaseModel):
    id: int
    occurred_at: datetime
    actor_type: str
    actor_id: str
    action: str
    entity_type: str
    entity_id: str
    reason_code: str | None
    reason: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    # The production the event belongs to, when it belongs to one.
    workflow_instance_id: UUID | None
    package_id: str | None
    title: str | None
    node_id: str | None
    # Server-derived subject and actor names. The UI never builds a route from an audit payload.
    subject_label: str | None = None
    subject_href: str | None = None
    actor_name: str | None = None


class AuditPage(BaseModel):
    items: list[AuditEvent]
    next: int | None


class QcResult(BaseModel):
    id: int
    checker: str
    checker_version: str
    verdict: str
    findings: list[dict[str, Any]]
    report_artifact_id: UUID
    created_at: datetime


class Decision(BaseModel):
    id: int
    destination: str
    decision: str
    qc_override: bool
    decided_by: str
    reason: str | None
    created_at: datetime


class Publication(BaseModel):
    id: UUID
    destination: str
    approval_id: int
    created_by: str
    created_at: datetime
    # How far the upload got: None while no adapter has picked the handoff up.
    upload_state: (
        Literal["UPLOADING", "PROCESSING", "RETRY_WAIT", "PUBLISHED", "FAILED", "UNCERTAIN"] | None
    ) = None
    remote_url: str | None = None
    error_code: str | None = None
    publish_at: datetime | None = None
    thumbnail_state: Literal["PENDING", "SET", "FAILED"] | None = None
    thumbnail_error: str | None = None
    playlist_state: Literal["PENDING", "ADDED", "FAILED"] | None = None
    playlist_error: str | None = None


class FootageCredit(BaseModel):
    provider: str
    author: str
    license: str
    source_url: str


class ProtectionStatus(BaseModel):
    """The logo and fingerprint step of one output; only ``protected`` can be published."""

    state: Literal["protected", "running", "failed", "pending", "waiting_logo"]
    source_artifact_id: UUID
    logo_version: int | None = None


class Review(BaseModel):
    artifact: Artifact
    workflow_instance_id: UUID
    workflow_key: str
    package_id: str | None
    package_revision: str | None
    brand_id: str | None
    # The Studio Video this output belongs to, when Studio owns it; its page has the Terbit tab.
    studio_video_id: str | None = None
    # That Video's editorial status; a rejected or superseded one no longer needs the owner.
    studio_video_status: str | None = None
    # Scenes of a Studio Video that show the picture of another scene.
    borrowed_pictures: BorrowedPictures | None = None
    # What the editorial handoff says about publishing, for the owner to read and edit.
    publish_metadata: dict[str, Any]
    has_thumbnail: bool
    # Stock pictures in the bundle, from the engine's own provenance; empty without any.
    credits: list[FootageCredit] = []
    credits_error: str | None = None
    title: str
    width: int | None
    height: int | None
    duration_seconds: float | None
    # Absent when protection does not apply (turned off, or published before it existed).
    protection: ProtectionStatus | None = None
    qc_passed: bool
    qc: list[QcResult]
    decisions: list[Decision]
    publications: list[Publication]


class ReviewPage(BaseModel):
    items: list[Review]
    next: UUID | None


class Summary(BaseModel):
    active_productions: int
    awaiting_review: int
    held_tasks: int
    workers_online: int
    workers_total: int
    storage_ready: bool
    orchestrator_active: bool
    orchestrator_last_pass: datetime | None
    server_time: datetime


class OwnerSettings(BaseModel):
    """The effective settings an operator can check. Some are managed in the dashboard."""

    intake_workflow_key: str | None
    storage_provider: str
    max_artifact_bytes: int
    session_seconds: int
    heartbeat_interval_seconds: float
    lease_seconds: float
    max_executions: int
    timeouts_seconds: dict[str, int]


# --- requests --------------------------------------------------------------------------------


class ReasonRequired(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class ReasonOptional(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


class ApprovalRequest(BaseModel):
    artifact_id: UUID
    destination: Destination
    decision: Literal["APPROVED", "REJECTED"]
    qc_override: bool = False
    reason: str | None = Field(default=None, max_length=2000)


class PublishOverrides(BaseModel):
    """What the owner edited at handoff. A field left out is not changed."""

    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    tags: list[str] | None = None
    # language and audio_language are not here: they are fixed at intake (DM12).
    license: Literal["standard", "creative_commons"] | None = None
    embeddable: bool | None = None
    public_stats_viewable: bool | None = None
    contains_synthetic_media: bool | None = None
    category_id: str | None = None
    playlist_id: str | None = None
    notify_subscribers: bool | None = None
    thumbnail: bool | None = None
    # Instagram: the frame of the cover, in milliseconds from the start.
    thumb_offset_ms: int | None = None


class PublicationRequest(BaseModel):
    artifact_id: UUID
    destination: Destination
    overrides: PublishOverrides | None = None
    # When the platform should publish; with a time zone. Left out: publish as soon as uploaded.
    publish_at: AwareDatetime | None = None
    # One action from a passed QC: record the owner's approval in the same transaction.
    approve: bool = False
    reason: str | None = Field(default=None, max_length=20000)


class UploadRetry(ReasonOptional):
    # A new time, for an upload whose time has passed.
    publish_at: AwareDatetime | None = None


class UploadResolution(ReasonOptional):
    """What the owner found on the channel for an uncertain upload."""

    uploaded: bool
    # The platform's ID of the video found, when ``uploaded``.
    remote_id: str | None = Field(
        default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$"
    )


class TaskStateReply(BaseModel):
    state: str


class ApprovalReply(BaseModel):
    approval_id: int


class PublicationReply(BaseModel):
    publication_id: UUID
    approval_id: int
    created: bool


# --- queries ---------------------------------------------------------------------------------


def _rows(conn: Connection, sql: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(text(sql), params).mappings()]


def _page(rows: list[dict[str, Any]], limit: int, key: str = "id") -> tuple[list[Any], Any]:
    """Queries ask for one row more than the page, which says whether another page exists."""
    items = rows[:limit]
    return items, items[-1][key] if len(rows) > limit else None


def _now(conn: Connection) -> datetime:
    value: datetime = conn.execute(text("SELECT now()")).scalar_one()
    return value


# A protection run belongs to the production of its master: it is not listed as one of its own.
_PRODUCTION = (
    "NOT EXISTS (SELECT 1 FROM media_protection mr WHERE mr.protection_instance_id = i.id)"
)
# A finished production still waits for the owner while a checked output has neither been
# handed off nor rejected.
# Only an output of the production itself can be approved.
_AWAITING = f"""(i.state = 'SUCCEEDED' AND {_PRODUCTION} AND EXISTS (
    SELECT 1 FROM qc_result q
    JOIN task_instance qt ON qt.id = q.task_id
    JOIN artifact qx ON qx.id = q.subject_artifact_id
    JOIN task_attempt qa ON qa.id = qx.produced_by_attempt_id
    JOIN task_instance made ON made.id = qa.task_id AND made.workflow_instance_id = i.id
    WHERE qt.workflow_instance_id = i.id
      AND NOT EXISTS (SELECT 1 FROM studio_video sv WHERE sv.video_id = r.package_id
                      AND sv.owner = 'studio'
                      AND sv.editorial_status IN ('rejected', 'superseded'))
      AND NOT EXISTS (SELECT 1 FROM publication p
                      WHERE p.artifact_id IN {protection_rules.copies("q.subject_artifact_id")})
      AND coalesce((SELECT ap.decision FROM approval ap
                    WHERE ap.artifact_id IN {protection_rules.copies("q.subject_artifact_id")}
                    ORDER BY ap.id DESC LIMIT 1), '') <> 'REJECTED'))"""  # noqa: S608
# A later accepted package revision of the same Video wins; its earlier productions stay in the
# history but are not active, not reviewed, and never published (ve_orchestrator.supersession).
_STALE = supersession.stale_sql("i", "r")
_AWAITING_CURRENT = f"({_AWAITING} AND NOT {_STALE})"
# BLOCKED means nothing can run because tasks were cancelled; it is not running production.
# It stays in the full Jobs list, where a cancelled task can be restarted.
_ACTIVE = (
    f"({_PRODUCTION} AND NOT {_STALE} "
    f"AND (i.state NOT IN ('SUCCEEDED', 'CANCELLED', 'BLOCKED') OR {_AWAITING}))"
)
# The title a person recognizes: the editorial one, else the workflow's name.
_TITLE = "coalesce(r.package ->> 'title', w.display_name)"

_INSTANCES = f"""
SELECT i.id, w.key AS workflow_key, w.display_name AS workflow_name, {_TITLE} AS title,
       i.state, i.state_reason_code, i.priority, i.created_at, i.completed_at,
       r.package_id, r.package_revision, v.version_number,
       {_AWAITING_CURRENT} AS awaiting_review,
       {_STALE} AS superseded,
       (SELECT greatest(i.updated_at, max(greatest(state_changed_at, progress_updated_at)))
        FROM task_instance WHERE workflow_instance_id = i.id) AS updated_at,
       (SELECT coalesce(jsonb_object_agg(c.state, c.n), '{{{{}}}}'::jsonb)
        FROM (SELECT state, count(*) AS n FROM task_instance
              WHERE workflow_instance_id = i.id GROUP BY state) c) AS task_counts,
       size.width, size.height, current.task AS current_task
FROM workflow_instance i
JOIN workflow_definition w ON w.id = i.workflow_id
JOIN workflow_definition_version v ON v.id = i.definition_version_id
LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
-- The output size the definition asks for, when it asks for one.
LEFT JOIN LATERAL (
    SELECT (n.spec -> 'parameters' ->> 'width')::int AS width,
           (n.spec -> 'parameters' ->> 'height')::int AS height
    FROM workflow_version_node n
    WHERE n.definition_version_id = i.definition_version_id
      AND jsonb_typeof(n.spec -> 'parameters' -> 'width') = 'number'
      AND jsonb_typeof(n.spec -> 'parameters' -> 'height') = 'number'
    ORDER BY (n.task_type = 'media.qc'), n.node_id LIMIT 1
) size ON true
LEFT JOIN LATERAL (
    SELECT jsonb_build_object(
        'id', t.id, 'node_id', t.node_id, 'task_type', n.task_type, 'state', t.state,
        'state_reason_code', t.state_reason_code, 'phase', t.phase,
        'progress_percent', t.progress_percent) AS task
    FROM task_instance t
    JOIN workflow_version_node n
      ON n.definition_version_id = t.definition_version_id AND n.node_id = t.node_id
    WHERE t.workflow_instance_id = i.id
    ORDER BY array_position(ARRAY['HOLD', 'FAILED', 'RUNNING', 'CANCEL_REQUESTED', 'CLAIMED',
        'DISPATCHED', 'RETRY_WAIT', 'READY', 'PENDING', 'SUCCEEDED', 'CANCELLED'], t.state),
        t.state_changed_at DESC, t.node_id
    LIMIT 1
) current ON true
WHERE w.owner_subject = :owner AND {{where}}
{{tail}}
"""  # noqa: S608  only fixed fragments are interpolated

_TASKS = """
SELECT t.id, t.workflow_instance_id, w.key AS workflow_key, t.node_id, n.task_type,
       t.task_class, t.state, t.state_reason_code, t.state_changed_at, t.phase,
       i.state AS workflow_state,
       EXISTS (SELECT 1 FROM task_dependency d WHERE d.successor_task_id = t.id
               AND d.satisfied_at IS NULL) AS waiting,
       t.progress_percent, t.progress_updated_at, a.last_heartbeat_at,
       coalesce((SELECT jsonb_agg(p.node_id ORDER BY p.node_id)
                 FROM task_dependency d JOIN task_instance p ON p.id = d.predecessor_task_id
                 WHERE d.successor_task_id = t.id), '[]'::jsonb) AS depends_on
FROM task_instance t
JOIN workflow_instance i ON i.id = t.workflow_instance_id
JOIN workflow_definition w ON w.id = i.workflow_id
JOIN workflow_version_node n
  ON n.definition_version_id = t.definition_version_id AND n.node_id = t.node_id
LEFT JOIN task_attempt a ON a.id = t.current_attempt_id
WHERE w.owner_subject = :owner AND {where}
ORDER BY {order}
LIMIT :limit
"""

_ARTIFACT_COLUMNS = (
    "x.id, x.artifact_type, x.media_type, x.state, x.size_bytes, x.sha256, x.created_at, "
    "(SELECT task_id FROM task_attempt WHERE id = x.produced_by_attempt_id) "
    "AS produced_by_task_id"
)


def _actions(row: dict[str, Any]) -> list[Literal["retry", "cancel"]]:
    state = row["state"]
    if control.can_restart(state, row["state_reason_code"], row["workflow_state"], row["waiting"]):
        return ["retry"]
    actions: list[Literal["retry", "cancel"]] = ["retry"] if state == State.HOLD else []
    if State(state) not in TERMINAL and state != State.CANCEL_REQUESTED:
        actions.append("cancel")
    return actions


def _tasks(conn: Connection, rows: list[dict[str, Any]]) -> list[Task]:
    blockers: dict[UUID, destinations.Blocker | None] = {}
    tasks = []
    for row in rows:
        task = Task(**row, actions=_actions(row))
        if "retry" in task.actions:
            instance = task.workflow_instance_id
            if instance not in blockers:
                blockers[instance] = destinations.blocker(conn, instance)
            # Shown, not enforced: rendering and checking a Video need no publishing destination.
            # Approval and publishing check it again (``destinations.require_ready``).
            task.destination_blocker = blockers[instance]
        tasks.append(task)
    return tasks


def _one_task(conn: Connection, task_id: UUID, owner: str) -> Task:
    rows = _rows(
        conn, _TASKS.format(where="t.id = :id", order="t.id"), owner=owner, id=task_id, limit=1
    )
    if not rows:
        raise NotFoundError("Task not found", code="task.not_found")
    return _tasks(conn, rows)[0]


def _one_instance(conn: Connection, instance_id: UUID, owner: str) -> dict[str, Any]:
    rows = _rows(
        conn,
        _INSTANCES.format(where="i.id = :id", tail="LIMIT :limit"),
        owner=owner,
        id=instance_id,
        limit=1,
    )
    if not rows:
        raise NotFoundError("Workflow instance not found", code="workflow_instance.not_found")
    return rows[0]


# --- views -----------------------------------------------------------------------------------

TELEMETRY = ("cpu_cores_total", "cpu_cores_free", "memory_mb_total", "memory_mb_free")
# Online means it said so within a lease: the same age at which the scheduler stops using it.
_ONLINE = (
    "coalesce(w.state IN ('ONLINE', 'DRAINING') "
    "AND w.last_heartbeat_at > now() - make_interval(secs => :lease), false)"
)


@router.get("/summary")
def summary(request: Request, who: CurrentOwner) -> Summary:
    """The counts and the health of the control plane, from one database snapshot."""
    execution = request.app.state.execution
    try:
        request.app.state.store.check(writable=())
        storage_ready = True
    except StorageError:
        storage_ready = False
    owned = (
        "FROM workflow_instance i JOIN workflow_definition w ON w.id = i.workflow_id "
        "LEFT JOIN intake_record r ON r.workflow_instance_id = i.id "
        "WHERE w.owner_subject = :owner"
    )
    with request.app.state.engine.connect() as conn:
        (row,) = _rows(
            conn,
            f"SELECT (SELECT count(*) {owned} AND {_ACTIVE}) AS active_productions, "  # noqa: S608
            f"(SELECT count(*) {owned} AND {_AWAITING_CURRENT}) AS awaiting_review, "
            "(SELECT count(*) FROM task_instance t "
            " JOIN workflow_instance i ON i.id = t.workflow_instance_id "
            " JOIN workflow_definition w ON w.id = i.workflow_id "
            " LEFT JOIN intake_record r ON r.workflow_instance_id = i.id "
            f" WHERE w.owner_subject = :owner AND t.state = 'HOLD' AND NOT {_STALE}) "
            " AS held_tasks, "
            f"(SELECT count(*) FROM worker w WHERE {_ONLINE}) AS workers_online, "
            "(SELECT count(*) FROM worker WHERE state <> 'DISABLED') AS workers_total, "
            "(SELECT beat_at FROM service_heartbeat WHERE service = 'orchestrator') "
            "AS orchestrator_last_pass, "
            "coalesce((SELECT beat_at > now() - make_interval(secs => :quiet) "
            " FROM service_heartbeat WHERE service = 'orchestrator'), false) "
            "AS orchestrator_active, now() AS server_time",
            owner=who.subject,
            lease=execution.lease_seconds,
            quiet=max(30.0, execution.tick_interval_seconds * 6),
        )
    return Summary(storage_ready=storage_ready, **row)


@router.get("/settings")
def owner_settings(request: Request, who: CurrentOwner) -> OwnerSettings:
    settings, storage = request.app.state.settings, request.app.state.storage
    execution = request.app.state.execution_view.get(request.app.state.engine)
    with request.app.state.engine.connect() as conn:
        intake_key = app_settings.effective(
            conn, "intake.workflow_key", settings.intake_workflow_key
        )
        session_seconds = app_settings.session_seconds(conn, settings.owner_session_seconds)
    return OwnerSettings(
        intake_workflow_key=intake_key,
        storage_provider=storage.provider,
        max_artifact_bytes=storage.max_artifact_bytes,
        session_seconds=session_seconds,
        heartbeat_interval_seconds=execution.heartbeat_interval_seconds,
        lease_seconds=execution.lease_seconds,
        max_executions=execution.max_executions,
        timeouts_seconds=execution.timeouts_seconds,
    )


@router.get("/workflows")
def list_workflows(request: Request, who: CurrentOwner) -> list[Workflow]:
    with request.app.state.engine.connect() as conn:
        rows = _rows(
            conn,
            "SELECT w.id, w.key, w.display_name, w.active_version_id, "
            "v.version_number AS active_version_number, d.revision AS draft_revision "
            "FROM workflow_definition w "
            "LEFT JOIN workflow_definition_version v ON v.id = w.active_version_id "
            "LEFT JOIN workflow_draft d ON d.workflow_id = w.id "
            "WHERE w.owner_subject = :owner ORDER BY w.key LIMIT :limit",
            owner=who.subject,
            limit=MAX_WORKERS,
        )
    return [Workflow(**r) for r in rows]


_INSTANCE_SORT = {
    "title": "lower(x.title)",
    "workflow": "lower(x.workflow_name)",
    "state": "x.state",
    "updated": "x.updated_at",
    "created": "x.created_at",
}


@router.get("/instances")
def list_instances(
    request: Request,
    who: CurrentOwner,
    state: InstanceState | None = None,
    active: bool = False,
    package_id: Annotated[str | None, Query(max_length=200)] = None,
    limit: PageSize = 25,
    before: UUID | None = None,
    sort: Literal["title", "workflow", "state", "updated", "created"] | None = None,
    order: SortOrder = "desc",
) -> InstancePage:
    """``active`` keeps what is unfinished or still waits for the owner's decision."""
    where = [_ACTIVE if active else _PRODUCTION]
    if state is not None:
        where.append("i.state = :state")
    if package_id is not None:
        where.append("r.package_id = :package_id")
    if sort is not None:
        query = sorting.keyset(
            _INSTANCES.format(where=" AND ".join(where), tail=""),
            _INSTANCES.format(where="i.id = :before", tail=""),
            _INSTANCE_SORT[sort],
            descending=order == "desc",
            before=before is not None,
        )
    else:
        if before is not None:
            where.append(
                "(i.created_at, i.id) < "
                "(SELECT created_at, id FROM workflow_instance WHERE id = :before)"
            )
        query = _INSTANCES.format(
            where=" AND ".join(where), tail="ORDER BY i.created_at DESC, i.id DESC LIMIT :limit"
        )
    with request.app.state.engine.connect() as conn:
        rows = _rows(
            conn,
            query,
            owner=who.subject,
            state=state,
            package_id=package_id,
            before=before,
            limit=limit + 1,
        )
    items, following = _page(rows, limit)
    return InstancePage(items=[InstanceSummary(**r) for r in items], next=following)


@router.get("/instances/{instance_id}")
def get_instance(request: Request, instance_id: UUID, who: CurrentOwner) -> InstanceDetail:
    with request.app.state.engine.connect() as conn:
        row = _one_instance(conn, instance_id, who.subject)
        # A definition holds at most 100 tasks, so one instance never needs a page.
        tasks = _rows(
            conn,
            _TASKS.format(where="t.workflow_instance_id = :id", order="t.node_id"),
            owner=who.subject,
            id=instance_id,
            limit=MAX_WORKERS,
        )
        now = _now(conn)
        visible = _tasks(conn, tasks)
    return InstanceDetail(
        instance=InstanceSummary(**row),
        version_number=row["version_number"],
        tasks=visible,
        can_cancel=row["state"] in ("PENDING", "RUNNING", "BLOCKED"),
        server_time=now,
    )


@router.get("/tasks")
def list_tasks(
    request: Request,
    who: CurrentOwner,
    state: TaskState | None = None,
    limit: PageSize = 25,
    before: UUID | None = None,
) -> TaskPage:
    where = ["true"]
    if state is not None:
        where.append("t.state = :state")
    if before is not None:
        where.append(
            "(t.state_changed_at, t.id) < "
            "(SELECT state_changed_at, id FROM task_instance WHERE id = :before)"
        )
    with request.app.state.engine.connect() as conn:
        rows = _rows(
            conn,
            _TASKS.format(where=" AND ".join(where), order="t.state_changed_at DESC, t.id DESC"),
            owner=who.subject,
            state=state,
            before=before,
            limit=limit + 1,
        )
        now = _now(conn)
        items, following = _page(rows, limit)
        return TaskPage(items=_tasks(conn, items), next=following, server_time=now)


@router.get("/tasks/{task_id}")
def get_task(request: Request, task_id: UUID, who: CurrentOwner) -> TaskDetail:
    with request.app.state.engine.connect() as conn:
        found = _one_task(conn, task_id, who.subject)
        attempts = _rows(
            conn,
            "SELECT a.attempt_number, a.state, w.name AS worker_name, n.name AS node_name, "
            "a.claimed_at, a.started_at, a.last_heartbeat_at, a.lease_expires_at, "
            "a.deadline_at, a.finished_at, a.failure_class, a.failure_reason_code "
            "FROM task_attempt a LEFT JOIN worker w ON w.id = a.worker_id "
            "LEFT JOIN node n ON n.id = w.node_id WHERE a.task_id = :t "
            "ORDER BY a.attempt_number DESC LIMIT :limit",
            t=task_id,
            limit=MAX_PAGE,
        )
        # Pinned instance assets and recorded outputs, then what predecessors will supply.
        linked = _rows(
            conn,
            f"SELECT s.role, s.name, {_ARTIFACT_COLUMNS} FROM ("  # noqa: S608  fixed columns
            "SELECT role, name, artifact_id FROM task_artifact WHERE task_id = :t "
            "UNION ALL SELECT 'input', ta.name, ta.artifact_id FROM task_dependency d "
            "JOIN task_artifact ta ON ta.task_id = d.predecessor_task_id AND ta.role = 'output' "
            "WHERE d.successor_task_id = :t AND d.required_artifacts "
            "@> jsonb_build_array(jsonb_build_object('name', ta.name))"
            ") s JOIN artifact x ON x.id = s.artifact_id ORDER BY s.role, s.name",
            t=task_id,
        )
        now = _now(conn)

    def named(role: str) -> list[NamedArtifact]:
        return [
            NamedArtifact(name=r["name"], artifact=Artifact(**r))
            for r in linked
            if r["role"] == role
        ]

    return TaskDetail(
        task=found,
        attempts=[Attempt(**a) for a in attempts],
        inputs=named("input"),
        outputs=named("output"),
        server_time=now,
    )


@router.get("/workers")
def list_workers(request: Request, who: CurrentOwner) -> WorkerList:
    execution = request.app.state.execution
    with request.app.state.engine.connect() as conn:
        rows = _rows(
            conn,
            "SELECT w.id, w.name, n.name AS node_name, w.state, w.max_concurrency, "  # noqa: S608
            "w.last_heartbeat_at, w.telemetry_at, "
            f"{_ONLINE} AS online, "
            + ", ".join(
                # Old telemetry describes a machine that may have changed: it is not shown.
                f"CASE WHEN w.telemetry_at > now() - make_interval(secs => :stale) "
                f"AND jsonb_typeof(w.telemetry -> '{key}') = 'number' "
                f"THEN (w.telemetry ->> '{key}')::float END AS {key}"
                for key in TELEMETRY
            )
            + ", "
            "(SELECT count(*) FROM task_attempt a WHERE a.worker_id = w.id "
            " AND a.state IN ('DISPATCHED', 'CLAIMED', 'RUNNING')) AS active_attempts, "
            "coalesce((SELECT jsonb_agg(jsonb_build_object('capability', c.capability, "
            " 'status', c.status) ORDER BY c.capability) FROM worker_capability c "
            " WHERE c.worker_id = w.id), '[]'::jsonb) AS capabilities "
            "FROM worker w JOIN node n ON n.id = w.node_id WHERE w.state <> 'DISABLED' "
            "ORDER BY n.name, w.name LIMIT :limit",
            limit=MAX_WORKERS,
            lease=execution.lease_seconds,
            stale=execution.telemetry_stale_seconds,
        )
        now = _now(conn)
    return WorkerList(items=[Worker(**r) for r in rows], server_time=now)


_ARTIFACT_SORT = {
    "type": "x.artifact_type",
    "status": "x.state",
    "size": "coalesce(x.size_bytes, -1)",
    "origin": "(x.produced_by_task_id IS NULL)",
    "created": "x.created_at",
}


@router.get("/artifacts")
def list_artifacts(
    request: Request,
    who: CurrentOwner,
    artifact_type: Annotated[str | None, Query(max_length=128)] = None,
    limit: PageSize = 25,
    before: UUID | None = None,
    sort: Literal["type", "status", "size", "origin", "created"] | None = None,
    order: SortOrder = "desc",
) -> ArtifactPage:
    where = ["true"]
    if artifact_type is not None:
        where.append("x.artifact_type = :artifact_type")
    listed = f"SELECT {_ARTIFACT_COLUMNS} FROM artifact x "  # noqa: S608  fixed clauses
    if sort is not None:
        query = sorting.keyset(
            f"{listed}WHERE {' AND '.join(where)}",
            f"{listed}WHERE x.id = :before",
            _ARTIFACT_SORT[sort],
            descending=order == "desc",
            before=before is not None,
        )
    else:
        if before is not None:
            where.append(
                "(x.created_at, x.id) < (SELECT created_at, id FROM artifact WHERE id = :before)"
            )
        query = (
            f"{listed}WHERE {' AND '.join(where)} "
            "ORDER BY x.created_at DESC, x.id DESC LIMIT :limit"
        )
    with request.app.state.engine.connect() as conn:
        rows = _rows(
            conn,
            query,
            artifact_type=artifact_type,
            before=before,
            limit=limit + 1,
        )
    items, following = _page(rows, limit)
    return ArtifactPage(items=[Artifact(**r) for r in items], next=following)


@router.get(
    "/artifacts/{artifact_id}/content",
    response_class=FileResponse,
    responses={200: {"description": "The bytes of a promoted artifact; supports Range"}},
)
def artifact_content(request: Request, artifact_id: UUID, who: CurrentOwner) -> FileResponse:
    with request.app.state.engine.connect() as conn:
        rows = _rows(
            conn,
            # A quarantined artifact stays readable: its bytes are the evidence the owner
            # weighs before accepting or rejecting a failed quality check.
            "SELECT object_key, media_type, storage_provider FROM artifact "
            "WHERE id = :id AND state IN ('PROMOTED', 'QUARANTINED')",
            id=artifact_id,
        )
    if not rows or rows[0]["storage_provider"] != request.app.state.storage.provider:
        raise NotFoundError("No readable artifact with this ID", code="artifact.not_found")
    try:
        path = request.app.state.store.readable_path(rows[0]["object_key"])
    except StorageError as exc:
        raise artifacts.api_error(exc) from None
    media_type = rows[0]["media_type"]
    inline = media_type in INLINE_TYPES
    return FileResponse(
        path,
        media_type=media_type if inline else "application/octet-stream",
        # A server filename takes precedence over the dashboard's MP4 download name.
        filename=None if media_type == "video/mp4" else str(artifact_id),
        content_disposition_type="inline" if inline else "attachment",
        headers={
            **({"Content-Disposition": "inline"} if media_type == "video/mp4" else {}),
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


# The page is cut first, then each of its events is traced to a production.
_AUDIT = """
WITH page AS (
    SELECT id, occurred_at, actor_type, actor_id, action, entity_type, entity_id,
           reason_code, reason, before, after,
           -- The entity as a key, so the lookups below use the primary key indexes.
           CASE WHEN entity_id ~ '^[0-9a-f]{{8}}(-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}$'
                THEN entity_id::uuid END AS ref
    FROM audit_event e WHERE {where} ORDER BY e.id DESC LIMIT :limit
)
SELECT page.*, i.id AS workflow_instance_id, r.package_id,
       coalesce(r.package ->> 'title', w.display_name) AS title, link.node_id,
       CASE page.entity_type
           WHEN 'studio_video' THEN sf.title
           WHEN 'visual_asset_version' THEN vast.name || ' v' || vv.version
           WHEN 'visual_asset_job' THEN trim(vj.kind || ' ' || coalesce(vast_job.name, ''))
           WHEN 'visual_demand' THEN vd.concept
           WHEN 'worker' THEN wk.name
           WHEN 'workflow_instance' THEN coalesce(r.package ->> 'title', w.display_name)
           WHEN 'intake_record' THEN coalesce(r.package ->> 'title', w.display_name)
       END AS subject_label,
       CASE page.entity_type
           WHEN 'studio_video' THEN '#/studio/' || page.entity_id
           WHEN 'visual_asset_version' THEN '#/visual-assets/assets/' || vast.id::text
           WHEN 'visual_asset_job' THEN '#/visual-assets/queue'
           WHEN 'visual_demand' THEN '#/visual-assets/demands/' || page.entity_id
           WHEN 'worker' THEN '#/workers'
           WHEN 'artifact' THEN '#/artifacts'
       END AS subject_href,
       CASE
           WHEN page.actor_type = 'system' THEN sc.name
           WHEN page.actor_type = 'worker' THEN wk_actor.name
       END AS actor_name
FROM page
LEFT JOIN studio_video sv
       ON page.entity_type = 'studio_video' AND sv.video_id = page.entity_id
LEFT JOIN studio_family sf ON sf.family_id = sv.family_id
LEFT JOIN visual_asset_version vv
       ON page.entity_type = 'visual_asset_version' AND vv.id = page.ref
LEFT JOIN visual_asset vast ON vast.id = vv.asset_id
LEFT JOIN visual_asset_job vj
       ON page.entity_type = 'visual_asset_job' AND vj.id = page.ref
LEFT JOIN visual_asset vast_job ON vast_job.id = vj.asset_id
LEFT JOIN visual_demand vd
       ON page.entity_type = 'visual_demand' AND vd.id = page.ref
LEFT JOIN worker wk
       ON page.entity_type = 'worker' AND wk.id = page.ref
LEFT JOIN visual_asset_schedule sc
       ON page.actor_type = 'system' AND sc.id::text = page.actor_id
LEFT JOIN worker wk_actor
       ON page.actor_type = 'worker' AND wk_actor.id::text = page.actor_id
LEFT JOIN LATERAL (
    SELECT t.workflow_instance_id AS instance_id, t.node_id FROM task_instance t
    WHERE page.entity_type = 'task_instance' AND t.id = page.ref
    UNION ALL
    SELECT x.id, NULL FROM workflow_instance x
    WHERE page.entity_type = 'workflow_instance' AND x.id = page.ref
    UNION ALL
    SELECT n.workflow_instance_id, NULL FROM intake_record n
    WHERE page.entity_type = 'intake_record' AND n.id = page.ref
    UNION ALL
    SELECT t.workflow_instance_id, t.node_id FROM artifact f
    JOIN task_attempt a ON a.id = f.produced_by_attempt_id
    JOIN task_instance t ON t.id = a.task_id
    WHERE page.entity_type = 'artifact' AND f.id = page.ref
    LIMIT 1
) link ON true
LEFT JOIN workflow_instance i ON i.id = link.instance_id
LEFT JOIN workflow_definition w ON w.id = i.workflow_id
LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
ORDER BY page.id DESC
"""


@router.get("/audit")
def list_audit(
    request: Request,
    who: CurrentOwner,
    entity_type: Annotated[str | None, Query(max_length=64)] = None,
    entity_id: Annotated[str | None, Query(max_length=256)] = None,
    limit: PageSize = 50,
    before: Annotated[int | None, Query(ge=1)] = None,
) -> AuditPage:
    where = ["true"]
    if entity_type is not None:
        where.append("entity_type = :entity_type")
    if entity_id is not None:
        where.append("entity_id = :entity_id")
    if before is not None:
        where.append("e.id < :before")
    with request.app.state.engine.connect() as conn:
        rows = _rows(
            conn,
            _AUDIT.format(where=" AND ".join(where)),
            entity_type=entity_type,
            entity_id=entity_id,
            before=before,
            limit=limit + 1,
        )
    items, following = _page(rows, limit)
    return AuditPage(items=[AuditEvent(**r) for r in items], next=following)


AUDIT_EXPORT_LIMIT = 5000


@router.get("/audit/export")
def export_audit(
    request: Request,
    who: CurrentOwner,
    entity_type: Annotated[str | None, Query(max_length=64)] = None,
    entity_id: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=AUDIT_EXPORT_LIMIT)] = AUDIT_EXPORT_LIMIT,
) -> Response:
    """The audit rows the owner filtered, as CSV: readable without the dashboard or a session."""
    where = ["true"]
    if entity_type is not None:
        where.append("entity_type = :entity_type")
    if entity_id is not None:
        where.append("entity_id = :entity_id")
    with request.app.state.engine.connect() as conn:
        rows = _rows(
            conn,
            _AUDIT.format(where=" AND ".join(where)),
            entity_type=entity_type,
            entity_id=entity_id,
            limit=limit,
        )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "occurred_at",
            "action",
            "subject_label",
            "subject_href",
            "actor_name",
            "actor_type",
            "actor_id",
            "reason_code",
            "reason",
            "before",
            "after",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row["occurred_at"].isoformat(),
                row["action"],
                row["subject_label"] or row["entity_type"],
                row["subject_href"] or "",
                row["actor_name"] or "",
                row["actor_type"],
                row["actor_id"],
                row["reason_code"] or "",
                row["reason"] or "",
                json.dumps(row["before"], ensure_ascii=False) if row["before"] else "",
                json.dumps(row["after"], ensure_ascii=False) if row["after"] else "",
            ]
        )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audit.csv"'},
    )


# The Studio Video that owns an intake record: Studio sends its packages under the Video's ID.
_STUDIO_OWNED = (
    "SELECT sv.video_id FROM studio_video sv WHERE sv.video_id = r.package_id "
    "AND sv.owner = 'studio'"
)


@router.get("/reviews")
def list_reviews(
    request: Request,
    who: CurrentOwner,
    limit: PageSize = 25,
    before: UUID | None = None,
    video_id: Annotated[str | None, Query(max_length=200)] = None,
    studio: bool | None = None,
    artifact_id: UUID | None = None,
) -> ReviewPage:
    """Outputs of succeeded workflows that a checker looked at, newest first.

    ``video_id`` keeps the outputs of one Video; ``studio`` keeps only the outputs of Studio-owned
    Videos (true) or only the others (false); ``artifact_id`` keeps one output.
    """
    filters = (
        "AND (x.created_at, x.id) < (SELECT created_at, id FROM artifact WHERE id = :before)"
        if before is not None
        else ""
    )
    if video_id is not None:
        filters += (
            " AND EXISTS (SELECT 1 FROM video_package vp WHERE vp.video_id = :video_id "
            "AND vp.package_id = r.package_id AND vp.package_revision = r.package_revision)"
        )
    if studio is not None:
        filters += f" AND {'' if studio else 'NOT '}EXISTS ({_STUDIO_OWNED})"
    if artifact_id is not None:
        # A master that has a protected copy is reviewed as that copy.
        filters += (
            " AND x.id = coalesce((SELECT m.protected_artifact_id FROM media_protection m "
            "WHERE m.source_artifact_id = :artifact_id AND m.protected_artifact_id IS NOT NULL "
            "ORDER BY m.id DESC LIMIT 1), :artifact_id)"
        )
    with request.app.state.engine.connect() as conn:
        rows = _rows(
            conn,
            f"SELECT {_ARTIFACT_COLUMNS}, i.id AS workflow_instance_id, "  # noqa: S608
            "w.key AS workflow_key, r.package_id, r.package_revision, "
            "r.package ->> 'brand_id' AS brand_id, "
            f"({_STUDIO_OWNED}) AS studio_video_id, "
            "(SELECT sv.editorial_status FROM studio_video sv WHERE sv.video_id = r.package_id "
            "AND sv.owner = 'studio') AS studio_video_status, "
            "(SELECT g.report -> 'borrowed' FROM studio_gate g JOIN video_package vp "
            "ON vp.video_revision = g.video_revision "
            "WHERE g.gate = 'pre_handoff' AND g.video_id = r.package_id "
            "AND vp.package_id = r.package_id "
            "AND vp.package_revision = r.package_revision) AS borrowed_pictures, "
            "r.package || coalesce(um.metadata, '{}'::jsonb) AS package, r.assets AS assets, "
            "r.submitter_credential_id AS submitter_id, "
            "coalesce(r.package ->> 'title', w.display_name) AS title, "
            # What the producing adapter recorded about the file; absent for other adapters.
            "CASE WHEN jsonb_typeof(x.provenance -> 'parameters' -> 'width') = 'number' "
            "THEN (x.provenance -> 'parameters' ->> 'width')::int END AS width, "
            "CASE WHEN jsonb_typeof(x.provenance -> 'parameters' -> 'height') = 'number' "
            "THEN (x.provenance -> 'parameters' ->> 'height')::int END AS height, "
            "CASE WHEN jsonb_typeof(x.provenance -> 'duration_seconds') = 'number' "
            "THEN (x.provenance ->> 'duration_seconds')::float END AS duration_seconds "
            "FROM artifact x "
            "JOIN task_attempt a ON a.id = x.produced_by_attempt_id "
            "JOIN task_instance t ON t.id = a.task_id "
            "LEFT JOIN media_protection mp ON mp.protected_artifact_id = x.id "
            "JOIN workflow_instance i "
            "ON i.id = coalesce(mp.production_instance_id, t.workflow_instance_id) "
            "JOIN workflow_definition w ON w.id = i.workflow_id "
            "LEFT JOIN intake_record r ON r.workflow_instance_id = i.id "
            "LEFT JOIN LATERAL (SELECT u.metadata FROM intake_metadata_update u "
            "WHERE u.intake_record_id = r.id ORDER BY u.id DESC LIMIT 1) um ON true "
            # A held production with a quarantined artifact is still the owner's to review:
            # a failed check is reported here, and the remedy is their recorded decision.
            "WHERE w.owner_subject = :owner AND i.state IN ('SUCCEEDED', 'FAILED') "
            "AND x.state IN ('PROMOTED', 'QUARANTINED') "
            # What was published may still go to another platform, whatever came after it.
            f"AND (NOT {_STALE} OR {video_finality.final_bytes_sql('x.id')}) "
            "AND EXISTS (SELECT 1 FROM qc_result q JOIN task_instance qt ON qt.id = q.task_id "
            " WHERE q.subject_artifact_id = x.id AND qt.workflow_instance_id "
            "     = coalesce(mp.protection_instance_id, i.id)) "
            # A master with a protected copy, an older copy, and an unrecorded one are not shown.
            "AND NOT EXISTS (SELECT 1 FROM media_protection m "
            " WHERE m.source_artifact_id = x.id AND m.protected_artifact_id IS NOT NULL) "
            "AND NOT EXISTS (SELECT 1 FROM media_protection newer "
            " WHERE newer.source_artifact_id = mp.source_artifact_id AND newer.id > mp.id "
            " AND newer.protected_artifact_id IS NOT NULL) "
            "AND NOT EXISTS (SELECT 1 FROM media_protection m "
            " WHERE m.protection_instance_id = t.workflow_instance_id "
            " AND m.protected_artifact_id IS DISTINCT FROM x.id) "
            f"{filters} ORDER BY x.created_at DESC, x.id DESC LIMIT :limit",
            owner=who.subject,
            before=before,
            video_id=video_id,
            artifact_id=artifact_id,
            limit=limit + 1,
        )
        items, following = _page(rows, limit)
        ids = [r["id"] for r in items]
        protections = protection.statuses(conn, ids)
        # Every result counts for the gate, so every result is shown: a protected copy also
        # carries the results of its master.
        masters = [s.source_artifact_id for s in protections.values()]
        checks = _rows(
            conn,
            "SELECT subject_artifact_id, id, checker, checker_version, verdict, findings, "
            "report_artifact_id, created_at FROM qc_result "
            "WHERE subject_artifact_id = ANY(:ids) ORDER BY subject_artifact_id, id",
            ids=ids + masters,
        )
        decisions = _rows(
            conn,
            "SELECT artifact_id, id, destination, decision, qc_override, decided_by, reason, "
            "created_at "
            "FROM approval WHERE artifact_id = ANY(:ids) ORDER BY id DESC",
            ids=ids,
        )
        publications = _rows(
            conn,
            "SELECT p.artifact_id, p.id, p.destination, p.approval_id, p.created_by, p.created_at, "
            "t.state AS upload_state, t.remote_url, t.error_code, pl.publish_at, "
            "t.thumbnail_state, t.thumbnail_error, t.playlist_state, t.playlist_error "
            "FROM publication p LEFT JOIN publication_attempt t ON t.publication_id = p.id "
            "LEFT JOIN publication_plan pl ON pl.publication_id = p.id "
            "WHERE p.artifact_id = ANY(:ids) ORDER BY p.created_at DESC",
            ids=ids,
        )
    reviews = []
    for row in items:
        status = protections.get(row["id"])
        subjects = {row["id"], status.source_artifact_id if status else row["id"]}
        qc = [c for c in checks if c["subject_artifact_id"] in subjects]
        credits: list[footage_credits.Credit] = []
        credits_error: str | None = None
        try:
            with request.app.state.engine.connect() as conn:
                credits = footage_credits.for_assets(
                    conn, request.app.state.store, row["assets"], row["submitter_id"]
                )
        except footage_credits.CreditsError as exc:
            credits_error = exc.code
        reviews.append(
            Review(
                artifact=Artifact(**row),
                workflow_instance_id=row["workflow_instance_id"],
                workflow_key=row["workflow_key"],
                package_id=row["package_id"],
                package_revision=row["package_revision"],
                brand_id=row["brand_id"],
                studio_video_id=row["studio_video_id"],
                studio_video_status=row["studio_video_status"],
                borrowed_pictures=row["borrowed_pictures"],
                publish_metadata={
                    k: v
                    for k, v in (row["package"] or {}).items()
                    if k in publish_metadata.HANDOFF_FIELDS
                },
                has_thumbnail=any(
                    isinstance(a, dict) and a.get("role") == publishing.THUMBNAIL_ROLE
                    for a in (row["assets"] or [])
                ),
                credits=[FootageCredit(**vars(c)) for c in credits],
                credits_error=credits_error,
                title=row["title"],
                width=row["width"],
                height=row["height"],
                duration_seconds=row["duration_seconds"],
                protection=None if status is None else ProtectionStatus(**vars(status)),
                qc_passed=all(c["verdict"] == "PASS" for c in qc),
                qc=[QcResult(**c) for c in qc],
                decisions=[Decision(**d) for d in decisions if d["artifact_id"] == row["id"]],
                publications=[
                    Publication(**p) for p in publications if p["artifact_id"] == row["id"]
                ],
            )
        )
    return ReviewPage(items=reviews, next=following)


# --- actions ---------------------------------------------------------------------------------


@router.post("/tasks/{task_id}/retry")
def retry_task(
    request: Request, task_id: UUID, body: ReasonRequired, who: CurrentOwner
) -> TaskStateReply:
    with request.app.state.engine.begin() as conn:
        task = _one_task(conn, task_id, who.subject)
        retry = (
            control.restart_cancelled_task
            if task.state == State.CANCELLED
            else control.retry_held_task
        )
        state = retry(conn, task_id, actor=who.actor, reason=body.reason)
    return TaskStateReply(state=state.value)


@router.post("/tasks/{task_id}/cancel")
def cancel_task(
    request: Request, task_id: UUID, body: ReasonOptional, who: CurrentOwner
) -> TaskStateReply:
    with request.app.state.engine.begin() as conn:
        _one_task(conn, task_id, who.subject)
        state = control.cancel_task(conn, task_id, actor=who.actor, reason=body.reason)
    return TaskStateReply(state=state.value)


@router.post("/instances/{instance_id}/cancel")
def cancel_instance(
    request: Request, instance_id: UUID, body: ReasonOptional, who: CurrentOwner
) -> TaskStateReply:
    with request.app.state.engine.begin() as conn:
        _one_instance(conn, instance_id, who.subject)
        state = control.cancel_workflow(conn, instance_id, actor=who.actor, reason=body.reason)
    return TaskStateReply(state=state)


def _owned_artifact(conn: Connection, artifact_id: UUID, owner: str) -> None:
    found = _rows(
        conn,
        "SELECT 1 FROM artifact x JOIN task_attempt a ON a.id = x.produced_by_attempt_id "
        "JOIN task_instance t ON t.id = a.task_id "
        "LEFT JOIN media_protection mp ON mp.protected_artifact_id = x.id "
        "JOIN workflow_instance i "
        "ON i.id = coalesce(mp.production_instance_id, t.workflow_instance_id) "
        "JOIN workflow_definition w ON w.id = i.workflow_id "
        "WHERE x.id = :id AND w.owner_subject = :owner",
        id=artifact_id,
        owner=owner,
    )
    if not found:
        raise NotFoundError("No task output with this ID", code="artifact.not_found")


@router.post("/approvals", status_code=201)
def create_approval(request: Request, body: ApprovalRequest, who: CurrentOwner) -> ApprovalReply:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        _owned_artifact(conn, body.artifact_id, who.subject)
        approval_id = publication.decide(
            conn,
            artifact_id=body.artifact_id,
            destination=body.destination,
            decision=body.decision,
            actor=who.actor,
            reason=body.reason,
            qc_override=body.qc_override,
        )
    return ApprovalReply(approval_id=approval_id)


@router.post("/publications", status_code=201)
def create_publication(
    request: Request, body: PublicationRequest, who: CurrentOwner
) -> PublicationReply:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        _owned_artifact(conn, body.artifact_id, who.subject)
        if body.approve:
            # The owner's click is the decision; both records commit together or not at all.
            publication.decide(
                conn,
                artifact_id=body.artifact_id,
                destination=body.destination,
                decision="APPROVED",
                actor=who.actor,
                reason=body.reason,
            )
        done = publication.hand_off(
            conn, artifact_id=body.artifact_id, destination=body.destination, actor=who.actor
        )
        if done.created and (body.overrides is not None or body.publish_at is not None):
            # In the transaction of the handoff: a plan that is refused undoes the handoff.
            publishing.save_plan(
                conn,
                done.publication_id,
                overrides=body.overrides.model_dump(exclude_none=True) if body.overrides else {},
                publish_at=body.publish_at,
                actor=who.actor,
            )
    return PublicationReply(
        publication_id=done.publication_id,
        approval_id=done.approval_id,
        created=done.created,
    )


@router.post("/publications/{publication_id}/retry", status_code=204)
def retry_upload(
    request: Request, publication_id: UUID, body: UploadRetry, who: CurrentOwner
) -> None:
    """Try a failed upload again. Check the channel first: it may hold a half-done video."""
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        found = _rows(conn, "SELECT artifact_id FROM publication WHERE id = :id", id=publication_id)
        if not found:
            raise NotFoundError("No handoff with this ID", code="publication.not_found")
        _owned_artifact(conn, found[0]["artifact_id"], who.subject)
        publishing.retry(
            conn,
            publication_id,
            actor=who.actor,
            reason=body.reason or "Owner retried the upload",
            publish_at=body.publish_at,
        )


@router.post("/publications/{publication_id}/resolve", status_code=204)
def resolve_upload(
    request: Request, publication_id: UUID, body: UploadResolution, who: CurrentOwner
) -> None:
    """Record what the channel shows for an uncertain upload: not there, or there with its ID."""
    with request.app.state.engine.begin() as conn:
        found = _rows(conn, "SELECT artifact_id FROM publication WHERE id = :id", id=publication_id)
        if not found:
            raise NotFoundError("No handoff with this ID", code="publication.not_found")
        _owned_artifact(conn, found[0]["artifact_id"], who.subject)
        publishing.resolve(
            conn,
            publication_id,
            uploaded=body.uploaded,
            remote_id=body.remote_id,
            actor=who.actor,
            reason=body.reason
            or (
                "Owner found the video on the channel"
                if body.uploaded
                else "Owner found no video on the channel"
            ),
        )


@router.post("/publications/{publication_id}/thumbnail/retry", status_code=204)
def retry_thumbnail(
    request: Request, publication_id: UUID, body: ReasonRequired, who: CurrentOwner
) -> None:
    """Try a failed thumbnail again. The video is already published and is not uploaded twice."""
    with request.app.state.engine.begin() as conn:
        found = _rows(conn, "SELECT artifact_id FROM publication WHERE id = :id", id=publication_id)
        if not found:
            raise NotFoundError("No handoff with this ID", code="publication.not_found")
        _owned_artifact(conn, found[0]["artifact_id"], who.subject)
        publishing.retry_thumbnail(conn, publication_id, actor=who.actor, reason=body.reason)
