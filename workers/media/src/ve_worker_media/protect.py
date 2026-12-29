"""``media.protect``: a clean master and the brand logo in, the deliverable to publish out.

Contract (task type ``media.protect``, task class ``ffmpeg``):

- input slots ``master`` (the video), ``logo`` (a PNG with transparency) and ``plan``
  (:class:`ve_contracts.protection.ProtectionPlan`);
- output slots ``video`` and ``report`` (``protection.report``: where the logo went and the
  perceptual fingerprint of the protected file);
- the size, frame rate, duration and audio of the master are kept; the audio is copied when MP4
  can carry it, and the same inputs and FFmpeg build give the same bytes.

The master is only read: a retry starts from it again, so a logo is never drawn twice.
"""

from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from ve_contracts import protection, video_fingerprint
from ve_contracts.protection import Placement, ProtectionPlan
from ve_worker import OutputObject, TaskContext, TaskFailureError
from ve_worker_media.transcode import INPUT_LIMITS, PROBE_TIMEOUT_SECONDS, run_ffmpeg

log = logging.getLogger("ve_worker_media")

ADAPTER = "ffmpeg-protect"
ADAPTER_VERSION = "3"
CRF = 18
PRESET = "medium"
AUDIO_COPIED = ("aac", "mp3")
# Instagram Reels: AAC at 128 kbps, at most 48 kHz stereo; no edit lists. Meta fetches a
# signed source over our public path at about 0.5 MB/s and gives up after about 120 seconds,
# so an Instagram deliverable is kept near 25 MB whatever its length: a long Reel is fetched
# in about 50 seconds. The margin covers rate-control overshoot and AAC's average.
INSTAGRAM_AUDIO_RATE, INSTAGRAM_AUDIO_BITS = 48_000, 128_000
INSTAGRAM_AUDIO_MARGIN = 1.05
INSTAGRAM_VIDEO_BITS = 25_000_000
INSTAGRAM_FILE_BYTES = 25_000_000
INSTAGRAM_SIZE_MARGIN = 0.90
# Below this bitrate the frame is scaled down to 720 px wide before encoding.
INSTAGRAM_720_BITS = 2_000_000
# A floor only keeps x264's rate control valid on clips longer than a Reel may be.
INSTAGRAM_MIN_VIDEO_BITS = 50_000
# A logo this close in brightness to what is behind it is drawn more solid.
LOW_CONTRAST = 40
CONTRAST_BOOST = 0.15
DURATION_TOLERANCE = 0.15
IMAGE_LIMITS = ("-protocol_whitelist", "file", "-format_whitelist", "png_pipe")


@dataclass(frozen=True)
class Stream:
    width: int
    height: int
    duration: float
    audio_codec: str | None
    audio_rate: int = 0
    audio_bits: int = 0
    audio_channels: int = 0


@dataclass(frozen=True)
class InstagramDelivery:
    video_bits: int
    width: int | None  # 720 when the size target needs a smaller frame


def probe(path: Path) -> Stream | None:
    argv = ["ffprobe", "-v", "error", *INPUT_LIMITS, "-show_entries"]
    argv += [
        "format=duration:stream=codec_type,codec_name,width,height,sample_rate,bit_rate,channels",
        "-of",
        "json",
    ]
    try:
        done = subprocess.run(  # noqa: S603  fixed argv, no shell
            [*argv, str(path)],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
        )
        report = json.loads(done.stdout)
        streams = report["streams"]
        video = next(s for s in streams if s.get("codec_type") == "video")
        audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
        return Stream(
            int(video["width"]),
            int(video["height"]),
            float(report["format"]["duration"]),
            None if audio is None else str(audio.get("codec_name")),
            int((audio or {}).get("sample_rate") or 0),
            int((audio or {}).get("bit_rate") or 0),
            int((audio or {}).get("channels") or 0),
        )
    except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError, StopIteration):
        return None


def _mean_grey(argv: list[str]) -> int | None:
    """The average grey of one picture, scaled down to a single pixel."""
    try:
        done = subprocess.run(  # noqa: S603  fixed argv, no shell
            [*argv, "-frames:v", "1", "-f", "rawvideo", "pipe:1"],
            capture_output=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    return done.stdout[0] if done.returncode == 0 and done.stdout else None


def opacities(
    plan: ProtectionPlan, master: Path, logo: Path, found: list[Placement], duration: float
) -> list[float]:
    """The plan's opacity, raised where the logo would fade into what is behind it."""
    base = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
    own = _mean_grey(
        [*base, *IMAGE_LIMITS, "-f", "png_pipe", "-i", str(logo), "-vf", "scale=1:1,format=gray"]
    )
    chosen = []
    for place in found:
        end = duration if place.end is None else place.end
        crop = f"crop={place.width}:{place.width}:{place.x}:{place.y},scale=1:1:flags=area"
        behind = _mean_grey(
            [*base, "-ss", f"{(place.start + end) / 2:.3f}", *INPUT_LIMITS, "-i", str(master),
             "-vf", f"{crop},format=gray"]
        )  # fmt: skip
        weak = own is not None and behind is not None and abs(own - behind) < LOW_CONTRAST
        chosen.append(min(1.0, round(plan.opacity + (CONTRAST_BOOST if weak else 0.0), 2)))
    return chosen


def filter_graph(found: list[Placement], solid: list[float]) -> str:
    """One overlay for each distinct place and opacity, switched on during its scenes."""
    groups: dict[tuple[int, int, int, float], list[str]] = {}
    for place, opacity in zip(found, solid, strict=True):
        window = f"gte(t,{place.start})"
        if place.end is not None:
            window += f"*lt(t,{place.end})"
        groups.setdefault((place.x, place.y, place.width, opacity), []).append(window)
    keys = list(groups)
    parts = [f"[1:v]format=rgba,split={len(keys)}" + "".join(f"[s{i}]" for i in range(len(keys)))]
    last = "0:v:0"
    for i, key in enumerate(keys):
        x, y, width, opacity = key
        parts.append(f"[s{i}]scale={width}:-1,colorchannelmixer=aa={opacity}[l{i}]")
        enable = "+".join(groups[key])
        parts.append(f"[{last}][l{i}]overlay=x={x}:y={y}:format=auto:enable='{enable}'[v{i}]")
        last = f"v{i}"
    parts.append(f"[{last}]format=yuv420p[out]")
    return ";".join(parts)


def _audio_fits_instagram(source: Stream) -> bool:
    return (
        source.audio_codec == "aac"
        and 0 < source.audio_bits <= INSTAGRAM_AUDIO_BITS * INSTAGRAM_AUDIO_MARGIN
        and source.audio_rate <= INSTAGRAM_AUDIO_RATE
        and source.audio_channels <= 2
    )


def _instagram_delivery(source: Stream) -> InstagramDelivery:
    room = (
        INSTAGRAM_FILE_BYTES * 8 * INSTAGRAM_SIZE_MARGIN / max(source.duration, 1.0)
        - INSTAGRAM_AUDIO_BITS
    )
    bits = int(max(INSTAGRAM_MIN_VIDEO_BITS, min(INSTAGRAM_VIDEO_BITS, room)))
    width = 720 if bits < INSTAGRAM_720_BITS and source.width > 720 else None
    return InstagramDelivery(bits, width)


def command(
    master: Path, logo: Path, graph: str, source: Stream, target: Path, delivery: str | None
) -> list[str]:
    video = ["-c:v", "libx264", "-preset", PRESET]
    if delivery == "instagram":
        chosen = _instagram_delivery(source)
        video += [
            "-b:v",
            str(chosen.video_bits),
            "-maxrate",
            str(int(chosen.video_bits * 1.2)),
            "-bufsize",
            str(chosen.video_bits * 2),
        ]
        if chosen.width is not None:
            graph = f"{graph};[out]scale={chosen.width}:-2,format=yuv420p[vout]"
        label = "vout" if chosen.width is not None else "out"
    else:
        video += ["-crf", str(CRF)]
        label = "out"
    argv = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    argv += [*INPUT_LIMITS, "-i", str(master)]
    argv += [*IMAGE_LIMITS, "-f", "png_pipe", "-i", str(logo)]
    argv += [
        "-filter_complex",
        graph,
        "-map",
        f"[{label}]",
        "-map",
        "0:a:0?",
        "-map_metadata",
        "-1",
    ]
    argv += video
    movflags = "+faststart"
    if delivery == "instagram":
        argv += ["-use_editlist", "0"]
        movflags += "+negative_cts_offsets"  # keeps B-frames on time without an edit list
        if _audio_fits_instagram(source):
            argv += ["-c:a", "copy"]
        else:
            argv += ["-c:a", "aac", "-b:a", str(INSTAGRAM_AUDIO_BITS)]
            argv += [
                "-ar",
                str(INSTAGRAM_AUDIO_RATE),
                "-ac",
                str(min(source.audio_channels, 2) or 2),
            ]
    elif source.audio_codec in AUDIO_COPIED:
        argv += ["-c:a", "copy"]
    else:
        argv += ["-c:a", "aac", "-b:a", "192k"]
    argv += ["-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"]
    argv += ["-movflags", movflags, "-f", "mp4"]
    argv += ["-progress", "pipe:1", "-nostats", str(target)]
    return argv


class ProtectAdapter:
    def __init__(self, ffmpeg_version: str) -> None:
        self._version = ffmpeg_version

    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        outputs = {slot["name"]: slot for slot in ctx.spec.get("outputs", [])}
        wanted = {protection.MASTER_SLOT, protection.LOGO_SLOT, protection.PLAN_SLOT}
        if (
            set(outputs) != {protection.VIDEO_SLOT, protection.REPORT_SLOT}
            or {i["name"] for i in ctx.inputs} != wanted
        ):
            raise TaskFailureError(
                "task.contract_mismatch",
                failure_class="fatal",
                detail={"inputs": sorted(wanted), "outputs": ["report", "video"]},
            )
        ctx.progress("stage")
        master = ctx.stage_input(protection.MASTER_SLOT)
        logo = ctx.stage_input(protection.LOGO_SLOT)
        try:
            plan = ProtectionPlan.model_validate_json(
                ctx.stage_input(protection.PLAN_SLOT).read_bytes()
            )
        except ValidationError:
            raise TaskFailureError("protection.plan_invalid", failure_class="fatal") from None
        source = probe(master)
        if source is None:
            raise TaskFailureError("ffmpeg.input_unreadable", failure_class="fatal")

        found = protection.placements(plan, source.width, source.height, source.duration)
        solid = opacities(plan, master, logo, found, source.duration)
        target = ctx.scratch / "protected.mp4"
        errors = ctx.scratch / "ffmpeg.log"
        argv = command(master, logo, filter_graph(found, solid), source, target, plan.delivery)
        code = run_ffmpeg(argv, ctx, source.duration, errors, phase="protect")
        if code != 0:
            self._fail(code, errors)

        ctx.progress("verify")
        made = probe(target)
        delivery = _instagram_delivery(source) if plan.delivery == "instagram" else None
        scaled = (
            delivery is not None
            and delivery.width is not None
            and made is not None
            and made.width == delivery.width
            and abs(made.height - source.height * delivery.width / source.width) <= 2
        )
        if (
            made is None
            or ((made.width, made.height) != (source.width, source.height) and not scaled)
            or abs(made.duration - source.duration) > DURATION_TOLERANCE
            or (made.audio_codec is None) != (source.audio_codec is None)
        ):
            raise TaskFailureError("protection.output_invalid", failure_class="fatal")
        try:
            frames = video_fingerprint.of_file(target)
        except video_fingerprint.FingerprintError:
            raise TaskFailureError("protection.fingerprint_failed", failure_class="fatal") from None
        report = ctx.scratch / "protection-report.json"
        report.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "algorithm": video_fingerprint.ALGORITHM,
                    "version": video_fingerprint.VERSION,
                    "frames": frames,
                    "logo_version": plan.logo_version,
                    "placements": [
                        {**place.model_dump(), "opacity": opacity}
                        for place, opacity in zip(found, solid, strict=True)
                    ],
                },
                sort_keys=True,
            )
        )
        parameters: dict[str, object] = {"width": made.width, "height": made.height}
        if delivery is None:
            parameters["crf"] = CRF
        else:
            parameters["delivery"] = "instagram"
            parameters["video_bits"] = delivery.video_bits
        provenance = {
            "adapter": ADAPTER,
            "adapter_version": ADAPTER_VERSION,
            "ffmpeg_version": self._version,
            "inputs": [i["artifact_id"] for i in ctx.inputs],
            "duration_seconds": made.duration,
            "parameters": parameters,
            "logo_version": plan.logo_version,
        }
        return {
            protection.VIDEO_SLOT: OutputObject(
                artifact_type=outputs[protection.VIDEO_SLOT]["artifact_type"],
                path=target,
                media_type="video/mp4",
                provenance=provenance,
            ),
            protection.REPORT_SLOT: OutputObject(
                artifact_type=outputs[protection.REPORT_SLOT]["artifact_type"],
                path=report,
                media_type="application/json",
                provenance={"adapter": ADAPTER, "adapter_version": ADAPTER_VERSION},
            ),
        }

    @staticmethod
    def _fail(code: int, errors: Path) -> None:
        tail = errors.read_text(errors="replace")[-2000:]
        log.error("ffmpeg failed with exit code %s: %s", code, json.dumps(tail)[1:-1])
        if "No space left on device" in tail:
            raise TaskFailureError("storage.scratch_full", failure_class="transient")
        if code < 0:
            raise TaskFailureError(
                "ffmpeg.killed", failure_class="transient", detail={"signal": -code}
            )
        raise TaskFailureError("ffmpeg.failed", failure_class="fatal", detail={"exit_code": code})
