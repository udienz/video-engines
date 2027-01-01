"""Production skills: the verified skills a Studio request may tell an editor session to follow.

The catalogue is the one registry: system skills from the runner bundle (pinned by
``runner/provenance.json``) plus the enabled, validated custom skills managed from the dashboard.
Internal workflow skills (``user-invocable: false``) stay out of the owner's selector, and an
untrusted or modified skill is listed as unavailable instead of being used. ``selectable`` is the
single eligibility rule: the selector, the preflight, and the schedule refusal all use it.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import Connection

from ve_api.skill_lifecycle import custom_metas
from ve_api.visual_assets.skills import SkillMeta, production_skills

AUTOMATIC = "auto"
DEFAULT = "ve-explainer"
STORY = "video-write"  # the short skill for a story or a finished script
STYLES = (AUTOMATIC, "cartoon-2d", "cartoon-2.5d", "full-3d")


def compatible_styles(meta: SkillMeta) -> list[str]:
    return list(meta.styles or STYLES[1:])


def style_conflict(meta: SkillMeta, style: str | None, locale: str = "id") -> str | None:
    allowed = compatible_styles(meta)
    if style and style != AUTOMATIC and style not in allowed:
        if locale == "en":
            return (
                f"Skill {meta.name} does not fit the visual style {style}. "
                f"Choose {', '.join(allowed)} or another skill."
            )
        return (
            f"Skill {meta.name} tidak cocok dengan gaya visual {style}. "
            f"Pilih gaya {', '.join(allowed)} atau pilih skill lain."
        )
    return None


def catalogue(settings: Any, conn: Connection | None = None) -> list[SkillMeta]:
    """The production skills a Studio request may follow, system and custom together."""
    system = production_skills(
        Path(str(settings.studio_skills_dir)),
        Path(str(settings.studio_skills_provenance)),
    )
    if conn is None:
        return system
    # An enabled, validated custom skill replaces the bundle skill of the same name; when it is
    # disabled or fails validation the bundle skill is listed again.
    custom = [meta for meta in custom_metas(conn) if meta.user_invocable]
    replaced = {meta.name for meta in custom}
    kept = [meta for meta in system if meta.name not in replaced]
    return sorted(kept + custom, key=lambda meta: meta.name)


def selectable(meta: SkillMeta) -> bool:
    """Whether a Studio request may choose this skill: invocable, pinned, and verified."""
    return meta.user_invocable and meta.trusted and meta.digest is not None


def selected(value: object) -> str | None:
    """The skill name a request or schedule chose, or ``None`` for Automatic."""
    if not isinstance(value, str):
        return None
    name = value.strip()
    return None if name in ("", AUTOMATIC) else name


def default(skills: Sequence[SkillMeta]) -> SkillMeta | None:
    """The verified skill Automatic follows when the bundle provides it."""
    meta = next((item for item in skills if item.name == DEFAULT), None)
    return meta if meta is not None and selectable(meta) else None


def automatic(
    skills: Sequence[SkillMeta], preset_key: str, input_type: str, style: str | None
) -> SkillMeta | None:
    """The skill Automatic follows: the short one for a story or a finished script, else default.

    A story preset or a script the owner wrote does not need the mechanism planning of the default
    skill. When the short skill is missing, unverified or does not fit the style, the default one
    stands in, so Automatic never blocks a video.
    """
    if preset_key.startswith("storytelling") or input_type == "raw_script":
        meta = next((item for item in skills if item.name == STORY), None)
        if meta is not None and selectable(meta) and style_conflict(meta, style) is None:
            return meta
    return default(skills)
