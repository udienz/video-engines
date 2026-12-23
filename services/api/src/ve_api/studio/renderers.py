"""What each render backend can draw right now, read from the deployed workers.

Remotion and HyperFrames are first-class backends with their own strengths (plan §27): the
advertised feature and template lists are the backend's own, so Studio offers what a worker
actually carries instead of a hardcoded menu. One renderer drawing a feature the other does not is
a capability difference, not a defect; a bundle that names a backend which cannot draw it is
refused by name, never swapped.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, text

from ve_orchestrator import app_settings

CAPABILITY = "media.render"


def gap(conn: Connection, feature: str) -> str | None:
    """Why a bundle may not count on ``feature`` yet, or None when every worker draws it.

    Any render worker may claim the next video, so one that lacks the feature is enough. While no
    worker answers, the last one that did decides: a restart does not change what a video shows.
    """
    rows = conn.execute(
        text(
            "SELECT c.details, w.state IN ('ONLINE', 'DRAINING') AS live "
            "FROM worker_capability c JOIN worker w ON w.id = c.worker_id "
            "WHERE c.capability = :capability AND c.status = 'validated' "
            "ORDER BY live DESC, w.last_heartbeat_at DESC NULLS LAST"
        ),
        {"capability": CAPABILITY},
    ).all()
    counted = [row for row in rows if row.live] or rows[:1]
    if not counted:
        return "no_render_worker"
    for row in counted:
        drawn = (row.details or {}).get("renderer_features") or {}
        if not drawn or any(feature not in names for names in drawn.values()):
            return "render_worker_outdated"
    return None


def options(conn: Connection, lease_seconds: float) -> list[dict[str, Any]]:
    """One entry per backend, merged from every render worker that is still alive."""
    rows = conn.execute(
        text(
            "SELECT c.details FROM worker_capability c JOIN worker w ON w.id = c.worker_id "
            "WHERE c.capability = :capability AND c.status = 'validated' "
            "AND w.state IN ('ONLINE', 'DRAINING') "
            "AND w.last_heartbeat_at > now() - make_interval(secs => :lease)"
        ),
        {"capability": CAPABILITY, "lease": lease_seconds},
    ).scalars()
    features: dict[str, set[str]] = {}
    templates: dict[str, set[str]] = {}
    offered: set[str] = set()
    for details in rows:
        if not isinstance(details, dict):
            continue
        offered.update(str(name) for name in details.get("renderers") or ())
        for field, into in (("renderer_features", features), ("renderer_templates", templates)):
            for name, values in (details.get(field) or {}).items():
                into.setdefault(str(name), set()).update(str(value) for value in values or ())
    return [
        {
            "name": name,
            "available": name in offered,
            "features": sorted(features.get(name, ())),
            "templates": sorted(templates.get(name, ())),
        }
        for name in app_settings.RENDERERS
        if name != "auto"
    ]
