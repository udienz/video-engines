"""Reads the front matter of a Video Editorial checkout.

The scanner reports where each artifact lives (ID, revision, stage, Topic, path, commit). The
title and the editorial status are Video Editorial's to report, so they are not read here.

Only the top-level ``key: value`` lines between the first two ``---`` lines are read; the file
body and nested values are ignored, and nothing in the repository is executed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# folder -> (artifact type, front matter key that holds its ID, ID prefix)
LAYOUT_VIDEO_EDITORIAL: dict[str, tuple[str, str, str]] = {
    "topics": ("topic", "topic_id", "TOP-"),
    "research/packages": ("research", "research_id", "RES-"),
    "concepts": ("concept", "concept_id", "CON-"),
    "story-treatments": ("treatment", "treatment_id", "TRT-"),
    "deliverables": ("deliverable", "deliverable_id", "DEL-"),
    "production-handoffs": ("handoff", "handoff_id", "PH-"),
}
# Used when a file carries no ``revision``: most artifact types are not versioned.
DEFAULT_REVISION = "1"
_KEY = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):[ \t]*(.*)$")


@dataclass(frozen=True)
class Found:
    package_id: str
    package_revision: str
    artifact_type: str
    topic_id: str | None
    path: str


def front_matter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    values: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return values
        match = _KEY.match(line)
        if match:
            values[match.group(1)] = _unquote(match.group(2).strip())
    return {}  # never closed: not front matter


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def scan(root: Path, *, max_files: int, max_file_bytes: int) -> list[Found]:
    """Every artifact in the checkout, and a Topic for each one that names it."""
    raw: list[tuple[str, dict[str, str], str, str]] = []
    count = 0
    for folder, (kind, key, prefix) in LAYOUT_VIDEO_EDITORIAL.items():
        base = root / folder
        if not base.is_dir():
            continue
        # Only files directly in the folder: assets and indexes live in subfolders or are not IDs.
        for path in sorted(base.glob(f"{prefix}*.md")):
            if path.is_symlink() or not path.is_file():
                continue
            count += 1
            if count > max_files:
                raise ValueError(f"more than {max_files} artifact files")
            with path.open("rb") as handle:
                head = handle.read(max_file_bytes + 1)
            if len(head) > max_file_bytes:
                continue
            meta = front_matter(head.decode("utf-8", errors="replace"))
            if meta.get(key):
                raw.append((kind, meta, key, path.relative_to(root).as_posix()))
    topic_of_deliverable = {
        meta["deliverable_id"]: meta["topic_id"]
        for kind, meta, _, _ in raw
        if kind == "deliverable" and meta.get("topic_id")
    }
    found = []
    for kind, meta, key, rel in raw:
        topic = meta.get("topic_id") if kind != "topic" else None
        if kind == "handoff" and not topic:
            topic = topic_of_deliverable.get(meta.get("deliverable_id", ""))
        found.append(
            Found(
                package_id=meta[key],
                package_revision=meta.get("revision") or DEFAULT_REVISION,
                artifact_type=kind,
                topic_id=topic or None,
                path=rel,
            )
        )
    return found
