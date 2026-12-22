"""Full 3D authoring checks shared by the isolated editor and the package builder."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def studio_style(task: dict[str, Any]) -> str:
    # The package and corrections carry the effective style directly. On develop it can
    # be inferred from the brief even with an explicit "auto" override.
    inputs = task.get("input") or {}
    plan = inputs.get("visual_plan") or {}
    return str(
        inputs.get("visual_style") or plan.get("style")
        or (task.get("overrides") or {}).get("visual_style") or "auto"
    )


VISUAL_TYPES = ("photo", "ai_image", "drawing")


def visual_choice(scene: dict[str, Any]) -> str | None:
    """What the session chose to show in this scene; None when absent or unknown."""
    visual = scene.get("visual")
    choice = visual.get("type") if isinstance(visual, dict) else None
    return choice if choice in VISUAL_TYPES else None


def template_only(plan: dict[str, Any]) -> bool:
    """A validated all-3D plan supplies its own shots without an image manifest."""
    import visual_plan

    shots = visual_plan.shots_of(plan)
    return bool(shots) and all(
        ((shot.get("animation_brief") or {}).get("render") or {}).get("mode") == "3d"
        for _, shot in shots
    )


def needs_geometry(root: Path) -> bool:
    """Check before collection, while the editor can still create the missing objects."""
    try:
        task = json.loads((root / ".studio/task.json").read_text())
    except (OSError, ValueError):
        return False
    if studio_style(task) != "full-3d":
        return False
    try:
        result = json.loads((root / ".studio/result.json").read_text())
    except (OSError, ValueError):
        # Studio can recover candidate files even if an editor lost the result marker.
        result = {}
    if result.get("outcome") == "needs_human":
        # A technique/asset miss merits a second authoring pass. Never override a verdict.
        reason = str(result.get("reason", ""))
        if re.search(r"unsourced|claim|klaim|unsafe|policy|kebijakan|lisensi|licen[cs]e", reason, re.I):
            return False
        return bool(re.search(r"template|aset|asset|model|objek|object|geometry|geometri|glb|3d", reason, re.I))
    import build_bundle
    import visual_plan

    paths = list((root / "videos").glob("*/scenes.json"))
    if not paths:
        return bool(result.get("outcome") == "done")
    for path in paths:
        scenes = json.loads(path.read_text())
        plan = visual_plan.plan_of(scenes)
        if plan is not None and visual_plan.review(scenes):
            return True
        try:
            doc = build_bundle.studio_story_document(root, path.parent, scenes, files={})
        except build_bundle.BundleError:
            return True
        if doc is not None:
            if any(
                all(obj["kind"] == "label" for obj in shot["params"]["objects"])
                for scene in doc["scenes"] for shot in scene["shots"]
            ):
                return True
            continue
        if not plan or not template_only(plan):
            return True
    return False


if __name__ == "__main__":
    try:
        repair = needs_geometry(Path.cwd())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        # A malformed scene still needs the editor. Never send it on as completed.
        repair = True
    raise SystemExit(3 if repair else 0)
