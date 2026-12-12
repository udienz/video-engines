"""A cache of spoken scenes, so that editing one scene speaks one scene.

The whole-script reuse (``narration_reuse``) still decides first: an equal script and equal
parameters take the earlier narration without a task attempt. This cache serves the next case, a
script that changed in some scenes. A scene whose spoken text, voice, and language are unchanged
is copied from an earlier synthesis instead of spoken again, and the archive comes out with the same
bytes as if every scene had been spoken (``docs/studio-st4-report-2026-12-12.md``: per-scene audio
is identical to audio from the whole script, 10 of 10 checks).

Only an engine whose output was measured to be repeatable may use it (``CACHEABLE``); the key holds
the voice revision, so new weights never reuse old audio. A cache problem is never a task problem:
an entry that cannot be read, fails its checksum, or cannot be written is a miss.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any

from ve_contracts.canonical import sha256_hex

log = logging.getLogger("ve_worker_render")

CACHEABLE = frozenset({"libra"})
KEY_VERSION = 1


def key(parameters: dict[str, Any], language: str | None, revision: str, spoken: str) -> str:
    """Identity of one spoken scene: everything that shapes its audio."""
    return sha256_hex(
        {
            "v": KEY_VERSION,
            "parameters": parameters,
            "language": language,
            "revision": revision,
            "text": spoken,
        }
    )


def _paths(root: Path, entry: str) -> tuple[Path, Path]:
    folder = root / entry[:2]
    return folder / f"{entry}.wav", folder / f"{entry}.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(root: Path, entry: str, target: Path) -> list[float] | None:
    """Copy the cached WAV to ``target`` and return its sentence seconds, or None on a miss."""
    wav, meta = _paths(root, entry)
    try:
        info = json.loads(meta.read_text(encoding="utf-8"))
        if info.get("wav_sha256") != _sha256(wav):
            log.warning("scene cache entry failed its checksum: %s", entry)
            return None
        seconds = info["sentence_seconds"]
        if not isinstance(seconds, list) or not all(isinstance(x, int | float) for x in seconds):
            return None
        shutil.copyfile(wav, target)
        return [float(x) for x in seconds]
    except (OSError, ValueError, KeyError):
        return None


def store(root: Path, entry: str, source: Path, seconds: list[float]) -> None:
    """Add one spoken scene. The WAV is written first, the checksum file last, both atomically."""
    wav, meta = _paths(root, entry)
    try:
        wav.parent.mkdir(parents=True, exist_ok=True)
        part = wav.with_suffix(f".wav.{os.getpid()}.part")
        shutil.copyfile(source, part)
        os.replace(part, wav)
        note = meta.with_suffix(f".json.{os.getpid()}.part")
        note.write_text(
            json.dumps({"wav_sha256": _sha256(wav), "sentence_seconds": seconds}), encoding="utf-8"
        )
        os.replace(note, meta)
    except OSError as exc:
        log.warning("scene cache not written: %s", exc)
