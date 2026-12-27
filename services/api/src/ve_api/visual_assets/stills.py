"""The Jolteon still of every model a Video uses, for a ``render`` scene.

One picture a pass, kept beside the version as ``render/hero.png``. It is not a render input of the
model: the package of a Video carries it on its own (``studio.materialize``).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy import text

from ve_api.studio.sculta import BuildError
from ve_api.visual_assets import engines, imports, registry, science, storage
from ve_persistence import audit

log = logging.getLogger(__name__)

ACTOR = audit.Actor("system", "visual-asset-studio")
PATH = "render/hero.png"
WIDTH, HEIGHT = 1080, 1920
_retry: dict[str, float] = {}

_MISSING = text(
    "SELECT v.id, a.object_key FROM visual_requirement r "
    "JOIN visual_asset_version v ON v.id = r.resolved_version_id "
    "JOIN artifact a ON a.id = v.artifact_id AND a.state = 'PROMOTED' "
    "WHERE v.format = 'glb' AND v.status = 'approved' AND NOT EXISTS (SELECT 1 FROM "
    "visual_asset_file f WHERE f.version_id = v.id AND f.relative_path = :path) "
    "ORDER BY r.updated_at DESC LIMIT 50"
)


def render_one(deps: Any) -> str | None:
    """Render the next missing still. Returns its version, or None when there is nothing to do."""
    with deps.engine.connect() as conn:
        rows = conn.execute(_MISSING, {"path": PATH}).all()
    row = next((r for r in rows if _retry.get(str(r.id), 0) <= time.monotonic()), None)
    if row is None:
        return None
    try:
        model = storage.readable_path(deps.store, row.object_key).read_bytes()
        picture = engines.render(model, width=WIDTH, height=HEIGHT)
    except (BuildError, OSError) as exc:  # the scene turns the model instead
        _retry[str(row.id)] = time.monotonic() + science.RETRY_SECONDS
        log.info("no still of version %s: %s", row.id, getattr(exc, "code", exc))
        return None
    stored = imports.store_bytes(deps, picture, media_type="image/png", actor=ACTOR)
    with deps.engine.begin() as conn:
        registry.add_file(
            conn,
            version_id=row.id,
            role="preview",
            relative_path=PATH,
            artifact_id=stored.artifact_id,
            sha256=stored.sha256,
            bytes=stored.size_bytes,
        )
    return str(row.id)
