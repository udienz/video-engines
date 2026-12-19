"""The scene-level contract of a render bundle, shared by the renderer and the callers.

The render worker refuses a bundle that breaks these rules (``render.bundle_invalid``). Studio
checks the same rules before it dispatches, so a package that cannot be drawn is held with the
scene named instead of failing after the claim. One module holds the limits so the two sides
cannot drift.
"""

from __future__ import annotations

from typing import Any

MAX_SCENES = 40
MAX_IMAGES = 12  # pictures in one scene of a version 1 bundle
MAX_SHOTS_PER_SCENE = 40  # shots in one scene of a version 2 or later bundle

MISSING_PICTURES_RECOVERY = (
    "Scenes without pictures need a storyboard drawn with compose, or an image for every scene. "
    "Package the approved Video again: a storyboard of compose scenes is drawn from the code."
)


def scene_issues(document: Any) -> list[dict[str, str]]:
    """Return what the renderer would refuse in the scenes of ``document``.

    Each entry has ``path``, ``code``, and a ``message`` the owner can act on. An empty list means
    the scene structure is acceptable; the worker still checks assets, templates, and sizes itself.
    """
    if not isinstance(document, dict):
        return [
            {
                "path": "bundle",
                "code": "bundle.not_object",
                "message": "bundle.json is not an object",
            }
        ]
    scenes = document.get("scenes")
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
        return [
            {
                "path": "scenes",
                "code": "bundle.scene_count",
                "message": f"a bundle holds 1 to {MAX_SCENES} scenes",
            }
        ]
    version = document.get("schema_version")
    issues: list[dict[str, str]] = []
    for index, scene in enumerate(scenes):
        scene_id = scene.get("id") if isinstance(scene, dict) else None
        label = str(scene_id) if isinstance(scene_id, str) else f"#{index + 1}"
        if not isinstance(scene, dict):
            issues.append(
                {
                    "path": f"scenes[{index}]",
                    "code": "bundle.scene_invalid",
                    "message": f"scene {label} is not an object",
                }
            )
        elif version == 1:
            images = scene.get("images")
            if not isinstance(images, list) or not 1 <= len(images) <= MAX_IMAGES:
                count = len(images) if isinstance(images, list) else 0
                issues.append(
                    {
                        "path": f"scenes[{index}].images",
                        "code": "bundle.scene_images",
                        "message": (
                            f"scene {label} has {count} pictures; a scene needs 1 to {MAX_IMAGES}. "
                            + MISSING_PICTURES_RECOVERY
                        ),
                    }
                )
        elif isinstance(version, int) and version >= 2 and "images" not in scene:
            shots = scene.get("shots")
            if not isinstance(shots, list) or not 1 <= len(shots) <= MAX_SHOTS_PER_SCENE:
                issues.append(
                    {
                        "path": f"scenes[{index}].shots",
                        "code": "bundle.scene_shots",
                        "message": f"scene {label} needs 1 to {MAX_SHOTS_PER_SCENE} shots",
                    }
                )
    return issues
