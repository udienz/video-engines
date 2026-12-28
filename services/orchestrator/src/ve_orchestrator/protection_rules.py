"""What other modules need to know about protection, with no imports of its own.

``protection`` imports the workflow machinery, which imports the notifications and digests that
ask these questions; keeping them here avoids the cycle.
"""

from __future__ import annotations

import os


def enabled() -> bool:
    """Protection is on unless ``VE_MEDIA_PROTECTION`` turns it off (development and tests)."""
    raw = os.environ.get("VE_MEDIA_PROTECTION", "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def copies(artifact: str) -> str:
    """SQL for an artifact and its protected copies, to use after ``IN``.

    A decision or a publication of a protected copy is one of the master it was made from.
    ``artifact`` is a column of the caller's own query, never a value.
    """
    return (
        f"(SELECT {artifact} UNION ALL SELECT copy.protected_artifact_id "  # noqa: S608
        f"FROM media_protection copy WHERE copy.source_artifact_id = {artifact} "
        "AND copy.protected_artifact_id IS NOT NULL)"
    )
