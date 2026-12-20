"""The narration contract: what the TTS task reads and writes, and when its result may be reused.

``narration.script`` is the text the voice reads (written by the editorial producer);
``audio.narration`` is the result of one synthesis (a zip with ``narration.json`` and one WAV per
scene). The same functions run in the TTS worker and in the orchestrator, so both compute the same
reuse key (docs/architecture/narration-lifecycle.md).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from ve_contracts.canonical import sha256_hex

SCRIPT_TYPE = "narration.script"
AUDIO_TYPE = "audio.narration"
TASK_TYPE = "media.tts"
SCRIPT_SCHEMA_VERSION = 1
AUDIO_SCHEMA_VERSION = 1
MANIFEST_NAME = "narration.json"

# Production synthesis uses Libra exclusively. Historical task parameters remain parseable so
# workers can report an explicit unavailable-engine failure without synthesizing or falling back.
ENGINES = ("libra",)
DEFAULT_ENGINE = "libra"
LIBRA_VOICES = ("nina", "sofia", "aliya", "maya", "omar", "jon", "bob", "sam")
# The languages the production model speaks, as its own config names them. The API offers these,
# so a request is not accepted for a language the voice would refuse after the claim.
LIBRA_LANGUAGES = (
    "id",
    "en",
    "de",
    "fr",
    "es",
    "it",
    "pt",
    "ru",
    "ja",
    "ko",
    "zh",
    "hi",
    "pa",
    "ar",
    "bn",
    "ur",
)
# Model offered by the production TTS worker.
VOICE_MODELS = {
    "libra": "Libra-TTS",
}
# Kept for parsing historical TTS task parameters; these are not exposed as production settings.
NFE_MIN = 8
NFE_MAX = 64
F5_NFE_DEFAULT = 32
PIPER_NFE = NFE_MIN


def text_sha256(text: str) -> str:
    """Hash of one scene's narration, as the voice reads it."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def reuse_key(script_sha256: str, parameters: Mapping[str, Any]) -> str:
    """Identity of a synthesis: the script bytes plus every parameter that shapes the audio.

    A change of narration, pronunciation, engine, model, or step count gives a new key. A change
    that does not reach the audio (pictures, layout, captions style) leaves it as it was.
    """
    return sha256_hex(
        {"task_type": TASK_TYPE, "script": script_sha256, "parameters": dict(parameters)}
    )
