"""The Studio package and workflow contract for production 2D animation."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

STYLE = "cartoon-2d"
CAPABILITY = "media.render.animation"
TEMPLATE = "story-run@1"
WORKFLOW = "production-render-animation"
PROFILE = {
    "schema_version": 5,
    "renderer": "remotion",
    "template": TEMPLATE,
    "width": 1080,
    "height": 1920,
    "fps": 30,
    "capability": CAPABILITY,
}
MAX_DOCUMENT = 2 * 1024 * 1024
MAX_SCENES = 40


def visual_style(conn: Connection, video_id: str) -> str:
    """Resolve the same style for packaging and intake, including an inferred brief style."""
    value = conn.execute(
        text(
            "SELECT COALESCE(NULLIF(r.overrides->>'visual_style','auto'), "
            "(SELECT t.input->'visual_plan'->>'style' FROM studio_task t "
            "WHERE t.request_id=r.request_id AND t.kind='develop' "
            "ORDER BY t.created_at DESC, t.task_id DESC LIMIT 1),'auto') "
            "FROM studio_request r "
            "WHERE r.video_id=:v ORDER BY r.created_at, r.request_id LIMIT 1"
        ),
        {"v": video_id},
    ).scalar_one_or_none()
    return str(value) if value else "auto"


def compatible(path: Path) -> bool:
    """Check the routing profile without extracting archives or executing the packager."""
    try:
        with zipfile.ZipFile(path) as bundle:
            entries = [info for info in bundle.infolist() if info.filename == "bundle.json"]
            if len(entries) != 1 or not 0 < entries[0].file_size <= MAX_DOCUMENT:
                return False
            with bundle.open(entries[0]) as stream:
                data = stream.read(MAX_DOCUMENT + 1)
            if len(data) > MAX_DOCUMENT:
                return False
            document: Any = json.loads(data)
    except (ValueError, OSError, NotImplementedError, RuntimeError, zipfile.BadZipFile):
        return False
    if not isinstance(document, dict) or any(
        document.get(key) != PROFILE[key]
        for key in ("schema_version", "renderer", "width", "height", "fps")
    ):
        return False
    scenes = document.get("scenes")
    return (
        isinstance(scenes, list)
        and 0 < len(scenes) <= MAX_SCENES
        and all(
            isinstance(scene, dict)
            and isinstance(shots := scene.get("shots"), list)
            and len(shots) == 1
            and isinstance(shots[0], dict)
            and shots[0].get("template") == TEMPLATE
            for scene in scenes
        )
    )
