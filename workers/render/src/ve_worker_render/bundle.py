"""Render one editorial render bundle (zip) into an MP4: Piper narration, then Remotion.

    python -m ve_worker_render.bundle bundle.zip out.mp4 --voice id_ID-news_tts-medium.onnx

The bundle is untrusted data: only the files its ``bundle.json`` names are extracted, under
fixed names, with size limits. Nothing from a bundle is executed.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import wave
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The Remotion project. An installed package does not hold it, so the worker image names it.
REMOTION_DIR = Path(
    os.environ.get("VE_RENDER_REMOTION_DIR") or Path(__file__).resolve().parents[2] / "remotion"
)
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_SCENES = 40
MAX_IMAGES = 12
# Version 2: shots bound to narration words (docs/architecture/render-bundle.md).
MAX_SHOTS_PER_SCENE = 40
MAX_SHOTS = 400
MAX_DISTINCT_IMAGES = 200
MAX_TRANSITION_MS = 1000
TRANSITIONS = ("cut", "crossfade", "dip")
MOTIONS = ("none", "slow_push")
MAX_TEXT = 1000
LEAD_SECONDS, TAIL_SECONDS = 0.25, 0.35
IMAGE_SUFFIXES = (".svg", ".png", ".jpg")

# Writes the narration to a WAV file. It may return the seconds of each sentence, in order.
Speak = Callable[[str, Path], list[float] | None]


class BundleError(ValueError):
    pass


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise BundleError(f"{name} must be a non-empty text of at most {MAX_TEXT} characters")
    return value


def _read(archive: zipfile.ZipFile, name: str) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError:
        raise BundleError(f"the bundle has no file {name!r}") from None
    if info.file_size > MAX_FILE_BYTES:
        raise BundleError(f"{name!r} is larger than {MAX_FILE_BYTES} bytes")
    return archive.read(info)


def unpack(bundle: Path, public: Path) -> dict[str, Any]:
    """Validate the bundle and extract its images into ``public`` under generated names."""
    try:
        with zipfile.ZipFile(bundle) as archive:
            document = json.loads(_read(archive, "bundle.json"))
            version = document.get("schema_version")
            if version not in (1, 2):
                raise BundleError("unsupported bundle schema_version")
            fps, width, height = (document.get(k) for k in ("fps", "width", "height"))
            if fps not in (24, 25, 30) or (width, height) != (1080, 1920):
                raise BundleError("this renderer supports 1080x1920 at 24, 25, or 30 fps")
            scenes = document.get("scenes")
            if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
                raise BundleError(f"a bundle holds 1 to {MAX_SCENES} scenes")
            names: dict[str, str] = {}

            def image_name(image: Any) -> str:
                suffix = Path(str(image)).suffix.lower()
                if suffix not in IMAGE_SUFFIXES:
                    raise BundleError(f"unsupported image type: {image!r}")
                if image not in names:
                    if len(names) >= (MAX_DISTINCT_IMAGES if version == 2 else 10**9):
                        raise BundleError(f"a bundle holds at most {MAX_DISTINCT_IMAGES} images")
                    names[image] = f"image{len(names)}{suffix}"
                    (public / names[image]).write_bytes(_read(archive, image))
                return names[image]

            out = []
            seen_shots: set[str] = set()
            for index, scene in enumerate(scenes):
                if version == 2:
                    out.append(_scene_v2(index, scene, image_name, seen_shots))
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
    except (zipfile.BadZipFile, json.JSONDecodeError, AttributeError) as exc:
        raise BundleError(f"not a render bundle: {exc}") from None
    if version == 2 and out[0]["shots"][0]["transition"] != "cut":
        raise BundleError("the first shot of a bundle must start with a cut")
    return {
        "title": _text(document.get("title"), "title"),
        "width": width,
        "height": height,
        "fps": fps,
        "scenes": out,
    }


def _scene_v2(
    index: int, scene: Any, image_name: Callable[[Any], str], seen: set[str]
) -> dict[str, Any]:
    """One version 2 scene: shots bound to the words of the narration."""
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
            "image": image_name(shot.get("image")),
            "words": words,
            "transition": transition["type"],
            "fadeMs": transition["duration_ms"],
            "motion": motion,
        }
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


def piper(voice: Path) -> Speak:
    from piper import PiperVoice  # imported here so tests and validation do not need it

    model = PiperVoice.load(str(voice))

    def speak(text: str, target: Path) -> list[float]:
        seconds: list[float] = []
        with wave.open(str(target), "wb") as out:
            for chunk in model.synthesize(text):  # one chunk per sentence
                if not seconds:
                    out.setframerate(chunk.sample_rate)
                    out.setsampwidth(chunk.sample_width)
                    out.setnchannels(chunk.sample_channels)
                out.writeframes(chunk.audio_int16_bytes)
                seconds.append(len(chunk.audio_int16_array) / chunk.sample_rate)
        return seconds

    return speak


def sentences(text: str) -> list[str]:
    """Split a narration the way the voice does: after . ! or ? followed by a space."""
    return [part for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part]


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


def place_shots(scene: dict[str, Any], timed: list[dict[str, Any]] | None, fps: int) -> None:
    """Give every shot of a version 2 scene its start and length in frames, and its fade."""
    starts = word_frames(scene["narration"], timed, scene["frames"], fps)
    shots = scene["shots"]
    edges = [0] + [starts[s["words"][0]] for s in shots[1:]] + [scene["frames"]]
    for shot, begin, end in zip(shots, edges[:-1], edges[1:], strict=True):
        if end - begin < 1:
            raise BundleError(f"a shot of {scene['id']} would last less than one frame")
        shot["start"], shot["frames"] = begin, end - begin
    for index, shot in enumerate(shots):
        fade = round(shot.pop("fadeMs") * fps / 1000)
        limit = shot["frames"] // 2
        if index:
            limit = min(limit, shots[index - 1]["frames"] // 2)
        shot["fade"] = 0 if shot["transition"] == "cut" else min(fade, limit)


def narrate(
    props: dict[str, Any], public: Path, speak: Speak, check: Callable[[], None] = lambda: None
) -> float:
    """One WAV per scene; the voice decides how long each scene lasts."""
    total = 0.0
    for scene in props["scenes"]:
        check()
        scene["audio"] = f"{scene['id']}.wav"
        target = public / scene["audio"]
        spoken = speak(scene["narration"], target)
        with wave.open(str(target)) as clip:
            seconds = clip.getnframes() / clip.getframerate()
        scene["frames"] = math.ceil((LEAD_SECONDS + seconds + TAIL_SECONDS) * props["fps"])
        timed = cues(scene["narration"], spoken, props["fps"])
        if timed is not None:
            scene["cues"] = timed
        if "shots" in scene:
            place_shots(scene, timed, props["fps"])
        total += scene["frames"] / props["fps"]
    return total


def command(
    node_modules: Path, public: Path, props: Path, target: Path, scale: float, concurrency: int
) -> list[str]:
    return [
        str(node_modules / ".bin" / "remotion"),
        "render",
        str(REMOTION_DIR / "src" / "index.tsx"),
        "Bundle",
        str(target),
        f"--props={props}",
        f"--public-dir={public}",
        f"--scale={scale}",
        f"--concurrency={concurrency}",
        "--log=warn",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("bundle", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--voice", required=True, type=Path, help="Piper .onnx voice")
    parser.add_argument("--node-modules", type=Path, default=REMOTION_DIR / "node_modules")
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--max-seconds", type=float, default=180.0)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as directory:
        public = Path(directory) / "public"
        public.mkdir()
        try:
            props = unpack(args.bundle, public)
            seconds = narrate(props, public, piper(args.voice))
            if seconds > args.max_seconds:
                raise BundleError(f"narration lasts {seconds:.1f}s, over {args.max_seconds}s")
        except (BundleError, OSError) as exc:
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
