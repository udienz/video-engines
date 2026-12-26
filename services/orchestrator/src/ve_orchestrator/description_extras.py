"""Lines the publisher adds to a description: chapters of a long video, and hashtags.

Both are derived from what the video already has, so nobody types them. Each is left out when it
does not fit; neither one ever stops an upload, and the owner's text is never cut.
"""

from __future__ import annotations

import json
import re
import zipfile
from collections.abc import Mapping, Sequence
from typing import Any

MIN_VIDEO_SECONDS = 180.0  # shorter than this is a Short: no chapters
MIN_CHAPTER_SECONDS = 10.0  # YouTube ignores all chapters when one is shorter
MIN_CHAPTERS = 3
MAX_HASHTAGS = 3
MAX_TITLE = 60


def scene_titles(path: str) -> dict[str, str]:
    """``scene id -> on-screen text`` of a render bundle; empty when it cannot be read."""
    try:
        with zipfile.ZipFile(path) as archive:
            scenes = json.loads(archive.read("bundle.json"))["scenes"]
        return {
            str(s["id"]): str(s["screen_text"])
            for s in scenes
            if isinstance(s.get("screen_text"), str)
        }
    except (OSError, KeyError, TypeError, ValueError, AttributeError, zipfile.BadZipFile):
        return {}


def chapters(timeline: Any, titles: Mapping[str, str]) -> str:
    """One ``m:ss title`` line per chapter, or nothing when YouTube would not show them."""
    try:
        end = float(timeline[-1]["end_seconds"])
        starts = [(float(s["start_seconds"]), titles.get(str(s["id"]), "")) for s in timeline]
    except (IndexError, KeyError, TypeError, ValueError):
        return ""
    if end < MIN_VIDEO_SECONDS:
        return ""
    found: list[tuple[int, str]] = []
    for at, title in starts:
        title = " ".join(re.sub(r"[<>\x00-\x1f\x7f]", " ", title).split())[:MAX_TITLE]
        if not title:
            continue
        second = int(at) if found else 0
        if not found or (second - found[-1][0] >= MIN_CHAPTER_SECONDS and title != found[-1][1]):
            found.append((second, title))
    if found and end - found[-1][0] < MIN_CHAPTER_SECONDS:
        found.pop()
    if len(found) < MIN_CHAPTERS:
        return ""
    return "\n".join(f"{_clock(second)} {title}" for second, title in found)


def _clock(second: int) -> str:
    hours, rest = divmod(second, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def hashtags(tags: Sequence[str] | None) -> str:
    """The first tags as hashtags."""
    words = [re.sub(r"\W", "", tag) for tag in tags or ()]
    return " ".join(f"#{w}" for w in list(dict.fromkeys(w for w in words if w))[:MAX_HASHTAGS])


def extend(
    description: str | None,
    tags: Sequence[str] | None,
    timeline: Any,
    titles: Mapping[str, str],
    limit: int,
) -> str | None:
    """The description with chapters and hashtags that fit in ``limit`` bytes.

    A description that already has timestamps or a hashtag keeps only its own.
    """
    result = description or ""
    blocks = []
    if not re.search(r"(?m)^\s*(\d+:)?\d{1,2}:\d{2}\s", result):
        blocks.append(chapters(timeline, titles))
    if not re.search(r"(?<!\S)#\w", result):
        blocks.append(hashtags(tags))
    for block in blocks:
        candidate = f"{result}\n\n{block}" if result else block
        if block and len(candidate.encode()) <= limit:
            result = candidate
    return result or description
