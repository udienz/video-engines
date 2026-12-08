"""The F5 narrator with a stand-in for torch and f5-tts: sentence timing, WAV output, CPU share,
and the TTS worker that reports what is missing instead of switching voice."""

from __future__ import annotations

import sys
import types
import wave
from pathlib import Path
from typing import Any

import pytest

from ve_worker import WorkerSettings
from ve_worker_render import f5_voice
from ve_worker_render.narration import TtsAdapter, TtsSettings

RATE = 24000


def test_threads_use_a_share_of_the_cores_and_at_least_one() -> None:
    assert f5_voice.threads(0.9, 6) == 5
    assert f5_voice.threads(0.9, 1) == 1
    assert f5_voice.threads(1.0, 4) == 4
    assert f5_voice.threads(0.5) >= 1


def fake_packages(monkeypatch: pytest.MonkeyPatch, threads: list[int], texts: list[str]) -> None:
    class Samples:
        """The few numpy array methods the narrator uses."""

        def __init__(self, count: int) -> None:
            self.count = count

        def __len__(self) -> int:
            return self.count

        def clip(self, low: float, high: float) -> Samples:
            return self

        def __mul__(self, factor: float) -> Samples:
            return self

        def astype(self, kind: str) -> Samples:
            return self

        def tobytes(self) -> bytes:
            return b"\x01\x00" * self.count

    class Model:
        def __init__(self, **_: Any) -> None:
            pass

        def infer(self, gen_text: str, **_: Any) -> tuple[Samples, int, None]:
            texts.append(gen_text)
            return Samples(RATE * len(texts)), RATE, None

    torch = types.ModuleType("torch")
    torch.set_num_threads = threads.append  # type: ignore[attr-defined]
    api = types.ModuleType("f5_tts.api")
    api.F5TTS = Model  # type: ignore[attr-defined]
    package = types.ModuleType("f5_tts")
    package.api = api  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "f5_tts", package)
    monkeypatch.setitem(sys.modules, "f5_tts.api", api)


def test_each_sentence_is_spoken_and_timed_into_one_wav(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[int] = []
    texts: list[str] = []
    fake_packages(monkeypatch, threads, texts)
    speak = f5_voice.f5(tmp_path, tmp_path, nfe=8, cpu_fraction=0.5)
    target = tmp_path / "scene1.wav"
    seconds = speak("Satu. Dua! Tiga?", target)
    assert texts == ["Satu.", "Dua!", "Tiga?"]
    assert seconds == [1.0, 2.0, 3.0]
    assert threads == [f5_voice.threads(0.5)]
    with wave.open(str(target)) as clip:
        assert clip.getframerate() == RATE and clip.getnchannels() == 1
        assert clip.getnframes() == RATE * 6


def test_a_worker_without_the_f5_files_reports_what_is_missing(tmp_path: Path) -> None:
    settings = WorkerSettings(
        storage_dir=tmp_path,
        gateway_url="http://gateway",
        agent_url="http://agent",
        worker_token="x",
        node_token="x",
    )
    tts = TtsAdapter(
        settings,
        TtsSettings(f5_dir=tmp_path / "tts", f5_vocoder_dir=tmp_path / "vocos"),
    )
    (report,) = tts.capabilities()
    assert report["status"] == "failed" and report["reason_code"] == "tts.engine_unavailable"
    assert "voice" in report["details"]["missing"]
    assert report["details"]["engine"] == "f5"  # the default voice; Piper is never the fallback
    assert tts.runtime()["voice"] == f5_voice.VOICE
