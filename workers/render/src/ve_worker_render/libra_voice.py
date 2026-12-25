"""Libra TTS narrator: the same ``Speak`` interface as Piper, run on the CPU through ONNX.

One model speaks 16 languages, so the language comes from the narration script, not from the
workflow. The ``libra_tts`` package is imported inside ``libra`` so that tests and validation do not
need it. The weights are a local folder baked into the image at a pinned revision; the worker has
no route to the Hub.
"""

from __future__ import annotations

import os
import wave
from pathlib import Path

from ve_worker_render.audio_archive import Speak, sentences

VOICE = "Libra-TTS"
# The Hub revision of the weights in the image (the ARG in worker-render.Dockerfile). A scene cached
# under another revision is never reused; a test keeps this equal to the Dockerfile.
REVISION = "a29b9e64155bffd08966f180502ca412cb358c92"
VOICES = ("nina", "sofia", "aliya", "maya", "omar", "jon", "bob", "sam")
SEED = 0
PAUSE_SECONDS = 0.25  # silence after each sentence but the last; counted in that sentence


def threads(fraction: float, available: int | None = None) -> int:
    """CPU threads for a share of the cores this process may use; at least one."""
    cores = available if available is not None else len(os.sched_getaffinity(0))
    return max(1, int(cores * fraction))


def model_files(model_dir: Path) -> list[Path]:
    return [
        model_dir / "config.json",
        model_dir / "tokenizer.json",
        *(model_dir / "onnx" / f"{name}.onnx" for name in ("talker", "predictor", "decoder")),
    ]


def languages(model_dir: Path) -> set[str]:
    """The ISO codes this model speaks, read from its own config."""
    import json

    return set(json.loads((model_dir / "config.json").read_text(encoding="utf-8"))["languages"])


def libra(model_dir: Path, voice: str, lang: str, threads: int) -> Speak:
    from libra_tts import LibraTTS

    model = LibraTTS(str(model_dir), backend="onnx", threads=threads)

    def speak(text: str, target: Path) -> list[float]:
        """One WAV for the scene; one duration per sentence, so captions can be timed."""
        seconds: list[float] = []
        parts = sentences(text)
        with wave.open(str(target), "wb") as out:
            out.setsampwidth(2)
            out.setnchannels(1)
            out.setframerate(model.sample_rate)
            for index, sentence in enumerate(parts):
                audio = model.synthesize(sentence, voice=voice, lang=lang, seed=SEED)
                # The model returns float samples in [-1, 1] as a numpy array.
                out.writeframes((audio.clip(-1.0, 1.0) * 32767).astype("<i2").tobytes())
                length = len(audio)
                if index < len(parts) - 1:
                    gap = int(PAUSE_SECONDS * model.sample_rate)
                    out.writeframes(b"\0\0" * gap)
                    length += gap
                seconds.append(length / model.sample_rate)
        return seconds

    return speak
