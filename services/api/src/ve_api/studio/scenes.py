"""Scenes: what each one should show, and the options for its picture.

A scene belongs to a Family (its Videos share the brief). ``sync_scenes`` reads a Video's
``scenes.json`` and asset manifest after every change to them. The brief is the scene's own
``visual_brief`` or, when it has none, the manifest's description of its first asset; the strategy
is the kind of the first shot of the Video's visual plan, when there is one. A locked asset is
never replaced by a task: when the brief changes, it is marked ``stale_upstream`` and stays.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import Connection, text

from ve_api.studio import ingest
from ve_api.studio.queue import Attempt
from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit
from ve_persistence.schema import STUDIO_SCENE_STRATEGIES

SYSTEM = audit.Actor("system", "studio-scenes")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
SCENE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# | AST-X | `file` | size | `sha256` | role | ...
MANIFEST_ROW = re.compile(
    r"^\|\s*(AST-[A-Za-z0-9_-]+)\s*\|\s*`([^`]+)`\s*\|\s*(\d+)\s*\|\s*`([0-9a-f]{64})`\s*\|\s*([^|]*?)\s*\|",
    re.MULTILINE,
)


def manifest_rows(body: str) -> dict[str, dict[str, str]]:
    return {
        m.group(1): {
            "file": m.group(2),
            "size": m.group(3),
            "sha256": m.group(4),
            "role": m.group(5),
        }
        for m in MANIFEST_ROW.finditer(body)
    }


def candidate_prefix(video_id: str, scene_id: str) -> str:
    return f"videos/{video_id}/assets/candidates/{scene_id}/"


def sync_scenes(conn: Connection, video_id: str, docs: dict[str, str]) -> int:
    """Store the scenes of a Video and link its assets to them. Returns the number of scenes.

    The briefs belong to the Family, written in the language of its first Video: a translation
    links its own assets to the scenes but never rewrites a brief or marks a picture stale.
    """
    try:
        plan = json.loads(docs["scenes"])
        scenes = plan["scenes"]
    except (KeyError, ValueError, TypeError):
        return 0
    family_id = conn.execute(
        text("SELECT family_id FROM studio_video WHERE video_id = :v"), {"v": video_id}
    ).scalar_one_or_none()
    if family_id is None or not isinstance(scenes, list):
        return 0
    first = conn.execute(
        text("SELECT video_id FROM studio_video WHERE family_id = :f ORDER BY created_at LIMIT 1"),
        {"f": family_id},
    ).scalar_one()
    owns_briefs = first == video_id
    manifest = manifest_rows(docs.get("asset_manifest", ""))
    shots: dict[str, str] = {}
    for item in ((plan.get("video") or {}).get("visual_plan") or {}).get("scenes") or []:
        kinds = [s.get("kind") for s in item.get("shots", []) if isinstance(s, dict)]
        if item.get("id") and kinds and kinds[0] in STUDIO_SCENE_STRATEGIES:
            shots[item["id"]] = kinds[0]
    for position, scene in enumerate(scenes):
        scene_id = str(scene.get("id", ""))
        if not scene_id:
            continue
        ids = [a for a in scene.get("assets", []) if isinstance(a, str)]
        brief = scene.get("visual_brief") or next(
            (manifest[a]["role"] for a in ids if a in manifest and manifest[a]["role"] != "—"), None
        )
        old = conn.execute(
            text("SELECT visual_brief FROM studio_scene WHERE family_id = :f AND scene_id = :s"),
            {"f": family_id, "s": scene_id},
        ).one_or_none()
        if owns_briefs or old is None:
            conn.execute(
                text(
                    "INSERT INTO studio_scene (family_id, scene_id, position, visual_brief, "
                    "strategy) VALUES (:f, :s, :p, :b, :k) ON CONFLICT (family_id, scene_id) "
                    "DO UPDATE SET position = :p, "
                    "visual_brief = COALESCE(:b, studio_scene.visual_brief), "
                    "strategy = COALESCE(:k, studio_scene.strategy), updated_at = now()"
                ),
                {
                    "f": family_id,
                    "s": scene_id,
                    "p": position,
                    "b": brief,
                    "k": shots.get(scene_id),
                },
            )
        if (
            owns_briefs
            and old is not None
            and brief is not None
            and old.visual_brief not in (None, brief)
        ):
            conn.execute(
                text(
                    "UPDATE studio_asset SET stale_upstream = true WHERE locked "
                    "AND candidate_of IS NULL AND superseded_by IS NULL AND scene_id = :s "
                    "AND scope_type = 'video' AND scope_id IN "
                    "(SELECT video_id FROM studio_video WHERE family_id = :f)"
                ),
                {"s": scene_id, "f": family_id},
            )
        for asset_id in ids:
            if asset_id not in manifest:
                continue
            conn.execute(
                text(
                    "UPDATE studio_asset SET scene_id = :s WHERE scope_type = 'video' "
                    "AND scope_id = :v AND path = :p AND superseded_by IS NULL "
                    "AND candidate_of IS NULL AND scene_id IS DISTINCT FROM :s"
                ),
                {
                    "s": scene_id,
                    "v": video_id,
                    "p": f"videos/{video_id}/assets/{manifest[asset_id]['file']}",
                },
            )
    return len(scenes)


def after_scene_visual(conn: Connection, attempt: Attempt, now: datetime) -> int:
    """The files of a scene_visual task are options for one scene, never a replacement."""
    task: Any = conn.execute(
        text("SELECT input FROM studio_task WHERE task_id = :t"), {"t": attempt.task_id}
    ).scalar_one()
    video_id, scene_id, current = str(attempt.video_id), task["scene_id"], task["asset_id"]
    exists = conn.execute(
        text(
            "SELECT 1 FROM studio_asset WHERE id = CAST(:a AS uuid) AND scope_type = 'video' "
            "AND scope_id = :v AND candidate_of IS NULL AND superseded_by IS NULL"
        ),
        {"a": current, "v": video_id},
    ).first()
    if exists is None:
        raise UnprocessableError(
            "The asset this task was to replace is no longer in use", code="studio.asset_changed"
        )
    prefix = candidate_prefix(video_id, scene_id)
    made = conn.execute(
        text(
            "UPDATE studio_asset SET scene_id = :s, candidate_of = CAST(:a AS uuid), "
            "provenance = provenance || CAST(:p AS jsonb) WHERE scope_type = 'video' "
            "AND scope_id = :v AND left(path, :n) = :prefix AND superseded_by IS NULL "
            "AND candidate_of IS NULL RETURNING id"
        ),
        {
            "s": scene_id,
            "a": current,
            "v": video_id,
            "prefix": prefix,
            "n": len(prefix),
            "p": json.dumps(
                {
                    "source": "scene_visual",
                    "task_id": str(attempt.task_id),
                    "brief": task.get("visual_brief"),
                    "notes": task.get("notes"),
                }
            ),
        },
    ).all()
    if not made:
        raise UnprocessableError("The task made no options", code="studio.no_candidates")
    audit.record(
        conn,
        actor=SYSTEM,
        action="studio.scene.candidates",
        entity_type="studio_video",
        entity_id=video_id,
        after={"scene": scene_id, "candidates": len(made)},
    )
    return len(made)


def check_scene_files(video_id: str, scene_id: str, paths: list[str]) -> None:
    """A scene_visual task may write only into its scene's folder of options."""
    if not SCENE_ID.fullmatch(scene_id):
        raise ingest.bad_path(scene_id, "is not a scene id")
    prefix = candidate_prefix(video_id, scene_id)
    for path in paths:
        name = path.removeprefix(prefix)
        if (
            not path.startswith(prefix)
            or not SAFE_NAME.fullmatch(name)
            or PurePosixPath(name).suffix.lower() not in IMAGE_SUFFIXES
        ):
            raise ingest.bad_path(
                path, f"a scene task writes only PNG, JPEG, or WebP files directly under {prefix}"
            )
