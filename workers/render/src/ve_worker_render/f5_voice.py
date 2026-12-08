"""F5-TTS Indonesia v2 narrator: the same ``Speak`` interface as Piper, run on the CPU.

The model weights are CC-BY-NC and are not cleared for commercial use with the model owner
(docs/decisions/mvp-f5-in-render-worker.md). torch and f5-tts are imported inside ``f5`` so that
tests and validation do not need them.
"""

from __future__ import annotations

import os
import wave
from pathlib import Path

from ve_worker_render.bundle import Speak, sentences

VOICE = "F5-TTS-INDO-FINETUNE-V2"
CHECKPOINT = "f5_tts_indo_v2.pt"
VOCAB = "vocab.txt"
REF_AUDIO = "ref_reporter.mp3"  # clean female reference from the model card
REF_TEXT = "dikatakan ternyata cek 3 miliar yang diberikan untuk mahar pernikahan ini adalah palsu."
VOCODER_FILES = ("config.yaml", "pytorch_model.bin")
SEED = 0


def threads(fraction: float, available: int | None = None) -> int:
    """CPU threads for a share of the cores this process may use; at least one."""
    cores = available if available is not None else len(os.sched_getaffinity(0))
    return max(1, int(cores * fraction))


def model_files(model_dir: Path, vocoder_dir: Path) -> list[Path]:
    return [model_dir / CHECKPOINT, model_dir / VOCAB, model_dir / REF_AUDIO] + [
        vocoder_dir / name for name in VOCODER_FILES
    ]


def f5(model_dir: Path, vocoder_dir: Path, nfe: int, cpu_fraction: float) -> Speak:
    import torch
    from f5_tts.api import F5TTS

    torch.set_num_threads(threads(cpu_fraction))
    # F5TTS_v1_Base is the architecture of the checkpoint; F5TTS_Base loads it but speaks noise.
    model = F5TTS(
        model="F5TTS_v1_Base",
        ckpt_file=str(model_dir / CHECKPOINT),
        vocab_file=str(model_dir / VOCAB),
        vocoder_local_path=str(vocoder_dir),
        device="cpu",
    )

    def speak(text: str, target: Path) -> list[float]:
        """One WAV for the scene; one duration per sentence, so captions can be timed."""
        seconds: list[float] = []
        with wave.open(str(target), "wb") as out:
            out.setsampwidth(2)
            out.setnchannels(1)
            for sentence in sentences(text):
                audio, rate, _ = model.infer(
                    ref_file=str(model_dir / REF_AUDIO),
                    ref_text=REF_TEXT,
                    gen_text=sentence,
                    nfe_step=nfe,
                    seed=SEED,
                    show_info=lambda *_: None,
                    progress=None,
                )
                if not seconds:
                    out.setframerate(rate)
                # The model returns float samples in [-1, 1] as a numpy array.
                out.writeframes((audio.clip(-1.0, 1.0) * 32767).astype("<i2").tobytes())
                seconds.append(len(audio) / rate)
        return seconds

    return speak
