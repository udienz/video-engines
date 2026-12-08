"""The ``audio.narration`` archive: one WAV per scene plus ``narration.json``.

The TTS worker writes it once; every later step (render, captions, alignment) reads the same
WAV files from it. The reader treats the archive as untrusted data: only the manifest and the
WAV files it names are read, under fixed names, with size limits.
"""

from __future__ import annotations

import json
import re
import wave
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ve_contracts.narration import AUDIO_SCHEMA_VERSION, MANIFEST_NAME

MAX_MANIFEST_BYTES = 1024 * 1024
MAX_WAV_BYTES = 64 * 1024 * 1024
MAX_SCENES = 40
WAV_NAME = re.compile(r"scene\d{1,3}\.wav")
SHA256 = re.compile(r"[0-9a-f]{64}")

# Writes one narration to a WAV file. It may return the seconds of each sentence, in order.
Speak = Callable[[str, Path], list[float] | None]


class NarrationError(ValueError):
    """The narration archive is not usable."""


class NarrationMismatchError(NarrationError):
    """The audio was spoken from other text than the bundle's narration."""


def sentences(text: str) -> list[str]:
    """Split a narration the way the voice does: after . ! or ? followed by a space."""
    return [part for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part]


def wav_seconds(path: Path) -> float:
    with wave.open(str(path)) as clip:
        return float(clip.getnframes() / clip.getframerate())


def write_archive(target: Path, meta: dict[str, Any], scenes: list[dict[str, Any]]) -> None:
    """Zip the manifest and the WAV files. The same input gives the same bytes."""
    manifest = {
        "schema_version": AUDIO_SCHEMA_VERSION,
        **meta,
        "scenes": [
            {
                "id": scene["id"],
                "file": f"scene{index}.wav",
                "text_sha256": scene["text_sha256"],
                "seconds": round(wav_seconds(scene["wav"]), 3),
                "sentence_seconds": scene.get("sentence_seconds"),
            }
            for index, scene in enumerate(scenes)
        ],
    }
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        entries = [(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=1).encode())]
        entries += [(f"scene{i}.wav", s["wav"].read_bytes()) for i, s in enumerate(scenes)]
        for name, data in entries:
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)


def _read(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError:
        raise NarrationError(f"the narration has no file {name!r}") from None
    if info.file_size > limit:
        raise NarrationError(f"{name!r} is larger than {limit} bytes")
    return archive.read(info)


def read_archive(source: Path, target: Path) -> dict[str, Any]:
    """Validate the archive, extract its WAV files into ``target``, and return the manifest."""
    try:
        with zipfile.ZipFile(source) as archive:
            manifest = json.loads(_read(archive, MANIFEST_NAME, MAX_MANIFEST_BYTES))
            scenes = manifest.get("scenes")
            if manifest.get("schema_version") != AUDIO_SCHEMA_VERSION:
                raise NarrationError("unsupported narration schema_version")
            if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
                raise NarrationError(f"a narration holds 1 to {MAX_SCENES} scenes")
            for index, scene in enumerate(scenes):
                if (
                    not isinstance(scene, dict)
                    or scene.get("file") != f"scene{index}.wav"
                    or not WAV_NAME.fullmatch(scene["file"])
                    or not SHA256.fullmatch(str(scene.get("text_sha256")))
                ):
                    raise NarrationError(f"scene {index} of the narration is malformed")
                spoken = scene.get("sentence_seconds")
                if spoken is not None and (
                    not isinstance(spoken, list)
                    or not all(isinstance(x, int | float) and x > 0 for x in spoken)
                ):
                    raise NarrationError(f"scene {index}: sentence_seconds is a list of seconds")
                (target / scene["file"]).write_bytes(_read(archive, scene["file"], MAX_WAV_BYTES))
    except (zipfile.BadZipFile, json.JSONDecodeError, AttributeError, KeyError) as exc:
        raise NarrationError(f"not a narration archive: {exc}") from None
    return dict(manifest)
