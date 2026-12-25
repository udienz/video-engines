"""The Libra narrator with a stand-in for libra_tts: sentence timing, WAV output, the language
read from the script, and the TTS task that never mixes another engine's parameters in."""

from __future__ import annotations

import json
import sys
import types
import wave
from pathlib import Path
from typing import Any

import pytest

from ve_contracts import narration as contract
from ve_worker import TaskFailureError, WorkerSettings
from ve_worker_render import libra_voice
from ve_worker_render.narration import TtsAdapter, TtsParameters, TtsSettings

RATE = 24000
PARAMS = {"engine": "libra", "model": libra_voice.VOICE, "voice": "nina"}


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


def fake_package(monkeypatch: pytest.MonkeyPatch, calls: list[dict[str, Any]]) -> None:
    class Model:
        sample_rate = RATE

        def __init__(self, path: str, **kwargs: Any) -> None:
            calls.append({"path": path, **kwargs})

        def synthesize(self, text: str, **kwargs: Any) -> Samples:
            calls.append({"text": text, **kwargs})
            return Samples(RATE * len([c for c in calls if "text" in c]))

    package = types.ModuleType("libra_tts")
    package.LibraTTS = Model  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "libra_tts", package)


def worker(tmp_path: Path) -> WorkerSettings:
    return WorkerSettings(
        storage_dir=tmp_path,
        gateway_url="http://gateway",
        agent_url="http://agent",
        worker_token="x",
        node_token="x",
    )


def test_each_sentence_is_spoken_in_the_scripts_language_and_timed_into_one_wav(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    fake_package(monkeypatch, calls)
    speak = libra_voice.libra(tmp_path, "omar", "en", threads=3)
    target = tmp_path / "scene0.wav"
    seconds = speak("One. Two! Three?", target)
    assert calls[0] == {"path": str(tmp_path), "backend": "onnx", "threads": 3}
    spoken = [c for c in calls if "text" in c]
    assert [c["text"] for c in spoken] == ["One.", "Two!", "Three?"]
    assert all(c["voice"] == "omar" and c["lang"] == "en" for c in spoken)
    pause = libra_voice.PAUSE_SECONDS
    assert seconds == pytest.approx(
        [1.0 + pause, 2.0 + pause, 3.0]
    )  # the pause belongs to the sentence
    with wave.open(str(target)) as clip:
        assert clip.getframerate() == RATE and clip.getnchannels() == 1
        assert clip.getnframes() / RATE == pytest.approx(sum(seconds), abs=0.001)


@pytest.mark.parametrize(
    "parameters",
    [
        {"engine": "libra", "model": "Libra-TTS"},  # the voice is required
        {**PARAMS, "voice": "nobody"},
        {**PARAMS, "nfe": 32},  # nfe is F5's
        {"engine": "f5", "model": "F5-TTS-INDO-FINETUNE-V2", "nfe": 32, "voice": "nina"},
        {"engine": "f5", "model": "F5-TTS-INDO-FINETUNE-V2"},
    ],
)
def test_parameters_of_another_engine_or_missing_ones_are_refused(
    parameters: dict[str, Any],
) -> None:
    with pytest.raises(ValueError, match=r"do not fit the engine|Input should be|Field required"):
        TtsParameters.model_validate(parameters)


def test_the_reuse_key_holds_only_the_parameters_of_the_engine() -> None:
    """F5 keys stay what the workflow defines; Libra's carries the voice and no nfe."""
    f5 = {"engine": "f5", "model": "F5-TTS-INDO-FINETUNE-V2", "nfe": 32}
    assert TtsParameters.model_validate(f5).model_dump(exclude_none=True) == f5
    assert TtsParameters.model_validate(PARAMS).model_dump(exclude_none=True) == PARAMS
    assert contract.reuse_key("a", f5) != contract.reuse_key("a", PARAMS)


def test_the_language_comes_from_the_script_and_must_be_one_the_model_speaks(
    tmp_path: Path,
) -> None:
    (tmp_path / "config.json").write_text(json.dumps({"languages": {"id": {}, "en": {}}}))
    tts = TtsAdapter(worker(tmp_path), TtsSettings(voice_engine="libra", libra_dir=tmp_path))
    params = TtsParameters.model_validate(PARAMS)
    assert tts._language(params, {"language": "en"}) == "en"
    assert tts._language(params, {"language": "id-ID"}) == "id"
    for script in ({"language": "xx"}, {}, {"language": 5}):
        with pytest.raises(TaskFailureError) as failure:
            tts._language(params, script)
        assert failure.value.reason_code == "tts.language_unsupported"


def test_a_worker_without_the_libra_files_reports_what_is_missing(tmp_path: Path) -> None:
    tts = TtsAdapter(worker(tmp_path), TtsSettings(voice_engine="libra", libra_dir=tmp_path / "x"))
    (report,) = tts.capabilities()
    assert report["status"] == "failed" and report["reason_code"] == "tts.engine_unavailable"
    assert "voice" in report["details"]["missing"] and report["details"]["engine"] == "libra"
    assert tts.runtime()["voice"] == libra_voice.VOICE
    for engine in ("f5", "piper"):
        with pytest.raises(ValueError, match="voice_engine"):
            TtsSettings.model_validate({"voice_engine": engine})


def test_threads_use_a_share_of_the_cores_and_at_least_one() -> None:
    assert libra_voice.threads(0.9, 6) == 5
    assert libra_voice.threads(0.9, 1) == 1
    assert libra_voice.threads(1.0, 4) == 4
    assert libra_voice.threads(0.5) >= 1


def test_the_voices_of_the_contract_are_the_voices_of_the_adapter() -> None:
    from ve_contracts.narration import LIBRA_VOICES

    assert LIBRA_VOICES == libra_voice.VOICES


F5 = {"engine": "f5", "model": "F5-TTS-INDO-FINETUNE-V2"}


def test_the_voice_options_of_the_settings_are_what_the_workers_and_the_workflow_hold() -> None:
    """Production settings offer the active worker model, while legacy audio params remain parseable."""

    assert contract.VOICE_MODELS["libra"] == libra_voice.VOICE
    assert TtsSettings().voice_engine == "libra"
    assert tuple(contract.VOICE_MODELS) == contract.ENGINES
    assert contract.DEFAULT_ENGINE == "libra"
    for nfe in (contract.NFE_MIN, contract.NFE_MAX, contract.F5_NFE_DEFAULT, contract.PIPER_NFE):
        assert TtsParameters.model_validate({**F5, "nfe": nfe}).nfe == nfe
    for nfe in (contract.NFE_MIN - 1, contract.NFE_MAX + 1):
        with pytest.raises(ValueError, match="nfe"):
            TtsParameters.model_validate({**F5, "nfe": nfe})
    workflow = json.loads(
        (Path(__file__).parents[2] / "config/workflows/production-render.json").read_text()
    )
    (tts,) = [t for t in workflow["tasks"] if t["task_type"] == "media.tts"]
    assert tts["parameters"] == {**PARAMS, "voice": "nina"}
    preview = json.loads(
        (Path(__file__).parents[2] / "config/workflows/studio-chase-dev.json").read_text()
    )
    (narrate,) = [t for t in preview["tasks"] if t["task_type"] == "media.tts"]
    assert narrate["parameters"] == tts["parameters"]
