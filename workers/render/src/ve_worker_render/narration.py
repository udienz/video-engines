"""``media.tts``: one narration script in, one narration audio archive out, spoken once.

This is the only place the platform turns text into production audio. F5-TTS Indonesia v2 is the
voice, and Libra TTS (``engine: libra``, language read from the script) is the engine that replaces
it once it is validated on the host. Piper is the last-resort fallback: a workflow must name it
(``engine: piper``) and the worker must be configured for it; a worker never switches to it
because F5 is missing.

Contract (task type ``media.tts``, task class ``tts``):

- input slot ``script`` (``narration.script``, JSON) and output slot ``narration``
  (``audio.narration``, a zip, see :mod:`ve_worker_render.audio_archive`);
- parameters in :class:`TtsParameters`; every one of them is required, because each shapes the
  audio and the orchestrator reuses a result only when they are all equal (``reuse_key``);
- capability ``media.tts``, ``validated`` only when the configured engine is present.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from ve_contracts.narration import (
    AUDIO_TYPE,
    SCRIPT_SCHEMA_VERSION,
    reuse_key,
    text_sha256,
)
from ve_worker import OutputObject, TaskContext, TaskFailureError, WorkerSettings
from ve_worker.profile import Profiler
from ve_worker_render import audio_archive, f5_voice, libra_voice, piper_voice, scene_cache
from ve_worker_render.audio_archive import Speak

log = logging.getLogger("ve_worker_render")

CAPABILITY = "media.tts"
ADAPTER = "f5-narration"
ADAPTER_VERSION = "1"
INPUT_SLOT = "script"
OUTPUT_SLOT = "narration"
MAX_SCRIPT_BYTES = 1024 * 1024
MAX_SCENES = 40
MAX_TEXT = 1000


class TtsSettings(BaseSettings):
    """``VE_RENDER_*``: the voice this host speaks with."""

    model_config = SettingsConfigDict(env_prefix="VE_RENDER_", extra="ignore", frozen=True)

    # F5 is the voice. "piper" is the last-resort fallback and must be named here; a worker
    # without the F5 files reports it as missing and never falls back by itself.
    voice_engine: Literal["f5", "libra", "piper"] = "f5"
    voice: Path = Path("/opt/voices/id_ID-news_tts-medium.onnx")  # the Piper voice
    f5_dir: Path = Path("/opt/f5/tts")
    f5_vocoder_dir: Path = Path("/opt/f5/vocos")
    libra_dir: Path = Path("/opt/libra")
    # A folder on a persistent volume where spoken scenes are kept, so that a script with one scene
    # changed speaks one scene. Unset: every scene is spoken (see scene_cache).
    scene_cache_dir: Path | None = None
    # Share of the cores F5 may use; the rest stays for the host.
    cpu_fraction: float = Field(default=0.9, gt=0, le=1)


class TtsParameters(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    engine: Literal["f5", "libra", "piper"]
    model: str = Field(min_length=1, max_length=100, description="Voice model, checked here")
    nfe: int | None = Field(default=None, ge=8, le=64, description="F5 diffusion steps (F5 only)")
    voice: str | None = Field(default=None, description="Libra preset voice (Libra only)")

    @model_validator(mode="after")
    def _engine_parameters(self) -> TtsParameters:
        # Every parameter that shapes the audio is required; another engine's are not allowed.
        if self.engine == "libra":
            ok = self.voice in libra_voice.VOICES and self.nfe is None
        else:
            ok = self.nfe is not None and self.voice is None
        if not ok:
            raise ValueError("parameters do not fit the engine")
        return self


class ScriptError(ValueError):
    pass


SUPPORTED_LANGUAGES = {
    "id",
    "id-ID",
    "en",
    "en-US",
    "ar",
    "ar-EG",
    "ja",
    "ja-JP",
    "ko",
    "ko-KR",
    "zh",
    "zh-CN",
    "vi",
    "vi-VN",
    "th",
    "th-TH",
}


def _script_error_code(message: str) -> str:
    """Map a ScriptError message to a TTS reason code."""
    if "unsupported language" in message.lower():
        return "tts.language_unsupported"
    if "missing language" in message.lower():
        return "tts.language_unsupported"
    return "tts.script_invalid"


def parse_script(data: bytes) -> dict[str, Any]:
    """Validate a ``narration.script`` document (untrusted data) and return it."""
    try:
        script = json.loads(data)
        if script.get("schema_version") != SCRIPT_SCHEMA_VERSION:
            raise ScriptError("unsupported script schema_version")
        scenes = script.get("scenes")
        if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
            raise ScriptError(f"a script holds 1 to {MAX_SCENES} scenes")
        seen: set[str] = set()
        for scene in scenes:
            ident, text = scene.get("id"), scene.get("narration")
            if not isinstance(ident, str) or not 1 <= len(ident) <= 64 or ident in seen:
                raise ScriptError("a scene needs an id of 1 to 64 characters, unique in the script")
            seen.add(ident)
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
                raise ScriptError(f"narration is text of 1 to {MAX_TEXT} characters")
        table = script.get("pronunciation", {})
        if not isinstance(table, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in table.items()
        ):
            raise ScriptError("pronunciation maps words to words")
        # Validate language field
        language = script.get("language")
        if language is None:
            raise ScriptError("missing language field in narration script")
        if language not in SUPPORTED_LANGUAGES:
            raise ScriptError(f"unsupported language: {language}")
    except (json.JSONDecodeError, AttributeError) as exc:
        raise ScriptError(f"not a narration script: {exc}") from None
    return dict(script)


def pronounce(text: str, table: dict[str, str]) -> str:
    for word, spoken in table.items():
        text = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", spoken, text)
    return text


class TtsAdapter:
    def __init__(
        self,
        settings: WorkerSettings,
        tts: TtsSettings | None = None,
        *,
        speaker: Speak | None = None,
    ) -> None:
        self._tts = tts or TtsSettings()
        self._speaker = speaker
        self._profiler = Profiler(
            settings.local_store, scratch_dir=settings.scratch_dir, media=False
        )

    def model_name(self) -> str:
        if self._tts.voice_engine == "f5":
            return f5_voice.VOICE
        if self._tts.voice_engine == "libra":
            return libra_voice.VOICE
        return self._tts.voice.stem

    def _missing(self) -> list[str]:
        if self._speaker is not None:
            return []
        missing = []
        if self._tts.voice_engine == "f5":
            files = f5_voice.model_files(self._tts.f5_dir, self._tts.f5_vocoder_dir)
            if not all(path.is_file() for path in files):
                missing.append("voice")
            if importlib.util.find_spec("f5_tts") is None:
                missing.append("f5_tts")
        elif self._tts.voice_engine == "libra":
            if not all(path.is_file() for path in libra_voice.model_files(self._tts.libra_dir)):
                missing.append("voice")
            for module in ("libra_tts", "onnxruntime"):
                if importlib.util.find_spec(module) is None:
                    missing.append(module)
        else:
            if not self._tts.voice.is_file():
                missing.append("voice")
            if importlib.util.find_spec("piper") is None:
                missing.append("piper")
        return missing

    def runtime(self) -> dict[str, Any]:
        return {
            "adapter": ADAPTER,
            "adapter_version": ADAPTER_VERSION,
            "engine": self._tts.voice_engine,
            "voice": self.model_name(),
            **self._profiler.runtime(),
        }

    def capabilities(self) -> list[dict[str, Any]]:
        missing = self._missing()
        report: dict[str, Any] = {
            "capability": CAPABILITY,
            "version": ADAPTER_VERSION,
            "status": "failed" if missing else "validated",
            "details": {"engine": self._tts.voice_engine, "missing": missing},
        }
        if missing:
            report["reason_code"] = "tts.engine_unavailable"
        return [report]

    def telemetry(self) -> dict[str, Any]:
        return self._profiler.telemetry()

    def _narrator(self, params: TtsParameters, language: str | None) -> Speak:
        if self._speaker is not None:
            return self._speaker
        if params.engine == "libra":
            assert params.voice and language  # noqa: S101 - checked before this call
            return libra_voice.libra(
                self._tts.libra_dir,
                params.voice,
                language,
                f5_voice.threads(self._tts.cpu_fraction),
            )
        if params.engine == "f5":
            assert params.nfe is not None  # noqa: S101 - the parameters validator requires it
            return f5_voice.f5(
                self._tts.f5_dir, self._tts.f5_vocoder_dir, params.nfe, self._tts.cpu_fraction
            )
        return piper_voice.piper(self._tts.voice)

    def _language(self, params: TtsParameters, script: dict[str, Any]) -> str | None:
        """The language the script names, for an engine that speaks more than one."""
        if params.engine != "libra":
            return None
        language = script.get("language")
        if self._speaker is not None:
            return language if isinstance(language, str) else None
        supported = libra_voice.languages(self._tts.libra_dir)
        if isinstance(language, str) and language not in supported:
            # A region tag such as "id-ID" names the model's language "id".
            language = language.split("-", 1)[0].lower()
        if not isinstance(language, str) or language not in supported:
            raise TaskFailureError(
                "tts.language_unsupported",
                failure_class="fatal",
                detail={"language": str(script.get("language"))},
            )
        return language

    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        try:
            params = TtsParameters.model_validate(ctx.parameters)
        except ValidationError as exc:
            problems = [".".join(str(p) for p in e["loc"]) or "$" for e in exc.errors()]
            raise TaskFailureError(
                "tts.invalid_parameters", failure_class="fatal", detail={"fields": problems}
            ) from None
        outputs = {slot["name"]: slot for slot in ctx.spec.get("outputs", [])}
        if set(outputs) != {OUTPUT_SLOT} or [i["name"] for i in ctx.inputs] != [INPUT_SLOT]:
            raise TaskFailureError(
                "task.contract_mismatch",
                failure_class="fatal",
                detail={"inputs": [INPUT_SLOT], "outputs": [OUTPUT_SLOT]},
            )
        # The workflow names the engine and the model; this worker has one. Never a substitute.
        if params.engine != self._tts.voice_engine or self._missing():
            raise TaskFailureError(
                "tts.engine_unavailable",
                failure_class="fatal",
                detail={"wanted": params.engine, "offered": self._tts.voice_engine},
            )
        if params.model != self.model_name():
            raise TaskFailureError(
                "tts.model_mismatch",
                failure_class="fatal",
                detail={"wanted": params.model, "offered": self.model_name()},
            )

        ctx.progress("stage")
        source = ctx.stage_input(INPUT_SLOT)
        data = source.read_bytes()
        if len(data) > MAX_SCRIPT_BYTES:
            raise TaskFailureError("tts.script_invalid", failure_class="fatal")
        try:
            script = parse_script(data)
        except ScriptError as exc:
            reason_code = _script_error_code(str(exc))
            log.error("script refused: %s", json.dumps(str(exc))[1:-1])
            raise TaskFailureError(reason_code, failure_class="fatal") from None

        language = self._language(params, script)
        ctx.progress("speak")
        speak = self._narrator(params, language)
        table = script.get("pronunciation", {})
        work = Path(tempfile.mkdtemp(dir=ctx.scratch))
        scenes: list[dict[str, Any]] = []
        cache = self._tts.scene_cache_dir if params.engine in scene_cache.CACHEABLE else None
        revision = libra_voice.REVISION
        cached = 0
        for index, scene in enumerate(script["scenes"]):
            ctx.check()
            wav = work / f"scene{index}.wav"
            text = pronounce(scene["narration"], table)
            entry = (
                scene_cache.key(params.model_dump(exclude_none=True), language, revision, text)
                if cache
                else None
            )
            spoken = scene_cache.fetch(cache, entry, wav) if cache and entry else None
            if spoken is None:
                spoken = speak(text, wav)
                if cache and entry and spoken is not None:
                    scene_cache.store(cache, entry, wav, [float(x) for x in spoken])
            else:
                cached += 1
            scenes.append(
                {
                    "id": scene["id"],
                    "wav": wav,
                    "text_sha256": text_sha256(scene["narration"]),
                    "sentence_seconds": [round(x, 3) for x in spoken] if spoken else None,
                }
            )
        key = reuse_key(hashlib.sha256(data).hexdigest(), params.model_dump(exclude_none=True))
        target = ctx.scratch / "narration.zip"
        meta = {**params.model_dump(exclude_none=True), "reuse_key": key}
        audio_archive.write_archive(target, meta, scenes)
        ctx.progress("verify")
        return {
            OUTPUT_SLOT: OutputObject(
                artifact_type=AUDIO_TYPE,
                path=target,
                media_type="application/zip",
                provenance={
                    "adapter": ADAPTER,
                    "adapter_version": ADAPTER_VERSION,
                    **meta,
                    "parameters": params.model_dump(exclude_none=True),
                    "inputs": [i["artifact_id"] for i in ctx.inputs],
                    "scenes": len(scenes),
                    "scenes_from_cache": cached,
                    "duration_seconds": round(
                        sum(audio_archive.wav_seconds(s["wav"]) for s in scenes), 3
                    ),
                },
            )
        }
