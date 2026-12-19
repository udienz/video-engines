"""Production skills: the verified skills a Studio request may tell an editor session to follow.

The index is the one in ``visual_assets.skills``: frontmatter only, pinned by
``runner/provenance.json``. Internal workflow skills (``user-invocable: false``) stay out of the
owner's selector, and an untrusted or modified skill is listed as unavailable instead of being used.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ve_api.visual_assets.skills import SkillMeta, production_skills

AUTOMATIC = "auto"


def catalogue(settings: Any) -> list[SkillMeta]:
    """The production skills the installed bundle carries, verified against its provenance."""
    return production_skills(
        Path(str(settings.studio_skills_dir)),
        Path(str(settings.studio_skills_provenance)),
    )


def selected(value: object) -> str | None:
    """The skill name a request or schedule chose, or ``None`` for Automatic."""
    if not isinstance(value, str):
        return None
    name = value.strip()
    return None if name in ("", AUTOMATIC) else name
