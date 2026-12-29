"""``media.qc``: check one video and write a ``qc-report``.

Contract (task type ``media.qc``, task class ``qc``):

- input slot ``video`` and output slot ``report`` (artifact type ``qc.report``);
- parameters in :class:`QcParameters`. Every limit belongs to the deliverable; with none set,
  the checks are that the file has a video stream and decodes completely without errors;
- capability ``media.qc``;
- a video that fails a check is a successful task with a ``FAIL`` verdict. The task fails only
  when the check itself cannot be carried out;
- each finding carries a severity (decision D30): a failed ``info`` or ``warning`` is reported and
  the verdict stays ``PASS``; a failed ``failure`` is a repairable defect; a failed ``critical``
  (the file cannot be read or decoded, or has no video stream) quarantines the artifact.

The same restrictions on the untrusted input apply as for ``media.transcode``.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ve_contracts.models import BLOCKING, QcReportV1
from ve_contracts.video_size import landscape
from ve_worker import OutputObject, TaskContext, TaskFailureError
from ve_worker_media.transcode import INPUT_LIMITS, PROBE_TIMEOUT_SECONDS, run_ffmpeg

CAPABILITY = "media.qc"
CHECKER = "media.qc"
CHECKER_VERSION = "1"
INPUT_SLOT = "video"
OUTPUT_SLOT = "report"
REPORT_TYPE = "qc.report"


class QcParameters(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    allow_landscape: bool = False
    width: int | None = Field(default=None, ge=1, le=15360)
    height: int | None = Field(default=None, ge=1, le=15360)
    delivery: Literal["instagram"] | None = None
    min_duration_seconds: float | None = Field(default=None, ge=0)
    max_duration_seconds: float | None = Field(default=None, gt=0)
    video_codec: str | None = Field(default=None, max_length=32)
    audio_codec: str | None = Field(default=None, max_length=32)
    require_audio: bool = False


def probe_streams(path: Path) -> dict[str, Any] | None:
    argv = ["ffprobe", "-v", "error", *INPUT_LIMITS, "-show_entries"]
    argv += ["format=duration:stream=codec_type,codec_name,width,height", "-of", "json"]
    try:
        done = subprocess.run(  # noqa: S603  fixed argv, no shell
            [*argv, str(path)],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
        )
        if done.returncode != 0:
            return None
        report: dict[str, Any] = json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError):
        return None
    return report


def _finding(
    rule: str,
    passed: bool,
    expected: object = None,
    actual: object = None,
    severity: str = "failure",
) -> Any:
    finding: dict[str, Any] = {"rule": rule, "passed": passed, "severity": severity}
    if expected is not None:
        finding["expected"] = str(expected)[:256]
    if actual is not None:
        finding["actual"] = str(actual)[:256]
    return finding


# Longer than any fade or cut to black a renderer of ours makes.
BLACK_SECONDS = 1.5


def black_finding(path: Path) -> Any:
    """Advisory: sustained black frames. A dark scene can be meant, so it never fails a Video."""
    argv = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", *INPUT_LIMITS, "-i", str(path)]
    # The middle of the frame, where the picture is: a screen title and a caption stay lit around
    # a black picture, so the whole frame never counts as black.
    middle = "crop=iw*0.8:ih*0.4:iw*0.1:ih*0.25"
    argv += ["-an", "-vf", f"{middle},blackdetect=d={BLACK_SECONDS}:pix_th=0.06"]
    argv += ["-f", "null", "-"]
    try:
        done = subprocess.run(  # noqa: S603  fixed argv, no shell
            argv, capture_output=True, text=True, timeout=PROBE_TIMEOUT_SECONDS, check=False
        )
    except subprocess.TimeoutExpired:
        return _finding("media.black_segments", True, severity="warning", actual="not checked")
    found = re.findall(r"black_start:([0-9.]+) black_end:([0-9.]+)", done.stderr)
    return _finding(
        "media.black_segments",
        not found,
        severity="warning",
        actual=", ".join(f"{a}-{b}s" for a, b in found) or None,
    )


def blocks(findings: list[dict[str, Any]]) -> bool:
    """True when a finding that is not advisory did not pass (the report's verdict, D30)."""
    return any(not f["passed"] and f.get("severity", "failure") in BLOCKING for f in findings)


def evaluate(probe: dict[str, Any] | None, params: QcParameters) -> list[dict[str, Any]]:
    """Findings from the container and stream facts; decoding is checked separately."""
    if probe is None:
        return [_finding("media.readable", False, severity="critical")]
    streams = probe.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    try:
        duration = float(probe.get("format", {}).get("duration", ""))
    except ValueError:
        duration = 0.0
    findings = [
        _finding("media.readable", True),
        _finding("media.video_stream", video is not None, severity="critical"),
        _finding("media.duration_known", duration > 0),
    ]
    video, found_audio = video or {}, audio or {}
    width, height = video.get("width"), video.get("height")
    if params.allow_landscape and width and height and width > height:
        findings.append(
            _finding(
                "media.landscape",
                landscape(width, height),
                "16:9 up to 2560x1440",
                f"{width}x{height}",
            )
        )
    else:
        widths = [params.width] if params.width is not None else []
        heights = [params.height] if params.height is not None else []
        if (
            params.delivery == "instagram"
            and params.width is not None
            and params.height is not None
            and params.width > 720
        ):
            widths.append(720)
            heights.append(round(params.height * 720 / params.width / 2) * 2)
        if widths:
            findings.append(
                _finding(
                    "media.width",
                    width in widths,
                    " or ".join(str(value) for value in widths),
                    width,
                )
            )
        if heights:
            findings.append(
                _finding(
                    "media.height",
                    height in heights,
                    " or ".join(str(value) for value in heights),
                    height,
                )
            )
    for rule, wanted, actual in (
        ("media.video_codec", params.video_codec, video.get("codec_name")),
        ("media.audio_codec", params.audio_codec, found_audio.get("codec_name")),
    ):
        if wanted is not None:
            findings.append(_finding(rule, actual == wanted, wanted, actual))
    if params.require_audio:
        findings.append(_finding("media.audio_stream", audio is not None))
    if params.min_duration_seconds is not None:
        low = params.min_duration_seconds
        findings.append(_finding("media.min_duration", duration >= low, low, duration))
    if params.max_duration_seconds is not None:
        high = params.max_duration_seconds
        findings.append(_finding("media.max_duration", 0 < duration <= high, high, duration))
    return findings


class QcAdapter:
    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        try:
            params = QcParameters.model_validate(ctx.parameters)
        except ValidationError as exc:
            problems = [".".join(str(p) for p in e["loc"]) or "$" for e in exc.errors()]
            raise TaskFailureError(
                "qc.invalid_parameters", failure_class="fatal", detail={"fields": problems}
            ) from None
        outputs = {slot["name"]: slot for slot in ctx.spec.get("outputs", [])}
        if (
            set(outputs) != {OUTPUT_SLOT}
            or outputs[OUTPUT_SLOT]["artifact_type"] != REPORT_TYPE
            or [i["name"] for i in ctx.inputs] != [INPUT_SLOT]
        ):
            raise TaskFailureError(
                "task.contract_mismatch",
                failure_class="fatal",
                detail={"inputs": [INPUT_SLOT], "outputs": [OUTPUT_SLOT]},
            )

        ctx.progress("stage")
        source = ctx.stage_input(INPUT_SLOT)
        probe = probe_streams(source)
        findings = evaluate(probe, params)
        if probe is not None:
            findings.append(self._decodes(ctx, source, probe))
            if findings[-1]["passed"]:
                findings.append(black_finding(source))
        report = {
            "schema_version": 1,
            "checker": CHECKER,
            "checker_version": CHECKER_VERSION,
            "subject": {
                "artifact_id": str(ctx.inputs[0]["artifact_id"]),
                "sha256": ctx.inputs[0]["sha256"],
            },
            "verdict": "FAIL" if blocks(findings) else "PASS",
            "findings": findings,
        }
        QcReportV1.model_validate(report)
        target = ctx.scratch / "qc-report.json"
        target.write_text(json.dumps(report, sort_keys=True))
        return {
            OUTPUT_SLOT: OutputObject(
                artifact_type=REPORT_TYPE,
                path=target,
                media_type="application/json",
                provenance={
                    "adapter": CHECKER,
                    "adapter_version": CHECKER_VERSION,
                    "inputs": [str(ctx.inputs[0]["artifact_id"])],
                },
            )
        }

    @staticmethod
    def _decodes(ctx: TaskContext, source: Path, probe: dict[str, Any]) -> Any:
        """Decode every frame; any decoder error fails the check."""
        argv = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror"]
        argv += [*INPUT_LIMITS, "-i", str(source), "-f", "null"]
        argv += ["-progress", "pipe:1", "-nostats", "-"]
        errors = ctx.scratch / "decode.log"
        try:
            duration = float(probe.get("format", {}).get("duration", ""))
        except ValueError:
            duration = 0.0
        code = run_ffmpeg(argv, ctx, duration or None, errors, phase="decode")
        if code < 0:  # stopped by a signal: the check did not happen
            raise TaskFailureError(
                "ffmpeg.killed", failure_class="transient", detail={"signal": -code}
            )
        return _finding(
            "media.decodes",
            code == 0 and errors.stat().st_size == 0,
            severity="critical",
            actual=None if code == 0 else f"ffmpeg exit {code}",
        )
