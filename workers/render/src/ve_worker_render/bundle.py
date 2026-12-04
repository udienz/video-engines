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
            if document.get("schema_version") != 1:
                raise BundleError("unsupported bundle schema_version")
            fps, width, height = (document.get(k) for k in ("fps", "width", "height"))
            if fps not in (24, 25, 30) or (width, height) != (1080, 1920):
                raise BundleError("this renderer supports 1080x1920 at 24, 25, or 30 fps")
            scenes = document.get("scenes")
            if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
                raise BundleError(f"a bundle holds 1 to {MAX_SCENES} scenes")
            names: dict[str, str] = {}
            out = []
            for index, scene in enumerate(scenes):
                images = scene.get("images")
                if not isinstance(images, list) or not 1 <= len(images) <= MAX_IMAGES:
                    raise BundleError(f"a scene holds 1 to {MAX_IMAGES} images")
                for image in images:
                    suffix = Path(str(image)).suffix.lower()
                    if suffix not in IMAGE_SUFFIXES:
                        raise BundleError(f"unsupported image type: {image!r}")
                    if image not in names:
                        names[image] = f"image{len(names)}{suffix}"
                        (public / names[image]).write_bytes(_read(archive, image))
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
    return {
        "title": _text(document.get("title"), "title"),
        "width": width,
        "height": height,
        "fps": fps,
        "scenes": out,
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
