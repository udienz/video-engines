"""Render one editorial render bundle (zip) and its narration archive into an MP4 with Remotion.

    python -m ve_worker_render.bundle bundle.zip out.mp4 --narration narration.zip

The narration is spoken once by the TTS task; this module only reads it.

The bundle is untrusted data: only the files its ``bundle.json`` names are extracted, under
fixed names, with size limits. Nothing from a bundle is executed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any

from ve_contracts import compose_scene, compose_scene_v2, humanoid
from ve_contracts.curated_models import credit_for
from ve_contracts.model import MAX_MODEL_BYTES
from ve_contracts.model import validate as validate_model
from ve_contracts.narration import text_sha256
from ve_contracts.render_bundle import MAX_IMAGES, MAX_SCENES, MAX_SHOTS_PER_SCENE
from ve_contracts.render_limits import DEFAULT_SECONDS
from ve_contracts.video_size import landscape
from ve_worker_render import music
from ve_worker_render.audio_archive import (
    NarrationError,
    NarrationMismatchError,
    read_archive,
    sentences,
    wav_seconds,
)

log = logging.getLogger(__name__)

# The Remotion project. An installed package does not hold it, so the worker image names it.
REMOTION_DIR = Path(
    os.environ.get("VE_RENDER_REMOTION_DIR") or Path(__file__).resolve().parents[2] / "remotion"
)
MAX_FILE_BYTES = 8 * 1024 * 1024
# The optional top-level ``model_triangles``: the render budget the owner set for 3D models.
DEFAULT_MODEL_TRIANGLES = 50_000
MAX_MODEL_TRIANGLES = 500_000
# Version 2: shots bound to narration words (docs/architecture/render-bundle.md).
MAX_SHOTS = 400
MAX_DISTINCT_IMAGES = 200
MAX_TRANSITION_MS = 1000
TRANSITIONS = ("cut", "crossfade", "dip")
MOTIONS = ("none", "slow_push")
MAX_TEXT = 1000
LEAD_SECONDS, TAIL_SECONDS = 0.25, 0.35
# The optional ``renderer`` field; remotion without it. ``auto`` asks the worker to pick the
# first enabled backend that draws every feature the bundle needs (plan §27).
RENDERERS = ("remotion", "hyperframes", "auto")
IMAGE_SUFFIXES = (".svg", ".png", ".jpg")
# Textures a compose@2 sprite or character part may name. SVG is drawn from a canvas, not a texture.
ASSET_SUFFIXES = (".png", ".jpg", ".webp")
MAX_COMPOSE_ASSETS = compose_scene_v2.MAX_ASSETS
DIGEST = re.compile(r"[0-9a-f]{64}")
# Version 3: stock video clips as shots. Bounds are starting values, not measured on the target.
MAX_CLIPS = 20
MAX_PREPARE_SECONDS = 600.0  # wall time for preparing all clips of one bundle
CLIP_CODECS = ("h264", "hevc", "vp9", "av1")
# A clip is untrusted: read it as an MP4 file only, from a local file only, so it cannot name a
# playlist, a network address, or another file for FFmpeg to open.
INPUT_GUARD = [
    "-f",
    "mov",
    "-format_whitelist",
    "mov,mp4,m4a,3gp,3g2,mj2",
    "-protocol_whitelist",
    "file",
]
MAX_CLIP_BYTES = 40 * 1024 * 1024
MAX_CLIP_SOURCE_SECONDS = 300.0  # longest source file accepted
MAX_CLIP_SECONDS = 20.0  # longest piece used after trimming
MAX_CLIP_SIDE = 4096  # widest or tallest source accepted, in pixels
MAX_CLIP_START_MS = 300_000
CLIP_SUFFIXES = (".mp4",)
SHOT_AREA = (1080, 1920)  # a clip fills the portrait frame, as a picture does
CLIP_TIMEOUT_SECONDS = 120

# Turns one clip into the bounded format: (source, target, start_ms, fps) -> frames in the target.
Transcode = Callable[[Path, Path, int, int, tuple[int, int]], int]


class BundleError(ValueError):
    pass


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise BundleError(f"{name} must be a non-empty text of at most {MAX_TEXT} characters")
    return value


def _read(archive: zipfile.ZipFile, name: str, limit: int = MAX_FILE_BYTES) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError:
        raise BundleError(f"the bundle has no file {name!r}") from None
    if info.file_size > limit:
        raise BundleError(f"{name!r} is larger than {limit} bytes")
    return archive.read(info)


def _probe(path: Path) -> dict[str, Any]:
    """Width, height, and duration of the first video stream, from ffprobe."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise BundleError("ffprobe is not installed, so clips cannot be checked")
    try:
        done = subprocess.run(  # noqa: S603
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v",
                "-show_entries",
                "stream=width,height,codec_name,duration:format=duration",
                "-of",
                "json",
                *INPUT_GUARD,
                str(path),
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
        found = json.loads(done.stdout or b"{}")
        (stream,) = found["streams"]  # exactly one video stream, so what we check is what we use
        duration = float(found["format"]["duration"])
        if stream.get("duration") not in (None, "N/A"):
            duration = max(duration, float(stream["duration"]))
        probed = {
            "width": int(stream["width"]),
            "height": int(stream["height"]),
            "duration": duration,
            "codec": stream.get("codec_name"),
        }
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise BundleError(
            "a clip could not be read as video (one video stream is required)"
        ) from None
    if probed["codec"] not in CLIP_CODECS:
        raise BundleError("a clip uses a video codec the renderer does not accept")
    return probed


def normalize_clip(
    source: Path, target: Path, start_ms: int, fps: int, area: tuple[int, int] = SHOT_AREA
) -> int:
    """Trim a clip, crop it to the picture area, drop its audio, and re-encode it.

    The result is H.264 without sound at the size of a shot, at most ``MAX_CLIP_SECONDS`` long,
    so the renderer never decodes an arbitrary file. Returns the frames in the result.
    """
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise BundleError("ffmpeg is not installed, so clips cannot be prepared")
    found = _probe(source)
    if max(found["width"], found["height"]) > MAX_CLIP_SIDE:
        raise BundleError(f"a clip is larger than {MAX_CLIP_SIDE} pixels on a side")
    if not 0 < found["duration"] <= MAX_CLIP_SOURCE_SECONDS:
        raise BundleError(f"a clip must last more than 0 and at most {MAX_CLIP_SOURCE_SECONDS}s")
    if start_ms / 1000 >= found["duration"]:
        raise BundleError("clip_start_ms is at or after the end of the clip")
    width, height = area
    try:
        done = subprocess.run(  # noqa: S603
            [
                ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-threads",
                "2",
                "-ss",
                f"{start_ms / 1000:.3f}",
                *INPUT_GUARD,
                "-i",
                str(source),
                "-map",
                "0:v:0",
                "-dn",
                "-sn",
                "-t",
                str(MAX_CLIP_SECONDS),
                "-an",
                "-vf",
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},fps={fps}",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "-y",
                str(target),
            ],
            capture_output=True,
            timeout=CLIP_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise BundleError("a clip could not be prepared") from None
    if done.returncode != 0 or not target.is_file():
        raise BundleError("a clip could not be prepared")
    return int(max(1, round(_probe(target)["duration"] * fps)))


CHASE_TEMPLATE = "timun-mas-chase@1"
STORY_TEMPLATE = "story-run@1"
STORY_25D_TEMPLATE = "story-run-2.5d@1"
SCENE_DECK_TEMPLATE = "scene-deck@1"
COMPOSE_TEMPLATE = "compose@1"
COMPOSE_V2_TEMPLATE = "compose@2"
THREE_TEMPLATES_DIR = REMOTION_DIR / "src" / "three" / "templates"
ACTIONS = {
    "timun-mas": ("walk", "run", "look-back", "reach", "carry"),
    "buto-ijo": ("walk", "run", "look-back"),
    "toba": ("fish", "listen", "look", "nod", "shout", "smile", "watch"),
    "ikan-emas": ("jump", "swim"),
    "putri": ("give", "listen", "point", "smile", "speak", "transform", "watch"),
    "samosir": (
        "climb",
        "eat",
        "give",
        "look",
        "receive",
        "run",
        "smile",
        "speak",
        "startle",
        "walk",
        "watch",
    ),
}
STORY_25D_ACTIONS = {
    "timun-mas": ACTIONS["timun-mas"],
    "buto-ijo": ACTIONS["buto-ijo"],
}
SCENE_DECK_TYPES = {"rect", "circle", "ellipse", "line", "arrow", "label", "layer", "flow"}
SCENE_DECK_COLORS = re.compile(r"^#[0-9a-fA-F]{6}$")
SCENE_DECK_ID = re.compile(r"^[A-Za-z0-9_-]{1,48}$")


TOBA_ENVIRONMENTS = (
    "river",
    "riverbank",
    "village",
    "yard",
    "kitchen",
    "trail",
    "field",
    "hill",
    "lake",
)


def _story_plan(shot: dict[str, Any], narration: str) -> dict[str, Any]:
    environment = shot["environment"]
    actors = shot["actors"]
    count = len(sentences(narration))
    if (
        environment not in ("forest", "rice-fields", *TOBA_ENVIRONMENTS)
        or not isinstance(actors, dict)
        or not actors
    ):
        raise BundleError("a story needs a known environment and at least one actor")
    for actor, actions in actors.items():
        if (
            (actor in ("timun-mas", "buto-ijo")) != (environment in ("forest", "rice-fields"))
            or actor not in ACTIONS
            or not isinstance(actions, list)
            or len(actions) != count
        ):
            raise BundleError("each known actor needs one action per sentence")
        if any(action not in ACTIONS[actor] for action in actions):
            raise BundleError(f"unsupported action for {actor}")
    return {"environment": environment, "actors": actors}


def _story_25d_plan(shot: dict[str, Any], narration: str) -> dict[str, Any]:
    params = shot.get("params")
    if not isinstance(params, dict) or set(params) != {"environment", "actors"}:
        raise BundleError("story-run-2.5d@1 params need environment and actors only")
    if params.get("environment") not in ("forest", "rice-fields"):
        raise BundleError("story-run-2.5d@1 environment must be forest or rice-fields")
    actors = params.get("actors")
    if not isinstance(actors, dict) or not actors or set(actors) - set(STORY_25D_ACTIONS):
        raise BundleError("story-run-2.5d@1 needs at least one supported actor")
    for actor, actions in actors.items():
        if (
            not isinstance(actions, list)
            or len(actions) != len(sentences(narration))
            or any(action not in STORY_25D_ACTIONS[actor] for action in actions)
        ):
            raise BundleError(f"story-run-2.5d@1 {actor} needs one supported action per sentence")
    return {"environment": params["environment"], "actors": actors}


def _scene_deck_plan(shot: dict[str, Any], narration: str) -> dict[str, Any]:
    params = shot.get("params")
    if not isinstance(params, dict) or set(params) != {"background", "camera", "elements"}:
        raise BundleError("scene-deck@1 params need background, camera, and elements only")
    background = params["background"]
    camera = params["camera"]
    elements = params["elements"]
    if not isinstance(background, str) or not SCENE_DECK_COLORS.fullmatch(background):
        raise BundleError("scene-deck@1 background must be a six-digit hex color")
    if (
        not isinstance(camera, dict)
        or set(camera) != {"move"}
        or camera["move"]
        not in (
            "static",
            "pan-left",
            "pan-right",
            "zoom-in",
            "zoom-out",
        )
    ):
        raise BundleError("scene-deck@1 camera move is unsupported")
    if not isinstance(elements, list) or not 1 <= len(elements) <= 40:
        raise BundleError("scene-deck@1 needs 1 to 40 elements")
    ids: set[str] = set()
    sentence_count = len(sentences(narration))
    for element in elements:
        required = {"id", "type", "x", "y", "width", "height"}
        optional = {
            "fill",
            "stroke",
            "stroke_width",
            "text",
            "text_color",
            "font_size",
            "tween",
            "depth",
        }
        if (
            not isinstance(element, dict)
            or not required <= set(element)
            or set(element) - required - optional
        ):
            raise BundleError("scene-deck@1 element has unknown or missing fields")
        identity, kind = element["id"], element["type"]
        if (
            not isinstance(identity, str)
            or not SCENE_DECK_ID.fullmatch(identity)
            or identity in ids
        ):
            raise BundleError("scene-deck@1 element ids must be unique simple names")
        ids.add(identity)
        if not isinstance(kind, str) or kind not in SCENE_DECK_TYPES:
            raise BundleError("scene-deck@1 element type is unsupported")
        if "depth" in element and (
            isinstance(element["depth"], bool)
            or not isinstance(element["depth"], (int, float))
            or not math.isfinite(element["depth"])
            or not 0 <= element["depth"] <= 1
        ):
            raise BundleError("scene-deck@1 depth must be from 0 to 1")
        for key, maximum in (("x", 360), ("width", 360), ("y", 640), ("height", 640)):
            value = element[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise BundleError(f"scene-deck@1 {key} must be a finite number")
            if (key in ("x", "y") and not 0 <= value <= maximum) or (
                key in ("width", "height") and not 0 <= value <= maximum
            ):
                raise BundleError(f"scene-deck@1 {key} is outside the 360x640 canvas")
        if element["x"] + element["width"] > 360 or element["y"] + element["height"] > 640:
            raise BundleError("scene-deck@1 element is outside the 360x640 canvas")
        for key in ("fill", "stroke", "text_color"):
            if key in element and (
                not isinstance(element[key], str) or not SCENE_DECK_COLORS.fullmatch(element[key])
            ):
                raise BundleError(f"scene-deck@1 {key} must be a six-digit hex color")
        if "stroke_width" in element and (
            isinstance(element["stroke_width"], bool)
            or not isinstance(element["stroke_width"], (int, float))
            or not 0 <= element["stroke_width"] <= 16
        ):
            raise BundleError("scene-deck@1 stroke_width must be from 0 to 16")
        if "text" in element and (
            not isinstance(element["text"], str)
            or not element["text"].strip()
            or len(element["text"]) > 120
        ):
            raise BundleError("scene-deck@1 text must be 1 to 120 characters")
        if kind == "label" and ("text" not in element or "fill" not in element):
            raise BundleError("scene-deck@1 labels need text and fill")
        if kind in {"rect", "circle", "ellipse", "layer"} and "fill" not in element:
            raise BundleError(f"scene-deck@1 {kind} needs fill")
        if kind in {"line", "arrow", "flow"} and "stroke" not in element:
            raise BundleError(f"scene-deck@1 {kind} needs stroke")
        if kind in {"circle", "ellipse"} and (element["width"] <= 0 or element["height"] <= 0):
            raise BundleError(f"scene-deck@1 {kind} needs positive width and height")
        if "font_size" in element and (
            isinstance(element["font_size"], bool)
            or not isinstance(element["font_size"], int)
            or not 12 <= element["font_size"] <= 64
        ):
            raise BundleError("scene-deck@1 font_size must be from 12 to 64")
        tween = element.get("tween")
        if tween is not None:
            if not isinstance(tween, dict) or set(tween) != {
                "property",
                "from",
                "to",
                "from_sentence",
                "to_sentence",
            }:
                raise BundleError("scene-deck@1 tween fields are invalid")
            prop = tween["property"]
            if not isinstance(prop, str) or prop not in ("x", "y", "opacity", "scale"):
                raise BundleError("scene-deck@1 tween property is unsupported")
            start, end = tween["from_sentence"], tween["to_sentence"]
            if (
                isinstance(start, bool)
                or not isinstance(start, int)
                or isinstance(end, bool)
                or not isinstance(end, int)
                or not 0 <= start < end < sentence_count
            ):
                raise BundleError("scene-deck@1 tween sentence range is invalid")
            low, high = {"x": (0, 360), "y": (0, 640), "opacity": (0, 1), "scale": (0.1, 4)}[prop]
            if any(
                isinstance(tween[key], bool)
                or not isinstance(tween[key], (int, float))
                or not low <= tween[key] <= high
                for key in ("from", "to")
            ):
                raise BundleError(f"scene-deck@1 tween {prop} values are out of range")
    return params


def unpack(
    bundle: Path,
    public: Path,
    transcode: Transcode = normalize_clip,
    check: Callable[[], None] = lambda: None,
    *,
    chase_preview: bool = False,
    animation_worker: bool = False,
    universal: bool = False,
) -> dict[str, Any]:
    """Validate the bundle and extract its images into ``public`` under generated names.

    A version 3 clip goes through ``transcode`` into a bounded format first. ``check`` runs
    before each clip, so a cancelled task stops there, and all clips share one time budget.
    ``universal`` reads every version in one worker, so the version decides which composition
    draws it; the three single-purpose modes keep refusing documents they were not built for.
    """
    started = time.monotonic()
    try:
        with zipfile.ZipFile(bundle) as archive:
            document = json.loads(_read(archive, "bundle.json"))
            model_triangles = document.get("model_triangles", DEFAULT_MODEL_TRIANGLES)
            if type(model_triangles) is not int or not (
                DEFAULT_MODEL_TRIANGLES <= model_triangles <= MAX_MODEL_TRIANGLES
            ):
                raise BundleError(
                    f"model_triangles must be {DEFAULT_MODEL_TRIANGLES} to {MAX_MODEL_TRIANGLES}"
                )
            version = document.get("schema_version")
            permitted: tuple[int, ...] = (
                (1, 2, 3, 4, 5, 6)
                if universal
                else ((5,) if chase_preview or animation_worker else (1, 2, 3, 4, 6))
            )
            if version not in permitted:
                raise BundleError("unsupported bundle schema_version")
            animated = version == 5 and (chase_preview or animation_worker or universal)
            renderer = document.get("renderer", "remotion")
            if renderer not in RENDERERS:
                raise BundleError(f"unsupported renderer: {str(renderer)[:40]!r}")
            fps, width, height = (document.get(k) for k in ("fps", "width", "height"))
            wide = landscape(width, height) and (version != 5 or (width, height) == (1920, 1080))
            if fps not in (24, 25, 30) or (not wide and (width, height) != (1080, 1920)):
                raise BundleError(
                    "expected 1080x1920 or even 16:9 up to 2560x1440 at 24, 25, or 30 fps"
                )
            scenes = document.get("scenes")
            if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
                raise BundleError(f"a bundle holds 1 to {MAX_SCENES} scenes")
            if version == 5 and fps != 30:
                raise BundleError("animation requires Remotion at 30 fps")
            # Version 6 is the 3D profile. The bundle stays readable with either renderer: the
            # worker that draws it names what it cannot draw (`render.capability_gap`), so a
            # HyperFrames request for compose@1/compose@2 is drawn by the page while a request for
            # a template the page does not have fails by name instead of being swapped for
            # Remotion (plan §27).
            names: dict[str, str] = {}

            def image_name(image: Any) -> str:
                suffix = Path(str(image)).suffix.lower()
                if suffix not in IMAGE_SUFFIXES:
                    raise BundleError(f"unsupported image type: {image!r}")
                if image not in names:
                    if len(names) >= (MAX_DISTINCT_IMAGES if version >= 2 else 10**9):
                        raise BundleError(f"a bundle holds at most {MAX_DISTINCT_IMAGES} images")
                    names[image] = f"image{len(names)}{suffix}"
                    (public / names[image]).write_bytes(_read(archive, image))
                return names[image]

            assets: dict[str, str] = {}
            listed = set(archive.namelist())

            def asset_file(digest: Any) -> str:
                """The bundle-local file of one verified image, named by its content address."""
                if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
                    raise BundleError("a compose@2 asset needs a sha256 hash")
                if digest in assets:
                    return assets[digest]
                if len(assets) >= MAX_COMPOSE_ASSETS:
                    raise BundleError(f"a bundle holds at most {MAX_COMPOSE_ASSETS} sprite images")
                for suffix in ASSET_SUFFIXES:
                    name = f"assets/{digest}{suffix}"
                    if name not in listed:
                        continue
                    data = _read(archive, name)  # one that is too large says so
                    if hashlib.sha256(data).hexdigest() != digest:
                        raise BundleError(f"asset.integrity: {name} does not match its hash")
                    (public / "assets").mkdir(exist_ok=True)
                    (public / name).write_bytes(data)
                    assets[digest] = name
                    return name
                raise BundleError(f"asset.missing: the bundle carries no image for {digest}")

            clips: dict[tuple[str, int], tuple[str, int]] = {}

            def clip_item(clip: Any, start_ms: int) -> tuple[str, int]:
                if not isinstance(clip, str) or Path(clip).suffix.lower() not in CLIP_SUFFIXES:
                    raise BundleError(f"unsupported clip type: {clip!r}")
                key = (clip, start_ms)
                if key not in clips:
                    if len(clips) >= MAX_CLIPS:
                        raise BundleError(f"a bundle holds at most {MAX_CLIPS} clips")
                    if time.monotonic() - started > MAX_PREPARE_SECONDS:
                        raise BundleError(f"preparing the clips took over {MAX_PREPARE_SECONDS}s")
                    check()
                    number = len(clips)
                    with tempfile.TemporaryDirectory() as scratch:
                        raw = Path(scratch) / "clip.mp4"
                        raw.write_bytes(_read(archive, clip, MAX_CLIP_BYTES))
                        target = public / f"clip{number}.mp4"
                        clips[key] = (
                            target.name,
                            transcode(
                                raw, target, start_ms, fps, (width, height) if wide else SHOT_AREA
                            ),
                        )
                return clips[key]

            models: set[str] = set()
            out = []
            seen_shots: set[str] = set()
            for index, scene in enumerate(scenes):
                if version >= 2 and not (
                    version == 6 and "images" in scene and "shots" not in scene
                ):
                    out.append(
                        _scene_v2(
                            index,
                            scene,
                            image_name,
                            seen_shots,
                            clip_item if version in (3, 4, 6) else None,
                            # compose@2 carries verified images in the animation profile too:
                            # a Studio story whose visuals are frozen bindings is v5, not 3D.
                            asset_file=asset_file if version in (5, 6) else None,
                            chase_preview=version == 5 and chase_preview,
                            animation_worker=animated,
                            three_d=version == 6,
                        )
                    )
                    for shot in out[-1]["shots"]:
                        rigs = {
                            obj["rig"]
                            for obj in (shot.get("params") or {}).get("objects") or ()
                            if "rig" in obj
                        }
                        for digest in shot.get("models", []):
                            if digest in models:
                                continue
                            if len(models) >= 12:
                                raise BundleError("model.limit: use up to twelve models")
                            name = f"models/{digest}.glb"
                            try:
                                data = _model(
                                    archive,
                                    name,
                                    digest,
                                    rigged=digest in rigs,
                                    max_triangles=model_triangles,
                                )
                            except BundleError as error:
                                # A staged scene has a picture of its own: it loses the model, the
                                # video does not fail.
                                if not show_picture(shot):
                                    raise
                                sid = scene.get("id")
                                log.warning("%s: %s; scene %s shows its picture", name, error, sid)
                                break
                            (public / "models").mkdir(exist_ok=True)
                            (public / name).write_bytes(data)
                            models.add(digest)
                    continue
                images = scene.get("images")
                if not isinstance(images, list) or not 1 <= len(images) <= MAX_IMAGES:
                    raise BundleError(f"a scene holds 1 to {MAX_IMAGES} images")
                for image in images:
                    image_name(image)
                out.append(
                    {
                        "id": f"scene{index}",
                        "narration": _text(scene.get("narration"), "narration"),
                        "screenText": _text(scene.get("screen_text"), "screen_text"),
                        "images": [names[i] for i in images],
                    }
                )
            if (
                version == 5
                and len(out) > 1
                and (
                    len({scene["shots"][0]["template"] for scene in out}) != 1
                    or out[0]["shots"][0]["template"]
                    not in (
                        STORY_TEMPLATE,
                        STORY_25D_TEMPLATE,
                        SCENE_DECK_TEMPLATE,
                        COMPOSE_TEMPLATE,
                        COMPOSE_V2_TEMPLATE,
                    )
                )
            ):
                raise BundleError("multi-scene animation requires one story template throughout")
            if (
                version == 5
                and wide
                and any(scene["shots"][0]["template"] != COMPOSE_TEMPLATE for scene in out)
            ):
                raise BundleError("landscape animation requires compose@1")
            if (
                version == 6
                and (width, height) not in ((1080, 1920), (1920, 1080))
                and any(
                    shot.get("template") == COMPOSE_TEMPLATE
                    for scene in out
                    for shot in scene.get("shots", ())
                )
            ):
                raise BundleError("compose@1 requires 1080x1920 or 1920x1080")
            track = _music(archive, document, public) if version >= 4 else None
    except (zipfile.BadZipFile, json.JSONDecodeError, AttributeError) as exc:
        raise BundleError(f"not a render bundle: {exc}") from None
    except music.MusicError as exc:
        raise BundleError(str(exc)) from None
    if version >= 2 and out[0].get("shots") and out[0]["shots"][0]["transition"] != "cut":
        raise BundleError("the first shot of a bundle must start with a cut")
    reason = document.get(
        "renderer_reason"
    )  # the producer's note why it did not ask for hyperframes
    templates = {shot.get("template") for scene in out for shot in scene.get("shots") or [] if shot}
    # A version 5 document is drawn by the animation composition, whatever drew the worker, unless
    # it is a Studio story of frozen visuals: compose@2 is drawn from verified bundle images, and
    # only the production composition knows it.
    drawn_by_animation = version == 5 and templates != {COMPOSE_V2_TEMPLATE}
    # A requested backend is never refused here: the page draws the story, deck and compose shots
    # it advertises, and what it does not draw is the adapter's named gap for that backend
    # (plan §27, capability selection).
    return {
        "renderer": renderer,
        "renderer_reason": reason if isinstance(reason, str) and len(reason) <= 40 else None,
        "animation": drawn_by_animation,
        "title": _text(document.get("title"), "title"),
        "width": width,
        "height": height,
        "fps": fps,
        "scenes": out,
        "music": track,
    }


def _model(
    archive: zipfile.ZipFile,
    name: str,
    digest: str,
    *,
    rigged: bool,
    max_triangles: int = DEFAULT_MODEL_TRIANGLES,
) -> bytes:
    """The verified bytes of one registered GLB."""
    data = _read(archive, name, MAX_MODEL_BYTES)
    if hashlib.sha256(data).hexdigest() != digest:
        raise BundleError("model.integrity: rebuild the registered model")
    try:
        if rigged:
            humanoid.inspect(data)
        else:
            validate_model(data, max_triangles=max_triangles)
    except ValueError as error:
        raise BundleError(str(error)) from None
    return data


def show_picture(shot: dict[str, Any]) -> bool:
    """Turn one staged model shot into a picture shot. False when it has no picture to show."""
    stage = (shot.get("params") or {}).get("stage") or {}
    picture = (shot.get("assets") or {}).get(stage.get("picture"))
    if picture is None:
        return False
    for key in ("template", "params", "assets", "models", "modelCredit", "id"):
        shot.pop(key, None)
    shot.update(image=picture, motion="slow_push")
    return True


def _music(
    archive: zipfile.ZipFile, document: dict[str, Any], public: Path
) -> dict[str, Any] | None:
    """The version 4 music track, extracted to ``public`` under a generated name, or None."""
    if "music" not in document:
        return None
    meta = music.parse(document["music"])
    suffix = Path(meta["file"]).suffix.lower()
    target = public / f"music{suffix}"
    target.write_bytes(_read(archive, meta["file"], music.MAX_BYTES))
    music.check(target, music.FORMATS[suffix])
    return {**meta, "file": target.name}


def _scene_v2(
    index: int,
    scene: Any,
    image_name: Callable[[Any], str],
    seen: set[str],
    clip_item: Callable[[Any, int], tuple[str, int]] | None = None,
    asset_file: Callable[[Any], str] | None = None,
    *,
    chase_preview: bool = False,
    animation_worker: bool = False,
    three_d: bool = False,
) -> dict[str, Any]:
    """One version 2 or 3 scene: shots bound to the words of the narration.

    ``clip_item`` is given for version 3, where a shot may hold a clip instead of an image.
    """
    narration = _text(scene.get("narration"), "narration")
    shots = scene.get("shots")
    if (
        "images" in scene
        or not isinstance(shots, list)
        or not 1 <= len(shots) <= MAX_SHOTS_PER_SCENE
    ):
        raise BundleError(f"a version 2 scene holds 1 to {MAX_SHOTS_PER_SCENE} shots and no images")
    if len(seen) + len(shots) > MAX_SHOTS:
        raise BundleError(f"a bundle holds at most {MAX_SHOTS} shots")
    total = len(narration.split())
    expected = 0
    out = []
    for shot in shots:
        shot_id = shot.get("id") if isinstance(shot, dict) else None
        if not isinstance(shot_id, str) or not 1 <= len(shot_id) <= 64 or shot_id in seen:
            raise BundleError("a shot needs an id of 1 to 64 characters, unique in the bundle")
        seen.add(shot_id)
        words = shot.get("words")
        if (
            not isinstance(words, list)
            or len(words) != 2
            or not all(isinstance(w, int) and not isinstance(w, bool) for w in words)
            or words[0] != expected
            or words[1] <= words[0]
        ):
            raise BundleError(f"shot {shot_id!r}: words must continue from word {expected}")
        expected = words[1]
        transition = shot.get("transition_in")
        if (
            not isinstance(transition, dict)
            or transition.get("type") not in TRANSITIONS
            or not isinstance(transition.get("duration_ms"), int)
            or isinstance(transition.get("duration_ms"), bool)
            or not 0 <= transition["duration_ms"] <= MAX_TRANSITION_MS
        ):
            raise BundleError(f"shot {shot_id!r}: transition_in needs a type and 0 to 1000 ms")
        motion = shot.get("motion", "none")
        if motion not in MOTIONS:
            raise BundleError(f"shot {shot_id!r}: unsupported motion")
        kind = shot.get("kind")
        if kind is not None and (not isinstance(kind, str) or len(kind) > 64):
            raise BundleError(f"shot {shot_id!r}: kind is text of at most 64 characters")
        item: dict[str, Any] = {
            "words": words,
            "transition": transition["type"],
            "fadeMs": transition["duration_ms"],
            "motion": motion,
        }
        if chase_preview or animation_worker:
            template = shot.get("template")
            fields = {"id", "template", "words", "transition_in"}
            if template == STORY_TEMPLATE:
                fields.update(("environment", "actors"))
            elif template in (STORY_25D_TEMPLATE, SCENE_DECK_TEMPLATE, COMPOSE_TEMPLATE):
                fields.add("params")
            elif template == COMPOSE_V2_TEMPLATE:
                fields.update(("params", "assets"))
            # A figure drawn from a registered rig names its GLB like any other compose shot.
            if template in (COMPOSE_TEMPLATE, COMPOSE_V2_TEMPLATE) and "models" in shot:
                fields.add("models")
            allowed_templates = (
                CHASE_TEMPLATE,
                STORY_TEMPLATE,
                STORY_25D_TEMPLATE,
                SCENE_DECK_TEMPLATE,
                COMPOSE_TEMPLATE,
                COMPOSE_V2_TEMPLATE,
            )
            if (
                len(shots) != 1
                or template not in allowed_templates
                or set(shot) != fields
                or transition != {"type": "cut", "duration_ms": 0}
            ):
                raise BundleError(
                    "expected one isolated story-run shot"
                    if animation_worker
                    else "expected one isolated animation shot"
                )
            item["template"] = template
            if template == STORY_TEMPLATE:
                item.update(_story_plan(shot, narration))
                if item["environment"] in TOBA_ENVIRONMENTS:
                    item["toba"] = True
            elif template == STORY_25D_TEMPLATE:
                item["params"] = _story_25d_plan(shot, narration)
            elif template == SCENE_DECK_TEMPLATE:
                item["params"] = _scene_deck_plan(shot, narration)
            elif template == COMPOSE_TEMPLATE:
                _compose_shot(shot, item, {"flat", "layered"}, len(sentences(narration)))
            elif template == COMPOSE_V2_TEMPLATE:
                if asset_file is None:
                    raise BundleError("compose@2 requires the 3D bundle profile")
                _compose2_shot(
                    shot,
                    item,
                    asset_file,
                    {"flat", "layered", "perspective"},
                    len(sentences(narration)),
                )
        elif three_d and "template" in shot:
            # Sentence windows index only the narration covered by this shot.
            shot_text = " ".join(narration.split()[words[0] : words[1]])
            _three_shot(
                shot,
                item,
                transition,
                sentence_count=len(sentences(shot_text)),
                asset_file=asset_file,
            )
        elif "template" in shot:
            raise BundleError("a template requires the development preview profile")
        elif "clip" in shot:
            start_ms = shot.get("clip_start_ms", 0)
            if (
                clip_item is None
                or "image" in shot
                or not isinstance(start_ms, int)
                or isinstance(start_ms, bool)
                or not 0 <= start_ms <= MAX_CLIP_START_MS
            ):
                raise BundleError(
                    f"shot {shot_id!r}: a clip shot has a clip (version 3 only), no image, "
                    f"and clip_start_ms from 0 to {MAX_CLIP_START_MS}"
                )
            item["clip"], item["clipFrames"] = clip_item(shot["clip"], start_ms)
        else:
            if "clip_start_ms" in shot:
                raise BundleError(f"shot {shot_id!r}: clip_start_ms needs a clip")
            item["image"] = image_name(shot.get("image"))
        if shot.get("screen_text") is not None:
            item["screenText"] = _text(shot["screen_text"], "screen_text")
        out.append(item)
    if expected != total:
        raise BundleError(f"the shots of scene {index} cover {expected} of {total} words")
    screen_text = scene.get("screen_text")
    return {
        "id": f"scene{index}",
        "narration": narration,
        "screenText": _text(screen_text, "screen_text") if screen_text is not None else "",
        "images": [],
        "shots": out,
    }


def _compose_shot(
    shot: dict[str, Any], item: dict[str, Any], projections: set[str], sentence_count: int | None
) -> None:
    params = shot.get("params")
    if not isinstance(params, dict):
        raise BundleError("compose@1 params: expected an object")
    try:
        item["params"] = compose_scene.validate(
            params,
            projections=projections,
            sentence_count=sentence_count,
            models=shot.get("models"),
        )
    except ValueError as error:
        raise BundleError(str(error)) from None
    item.update(template=COMPOSE_TEMPLATE, id=shot.get("id", "compose"))
    if "models" in shot:
        item["models"] = shot["models"]
        if credit := credit_for(shot["models"]):
            item["modelCredit"] = credit


def _compose2_shot(
    shot: dict[str, Any],
    item: dict[str, Any],
    asset_file: Callable[[Any], str],
    projections: set[str],
    sentence_count: int | None,
) -> None:
    """A compose@2 shot: parameterized sprites, characters, and the compose@1 vocabulary."""
    params = shot.get("params")
    if not isinstance(params, dict):
        raise BundleError("compose@2 params: expected an object")
    hashes = shot.get("assets", [])
    if not isinstance(hashes, list) or len(hashes) > MAX_COMPOSE_ASSETS:
        raise BundleError(f"compose@2 assets: expected up to {MAX_COMPOSE_ASSETS} image hashes")
    try:
        scene = compose_scene_v2.validate(
            params,
            projections=projections,
            sentence_count=sentence_count,
            assets=hashes,
            models=shot.get("models"),
        )
    except ValueError as error:
        raise BundleError(str(error)) from None
    item["params"] = scene
    item["assets"] = {digest: asset_file(digest) for digest in sorted(set(hashes))}
    item.update(template=COMPOSE_V2_TEMPLATE, id=shot.get("id", "compose2"))
    if "models" in shot:
        item["models"] = shot["models"]
        if credit := credit_for(shot["models"]):
            item["modelCredit"] = credit


def _three_shot(
    shot: dict[str, Any],
    item: dict[str, Any],
    transition: Any,
    *,
    sentence_count: int | None = None,
    asset_file: Callable[[Any], str] | None = None,
) -> None:
    """Validate a production 3D template shot against its bundled manifest."""
    import math

    template = shot.get("template")
    if (
        not isinstance(template, str)
        or "@" not in template
        or not template.rsplit("@", 1)[0].replace("_", "").isalnum()
    ):
        raise BundleError("a 3D shot needs a versioned template")
    if template == COMPOSE_V2_TEMPLATE:
        # compose@2 is defined by the bundle contract, not by a 3D template manifest.
        if set(shot) - {
            "id",
            "kind",
            "words",
            "transition_in",
            "screen_text",
            "template",
            "params",
            "assets",
            "models",
            "area",
        }:
            raise BundleError("a compose@2 shot has unsupported fields")
        if transition != {"type": "cut", "duration_ms": 0}:
            raise BundleError("compose@2 requires a zero-duration cut")
        if asset_file is None:
            raise BundleError("compose@2 requires the 3D bundle profile")
        _compose2_shot(shot, item, asset_file, {"flat", "layered", "perspective"}, sentence_count)
        return
    template_id, version_text = template.rsplit("@", 1)
    if not version_text.isdigit():
        raise BundleError("a 3D shot needs a versioned template")
    manifest_path = THREE_TEMPLATES_DIR / template_id / "template.json"
    try:
        manifest = json.loads(manifest_path.read_text())
    except (OSError, json.JSONDecodeError):
        raise BundleError(f"unsupported 3D template: {template!r}") from None
    if manifest.get("id") != template_id or manifest.get("version") != int(version_text):
        raise BundleError(f"unsupported 3D template: {template!r}")
    if template == COMPOSE_TEMPLATE:
        required = {"id", "words", "transition_in", "template", "params"}
        if set(shot) - (required | {"models"}) or ("models" in shot and shot["models"] is None):
            raise BundleError("compose@1 shot has unsupported fields")
        if transition != {"type": "cut", "duration_ms": 0}:
            raise BundleError("compose@1 requires a zero-duration cut")
        _compose_shot(shot, item, {"perspective"}, sentence_count)
        return
    if set(shot) - {
        "id",
        "kind",
        "words",
        "transition_in",
        "screen_text",
        "template",
        "params",
        "camera",
        "seed",
        "area",
        "models",
    }:
        raise BundleError("a 3D shot has unsupported fields")
    if transition != {"type": "cut", "duration_ms": 0}:
        raise BundleError("a 3D shot requires a zero-duration cut")
    params = shot.get("params", {})
    if not isinstance(params, dict):
        raise BundleError("3D shot params must be an object")
    specs = manifest.get("params", {})
    if set(params) - set(specs):
        raise BundleError(f"{template}: unknown parameter")
    for name, spec in specs.items():
        value = params.get(name, spec.get("default"))
        if spec["type"] == "string":
            valid = isinstance(value, str) and value in spec["enum"]
        else:
            valid = (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
                and spec["min"] <= value <= spec["max"]
                and (spec["type"] != "integer" or isinstance(value, int))
            )
        if not valid:
            raise BundleError(f"{template}: invalid parameter {name!r}")
    area = shot.get("area", "full")
    if area not in ("full", "image"):
        raise BundleError("3D shot area must be full or image")
    seed = shot.get("seed", 0)
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 2**31 - 1:
        raise BundleError("3D shot seed must be an integer from 0 to 2147483647")
    camera = shot.get("camera")
    if camera is not None:
        if (
            not isinstance(camera, dict)
            or set(camera) - {"move", "from", "to", "ease"}
            or camera.get("move") not in ("orbit", "dolly", "fly", "static")
            or camera.get("ease", "smooth") not in ("linear", "smooth")
        ):
            raise BundleError("3D shot camera is invalid")
        # Either camera vocabulary (orbit's angle/dist/height around a target, or dolly/fly/
        # static's pos) is accepted for any move: a non-orbit shot given angle/dist/height is
        # converted below to the pos the renderer reads, with the same spherical formula the
        # orbit camera itself uses (local/remotion/src/three/common/camera.ts), instead of
        # being refused.
        vector_fields = {"target", "pos"}
        scalar_fields = {"fov", "angle", "dist", "height"}
        for endpoint in ("from", "to"):
            value = camera.get(endpoint)
            if value is None:
                continue
            if not isinstance(value, dict) or set(value) - vector_fields - scalar_fields:
                raise BundleError("3D shot camera is invalid")
            for key, number in value.items():
                if key in vector_fields:
                    valid = (
                        isinstance(number, list)
                        and len(number) == 3
                        and all(
                            isinstance(part, (int, float))
                            and not isinstance(part, bool)
                            and math.isfinite(part)
                            and -400 <= part <= 400
                            for part in number
                        )
                    )
                else:
                    valid = (
                        isinstance(number, (int, float))
                        and not isinstance(number, bool)
                        and math.isfinite(number)
                        and (-400 <= number <= 400 if key != "fov" else 10 <= number <= 100)
                    )
                if not valid:
                    raise BundleError("3D shot camera is invalid")
            if (
                camera["move"] != "orbit"
                and "pos" not in value
                and {"angle", "dist", "height"} & set(value)
            ):
                target = value.get("target", [0, 0, 0])
                angle = value.get("angle", 0)
                dist = value.get("dist", 8)
                height = value.get("height", 1)
                value["pos"] = [
                    target[0] + math.sin(angle) * dist,
                    target[1] + height,
                    target[2] + math.cos(angle) * dist,
                ]
    if template_id in ("model_showcase", "scale_comparison"):
        models = shot.get("models")
        if (
            not isinstance(models, list)
            or len(models) != (2 if template_id == "scale_comparison" else 1)
            or any(not isinstance(m, str) or not re.fullmatch("[a-f0-9]{64}", m) for m in models)
        ):
            raise BundleError("model.missing: select a registered SHA-256 asset")
        item["models"] = models
        if credit := credit_for(models):
            item["modelCredit"] = credit
    elif "models" in shot:
        raise BundleError("model.unsupported: this template does not accept models")
    item.update({"template": template, "params": params, "area": area, "seed": seed})
    if camera is not None:
        item["camera"] = camera


def cues(text: str, spoken: list[float] | None, fps: int) -> list[dict[str, Any]] | None:
    """One cue per sentence, timed by the voice. None when the voice gave no usable timing.

    ``start`` and ``frames`` count from the start of the scene, after the lead-in silence.
    """
    parts = sentences(text)
    if not spoken or len(spoken) != len(parts):
        return None
    out, at = [], LEAD_SECONDS
    for part, seconds in zip(parts, spoken, strict=True):
        out.append({"text": part, "start": round(at * fps), "frames": max(1, round(seconds * fps))})
        at += seconds
    return out


def word_frames(
    text: str, timed: list[dict[str, Any]] | None, scene_frames: int, fps: int
) -> list[int]:
    """Start frame of every word, from the start of the scene.

    With sentence cues, a word sits in its sentence by character count, as the captions do.
    Without them, the words are spread by character count over the spoken part of the scene.
    """
    words = text.split()
    out: list[int] = []
    if timed:
        for cue in timed:
            parts = cue["text"].split()
            whole = sum(len(p) + 1 for p in parts)
            before = 0
            for part in parts:
                out.append(cue["start"] + round(cue["frames"] * before / whole))
                before += len(part) + 1
    else:
        lead = round(LEAD_SECONDS * fps)
        span = max(1, scene_frames - lead - round(TAIL_SECONDS * fps))
        whole = sum(len(w) + 1 for w in words)
        before = 0
        for word in words:
            out.append(lead + round(span * before / whole))
            before += len(word) + 1
    if len(out) != len(words):
        raise BundleError("the narration could not be split into words the same way twice")
    return out


def place_motions(scene: dict[str, Any], shot: dict[str, Any], starts: list[int], fps: int) -> None:
    """Turn the words that bound a motion into its share of the shot (``t``), as it is spoken."""
    motions = (shot.get("params") or {}).get("motions")
    if not motions or not any("words" in motion for motion in motions):
        return
    spoken = scene["frames"] - round(TAIL_SECONDS * fps)
    placed = []
    for motion in motions:
        if "words" in motion:
            first, last = motion["words"]
            if last > len(starts):
                raise BundleError(f"a motion of {scene['id']} is bounded by words nobody says")
            end = starts[last] if last < len(starts) else spoken
            t = [(at - shot["start"]) / shot["frames"] for at in (starts[first], end)]
            t = [min(1.0, max(0.0, at)) for at in t]
            if t[0] >= t[1]:
                raise BundleError(f"a motion of {scene['id']} lies outside its shot")
            motion = {**{k: v for k, v in motion.items() if k != "words"}, "t": t}
        placed.append(motion)
    shot["params"] = {**shot["params"], "motions": placed}


def place_shots(scene: dict[str, Any], timed: list[dict[str, Any]] | None, fps: int) -> None:
    """Give every shot of a version 2 scene its start and length in frames, and its fade."""
    starts = word_frames(scene["narration"], timed, scene["frames"], fps)
    shots = scene["shots"]
    edges = [0] + [starts[s["words"][0]] for s in shots[1:]] + [scene["frames"]]
    for shot, begin, end in zip(shots, edges[:-1], edges[1:], strict=True):
        if end - begin < 1:
            raise BundleError(f"a shot of {scene['id']} would last less than one frame")
        shot["start"], shot["frames"] = begin, end - begin
        place_motions(scene, shot, starts, fps)
    for index, shot in enumerate(shots):
        fade = round(shot.pop("fadeMs") * fps / 1000)
        limit = shot["frames"] // 2
        if index:
            limit = min(limit, shots[index - 1]["frames"] // 2)
        shot["fade"] = 0 if shot["transition"] == "cut" else min(fade, limit)


def apply_narration(
    props: dict[str, Any],
    public: Path,
    narration: Path,
    check: Callable[[], None] = lambda: None,
) -> tuple[float, dict[str, Any]]:
    """Take the scene audio from the narration archive; the voice decides how long a scene lasts.

    The archive holds the one synthesis of this text. Nothing is spoken here: audio that was
    spoken from other text than this bundle's narration is refused (``NarrationMismatchError``).
    Returns the total seconds and the archive's manifest.
    """
    manifest = read_archive(narration, public)
    spoken = manifest["scenes"]
    if len(spoken) != len(props["scenes"]):
        raise NarrationMismatchError(
            f"the narration has {len(spoken)} scenes, the bundle {len(props['scenes'])}"
        )
    total = 0.0
    for index, (scene, entry) in enumerate(zip(props["scenes"], spoken, strict=True)):
        check()
        if entry["text_sha256"] != text_sha256(scene["narration"]):
            raise NarrationMismatchError(f"scene {index}: the audio was spoken from other text")
        scene["audio"] = entry["file"]
        seconds = wav_seconds(public / scene["audio"])
        scene["frames"] = math.ceil((LEAD_SECONDS + seconds + TAIL_SECONDS) * props["fps"])
        timed = cues(scene["narration"], entry.get("sentence_seconds"), props["fps"])
        if scene.get("shots") and "template" in scene["shots"][0]:
            legacy = scene["shots"][0]["template"] == CHASE_TEMPLATE
            # Share rounded boundaries so the action and caption switch on the same frame.
            if timed and not legacy:
                for left, right in pairwise(timed):
                    left["frames"] = right["start"] - left["start"]
                timed[-1]["frames"] = (
                    round((LEAD_SECONDS + seconds) * props["fps"]) - timed[-1]["start"]
                )
            params = scene["shots"][0].get("params") or {}
            # A staged model without motions follows the length of its shot, not the sentences, and
            # a motion bounded by words finds them without the time of every sentence.
            moves = params.get("motions") or []
            free = moves and all("words" in motion for motion in moves)
            if not (free or ("stage" in params and not moves)) and (
                not timed
                or (legacy and len(timed) != 4)
                or any(cue["frames"] < 6 for cue in timed)
                or abs(sum(entry["sentence_seconds"]) - seconds) > 0.1
            ):
                raise BundleError("animation requires accurate sentence timings")
            if legacy and not 8 <= seconds <= 12:
                raise BundleError("the chase preview needs 8 to 12 seconds of speech")
        if timed is not None:
            scene["cues"] = timed
        if "shots" in scene:
            place_shots(scene, timed, props["fps"])
            for shot in scene["shots"]:
                if "template" not in shot:
                    continue
                template_id = shot["template"].rsplit("@", 1)[0]
                manifest_path = THREE_TEMPLATES_DIR / template_id / "template.json"
                if not manifest_path.is_file():  # development-only previews have no 3D manifest
                    continue
                # min_ms and max_ms are readability advice, not limits: a template is driven by
                # a progress from 0 to 1 and plays at any length, so a shot outside the range is
                # rendered at a faster or slower pace rather than refused (nothing may be blocked
                # because of the length the narration came out to).
        total += scene["frames"] / props["fps"]
    # Spread spare frames across the episode without changing speech or cue durations.
    scenes = props["scenes"]
    if len(scenes) == 10 and all(s.get("shots") and s["shots"][0].get("toba") for s in scenes):
        spare = 60 * props["fps"] - sum(s["frames"] for s in scenes)
        if 0 < spare <= len(scenes) * props["fps"]:
            gap, remainder = divmod(spare, len(scenes))
            for index, scene in enumerate(scenes):
                scene["frames"] += gap + int(index < remainder)
                scene["shots"][0]["frames"] = scene["frames"]
            total = 60.0
    return total, manifest


def timeline(props: dict[str, Any]) -> list[dict[str, Any]]:
    """Start and end second of every scene and of every timed sentence, on the video clock."""
    fps = props["fps"]
    out: list[dict[str, Any]] = []
    at = 0
    for scene in props["scenes"]:
        entry: dict[str, Any] = {
            "id": scene["id"],
            "start_seconds": round(at / fps, 3),
            "end_seconds": round((at + scene["frames"]) / fps, 3),
        }
        if scene.get("shots") and "template" in scene["shots"][0]:
            entry["template"] = scene["shots"][0]["template"]
        if "cues" in scene:
            entry["sentences"] = [
                {
                    "text": cue["text"],
                    "start_seconds": round((at + cue["start"]) / fps, 3),
                    "end_seconds": round((at + cue["start"] + cue["frames"]) / fps, 3),
                }
                for cue in scene["cues"]
            ]
        if entry.get("template") in (STORY_TEMPLATE, STORY_25D_TEMPLATE):
            shot = scene["shots"][0]
            plan = shot if entry["template"] == STORY_TEMPLATE else shot["params"]
            entry["environment"] = plan["environment"]
            for index, cue in enumerate(entry["sentences"]):
                cue["actions"] = {actor: track[index] for actor, track in plan["actors"].items()}
        if moved := _moves(scene, at, fps):
            entry["motions"] = moved
        out.append(entry)
        at += scene["frames"]
    return out


def _moves(scene: dict[str, Any], at: int, fps: int) -> list[dict[str, Any]]:
    """When which part of a declared scene moves, on the video clock: what a check looks at."""
    found = []
    for shot in scene.get("shots") or []:
        if shot.get("template") != COMPOSE_V2_TEMPLATE:
            continue
        for motion in shot["params"]["motions"]:
            if "t" not in motion:
                continue
            start, end = ((at + shot["start"] + shot["frames"] * t) / fps for t in motion["t"])
            found.append(
                {
                    "target": motion["target"],
                    "type": motion["type"],
                    **({"property": motion["property"]} if "property" in motion else {}),
                    "start_seconds": round(start, 3),
                    "end_seconds": round(end, 3),
                }
            )
    return found


def required_features(props: dict[str, Any], scale: float = 1.0) -> list[str]:
    """The production features this bundle needs, named as the capability advertisement names them.

    A backend that draws all of them may render it; ``auto`` picks the first such backend in the
    operator's order, and a bundle no backend covers fails by name instead of being swapped for the
    other renderer (plan §27).
    """
    needed: list[str] = []
    if props["width"] > props["height"]:
        needed.append("landscape")
    if scale != 1.0:
        needed.append("scale")
    if props.get("animation"):
        needed.append("animation-templates")
    for scene in props["scenes"]:
        for shot in scene.get("shots") or ():
            if "clip" in shot:
                needed.append("clips")
            template = shot.get("template")
            if template and template not in needed:
                needed.append(template)
            params = shot.get("params") or {}
            if "glb" not in needed and any(
                obj.get("kind") == "model" for obj in params.get("objects", ())
            ):
                needed.append("glb")
            if humanoid.FEATURE not in needed and any(
                "rig" in obj for obj in params.get("objects", ())
            ):
                needed.append(humanoid.FEATURE)
    return needed


def duration_limit() -> float:
    """Longest narration a bundle may render when the workflow sets no limit.

    The same ceiling for portrait and landscape: an approved story is not refused because the
    narration ran past an orientation's budget, and the worker's own deadline still bounds it.
    """
    return float(DEFAULT_SECONDS)


def command(
    node_modules: Path,
    public: Path,
    props: Path,
    target: Path,
    scale: float,
    concurrency: int,
    *,
    chase_preview: bool = False,
    animation_worker: bool = False,
) -> list[str]:
    plan = json.loads(props.read_text())
    has_three = any(
        "template" in shot for scene in plan["scenes"] for shot in scene.get("shots", [])
    )
    return [
        str(node_modules / ".bin" / "remotion"),
        "render",
        str(node_modules.parent / "src/prototype/ChaseBundle.tsx")
        if chase_preview or animation_worker
        else str(REMOTION_DIR / "src" / "index.tsx"),
        "ChaseBundle" if chase_preview or animation_worker else "Bundle",
        str(target),
        f"--props={props}",
        f"--public-dir={public}",
        f"--scale={scale}",
        f"--concurrency={concurrency}",
        "--log=warn",
        *(["--gl=swangle"] if has_three and not (chase_preview or animation_worker) else []),
        *(["--gl=swangle"] if chase_preview or animation_worker else []),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("bundle", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--narration", required=True, type=Path, help="audio.narration zip")
    parser.add_argument("--node-modules", type=Path, default=REMOTION_DIR / "node_modules")
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--max-seconds", type=float)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as directory:
        public = Path(directory) / "public"
        public.mkdir()
        try:
            props = unpack(args.bundle, public)
            seconds, _ = apply_narration(props, public, args.narration)
            limit = args.max_seconds if args.max_seconds is not None else duration_limit()
            if seconds > limit:
                raise BundleError(f"narration lasts {seconds:.1f}s, over {limit}s")
        except (BundleError, NarrationError, OSError) as exc:
            print(f"failed: {exc}", file=sys.stderr)
            return 1
        print(f"narration and scenes: {seconds:.1f}s", flush=True)
        props_file = Path(directory) / "props.json"
        props_file.write_text(json.dumps(props, ensure_ascii=False))
        argv_ = command(
            args.node_modules.resolve(),
            public,
            props_file,
            args.target.resolve(),
            args.scale,
            args.concurrency,
        )
        return subprocess.run(argv_, cwd=REMOTION_DIR, check=False).returncode  # noqa: S603


if __name__ == "__main__":
    sys.exit(main())
