"""The Jolteon still of a model, for the ``render`` scenes of a Video.

One picture a pass, kept beside the version, one file per frame shape. It is not a render input of
the model: the package of a Video carries it on its own (``studio.materialize``). A package waits
for the still of its own ``render`` scenes (``pending``), for minutes at most. A still that fails is
recorded on the version, and the scene turns the model instead.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from ve_api.studio.sculta import BuildError
from ve_api.visual_assets import engines, imports, registry, science, storage
from ve_persistence import audit

log = logging.getLogger(__name__)

ACTOR = audit.Actor("system", "visual-asset-studio")
VALIDATOR = "visual.still@1"
PORTRAIT, LANDSCAPE = "render/hero.png", "render/hero-landscape.png"
SIZES = {PORTRAIT: (1080, 1920), LANDSCAPE: (1920, 1080)}
MAX_ATTEMPTS = 3
WAIT = timedelta(minutes=15)  # counted from the moment the scene got its model


@dataclass(frozen=True)
class Wanted:
    """A still a scene asked for and no version has yet."""

    version_id: UUID
    object_key: str
    concept: str
    path: str
    since: datetime
    failures: int
    failed_at: datetime | None


def path_for(document: dict[str, Any]) -> str:
    """The still that fits the frame of a ``scenes.json``."""
    wide = int(document.get("width") or 1080) > int(document.get("height") or 1920)
    return LANDSCAPE if wide else PORTRAIT


def wanted(conn: Connection, video_id: str | None = None) -> list[Wanted]:
    """The missing stills of the ``render`` scenes of current revisions, the newest needs first."""
    from ve_api.studio import visuals  # cycle at import time

    rows = conn.execute(
        text(
            "SELECT r.video_id, r.concept, r.scene_ids, r.updated_at, v.id, a.object_key, "
            "ARRAY(SELECT f.relative_path FROM visual_asset_file f WHERE f.version_id = v.id "
            "AND f.role = 'preview') AS made FROM visual_requirement r "
            "JOIN studio_video s ON s.video_id = r.video_id "
            "AND s.video_revision = r.video_revision "
            "JOIN visual_asset_version v ON v.id = r.resolved_version_id "
            "JOIN artifact a ON a.id = v.artifact_id AND a.state = 'PROMOTED' "
            "WHERE v.format = 'glb' AND v.status = 'approved' "
            "AND (CAST(:v AS text) IS NULL OR r.video_id = :v) "
            "AND NOT EXISTS (SELECT 1 FROM visual_asset_file f WHERE f.version_id = v.id "
            "AND f.relative_path = :portrait AND EXISTS (SELECT 1 FROM visual_asset_file g "
            "WHERE g.version_id = v.id AND g.relative_path = :landscape)) "
            "ORDER BY r.updated_at DESC, r.requirement_key LIMIT 50"
        ),
        {"v": video_id, "portrait": PORTRAIT, "landscape": LANDSCAPE},
    ).all()
    documents: dict[str, dict[str, Any]] = {}
    found: dict[tuple[UUID, str], Wanted] = {}
    for row in rows:
        if row.video_id not in documents:
            documents[row.video_id] = visuals.scenes_of(conn, row.video_id)
        document = documents[row.video_id]
        path = path_for(document)
        asked = any(
            scene.get("id") in (row.scene_ids or [])
            and (scene.get("visual") or {}).get("type") == "render"
            for scene in document.get("scenes", [])
        )
        if not asked or path in row.made or (row.id, path) in found:
            continue
        failed = conn.execute(
            text(
                "SELECT count(*) AS n, max(created_at) AS at FROM visual_asset_validation "
                "WHERE version_id = :v AND validator_version = :vv AND detail->>'still' = :p"
            ),
            {"v": row.id, "vv": VALIDATOR, "p": path},
        ).one()
        found[row.id, path] = Wanted(
            row.id, row.object_key, row.concept, path, row.updated_at, failed.n, failed.at
        )
    return list(found.values())


def pending(conn: Connection, video_id: str, now: datetime) -> list[str]:
    """The objects whose still a package should wait for. A failed or late one is not waited for."""
    if not engines.installed("jolteon"):
        return []
    return sorted(
        {w.concept for w in wanted(conn, video_id) if not w.failures and w.since + WAIT > now}
    )


def render_one(deps: Any, now: datetime) -> str | None:
    """Render the next missing still. Returns its version, or None when there is nothing to do."""
    if not engines.installed("jolteon"):
        return None
    again = now - timedelta(seconds=science.RETRY_SECONDS)
    with deps.engine.connect() as conn:
        need = next(
            (
                w
                for w in wanted(conn)
                if w.failures < MAX_ATTEMPTS and (w.failed_at is None or w.failed_at < again)
            ),
            None,
        )
    if need is None:
        return None
    width, height = SIZES[need.path]
    try:
        model = storage.readable_path(deps.store, need.object_key).read_bytes()
        picture = engines.render(model, width=width, height=height)
    except (BuildError, OSError) as exc:  # the scene turns the model instead
        code = str(getattr(exc, "code", type(exc).__name__))
        log.warning("no still of version %s: %s", need.version_id, code)
        with deps.engine.begin() as conn:
            registry.record_validation(
                conn,
                version_id=need.version_id,
                validator_version=VALIDATOR,
                kind="visual",
                result="warn",
                detail={
                    "still": need.path,
                    "reason_code": code,
                    "error": str(getattr(exc, "detail", exc))[:500],
                    "fallback": "the scene turns the model",
                },
            )
        return None
    stored = imports.store_bytes(deps, picture, media_type="image/png", actor=ACTOR)
    with deps.engine.begin() as conn:
        registry.add_file(
            conn,
            version_id=need.version_id,
            role="preview",
            relative_path=need.path,
            artifact_id=stored.artifact_id,
            sha256=stored.sha256,
            bytes=stored.size_bytes,
        )
    return str(need.version_id)
