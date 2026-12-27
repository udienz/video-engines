"""The Studio package and workflow contract for production 2D animation."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

STYLE = "cartoon-2d"
STYLE_25D = "cartoon-2.5d"
STYLE_PREFIX = "cartoon-2"
CAPABILITY = "media.render.animation"
TEMPLATE = "story-run@1"
STORY_25D_TEMPLATE = "story-run-2.5d@1"
SCENE_DECK_TEMPLATE = "scene-deck@1"
COMPOSE_TEMPLATE = "compose@1"
COMPOSE_V2_TEMPLATE = "compose@2"
TEMPLATES = (
    TEMPLATE,
    STORY_25D_TEMPLATE,
    SCENE_DECK_TEMPLATE,
    COMPOSE_TEMPLATE,
    COMPOSE_V2_TEMPLATE,
)
STYLE_TEMPLATES = {
    STYLE: (TEMPLATE, SCENE_DECK_TEMPLATE, COMPOSE_TEMPLATE, COMPOSE_V2_TEMPLATE),
    STYLE_25D: (STORY_25D_TEMPLATE, SCENE_DECK_TEMPLATE, COMPOSE_TEMPLATE, COMPOSE_V2_TEMPLATE),
}
WORKFLOW = "production-render-animation"
PROFILE = {
    "schema_version": 5,
    "renderer": "remotion",
    "template": TEMPLATE,
    "width": 1080,
    "height": 1920,
    "fps": 30,
    "capability": CAPABILITY,
    "templates": list(TEMPLATES),
}
MAX_DOCUMENT = 2 * 1024 * 1024
MAX_SCENES = 40
TEMPLATE_CAPABILITY_PREFIX = f"{CAPABILITY}.template."


def workflow_for_style(style: str) -> str | None:
    """Return the isolated render workflow for an animation style."""
    if style in (STYLE, STYLE_25D):
        return WORKFLOW
    if style == "full-3d":
        return "production-render-3d"
    return None


def templates_for_style(style: str) -> tuple[str, ...]:
    return STYLE_TEMPLATES.get(style, ())


def profile_for_style(style: str) -> dict[str, Any] | None:
    templates = templates_for_style(style)
    if not templates:
        return None
    return {**PROFILE, "template": templates[0], "templates": list(templates)}


def template_capability(template: str) -> str:
    if template not in TEMPLATES:
        raise ValueError(f"unsupported animation template: {template}")
    # Workflow capability names follow the contract's dotted-segment syntax; template versions
    # use @ in bundles, so express that delimiter as a version segment here.
    return TEMPLATE_CAPABILITY_PREFIX + template.replace("@", ".v")


def visual_style(conn: Connection, video_id: str) -> str:
    """Resolve the same style for packaging and intake, including an inferred brief style.

    The owner's correction wins over everything: it is the only way a Video held for a style it
    cannot draw continues with the script and assets it already has.
    """
    corrected = conn.scalar(
        text("SELECT visual_style FROM studio_video WHERE video_id = :v"), {"v": video_id}
    )
    if corrected:
        return str(corrected)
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


def _approved_only(shot: dict[str, Any]) -> bool:
    """Whether a shot shows approved files and no drawn shape: a picture, or pictures that move."""
    if "template" not in shot:
        return True
    objects = shot.get("params", {}).get("objects")
    return (
        shot["template"] == COMPOSE_V2_TEMPLATE
        and bool(objects)
        and all(item.get("kind") in ("sprite", "character", "model") for item in objects)
    )


def pictures_only(path: Path) -> bool:
    """True for a readable bundle whose scenes show only approved pictures, clips and models.

    Such a bundle needs no style template: the render worker it asks for follows from its shots.
    """
    try:
        with zipfile.ZipFile(path) as bundle:
            if not 0 < bundle.getinfo("bundle.json").file_size <= MAX_DOCUMENT:
                return False
            document = json.loads(bundle.read("bundle.json"))
        return all(
            "template" not in scene and all(map(_approved_only, scene.get("shots", [])))
            for scene in document["scenes"]
        )
    except (OSError, KeyError, TypeError, ValueError, AttributeError, zipfile.BadZipFile):
        return False


def bundle_templates(path: Path) -> tuple[str, ...] | None:
    """Return one supported v5 template when the animation profile is compatible."""
    try:
        with zipfile.ZipFile(path) as bundle:
            entries = [info for info in bundle.infolist() if info.filename == "bundle.json"]
            if len(entries) != 1 or not 0 < entries[0].file_size <= MAX_DOCUMENT:
                return None
            with bundle.open(entries[0]) as stream:
                data = stream.read(MAX_DOCUMENT + 1)
            if len(data) > MAX_DOCUMENT:
                return None
            document: Any = json.loads(data)
    except (ValueError, OSError, NotImplementedError, RuntimeError, zipfile.BadZipFile):
        return None
    if not isinstance(document, dict) or any(
        document.get(key) != PROFILE[key] for key in ("schema_version", "renderer", "fps")
    ):
        return None
    scenes = document.get("scenes")
    if not isinstance(scenes, list) or not 0 < len(scenes) <= MAX_SCENES:
        return None
    templates: list[str] = []
    for scene in scenes:
        shots = scene.get("shots") if isinstance(scene, dict) else None
        if not isinstance(shots, list) or len(shots) != 1 or not isinstance(shots[0], dict):
            return None
        template = shots[0].get("template")
        if template not in TEMPLATES or (templates and templates[-1] != template):
            return None
        templates.append(template)
    size = document.get("width"), document.get("height")
    portrait = PROFILE["width"], PROFILE["height"]
    if size != portrait and (templates[0] != COMPOSE_TEMPLATE or size != (1920, 1080)):
        return None
    return (templates[0],)


def bundle_size(path: Path) -> tuple[int, int] | None:
    """The declared picture size of a render bundle (``width`` and ``height``), or None."""
    try:
        with zipfile.ZipFile(path) as bundle:
            info = bundle.getinfo("bundle.json")
            if not 0 < info.file_size <= MAX_DOCUMENT:
                return None
            document: Any = json.loads(bundle.read(info))
    except (KeyError, ValueError, OSError, NotImplementedError, RuntimeError, zipfile.BadZipFile):
        return None
    if not isinstance(document, dict):
        return None
    width, height = document.get("width"), document.get("height")
    if type(width) is int and type(height) is int and width > 0 and height > 0:
        return (width, height)
    return None


def compatible(path: Path) -> bool:
    """Check the routing profile without extracting archives or executing the packager."""
    return bundle_templates(path) is not None
