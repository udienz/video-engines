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
