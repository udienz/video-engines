"""Hear a sentence in the voice of a preset, with the Family's lexicon applied.

A preview is an ordinary workflow instance with one ``media.tts`` task. Task parameters belong to a
workflow definition and an instance cannot override them, so each voice profile gets its own
published definition, named by the hash of the profile (``studio-voice-<hash>``). Publishing the
same profile twice is the same version. The narration is reused when the same text, voice, and
lexicon were spoken before (``tts.reused``), so a repeated preview costs nothing.

Studio does not run a voice. A render worker with the TTS capability must be attached to the
stack; without one the instance waits and the screen says it is waiting.
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, text

from ve_contracts.narration import AUDIO_TYPE, SCRIPT_TYPE

KEY_PREFIX = "studio-voice-"
WAV_ENTRY = re.compile(r"scene\d{1,3}\.wav")
MAX_WAV_BYTES = 64 * 1024 * 1024
MAX_TEXT = 300


def profile_key(profile: dict[str, Any]) -> str:
    canonical = json.dumps(profile, sort_keys=True, separators=(",", ":"))
    return KEY_PREFIX + hashlib.sha256(canonical.encode()).hexdigest()[:12]


def definition(profile: dict[str, Any]) -> dict[str, Any]:
    """A one-task workflow that speaks ``narration.script`` with this voice."""
    return {
        "schema_version": 2,
        "name": profile_key(profile),
        "instance_inputs": [
            {
                "id": "narration-script",
                "asset": {"role": "narration-script"},
                "artifact_type": SCRIPT_TYPE,
                "contract_version": 1,
            }
        ],
        "tasks": [
            {
                "id": "narrate",
                "task_type": "media.tts",
                "task_class": "tts",
                "requires": {"capabilities": ["media.tts"]},
                "parameters": profile,
                "inputs": [
                    {
                        "name": "script",
                        "instance_input": "narration-script",
                        "artifact_type": SCRIPT_TYPE,
                        "contract_version": 1,
                    }
                ],
                "outputs": [
                    {"name": "narration", "artifact_type": AUDIO_TYPE, "contract_version": 1}
                ],
            }
        ],
        "edges": [],
    }


def spoken(text_: str, entries: list[dict[str, Any]]) -> str:
    """The same respelling as ``video-editorial`` ``scripts/lexicon.py`` (whole words, longest
    entry first, one pass); the two files share their test vectors."""
    if not entries:
        return text_
    ordered = sorted(entries, key=lambda e: -len(e["from"]))
    parts = [
        (re.escape(e["from"]), e["to"], 0 if e.get("case") else re.IGNORECASE) for e in ordered
    ]
    pattern = re.compile(
        "|".join(
            f"(?P<g{i}>(?<!\\w){('(?i:' + p + ')') if flag else p}(?!\\w))"
            for i, (p, _, flag) in enumerate(parts)
        )
    )
    return pattern.sub(lambda m: parts[int(m.lastgroup[1:])][1], text_)  # type: ignore[index]


def script_bytes(language: str, narration: str) -> bytes:
    document = {
        "schema_version": 1,
        "language": language,
        "scenes": [{"id": "S1", "narration": narration}],
    }
    return json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")


def first_wav(archive: Path) -> bytes | None:
    """The first scene's WAV of an ``audio.narration`` zip, read with a size limit."""
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            if WAV_ENTRY.fullmatch(info.filename) and info.file_size <= MAX_WAV_BYTES:
                with zf.open(info) as handle:
                    return handle.read(MAX_WAV_BYTES + 1)[:MAX_WAV_BYTES]
    return None


def status(conn: Connection, instance_id: Any) -> dict[str, Any] | None:
    row = conn.execute(
        text(
            "SELECT i.state, i.state_reason_code, i.request, t.state AS task_state, "
            "(SELECT ta.artifact_id FROM task_artifact ta WHERE ta.task_id = t.id "
            "AND ta.role = 'output' LIMIT 1) AS artifact_id "
            "FROM workflow_instance i JOIN task_instance t ON t.workflow_instance_id = i.id "
            "WHERE i.id = :i AND i.request ? 'studio_voice_preview'"
        ),
        {"i": instance_id},
    ).one_or_none()
    if row is None:
        return None
    return {
        "state": row.state,
        "task_state": row.task_state,
        "reason": row.state_reason_code,
        "ready": row.state == "SUCCEEDED" and row.artifact_id is not None,
        "artifact_id": row.artifact_id,
        "video_id": row.request["studio_voice_preview"],
    }


def ensure_published(engine: Engine, profile: dict[str, Any], owner: str) -> str:
    from ve_api import workflows

    key = profile_key(profile)
    workflows.publish(engine, key, definition(profile), owner)
    return key
