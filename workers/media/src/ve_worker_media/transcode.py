"""``media.transcode``: one video in, one H.264/AAC MP4 out, on the CPU.

Contract (task type ``media.transcode``, task class ``ffmpeg``, so the central ``ffmpeg``
timeout applies):

- input slot ``source`` and output slot ``video``;
- parameters in :class:`TranscodeParameters`; resolution and frame rate come from the
  deliverable and default to those of the source;
- capability ``media.transcode``, reported ``validated`` only when the software encode probe
  passed;
- progress: phases ``stage``, ``transcode``, ``verify``; a percentage only when the source
  states its duration;
- cancellation: FFmpeg is asked to stop, then killed after a grace period;
- the same source, parameters, and FFmpeg build give the same bytes.

The source is untrusted media: FFmpeg may open local files only, through a fixed list of
demuxers, so a playlist or a crafted container cannot make it read a URL or another path.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ve_contracts.video_size import landscape
from ve_worker import OutputObject, TaskContext, TaskFailureError, WorkerSettings
from ve_worker.profile import CAPABILITY_SOFTWARE, Profiler

log = logging.getLogger("ve_worker_media")

CAPABILITY = "media.transcode"
ADAPTER = "ffmpeg-transcode"
ADAPTER_VERSION = "1"
INPUT_SLOT = "source"
OUTPUT_SLOT = "video"
DEMUXERS = "mov,matroska,avi,mpegts,wav"
INPUT_LIMITS = ("-protocol_whitelist", "file", "-format_whitelist", DEMUXERS)
PROBE_TIMEOUT_SECONDS = 60
STOP_GRACE_SECONDS = 5.0
POLL_SECONDS = 0.5
PROGRESS_SECONDS = 2.0


class TranscodeParameters(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    allow_landscape: bool = False
    width: int | None = Field(default=None, ge=16, le=7680, multiple_of=2)
    height: int | None = Field(default=None, ge=16, le=7680, multiple_of=2)
    fps: int | None = Field(default=None, ge=1, le=120)
    crf: int = Field(default=23, ge=0, le=51)
    preset: Literal[
        "ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower"
    ] = "medium"
    audio_bitrate_kbps: int = Field(default=128, ge=32, le=512)

    @model_validator(mode="after")
    def _both_or_neither(self) -> Self:
        if (self.width is None) != (self.height is None):
            raise ValueError("width and height go together")
        return self


@dataclass(frozen=True)
class MediaInfo:
    duration_seconds: float | None
    has_video: bool
    size: tuple[int, int] = (0, 0)


def command(source: Path, target: Path, params: TranscodeParameters) -> list[str]:
    argv = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    argv += [*INPUT_LIMITS, "-i", str(source)]
    argv += ["-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1"]
    argv += ["-c:v", "libx264", "-preset", params.preset, "-crf", str(params.crf)]
    argv += ["-pix_fmt", "yuv420p"]
    if params.width is not None:
        argv += ["-vf", f"scale={params.width}:{params.height}"]
    if params.fps is not None:
        argv += ["-r", str(params.fps)]
    argv += ["-c:a", "aac", "-b:a", f"{params.audio_bitrate_kbps}k"]
    argv += ["-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"]
    argv += ["-movflags", "+faststart", "-f", "mp4"]
    argv += ["-progress", "pipe:1", "-nostats", str(target)]
    return argv


def probe_media(path: Path) -> MediaInfo | None:
    """What FFprobe can read from the file, or None when it cannot."""
    argv = ["ffprobe", "-v", "error", *INPUT_LIMITS]
    argv += [
        "-show_entries",
        "format=duration:stream=codec_type,width,height",
        "-of",
        "json",
        str(path),
    ]
    try:
        done = subprocess.run(  # noqa: S603  fixed argv, no shell
            argv, capture_output=True, text=True, timeout=PROBE_TIMEOUT_SECONDS, check=False
        )
        if done.returncode != 0:
            return None
        report = json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError):
        return None
    video: dict[str, Any] = next(
        (s for s in report.get("streams", []) if s.get("codec_type") == "video"), {}
    )
    try:
        duration = float(report.get("format", {}).get("duration", ""))
    except ValueError:
        duration = 0.0
    return MediaInfo(
        duration if duration > 0 else None,
        bool(video),
        (video.get("width", 0), video.get("height", 0)),
    )


def _follow(stream: IO[str], position: list[float]) -> None:
    """Keep the latest output time FFmpeg reported, in seconds."""
    for line in stream:
        key, _, value = line.strip().partition("=")
        if key == "out_time_us" and value.isdigit():
            position[0] = int(value) / 1_000_000


def run_ffmpeg(
    argv: list[str],
    ctx: TaskContext,
    duration: float | None,
    errors: Path,
    phase: str = "transcode",
) -> int:
    """Run to completion, reporting progress. Cancellation or fencing stops the process."""
    position = [0.0]
    with errors.open("w") as stderr:
        process = subprocess.Popen(  # noqa: S603  fixed argv, no shell
            argv, stdout=subprocess.PIPE, stderr=stderr, text=True
        )
    assert process.stdout is not None  # noqa: S101  stdout=PIPE above
    reader = threading.Thread(target=_follow, args=(process.stdout, position), daemon=True)
    reader.start()
    waited = PROGRESS_SECONDS
    try:
        while True:
            try:
                return process.wait(POLL_SECONDS)
            except subprocess.TimeoutExpired:
                pass
            ctx.check()
            waited += POLL_SECONDS
            if waited >= PROGRESS_SECONDS:
                waited = 0.0
                percent = None
                if duration:
                    percent = round(min(99.0, position[0] / duration * 100), 1)
                ctx.progress(phase, percent)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(STOP_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        reader.join(timeout=STOP_GRACE_SECONDS)
        process.stdout.close()


def ffmpeg_version() -> str:
    try:
        done = subprocess.run(
            ["ffmpeg", "-version"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return "unavailable"
    found = re.match(r"ffmpeg version (\S+)", done.stdout)
    return found.group(1)[:64] if found else "unknown"


class TranscodeAdapter:
    def __init__(self, settings: WorkerSettings, profiler: Profiler | None = None) -> None:
        self._profiler = profiler or Profiler(
            settings.local_store,
            scratch_dir=settings.scratch_dir,
            probe_interval_seconds=settings.probe_interval_seconds,
        )
        self._version = ffmpeg_version()

    def runtime(self) -> dict[str, Any]:
        return {
            "adapter": ADAPTER,
            "adapter_version": ADAPTER_VERSION,
            "ffmpeg_version": self._version,
            **self._profiler.runtime(),
        }

    def capabilities(self) -> list[dict[str, Any]]:
        probed = self._profiler.capabilities()
        software = next(c for c in probed if c["capability"] == CAPABILITY_SOFTWARE)
        transcode: dict[str, Any] = {
            "capability": CAPABILITY,
            "version": ADAPTER_VERSION,
            "status": software["status"],
            "details": {"path": "cpu", "ffmpeg_version": self._version},
        }
        if "reason_code" in software:
            transcode["reason_code"] = software["reason_code"]
        return [transcode, *probed]

    def telemetry(self) -> dict[str, Any]:
        return self._profiler.telemetry()

    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        try:
            params = TranscodeParameters.model_validate(ctx.parameters)
        except ValidationError as exc:
            problems = [".".join(str(p) for p in e["loc"]) or "$" for e in exc.errors()]
            raise TaskFailureError(
                "ffmpeg.invalid_parameters", failure_class="fatal", detail={"fields": problems}
            ) from None
        outputs = {slot["name"]: slot for slot in ctx.spec.get("outputs", [])}
        if set(outputs) != {OUTPUT_SLOT} or [i["name"] for i in ctx.inputs] != [INPUT_SLOT]:
            raise TaskFailureError(
                "task.contract_mismatch",
                failure_class="fatal",
                detail={"inputs": [INPUT_SLOT], "outputs": [OUTPUT_SLOT]},
            )

        ctx.progress("stage")
        source = ctx.stage_input(INPUT_SLOT)
        info = probe_media(source)
        if info is None or not info.has_video:
            raise TaskFailureError("ffmpeg.input_unreadable", failure_class="fatal")

        if params.allow_landscape and info.size[0] > info.size[1]:
            if not landscape(*info.size):
                raise TaskFailureError("ffmpeg.invalid_parameters", failure_class="fatal")
            params = params.model_copy(update={"width": info.size[0], "height": info.size[1]})
        target = ctx.scratch / "output.mp4"
        errors = ctx.scratch / "ffmpeg.log"
        code = run_ffmpeg(command(source, target, params), ctx, info.duration_seconds, errors)
        if code != 0:
            self._fail(code, errors)

        ctx.progress("verify")
        produced = probe_media(target)
        if produced is None or not produced.has_video or produced.duration_seconds is None:
            raise TaskFailureError("ffmpeg.output_invalid", failure_class="fatal")
        return {
            OUTPUT_SLOT: OutputObject(
                artifact_type=outputs[OUTPUT_SLOT]["artifact_type"],
                path=target,
                media_type="video/mp4",
                provenance={
                    "adapter": ADAPTER,
                    "adapter_version": ADAPTER_VERSION,
                    "ffmpeg_version": self._version,
                    "encoder": "libx264",
                    "acceleration": "cpu",
                    "parameters": params.model_dump(exclude_none=True),
                    "inputs": [i["artifact_id"] for i in ctx.inputs],
                    "duration_seconds": produced.duration_seconds,
                },
            )
        }

    @staticmethod
    def _fail(code: int, errors: Path) -> None:
        tail = errors.read_text(errors="replace")[-2000:]
        # Escaped, so the multi-line tail stays inside the worker's JSON log line.
        log.error("ffmpeg failed with exit code %s: %s", code, json.dumps(tail)[1:-1])
        if "No space left on device" in tail:
            raise TaskFailureError("storage.scratch_full", failure_class="transient")
        if code < 0:  # stopped by a signal, for example the memory limit
            raise TaskFailureError(
                "ffmpeg.killed", failure_class="transient", detail={"signal": -code}
            )
        raise TaskFailureError("ffmpeg.failed", failure_class="fatal", detail={"exit_code": code})
