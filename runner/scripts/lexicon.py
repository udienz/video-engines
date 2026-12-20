#!/usr/bin/env python3
"""Pronunciation lexicon: respell words in the narration the voice reads, never in the captions.

Two files feed it: `config/lexicon/<language>.json` (all Videos in that language) and
`families/<slug>/lexicon.json` (one Family; its entries win). Each is
`{"entries": [{"from": "NASA", "to": "nasa", "case": false}]}`. `case: true` makes the match
case-sensitive. A word matches whole, longest entry first. The deliverable and the on-screen text
keep the original spelling; only `narration.script` changes, so the audio key changes with it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import cast

LANGUAGE = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})*")
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")

MAX_ENTRIES = 500
MAX_TEXT = 80


class LexiconError(ValueError):
    pass


def parse(data: str, source: str) -> list[dict]:
    try:
        entries = json.loads(data)["entries"]
    except (ValueError, KeyError, TypeError) as exc:
        raise LexiconError(f"{source}: expected an object with an 'entries' list") from exc
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise LexiconError(f"{source}: at most {MAX_ENTRIES} entries")
    seen = set()
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or set(entry) - {"from", "to", "case"}
            or not isinstance(entry.get("from"), str)
            or not isinstance(entry.get("to"), str)
            or not 1 <= len(entry["from"]) <= MAX_TEXT
            or not 1 <= len(entry["to"]) <= MAX_TEXT
            or not isinstance(entry.get("case", False), bool)
        ):
            raise LexiconError(f"{source}: each entry needs text 'from' and 'to' (1 to {MAX_TEXT} characters)")
        key = (entry["from"], bool(entry.get("case")))
        if key in seen:
            raise LexiconError(f"{source}: {entry['from']!r} appears twice")
        seen.add(key)
    return entries


def load(root: Path, language: str, family_slug: str | None) -> list[dict]:
    """Entries for one Video: the language's, then the Family's (which replace the same word)."""
    # Both names come from files a session wrote: check them before they become part of a path.
    if not LANGUAGE.fullmatch(language or ""):
        raise LexiconError(f"not a language code: {language!r}")
    if family_slug is not None and not SLUG.fullmatch(family_slug):
        raise LexiconError(f"not a Family slug: {family_slug!r}")
    merged: dict[tuple[str, bool], dict] = {}
    paths = [root / "config" / "lexicon" / f"{language.split('-')[0]}.json"]
    if family_slug:
        paths.append(root / "families" / family_slug / "lexicon.json")
    base = root.resolve()
    for path in paths:
        if base not in path.resolve().parents:
            raise LexiconError(f"{path} is outside the repository")
        if path.is_file() and not path.is_symlink():
            for entry in parse(path.read_text(encoding="utf-8"), str(path.relative_to(root))):
                merged[(entry["from"].casefold() if not entry.get("case") else entry["from"], bool(entry.get("case")))] = entry
    return list(merged.values())


def apply(text: str, entries: list[dict]) -> str:
    """Replace whole words, longest entry first, in one pass so one replacement is never re-read."""
    if not entries:
        return text
    ordered = sorted(entries, key=lambda e: -len(e["from"]))
    parts = [
        (f"(?<!\\w){re.escape(e['from'])}(?!\\w)", e["to"], 0 if e.get("case") else re.IGNORECASE)
        for e in ordered
    ]
    pattern = re.compile(
        "|".join(f"(?P<g{i}>{('(?i:' + p + ')') if flag else p})" for i, (p, _, flag) in enumerate(parts))
    )
    return pattern.sub(lambda m: parts[int(cast(str, m.lastgroup)[1:])][1], text)
