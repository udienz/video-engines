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

# The voice engines. F5 is the voice today and Libra (one model, 16 languages, the language read
# from the script) is the engine that replaces it; Piper is the last-resort fallback and is used
# only when a workflow names it. Nothing picks another engine because one is missing.
ENGINES = ("f5", "libra", "piper")
DEFAULT_ENGINE = "f5"
LIBRA_VOICES = ("nina", "sofia", "aliya", "maya", "omar", "jon", "bob", "sam")
# The one model each engine's worker offers: the worker refuses any other name with
# ``tts.model_mismatch``. Piper's is the stem of the voice file the image ships
# (``VE_RENDER_VOICE``). The Studio production settings offer exactly these, so a model that no
# worker has cannot be saved (tests/unit/test_render_libra.py keeps them equal to the workers').
VOICE_MODELS = {
    "f5": "F5-TTS-INDO-FINETUNE-V2",
    "libra": "Libra-TTS",
    "piper": "id_ID-news_tts-medium",
}
# Diffusion steps of F5 (``TtsParameters.nfe``). ``F5_NFE_DEFAULT`` is the step count a Studio F5
# profile gets when none is set (``production-render`` names Libra now). Piper ignores the steps but
# the parameter model requires them, so a Piper profile carries the lowest value.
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
