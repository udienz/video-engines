"""Reading and writing the visual asset registry.

Every function here takes an open connection and does not commit: the caller owns the transaction,
so a change and its audit event land together. The database enforces the rules that matter — a
version's content is written once, an approved version is never deleted, a validation is
append-only — and this module refuses the transitions those rules would reject, with a stable code
of its own instead of a trigger error.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Row, text, update

from ve_api import sorting
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_persistence import audit
from ve_persistence.schema import visual_asset

# Which statuses a version may move to. A deprecated version is final; an approved one is
# withdrawn by quarantine or deprecation, never by returning it to draft.
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"approved", "quarantined", "deprecated"}),
    "approved": frozenset({"quarantined", "deprecated"}),
    "quarantined": frozenset({"approved", "deprecated"}),
    "deprecated": frozenset(),
}

ASSET_COLUMNS = "id, slug, name, description, category, tags, created_at, updated_at"
VERSION_COLUMNS = (
    "id, asset_id, version, artifact_id, sha256, format, status, source_id, created_by, "
    "created_at, approved_by, approved_at, reason, manifest"
)


def _not_found(kind: str, ident: object) -> NotFoundError:
    return NotFoundError(f"No such {kind}", code=f"visual.{kind}_not_found")


# --- assets ------------------------------------------------------------------------------------


def create_asset(
    conn: Connection,
    *,
    slug: str,
    name: str,
    description: str | None,
    category: str,
    tags: Iterable[str],
    now: datetime,
) -> UUID:
    """Insert the asset. A slug is one asset for good, so a repeat is a conflict."""
    existing = conn.execute(
        text("SELECT id FROM visual_asset WHERE slug = :slug"), {"slug": slug}
    ).one_or_none()
    if existing is not None:
        raise ConflictError(f"The slug {slug} is taken", code="visual.asset_slug_taken")
    asset_id = uuid4()
    conn.execute(
        text(
            "INSERT INTO visual_asset (id, slug, name, description, category, tags, created_at, "
            "updated_at) VALUES (:id, :slug, :name, :description, :category, :tags, :now, :now)"
        ),
        {
            "id": asset_id,
            "slug": slug,
            "name": name,
            "description": description,
            "category": category,
            "tags": list(tags),
            "now": now,
        },
    )
    return asset_id


def asset(conn: Connection, asset_id: UUID, *, lock: bool = False) -> Row[Any]:
    suffix = " FOR UPDATE" if lock else ""
    row = conn.execute(
        text(f"SELECT {ASSET_COLUMNS} FROM visual_asset WHERE id = :id{suffix}"),  # noqa: S608
        {"id": asset_id},
    ).one_or_none()
    if row is None:
        raise _not_found("asset", asset_id)
    return row


def asset_by_slug(conn: Connection, slug: str) -> Row[Any]:
    row = conn.execute(
        text(f"SELECT {ASSET_COLUMNS} FROM visual_asset WHERE slug = :slug"),  # noqa: S608
        {"slug": slug},
    ).one_or_none()
    if row is None:
        raise _not_found("asset", slug)
    return row


def change_asset(conn: Connection, asset_id: UUID, values: dict[str, Any], now: datetime) -> None:
    """Write the catalogue details an ``AssetChange`` holds; versions and their bytes stay."""
    conn.execute(
        update(visual_asset).where(visual_asset.c.id == asset_id).values(**values, updated_at=now)
    )


def touch_asset(conn: Connection, asset_id: UUID, now: datetime) -> None:
    conn.execute(
        text("UPDATE visual_asset SET updated_at = :now WHERE id = :id"),
        {"id": asset_id, "now": now},
    )


def versions_of(conn: Connection, asset_id: UUID) -> list[Row[Any]]:
    return list(
        conn.execute(
            text(
                f"SELECT {VERSION_COLUMNS} FROM visual_asset_version WHERE asset_id = :a "  # noqa: S608
                "ORDER BY version DESC"
            ),
            {"a": asset_id},
        )
    )


def latest_version(conn: Connection, asset_id: UUID) -> Row[Any] | None:
    return conn.execute(
        text(
            f"SELECT {VERSION_COLUMNS} FROM visual_asset_version WHERE asset_id = :a "  # noqa: S608
            "ORDER BY version DESC LIMIT 1"
        ),
        {"a": asset_id},
    ).one_or_none()


_SEARCH = """
                SELECT a.id, a.slug, a.name, a.description, a.category, a.tags, a.created_at,
                       a.updated_at, lv.version AS latest_version, lv.status AS latest_status,
                       (SELECT count(*) FROM visual_asset_version c
                         WHERE c.asset_id = a.id) AS versions,
                       (SELECT array_agg(DISTINCT fx.format) FROM visual_asset_version fx
                         WHERE fx.asset_id = a.id) AS formats,
                       (SELECT ff.artifact_id FROM visual_asset_file ff
                         WHERE ff.version_id = lv.id AND ff.role = 'preview' LIMIT 1) AS thumbnail,
                       lv.science, lv.license_id,
                       CASE WHEN lv.format IN ('glb', 'gltf') THEN '3d'
                            WHEN lv.format IS NOT NULL THEN '2d' END AS dimension
                  FROM visual_asset a
                  LEFT JOIN LATERAL (
                      SELECT v.id, v.version, v.status, v.format,
                             COALESCE(v.manifest->'science', v.manifest->'generated')
                                 AS science,
                             s.license_id
                        FROM visual_asset_version v
                        LEFT JOIN visual_asset_source s ON s.id = v.source_id
                       WHERE v.asset_id = a.id ORDER BY v.version DESC LIMIT 1
                  ) lv ON true
"""

_SEARCH_SORT = {
    "name": "lower(x.name)",
    "category": "lower(x.category)",
    "status": "coalesce(x.latest_status, '')",
    "versions": "x.versions",
    "created": "x.created_at",
    "updated": "x.updated_at",
}


def search(
    conn: Connection,
    *,
    q: str | None,
    category: str | None,
    format_: str | None,
    status: str | None,
    tag: str | None,
    cursor: tuple[datetime, UUID] | None,
    limit: int,
    sort: str | None = None,
    descending: bool = True,
    after: UUID | None = None,
    domain: str | None = None,
    dimension: str | None = None,
    kind: str | None = None,
) -> tuple[list[Row[Any]], bool]:
    """One page of assets, newest first. Returns the rows and whether another page follows.

    The SQL is one statement with a null-safe filter per optional argument, so no caller value is
    ever concatenated into it.
    """
    where = """
                 WHERE (CAST(:words AS text[]) IS NULL
                        OR concat_ws(' ', a.name, a.slug, a.description, a.category,
                                     array_to_string(a.tags, ' '),
                                     lv.science->'name'->>'id', lv.science->'name'->>'en',
                                     lv.science->'description'->>'id')
                           ILIKE ALL (CAST(:words AS text[])))
                   AND (CAST(:domain AS text) IS NULL
                        OR split_part(a.category, '.', 1) = :domain)
                   AND (CAST(:dimension AS text) IS NULL
                        OR (lv.format IN ('glb', 'gltf')) = (:dimension = '3d'))
                   AND (CAST(:kind AS text) IS NULL OR lv.science->>'type' = :kind)
                   AND (CAST(:category AS text) IS NULL OR a.category = :category)
                   AND (CAST(:tag AS text) IS NULL OR :tag = ANY(a.tags))
                   AND (CAST(:format AS text) IS NULL
                        OR EXISTS (SELECT 1 FROM visual_asset_version f
                                    WHERE f.asset_id = a.id AND f.format = :format))
                   AND (CAST(:status AS text) IS NULL OR lv.status = :status)
"""
    if sort is None:
        query = (
            _SEARCH
            + where
            + """
                   AND (CAST(:cursor_at AS timestamptz) IS NULL
                        OR (a.created_at, a.id) < (:cursor_at, :cursor_id))
                 ORDER BY a.created_at DESC, a.id DESC
                 LIMIT :limit
            """
        )
    else:
        query = sorting.keyset(
            _SEARCH + where,
            _SEARCH + "WHERE a.id = :before",
            _SEARCH_SORT[sort],
            descending=descending,
            before=after is not None,
        )
    rows = list(
        conn.execute(
            text(query),
            {
                "before": after,
                # Every word must appear, in any order and in either language.
                "words": [f"%{word}%" for word in q.split()] or None if q else None,
                "domain": domain,
                "dimension": dimension,
                "kind": kind,
                "category": category,
                "tag": tag,
                "format": format_,
                "status": status,
                "cursor_at": cursor[0] if cursor else None,
                "cursor_id": cursor[1] if cursor else None,
                "limit": limit + 1,
            },
        )
    )
    more = len(rows) > limit
    return rows[:limit], more


def choices(conn: Connection) -> tuple[list[str], list[str]]:
    """The domains and the kinds of picture or model the library holds, for its filters."""
    domains = conn.execute(
        text("SELECT DISTINCT split_part(category, '.', 1) FROM visual_asset ORDER BY 1 LIMIT 200")
    ).scalars()
    kinds = conn.execute(
        text(
            "SELECT DISTINCT COALESCE(manifest->'science', manifest->'generated')->>'type' "
            "FROM visual_asset_version "
            "WHERE COALESCE(manifest->'science', manifest->'generated') ? 'type' "
            "ORDER BY 1 LIMIT 50"
        )
    ).scalars()
    return list(domains), list(kinds)


# --- versions ----------------------------------------------------------------------------------


def version_with_duplicate(conn: Connection, asset_id: UUID, sha256: str) -> Row[Any] | None:
    """A version of this asset that already holds these bytes, if any."""
    return conn.execute(
        text(
            f"SELECT {VERSION_COLUMNS} FROM visual_asset_version "  # noqa: S608
            "WHERE asset_id = :a AND sha256 = :h ORDER BY version LIMIT 1"
        ),
        {"a": asset_id, "h": sha256},
    ).one_or_none()


def add_version(
    conn: Connection,
    *,
    asset_id: UUID,
    artifact_id: UUID,
    sha256: str,
    format_: str,
    manifest: dict[str, Any],
    source_id: UUID | None,
    actor: audit.Actor,
    now: datetime,
) -> Row[Any]:
    """Append a version. The number is the next one for this asset, under a row lock."""
    locked = conn.execute(
        text("SELECT id FROM visual_asset WHERE id = :a FOR UPDATE"), {"a": asset_id}
    ).one_or_none()
    if locked is None:
        raise _not_found("asset", asset_id)
    number = conn.execute(
        text(
            "SELECT coalesce(max(version), 0) + 1 AS next FROM visual_asset_version "
            "WHERE asset_id = :a"
        ),
        {"a": asset_id},
    ).scalar_one()
    version_id = uuid4()
    conn.execute(
        text(
            "INSERT INTO visual_asset_version (id, asset_id, version, artifact_id, sha256, "
            "format, manifest, status, source_id, created_by, created_at) VALUES (:id, :a, :n, "
            ":artifact, :sha, :format, CAST(:manifest AS jsonb), 'draft', :source, :by, :now)"
        ),
        {
            "id": version_id,
            "a": asset_id,
            "n": number,
            "artifact": artifact_id,
            "sha": sha256,
            "format": format_,
            "manifest": json.dumps(manifest),
            "source": source_id,
            "by": f"{actor.type}:{actor.id}",
            "now": now,
        },
    )
    return version(conn, version_id)


def version(conn: Connection, version_id: UUID) -> Row[Any]:
    row = conn.execute(
        text(f"SELECT {VERSION_COLUMNS} FROM visual_asset_version WHERE id = :id"),  # noqa: S608
        {"id": version_id},
    ).one_or_none()
    if row is None:
        raise _not_found("version", version_id)
    return row


def add_file(
    conn: Connection,
    *,
    version_id: UUID,
    role: str,
    relative_path: str,
    artifact_id: UUID,
    sha256: str,
    bytes: int,
) -> UUID:
    """Name one file of a version. A version's files are written once, with the version."""
    version(conn, version_id)
    file_id = uuid4()
    conn.execute(
        text(
            "INSERT INTO visual_asset_file (id, version_id, role, relative_path, artifact_id, "
            "sha256, bytes) VALUES (:id, :v, :role, :path, :artifact, :sha, :bytes)"
        ),
        {
            "id": file_id,
            "v": version_id,
            "role": role,
            "path": relative_path,
            "artifact": artifact_id,
            "sha": sha256,
            "bytes": bytes,
        },
    )
    return file_id


def files_of(conn: Connection, version_id: UUID) -> list[Row[Any]]:
    return list(
        conn.execute(
            text(
                "SELECT role, relative_path, artifact_id, sha256, bytes FROM visual_asset_file "
                "WHERE version_id = :v ORDER BY relative_path"
            ),
            {"v": version_id},
        )
    )


def validations_of(conn: Connection, version_id: UUID) -> list[Row[Any]]:
    return list(
        conn.execute(
            text(
                "SELECT id, validator_version, kind, result, detail, report_artifact_id, "
                "reviewer, created_at FROM visual_asset_validation WHERE version_id = :v "
                "ORDER BY created_at"
            ),
            {"v": version_id},
        )
    )


def source(conn: Connection, source_id: UUID) -> Row[Any] | None:
    return conn.execute(
        text(
            "SELECT id, source_url, creator, license_id, license_url, attribution, retrieved_at, "
            "commercial_use, redistribution, derivative_allowed, verification_status, checked_by, "
            "checked_at, evidence_artifact_id FROM visual_asset_source WHERE id = :id"
        ),
        {"id": source_id},
    ).one_or_none()


def add_source(conn: Connection, values: dict[str, Any]) -> UUID:
    source_id = uuid4()
    conn.execute(
        text(
            "INSERT INTO visual_asset_source (id, source_url, creator, license_id, license_url, "
            "attribution, retrieved_at, commercial_use, redistribution, derivative_allowed, "
            "verification_status, evidence_artifact_id) VALUES (:id, :source_url, :creator, "
            ":license_id, :license_url, :attribution, :retrieved_at, :commercial_use, "
            ":redistribution, :derivative_allowed, 'unverified', :evidence_artifact_id)"
        ),
        {"id": source_id, **values},
    )
    return source_id


def change_status(
    conn: Connection,
    *,
    version_id: UUID,
    target: str,
    actor: audit.Actor,
    reason: str,
    expected_status: str | None,
) -> tuple[Row[Any], Row[Any]]:
    """Move a version to another review state. Returns (before, after)."""
    before = version(conn, version_id)
    current = str(before.status)
    if expected_status is not None and expected_status != current:
        raise ConflictError(
            f"The version is {current}, not {expected_status}",
            code="visual.stale_revision",
            details={"status": current},
        )
    if target not in ALLOWED_TRANSITIONS[current]:
        raise ConflictError(
            f"A {current} version cannot become {target}",
            code="visual.invalid_transition",
            details={"status": current, "target": target},
        )
    approved_by = f"{actor.type}:{actor.id}" if target == "approved" else before.approved_by
    approved_at = datetime.now(UTC) if target == "approved" else before.approved_at
    conn.execute(
        text(
            "UPDATE visual_asset_version SET status = :status, approved_by = :by, "
            "approved_at = :at, reason = :reason WHERE id = :id"
        ),
        {
            "status": target,
            "by": approved_by,
            "at": approved_at,
            "reason": reason,
            "id": version_id,
        },
    )
    return before, version(conn, version_id)


def record_validation(
    conn: Connection,
    *,
    version_id: UUID,
    validator_version: str,
    kind: str,
    result: str,
    detail: dict[str, Any],
    report_artifact_id: UUID | None = None,
    reviewer: str | None = None,
) -> UUID:
    version(conn, version_id)  # a validation of nothing is a 404, not a foreign key error
    validation_id = uuid4()
    conn.execute(
        text(
            "INSERT INTO visual_asset_validation (id, version_id, validator_version, kind, result, "
            "detail, report_artifact_id, reviewer) VALUES (:id, :v, :vv, :kind, :result, "
            "CAST(:detail AS jsonb), :report, :reviewer)"
        ),
        {
            "id": validation_id,
            "v": version_id,
            "vv": validator_version,
            "kind": kind,
            "result": result,
            "detail": json.dumps(detail),
            "report": report_artifact_id,
            "reviewer": reviewer,
        },
    )
    return validation_id


def artifact_row(conn: Connection, artifact_id: UUID) -> Row[Any]:
    """The stored bytes a version would point at. Only a promoted object is acceptable."""
    row = conn.execute(
        text(
            "SELECT id, state, sha256, size_bytes, media_type, object_key FROM artifact "
            "WHERE id = :id"
        ),
        {"id": artifact_id},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such artifact", code="visual.artifact_not_found")
    if row.state != "PROMOTED":
        raise UnprocessableError(
            "The artifact is not promoted, so its bytes may not be durable",
            code="visual.artifact_not_promoted",
            details={"state": row.state},
        )
    return row
