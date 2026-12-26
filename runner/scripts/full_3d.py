"""Visual style helpers shared by the isolated editor and the package builder."""

from __future__ import annotations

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


VISUAL_TYPES = ("photo", "ai_image", "model", "render", "vector", "drawing")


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
