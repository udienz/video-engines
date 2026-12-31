"""What a held Studio task means and what the owner does about it.

``hold_reasons.json`` is the one list: the dashboard shows ``meaning``, ``action`` and ``link``
(translated by the dashboard's catalog), and agents read ``agent``
(docs/agents/troubleshoot.md). A code without an entry gets the ``*`` entry, never silence.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

REASONS: dict[str, dict[str, str | None]] = json.loads(
    Path(__file__).with_suffix(".json").read_text("utf-8")
)


class HoldHelp(BaseModel):
    code: str | None
    meaning: str
    action: str
    link: str | None
    link_label: str | None


def help_for(code: str | None) -> HoldHelp:
    entry = REASONS.get(code or "*") or REASONS["*"]
    return HoldHelp.model_validate({**entry, "code": code})
