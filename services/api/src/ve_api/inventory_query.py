"""The one query model behind the inventory list and detail.

An item is a ``(package_id, package_revision)``. It exists when a producer registered it
(``inventory_item``), when the engine accepted it (``intake_record``), or both; the two are
joined on that key, so an old package that is registered later stays one row, and an old
package nobody registered still shows up without a backfill. The engine status is derived
from the workflow with ``intake_status.derive``, the same function the submitter's status
uses, so the two cannot disagree. Nothing here writes.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.intake_status import RENDER_CLASSES, derive, derive_stages

FirstSeenBy = Literal["video_editorial", "git_repository", "studio", "engine"]
CHUNK = (
    200  # rows whose engine status is derived per query while an engine-status filter is applied
)
SCAN_CAP = 2000  # most rows an engine-status filter looks at; beyond it the total is a lower bound

_RESOLVED = """
WITH resolved AS (
    SELECT coalesce(i.package_id, r.package_id) AS package_id,
           coalesce(i.package_revision, r.package_revision) AS package_revision,
           coalesce(i.artifact_type, 'handoff') AS artifact_type, i.topic_id,
           i.title, i.editorial_status, i.editorial_synced_at,
           i.repository, i.repository_synced_at,
           CASE WHEN i.package_id IS NULL OR r.created_at < i.created_at
                THEN 'engine' ELSE i.created_by_producer END AS first_seen_by,
           least(i.created_at, r.created_at) AS created_at,
           greatest(i.created_at, r.created_at, i.editorial_synced_at, i.repository_synced_at,
                    w.updated_at) AS updated_at,
           r.workflow_instance_id
    FROM {item} i
    FULL JOIN {intake} r
      ON r.package_id = i.package_id AND r.package_revision = i.package_revision
    LEFT JOIN workflow_instance w ON w.id = r.workflow_instance_id
)
"""
_ALL = _RESOLVED.replace("{item}", "inventory_item").replace("{intake}", "intake_record")
# One key: filter each side by its index before the join, so the cost does not grow with history.
_ONE = _RESOLVED.replace(
    "{item}",
    "(SELECT * FROM inventory_item WHERE package_id = :p AND package_revision = :r)",
).replace(
    "{intake}",
    "(SELECT * FROM intake_record WHERE package_id = :p AND package_revision = :r)",
)


class EngineStatus(BaseModel):
    """Same values as ``intake_status.IntakeStatus``."""

    status: str
    stage: str | None
    reason_code: str | None
    stages: dict[str, str]


Posisi = Literal[
    "terbit",
    "di_engine",
    "siap_ke_engine",
    "belum_direview",
    "ditunda",
    "disetujui",
    "baru_dimulai",
    "hanya_di_git",
    "belum_dilaporkan",
]


def posisi(
    editorial_status: str | None,
    *,
    in_engine: bool,
    published: bool,
    has_repository: bool,
) -> Posisi:
    """Where the item stands in the pipeline, from the first rule that fits.

    It reads the engine's facts first (published, accepted by intake) because they are the
    furthest along, then the editorial status, then whether only a repository knows the item.
    """
    if published:
        return "terbit"
    if in_engine:
        return "di_engine"
    if editorial_status == "approved_for_handoff":
        return "siap_ke_engine"
    if editorial_status in ("in_review", "revision_required"):
        return "belum_direview"
    if editorial_status in ("on_hold", "rejected", "superseded"):
        return "ditunda"
    if editorial_status == "approved":
        return "disetujui"
    if editorial_status in ("draft", "in_research"):
        return "baru_dimulai"
    return "hanya_di_git" if has_repository else "belum_dilaporkan"


class ItemRow(BaseModel):
    package_id: str
    package_revision: str
    artifact_type: str
    topic_id: str | None
    posisi: Posisi
    title: str | None
    editorial_status: str | None
    editorial_synced_at: datetime | None
    repository: dict[str, Any] | None
    repository_synced_at: datetime | None
    first_seen_by: FirstSeenBy
    created_at: datetime
    updated_at: datetime  # the latest of every time we know: producers' syncs and the workflow
    engine: EngineStatus | None
    workflow_instance_id: UUID | None
    published_at: datetime | None
    published_url: str | None


class ItemPage(BaseModel):
    items: list[ItemRow]
    total: int
    page: int
    page_size: int
    total_capped: bool  # True when an engine-status filter stopped at SCAN_CAP rows


def _engine_statuses(conn: Connection, ids: list[UUID]) -> dict[UUID, EngineStatus]:
    if not ids:
        return {}
    params = {"ids": ids}
    instances = {
        row.id: row
        for row in conn.execute(
            text(
                "SELECT id, state, state_reason_code FROM workflow_instance "
                "WHERE id = ANY(CAST(:ids AS uuid[]))"
            ),
            params,
        )
    }
    tasks: dict[UUID, list[tuple[str, str, str | None]]] = defaultdict(list)
    for row in conn.execute(
        text(
            "SELECT workflow_instance_id AS wid, task_class, state, state_reason_code "
            "FROM task_instance WHERE workflow_instance_id = ANY(CAST(:ids AS uuid[]))"
        ),
        params,
    ):
        tasks[row.wid].append((row.task_class, row.state, row.state_reason_code))
    decisions = {
        row.wid: row.decision
        for row in conn.execute(
            text(
                "SELECT DISTINCT ON (workflow_instance_id) workflow_instance_id AS wid, decision "
                "FROM approval WHERE workflow_instance_id = ANY(CAST(:ids AS uuid[])) "
                "ORDER BY workflow_instance_id, id DESC"
            ),
            params,
        )
    }
    verdicts = {
        row.wid: row.verdict
        for row in conn.execute(
            text(
                "SELECT DISTINCT ON (t.workflow_instance_id) t.workflow_instance_id AS wid, "
                "q.verdict FROM qc_result q JOIN task_instance t ON t.id = q.task_id "
                "WHERE t.workflow_instance_id = ANY(CAST(:ids AS uuid[])) "
                "ORDER BY t.workflow_instance_id, q.id DESC"
            ),
            params,
        )
    }
    uploads = {
        row.wid: (row.state,)
        for row in conn.execute(
            text(
                "SELECT DISTINCT ON (a.workflow_instance_id) a.workflow_instance_id AS wid, "
                "pa.state FROM publication p JOIN approval a ON a.id = p.approval_id "
                "LEFT JOIN publication_attempt pa ON pa.publication_id = p.id "
                "WHERE a.workflow_instance_id = ANY(CAST(:ids AS uuid[])) "
                "ORDER BY a.workflow_instance_id, p.created_at DESC"
            ),
            params,
        )
    }
    result: dict[UUID, EngineStatus] = {}
    for wid, instance in instances.items():
        found = tasks.get(wid, [])
        decision = decisions.get(wid)
        status, stage, reason = derive(instance.state, instance.state_reason_code, found, decision)
        stages = derive_stages(found, verdicts.get(wid), decision, uploads.get(wid))
        result[wid] = EngineStatus(
            status=status, stage=stage, reason_code=reason, stages=stages.model_dump()
        )
    return result


def _publications(conn: Connection, ids: list[UUID]) -> dict[UUID, tuple[datetime, str | None]]:
    """The latest published video per workflow instance: when, and where.

    The time is the ``publication.published`` audit event. ``publication_attempt.updated_at``
    also moves with thumbnail work, so it is only the fallback when no audit event exists.
    """
    if not ids:
        return {}
    best: dict[UUID, tuple[datetime, str | None]] = {}
    for row in conn.execute(
        text(
            "SELECT a.workflow_instance_id AS wid, pa.remote_url, pa.updated_at, "
            "(SELECT max(e.occurred_at) FROM audit_event e WHERE e.entity_type = 'publication' "
            " AND e.entity_id = CAST(p.id AS text) AND e.action = 'publication.published') "
            "AS audited_at "
            "FROM publication p JOIN approval a ON a.id = p.approval_id "
            "JOIN publication_attempt pa ON pa.publication_id = p.id AND pa.state = 'PUBLISHED' "
            "WHERE a.workflow_instance_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": ids},
    ):
        published_at = row.audited_at or row.updated_at
        if row.wid not in best or published_at > best[row.wid][0]:
            best[row.wid] = (published_at, row.remote_url)
    return best


def _rows(conn: Connection, found: list[Any]) -> list[ItemRow]:
    ids = [row.workflow_instance_id for row in found if row.workflow_instance_id is not None]
    engine = _engine_statuses(conn, ids)
    published = _publications(conn, ids)
    return [
        ItemRow(
            package_id=row.package_id,
            package_revision=row.package_revision,
            artifact_type=row.artifact_type,
            topic_id=row.topic_id,
            posisi=posisi(
                row.editorial_status,
                in_engine=row.workflow_instance_id is not None,
                published=published.get(row.workflow_instance_id) is not None,
                has_repository=row.repository is not None,
            ),
            title=row.title,
            editorial_status=row.editorial_status,
            editorial_synced_at=row.editorial_synced_at,
            repository=row.repository,
            repository_synced_at=row.repository_synced_at,
            first_seen_by=row.first_seen_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
            engine=engine.get(row.workflow_instance_id),
            workflow_instance_id=row.workflow_instance_id,
            published_at=published.get(row.workflow_instance_id, (None, None))[0],
            published_url=published.get(row.workflow_instance_id, (None, None))[1],
        )
        for row in found
    ]


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


_SORT = {
    "package": "package_id",
    "title": "lower(title)",
    "editorial": "editorial_status",
    "updated": "updated_at",
}


def headlines(conn: Connection) -> dict[tuple[str, str], tuple[str | None, datetime]]:
    """Title and last change of every package revision, in one read."""
    sql = _ALL + "SELECT package_id, package_revision, title, updated_at FROM resolved"  # noqa: S608
    return {
        (row.package_id, row.package_revision): (row.title, row.updated_at)
        for row in conn.execute(text(sql))
    }


def list_items(
    conn: Connection,
    *,
    editorial_status: str | None,
    engine_status: str | None,
    producer: str | None,
    q: str | None,
    page: int,
    page_size: int,
    artifact_type: str | None = None,
    topic_id: str | None = None,
    posisi_filter: str | None = None,
    sort: str | None = None,
    descending: bool = True,
) -> ItemPage:
    """One numbered page, newest first, with the number of items that match the filters.

    ``editorial_status`` and ``engine_status`` accept ``none`` for items with no report yet.
    ``producer`` matches the one that first saw the item (``engine`` for an old package).
    """
    where: list[str] = []
    params: dict[str, Any] = {}
    if editorial_status == "none":
        where.append("editorial_status IS NULL")
    elif editorial_status is not None:
        where.append("editorial_status = :editorial_status")
        params["editorial_status"] = editorial_status
    if engine_status == "none":
        where.append("workflow_instance_id IS NULL")
    elif engine_status is not None:
        where.append("workflow_instance_id IS NOT NULL")
    if producer is not None:
        where.append("first_seen_by = :producer")
        params["producer"] = producer
    if artifact_type is not None:
        where.append("artifact_type = :artifact_type")
        params["artifact_type"] = artifact_type
    if topic_id is not None:
        where.append("topic_id = :topic_id")
        params["topic_id"] = topic_id
    if q:
        where.append(
            "(package_id ILIKE :q ESCAPE '\\' OR coalesce(title, '') ILIKE :q ESCAPE '\\' "
            "OR coalesce(topic_id, '') ILIKE :q ESCAPE '\\')"
        )
        params["q"] = _like(q)
    # Only fixed fragments are joined; every value travels as a bind parameter.
    condition = "WHERE " + " AND ".join(where) + " " if where else ""
    # Both parts come from fixed sets; the key columns keep the pages stable.
    direction = "DESC" if descending else "ASC"
    column = _SORT[sort] if sort else "created_at"
    order = f"ORDER BY {column} {direction} NULLS LAST, package_id, package_revision "
    skip = (page - 1) * page_size
    select = _ALL + "SELECT * FROM resolved " + condition + order  # noqa: S608
    if engine_status in (None, "none") and posisi_filter is None:
        count_sql = _ALL + "SELECT count(*) FROM resolved " + condition  # noqa: S608
        total = conn.execute(text(count_sql), params).scalar_one()
        found = list(
            conn.execute(
                text(select + "LIMIT :n OFFSET :skip"), {**params, "n": page_size, "skip": skip}
            )
        )
        return ItemPage(
            items=_rows(conn, found),
            total=total,
            page=page,
            page_size=page_size,
            total_capped=False,
        )
    # The engine status and the position are derived in Python, so the filter looks at rows in
    # chunks, newest first.
    found = list(conn.execute(text(select + "LIMIT :n"), {**params, "n": SCAN_CAP + 1}))
    capped = len(found) > SCAN_CAP
    matching: list[ItemRow] = []
    for start in range(0, min(len(found), SCAN_CAP), CHUNK):
        chunk = found[start : min(start + CHUNK, SCAN_CAP)]
        matching += [
            r for r in _rows(conn, chunk) if _matches_derived(r, engine_status, posisi_filter)
        ]
    return ItemPage(
        items=matching[skip : skip + page_size],
        total=len(matching),
        page=page,
        page_size=page_size,
        total_capped=capped,
    )


def _matches_derived(row: ItemRow, engine_status: str | None, posisi_filter: str | None) -> bool:
    if engine_status == "none":
        if row.engine is not None:
            return False
    elif engine_status is not None and (row.engine is None or row.engine.status != engine_status):
        return False
    return posisi_filter is None or row.posisi == posisi_filter


def get_item(conn: Connection, package_id: str, revision: str) -> ItemRow | None:
    found = list(
        conn.execute(
            text(
                _ONE  # noqa: S608
                + "SELECT * FROM resolved"
            ),
            {"p": package_id, "r": revision},
        )
    )
    return _rows(conn, found)[0] if found else None


class TimelineEvent(BaseModel):
    """One thing that happened to an item, from a producer or from the engine's own records."""

    id: str
    kind: str
    source: FirstSeenBy
    occurred_at: datetime
    recorded_at: datetime
    late: bool
    approximate: bool
    detail: dict[str, Any]
    job_id: UUID | None
    artifact_id: UUID | None
    url: str | None


def _event(
    id: str,
    kind: str,
    source: FirstSeenBy,
    at: datetime,
    *,
    recorded_at: datetime | None = None,
    late: bool = False,
    approximate: bool = False,
    detail: dict[str, Any] | None = None,
    job_id: UUID | None = None,
    artifact_id: UUID | None = None,
    url: str | None = None,
) -> TimelineEvent:
    return TimelineEvent(
        id=id,
        kind=kind,
        source=source,
        occurred_at=at,
        recorded_at=recorded_at or at,
        late=late,
        approximate=approximate,
        detail=detail or {},
        job_id=job_id,
        artifact_id=artifact_id,
        url=url,
    )


def _external(conn: Connection, package_id: str, revision: str) -> list[TimelineEvent]:
    return [
        _event(
            f"ext:{row.producer}:{row.event_id}",
            row.kind,
            row.producer,
            row.occurred_at,
            recorded_at=row.recorded_at,
            late=row.late,
            detail={
                **row.detail,
                **(
                    {"from_status": row.from_status, "to_status": row.to_status}
                    if row.to_status
                    else {}
                ),
            },
        )
        for row in conn.execute(
            text(
                "SELECT producer, event_id, kind, occurred_at, recorded_at, late, from_status, "
                "to_status, detail FROM inventory_event "
                "WHERE package_id = :p AND package_revision = :r"
            ),
            {"p": package_id, "r": revision},
        )
    ]


def _engine_events(conn: Connection, package_id: str, revision: str) -> list[TimelineEvent]:
    record = conn.execute(
        text(
            "SELECT r.id, r.created_at, r.decision_id, r.workflow_instance_id AS wid, "
            "i.state, i.completed_at FROM intake_record r "
            "JOIN workflow_instance i ON i.id = r.workflow_instance_id "
            "WHERE r.package_id = :p AND r.package_revision = :r"
        ),
        {"p": package_id, "r": revision},
    ).one_or_none()
    if record is None:
        return []
    wid = record.wid
    out = [
        _event(
            f"intake.accepted:{record.id}",
            "intake.accepted",
            "engine",
            record.created_at,
            detail={"decision_id": record.decision_id},
            job_id=wid,
        )
    ]
    if record.completed_at is not None:
        out.append(
            _event(
                f"workflow.finished:{wid}",
                "workflow.finished",
                "engine",
                record.completed_at,
                detail={"state": record.state},
                job_id=wid,
            )
        )
    for row in conn.execute(
        text(
            "SELECT a.id, a.attempt_number, a.state, a.started_at, a.finished_at, "
            "a.failure_reason_code, t.task_class, "
            "(SELECT x.id FROM artifact x WHERE x.produced_by_attempt_id = a.id "
            " ORDER BY x.created_at LIMIT 1) AS artifact_id "
            "FROM task_attempt a JOIN task_instance t ON t.id = a.task_id "
            "WHERE t.workflow_instance_id = :w AND t.task_class = ANY(:classes)"
        ),
        {"w": wid, "classes": list(RENDER_CLASSES)},
    ):
        base = {"attempt_number": row.attempt_number, "task_class": row.task_class}
        if row.started_at is not None:
            out.append(
                _event(
                    f"render.attempt_started:{row.id}",
                    "render.attempt_started",
                    "engine",
                    row.started_at,
                    detail=base,
                    job_id=wid,
                )
            )
        if row.finished_at is not None:
            out.append(
                _event(
                    f"render.attempt_finished:{row.id}",
                    "render.attempt_finished",
                    "engine",
                    row.finished_at,
                    detail={
                        **base,
                        "state": row.state,
                        "failure_reason_code": row.failure_reason_code,
                    },
                    job_id=wid,
                    artifact_id=row.artifact_id,
                )
            )
    for row in conn.execute(
        text(
            "SELECT q.id, q.created_at, q.verdict, q.checker, q.checker_version, "
            "q.subject_artifact_id FROM qc_result q JOIN task_instance t ON t.id = q.task_id "
            "WHERE t.workflow_instance_id = :w"
        ),
        {"w": wid},
    ):
        out.append(
            _event(
                f"qc.completed:{row.id}",
                "qc.completed",
                "engine",
                row.created_at,
                detail={
                    "verdict": row.verdict,
                    "checker": row.checker,
                    "checker_version": row.checker_version,
                },
                job_id=wid,
                artifact_id=row.subject_artifact_id,
            )
        )
    for row in conn.execute(
        text(
            "SELECT id, created_at, decision, destination, artifact_id FROM approval "
            "WHERE workflow_instance_id = :w"
        ),
        {"w": wid},
    ):
        out.append(
            _event(
                f"approval.decided:{row.id}",
                "approval.decided",
                "engine",
                row.created_at,
                detail={"decision": row.decision, "destination": row.destination},
                job_id=wid,
                artifact_id=row.artifact_id,
            )
        )
    return out + _publication_events(conn, wid)


_PUBLICATION_ACTIONS = ("publication.published", "publication.retry_wait", "publication.failed")


def _publication_events(conn: Connection, wid: UUID) -> list[TimelineEvent]:
    out: list[TimelineEvent] = []
    for pub in conn.execute(
        text(
            "SELECT p.id, p.created_at, p.destination, p.artifact_id, pa.state, pa.remote_url, "
            "pa.updated_at FROM publication p JOIN approval a ON a.id = p.approval_id "
            "LEFT JOIN publication_attempt pa ON pa.publication_id = p.id "
            "WHERE a.workflow_instance_id = :w"
        ),
        {"w": wid},
    ):
        out.append(
            _event(
                f"publication.handoff:{pub.id}",
                "publication.handoff",
                "engine",
                pub.created_at,
                detail={"destination": pub.destination},
                job_id=wid,
                artifact_id=pub.artifact_id,
            )
        )
        published = False
        for audited in conn.execute(
            text(
                "SELECT id, action, occurred_at, after FROM audit_event "
                "WHERE entity_type = 'publication' AND entity_id = :p AND action = ANY(:actions)"
            ),
            {"p": str(pub.id), "actions": list(_PUBLICATION_ACTIONS)},
        ):
            is_published = audited.action == "publication.published"
            published = published or is_published
            out.append(
                _event(
                    f"audit:{audited.id}",
                    audited.action,
                    "engine",
                    audited.occurred_at,
                    detail=audited.after or {},
                    job_id=wid,
                    artifact_id=pub.artifact_id,
                    url=pub.remote_url if is_published else None,
                )
            )
        if pub.state == "PUBLISHED" and not published:
            out.append(
                _event(
                    f"publication.published:{pub.id}",
                    "publication.published",
                    "engine",
                    pub.updated_at,
                    approximate=True,
                    detail={"destination": pub.destination},
                    job_id=wid,
                    artifact_id=pub.artifact_id,
                    url=pub.remote_url,
                )
            )
    return out


def timeline(conn: Connection, package_id: str, revision: str) -> list[TimelineEvent]:
    """Every event of one item, oldest first. Read-only: engine events are computed from the
    operational tables on each call, with ids built from their primary keys, and never copied
    into ``inventory_event``."""
    events = _external(conn, package_id, revision) + _engine_events(conn, package_id, revision)
    return sorted(events, key=lambda e: (e.occurred_at, e.id))
