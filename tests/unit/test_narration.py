"""The TTS task: the one place speech is made. Stand-in voice; no torch, no Piper."""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
import wave
import zipfile
from pathlib import Path
from typing import Any

import pytest

from ve_artifacts import Measured
from ve_contracts import narration as contract
from ve_worker import TaskContext, TaskFailureError, WorkerSettings
from ve_worker_render import audio_archive, f5_voice, piper_voice
from ve_worker_render.narration import TtsAdapter, TtsSettings

BASE: dict[str, Any] = {
    "gateway_url": "http://gateway",
    "agent_url": "http://agent",
    "worker_token": "x",
    "node_token": "x",
}
PARAMS = {"engine": "f5", "model": f5_voice.VOICE, "nfe": 32}
SCRIPT = {
    "schema_version": 1,
    "language": "id",
    "pronunciation": {"REM": "rem"},
    "scenes": [
        {"id": "S1", "narration": "Satu. Dua."},
        {"id": "S2", "narration": "Tentang REM."},
    ],
}


class Voice:
    """A stand-in for F5 that counts every text it is asked to speak."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def __call__(self, text: str, target: Path) -> list[float]:
        self.texts.append(text)
        with wave.open(str(target), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\0\0" * 8000 * len(audio_archive.sentences(text)))
        return [1.0] * len(audio_archive.sentences(text))


class Store:
    def __init__(self, source: Path) -> None:
        self.source = source

    def fetch(self, _: str, destination: Path, __: Measured) -> None:
        shutil.copy(self.source, destination)


def script_file(tmp_path: Path, document: dict[str, Any] | bytes = SCRIPT) -> Path:
    path = tmp_path / "script.json"
    path.write_bytes(document if isinstance(document, bytes) else json.dumps(document).encode())
    return path


def context(tmp_path: Path, source: Path, parameters: dict[str, Any]) -> TaskContext:
    scratch = tmp_path / "attempt"
    scratch.mkdir()
    return TaskContext(
        task_id="t",
        attempt_id="a",
        generation=1,
        spec={
            "parameters": parameters,
            "outputs": [{"name": "narration", "artifact_type": "audio.narration"}],
        },
        inputs=[
            {"name": "script", "artifact_id": "id", "object_key": "k", "size_bytes": 1, "sha256": "0"}
        ],
        scratch=scratch,
        _store=Store(source),  # type: ignore[arg-type]
        _progress=lambda *_: None,
        _cancel=threading.Event(),
        _fenced=threading.Event(),
    )  # fmt: skip


def adapter(tmp_path: Path, voice: Voice | None = None, **settings: Any) -> TtsAdapter:
    worker = WorkerSettings(storage_dir=tmp_path, scratch_dir=tmp_path, **BASE)
    return TtsAdapter(worker, TtsSettings(**settings), speaker=voice)


def test_every_scene_is_spoken_once_into_one_archive(tmp_path: Path) -> None:
    voice = Voice()
    ctx = context(tmp_path, script_file(tmp_path), PARAMS)
    output = adapter(tmp_path, voice).execute(ctx)["narration"]
    assert output.artifact_type == contract.AUDIO_TYPE
    assert voice.texts == [
        "Satu. Dua.",
        "Tentang rem.",
    ]  # one call per scene, pronunciation applied
    work = tmp_path / "read"
    work.mkdir()
    manifest = audio_archive.read_archive(output.path, work)
    assert [s["text_sha256"] for s in manifest["scenes"]] == [
        contract.text_sha256("Satu. Dua."),
        contract.text_sha256("Tentang REM."),  # the hash is of the text the editor wrote
    ]
    assert manifest["scenes"][0]["sentence_seconds"] == [1.0, 1.0]
    assert (work / "scene0.wav").is_file() and (work / "scene1.wav").is_file()


def test_the_result_carries_the_reuse_key_the_orchestrator_computes(tmp_path: Path) -> None:
    source = script_file(tmp_path)
    output = adapter(tmp_path, Voice()).execute(context(tmp_path, source, PARAMS))["narration"]
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    assert output.provenance["reuse_key"] == contract.reuse_key(sha, PARAMS)


def test_the_same_script_gives_the_same_archive_bytes(tmp_path: Path) -> None:
    first = adapter(tmp_path, Voice()).execute(context(tmp_path, script_file(tmp_path), PARAMS))
    (tmp_path / "attempt").rename(tmp_path / "attempt1")
    second = adapter(tmp_path, Voice()).execute(context(tmp_path, script_file(tmp_path), PARAMS))
    assert first["narration"].path.read_bytes() == second["narration"].path.read_bytes()


@pytest.mark.parametrize(
    ("parameters", "reason"),
    [
        ({"engine": "f5", "model": f5_voice.VOICE}, "tts.invalid_parameters"),  # nfe is required
        ({**PARAMS, "engine": "espeak"}, "tts.invalid_parameters"),
        ({**PARAMS, "model": "another-model"}, "tts.model_mismatch"),
        ({**PARAMS, "engine": "piper"}, "tts.engine_unavailable"),  # this worker speaks F5 only
    ],
)
def test_parameters_that_do_not_fit_this_worker_fail_for_good(
    tmp_path: Path, parameters: dict[str, Any], reason: str
) -> None:
    voice = Voice()
    with pytest.raises(TaskFailureError) as failure:
        adapter(tmp_path, voice).execute(context(tmp_path, script_file(tmp_path), parameters))
    assert failure.value.reason_code == reason and failure.value.failure_class == "fatal"
    assert voice.texts == []  # nothing was spoken, and no other voice stepped in


def test_a_worker_without_f5_never_falls_back_to_piper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(_: Path) -> None:
        raise AssertionError("Piper must be named by the workflow, never chosen by the worker")

    monkeypatch.setattr(piper_voice, "piper", forbidden)
    tts = adapter(tmp_path, f5_dir=tmp_path / "none", f5_vocoder_dir=tmp_path / "none")
    (report,) = tts.capabilities()
    assert report["status"] == "failed" and report["details"]["engine"] == "f5"
    with pytest.raises(TaskFailureError) as failure:
        tts.execute(context(tmp_path, script_file(tmp_path), PARAMS))
    assert failure.value.reason_code == "tts.engine_unavailable"


def test_piper_is_spoken_only_when_the_worker_and_the_workflow_both_name_it(
    tmp_path: Path,
) -> None:
    voice = Voice()
    piper_params = {"engine": "piper", "model": "id_ID-news_tts-medium", "nfe": 8}
    tts = adapter(tmp_path, voice, voice_engine="piper")
    output = tts.execute(context(tmp_path, script_file(tmp_path), piper_params))["narration"]
    assert output.provenance["engine"] == "piper" and len(voice.texts) == 2


@pytest.mark.parametrize(
    "document",
    [
        b"not json",
        {"schema_version": 2, "scenes": [{"id": "a", "narration": "x"}]},
        {"schema_version": 1, "scenes": []},
        {"schema_version": 1, "scenes": [{"id": "a", "narration": " "}]},
        {"schema_version": 1, "scenes": [{"id": "a", "narration": "x"}] * 2},
        {"schema_version": 1, "scenes": [{"id": "a", "narration": "x"}], "pronunciation": []},
    ],
)
def test_a_bad_script_is_refused_before_anything_is_spoken(
    tmp_path: Path, document: dict[str, Any] | bytes
) -> None:
    voice = Voice()
    with pytest.raises(TaskFailureError) as failure:
        adapter(tmp_path, voice).execute(context(tmp_path, script_file(tmp_path, document), PARAMS))
    assert failure.value.reason_code == "tts.script_invalid" and voice.texts == []


def test_a_malformed_archive_is_refused_by_the_reader(tmp_path: Path) -> None:
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr(
            "narration.json", json.dumps({"schema_version": 1, "scenes": [{"file": "../x.wav"}]})
        )
    with pytest.raises(audio_archive.NarrationError):
        audio_archive.read_archive(bad, tmp_path)


def test_libra_is_spoken_when_named_with_its_voice_and_the_result_carries_no_nfe(
    tmp_path: Path,
) -> None:
    voice = Voice()
    params = {"engine": "libra", "model": "Libra-TTS", "voice": "nina"}
    source = script_file(tmp_path)
    output = adapter(tmp_path, voice, voice_engine="libra").execute(
        context(tmp_path, source, params)
    )["narration"]
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    assert output.provenance["reuse_key"] == contract.reuse_key(sha, params)
    assert output.provenance["voice"] == "nina" and "nfe" not in output.provenance
    assert len(voice.texts) == 2


# --- the spoken-scene cache (ST4) --------------------------------------------------------------

LIBRA = {"engine": "libra", "model": "Libra-TTS", "voice": "nina"}


def _spoken(tmp_path: Path, document: dict[str, Any], voice: Voice, params=LIBRA, **settings: Any):
    folder = tmp_path / f"run{len(list(tmp_path.glob('run*')))}"
    folder.mkdir()
    ctx = context(folder, script_file(folder, document), params)
    return adapter(folder, voice, voice_engine=params["engine"], **settings).execute(ctx)[
        "narration"
    ]


def test_a_script_with_one_scene_changed_speaks_one_scene_and_gives_the_same_bytes(
    tmp_path: Path,
) -> None:
    cache = tmp_path / "cache"
    first = Voice()
    _spoken(tmp_path, SCRIPT, first, scene_cache_dir=cache)
    assert len(first.texts) == 2
    edited = {**SCRIPT, "scenes": [SCRIPT["scenes"][0], {"id": "S2", "narration": "Lain lagi."}]}
    second = Voice()
    cached = _spoken(tmp_path, edited, second, scene_cache_dir=cache)
    assert second.texts == ["Lain lagi."]  # only the changed scene was spoken
    assert cached.provenance["scenes_from_cache"] == 1
    everything = _spoken(tmp_path, edited, Voice())  # no cache: every scene spoken
    assert cached.path.read_bytes() == everything.path.read_bytes()
    third = Voice()  # the unchanged first script comes back entirely from the cache
    again = _spoken(tmp_path, SCRIPT, third, scene_cache_dir=cache)
    assert third.texts == [] and again.provenance["scenes_from_cache"] == 2


def test_another_voice_language_or_text_is_a_miss(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    _spoken(tmp_path, SCRIPT, Voice(), scene_cache_dir=cache)
    other_voice = Voice()
    _spoken(tmp_path, SCRIPT, other_voice, params={**LIBRA, "voice": "omar"}, scene_cache_dir=cache)
    assert len(other_voice.texts) == 2
    other_language = Voice()
    _spoken(tmp_path, {**SCRIPT, "language": "en"}, other_language, scene_cache_dir=cache)
    assert len(other_language.texts) == 2
    other_pronunciation = Voice()
    _spoken(
        tmp_path,
        {**SCRIPT, "pronunciation": {"REM": "rim"}},
        other_pronunciation,
        scene_cache_dir=cache,
    )
    assert other_pronunciation.texts == ["Tentang rim."]  # scene 1 is unchanged, scene 2 is not


def test_only_a_measured_engine_uses_the_cache(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    for _ in range(2):
        voice = Voice()
        _spoken(tmp_path, SCRIPT, voice, params=PARAMS, scene_cache_dir=cache)
        assert len(voice.texts) == 2  # F5 speaks every time: its repeatability was not measured
    assert not cache.exists()


def test_a_damaged_cache_entry_is_spoken_again_and_never_fails_the_task(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    _spoken(tmp_path, SCRIPT, Voice(), scene_cache_dir=cache)
    for wav in cache.rglob("*.wav"):
        wav.write_bytes(b"damaged")
    voice = Voice()
    _spoken(tmp_path, SCRIPT, voice, scene_cache_dir=cache)
    assert len(voice.texts) == 2
    cache_file = tmp_path / "plain-file"
    cache_file.write_text("not a folder")  # an unwritable cache folder must not fail the task
    _spoken(tmp_path, SCRIPT, Voice(), scene_cache_dir=cache_file / "inside")


def test_the_cache_revision_is_the_one_in_the_image() -> None:
    dockerfile = (
        Path(__file__).parents[2] / "infrastructure/docker/worker-render.Dockerfile"
    ).read_text()
    from ve_worker_render import libra_voice

    assert f"resolve/{libra_voice.REVISION}" in dockerfile
