"""The one query model behind the inventory list and detail.

An item is a ``(package_id, package_revision)``. It exists when a producer registered it
(``inventory_item``), when the engine accepted it (``intake_record``), or both; the two are
joined on that key, so an old package that is registered later stays one row, and an old
package nobody registered still shows up without a backfill. The engine status is derived
from the workflow with ``intake_status.derive``, the same function the submitter's status
uses, so the two cannot disagree. Nothing here writes.
"""

from __future__ import annotations

import base64
import json
from collections import defaultdict
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.intake_status import derive, derive_stages

FirstSeenBy = Literal["video_editorial", "git_repository", "engine"]
CHUNK = 200  # candidate rows examined per round while an engine-status filter is applied

_RESOLVED = """
WITH resolved AS (
    SELECT coalesce(i.package_id, r.package_id) AS package_id,
           coalesce(i.package_revision, r.package_revision) AS package_revision,
           i.title, i.editorial_status, i.editorial_synced_at,
           i.repository, i.repository_synced_at,
           CASE WHEN i.package_id IS NULL OR r.created_at < i.created_at
                THEN 'engine' ELSE i.created_by_producer END AS first_seen_by,
           least(i.created_at, r.created_at) AS created_at,
           r.workflow_instance_id
    FROM inventory_item i
    FULL JOIN intake_record r
      ON r.package_id = i.package_id AND r.package_revision = i.package_revision
)
"""


class EngineStatus(BaseModel):
    """Same values as ``intake_status.IntakeStatus``."""

    status: str
    stage: str | None
    reason_code: str | None
    stages: dict[str, str]


class ItemRow(BaseModel):
    package_id: str
    package_revision: str
    title: str | None
    editorial_status: str | None
    editorial_synced_at: datetime | None
    repository: dict[str, Any] | None
    repository_synced_at: datetime | None
    first_seen_by: FirstSeenBy
    created_at: datetime
    engine: EngineStatus | None
    workflow_instance_id: UUID | None
    published_at: datetime | None
    published_url: str | None


class ItemPage(BaseModel):
    items: list[ItemRow]
    next: str | None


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
            title=row.title,
            editorial_status=row.editorial_status,
            editorial_synced_at=row.editorial_synced_at,
            repository=row.repository,
            repository_synced_at=row.repository_synced_at,
            first_seen_by=row.first_seen_by,
            created_at=row.created_at,
            engine=engine.get(row.workflow_instance_id),
            workflow_instance_id=row.workflow_instance_id,
            published_at=published.get(row.workflow_instance_id, (None, None))[0],
            published_url=published.get(row.workflow_instance_id, (None, None))[1],
        )
        for row in found
    ]


def _encode(row: ItemRow) -> str:
    raw = json.dumps([row.created_at.isoformat(), row.package_id, row.package_revision])
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode(cursor: str) -> tuple[datetime, str, str]:
    created, package_id, revision = json.loads(base64.urlsafe_b64decode(cursor.encode()))
    return datetime.fromisoformat(created), package_id, revision


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_items(
    conn: Connection,
    *,
    editorial_status: str | None,
    engine_status: str | None,
    producer: str | None,
    q: str | None,
    before: str | None,
    limit: int,
) -> ItemPage:
    """One page, newest first. ``next`` continues after the last row of this page.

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
    if q:
        where.append(
            "(package_id ILIKE :q ESCAPE '\\' OR coalesce(title, '') ILIKE :q ESCAPE '\\')"
        )
        params["q"] = _like(q)
    if before:
        params["c_at"], params["c_id"], params["c_rev"] = _decode(before)
        where.append(
            "(created_at < :c_at OR (created_at = :c_at AND (package_id, package_revision) "
            "> (:c_id, :c_rev)))"
        )
    # Only fixed fragments are joined; every value travels as a bind parameter.
    sql = (
        _RESOLVED  # noqa: S608
        + "SELECT * FROM resolved "
        + ("WHERE " + " AND ".join(where) + " " if where else "")
        + "ORDER BY created_at DESC, package_id, package_revision LIMIT :n OFFSET :skip"
    )
    chunk = CHUNK if engine_status not in (None, "none") else limit + 1
    items: list[ItemRow] = []
    skip = 0
    while len(items) <= limit:
        found = list(conn.execute(text(sql), {**params, "n": chunk, "skip": skip}))
        rows = _rows(conn, found)
        if engine_status not in (None, "none"):
            rows = [r for r in rows if r.engine is not None and r.engine.status == engine_status]
        items += rows
        if len(found) < chunk:
            break
        skip += chunk
    page = items[:limit]
    more = len(items) > limit
    return ItemPage(items=page, next=_encode(page[-1]) if more and page else None)


def get_item(conn: Connection, package_id: str, revision: str) -> ItemRow | None:
    found = list(
        conn.execute(
            text(
                _RESOLVED  # noqa: S608
                + "SELECT * FROM resolved WHERE package_id = :p AND package_revision = :r"
            ),
            {"p": package_id, "r": revision},
        )
    )
    return _rows(conn, found)[0] if found else None
