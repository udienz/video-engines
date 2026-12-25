"""Piper narrator: the last-resort fallback voice, used only when a workflow names ``piper``.

Libra is the voice (docs/architecture/narration-lifecycle.md). Nothing falls back to this module by
itself. The ``piper`` package is imported inside ``piper`` so that tests and validation do not
need it.
"""

from __future__ import annotations

import wave
from pathlib import Path

from ve_worker_render.audio_archive import Speak


def piper(voice: Path) -> Speak:
    from piper import PiperVoice  # imported here so tests and validation do not need it

    model = PiperVoice.load(str(voice))

    def speak(text: str, target: Path) -> list[float]:
        seconds: list[float] = []
        with wave.open(str(target), "wb") as out:
            for chunk in model.synthesize(text):  # one chunk per sentence
                if not seconds:
                    out.setframerate(chunk.sample_rate)
                    out.setsampwidth(chunk.sample_width)
                    out.setnchannels(chunk.sample_channels)
                out.writeframes(chunk.audio_int16_bytes)
                seconds.append(len(chunk.audio_int16_array) / chunk.sample_rate)
        return seconds

    return speak
