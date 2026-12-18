"""The HyperFrames renderer for ``media.render``: the same bundle props as Remotion, drawn by
headless Chrome frame by frame and encoded with FFmpeg (docs/architecture/render-bundle.md).

HyperFrames writes the picture only. The narration is built here from the per-scene WAV files and
muxed in, so the output is the same MP4 as Remotion's: H.264 and AAC at the bundle's frame rate.
Nothing in the bundle is executed: the page is our template and the props are data in it.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import wave
from pathlib import Path
from typing import Any

from ve_worker_render.bundle import BundleError

HYPERFRAMES_DIR = Path(
    os.environ.get("VE_RENDER_HYPERFRAMES_DIR")
    or Path(__file__).resolve().parents[2] / "hyperframes"
)

# What this page draws, named the way the capability matrix and the adapter talk about it. A feature
# is here only when the page draws it at parity with the Remotion composition; everything else is a
# named gap that the worker reports instead of rendering a different picture (plan §27, review B4).
FEATURES = ("2d", "captions", "transitions", "landscape", "scale")


def gaps(props: dict[str, Any], scale: float) -> tuple[str, ...]:
    """The production features of this bundle the HyperFrames page does not draw yet."""
    missing: list[str] = []
    if scale != 1.0 and "scale" not in FEATURES:
        missing.append("scale")
    if props["width"] > props["height"] and "landscape" not in FEATURES:
        missing.append("landscape")
    for scene in props["scenes"]:
        for shot in scene.get("shots", ()):
            name = "clips" if "clip" in shot else shot.get("template")
            if name and name not in FEATURES and name not in missing:
                missing.append(name)
    return tuple(missing)


def unsupported(props: dict[str, Any], scale: float) -> str | None:
    """The first feature this renderer cannot draw, for callers that show one reason."""
    missing = gaps(props, scale)
    return missing[0] if missing else None


def check(props: dict[str, Any], scale: float) -> None:
    """Refuse what this renderer does not draw, before any time is spent."""
    missing = gaps(props, scale)
    if missing:
        raise BundleError(f"the HyperFrames renderer does not draw {', '.join(missing)}")


def project(props: dict[str, Any], public: Path, target: Path, scale: float = 1.0) -> Path:
    """The project HyperFrames renders: our page, our scene logic, and the bundle's images."""
    target.mkdir(parents=True)
    assets = target / "assets"
    assets.mkdir()
    for name in sorted(
        {i for s in props["scenes"] for i in s["images"]}
        | {shot["image"] for s in props["scenes"] for shot in s.get("shots", []) if "image" in shot}
    ):
        shutil.copy(public / name, assets / name)
    shutil.copy(HYPERFRAMES_DIR / "scene-state.js", target / "scene-state.js")
    total = sum(s["frames"] for s in props["scenes"])
    page = (HYPERFRAMES_DIR / "template.html").read_text(encoding="utf-8")
    drawn = {k: props[k] for k in ("title", "width", "height", "fps")}
    drawn["scenes"] = [
        {k: v for k, v in scene.items() if k != "audio"} for scene in props["scenes"]
    ]
    # A scaled render is a smaller page, not a smaller crop: the same picture at the size the
    # inspector then expects (output.inspect takes the bundle size and the scale).
    page = page.replace("__DURATION__", str(total / props["fps"])).replace(
        "__FPS__", str(props["fps"])
    )
    page = page.replace("__WIDTH__", str(props["width"])).replace(
        "__HEIGHT__", str(props["height"])
    )
    page = page.replace("__SCALE__", repr(float(scale)))
    page = page.replace("__WIDE__", "true" if props["width"] > props["height"] else "false")
    # The props are JSON inside a script element: "</" must not close it.
    page = page.replace("__PROPS__", json.dumps(drawn, ensure_ascii=False).replace("</", "<\\/"))
    (target / "index.html").write_text(page, encoding="utf-8")
    return target


def command(
    node_modules: Path, project_dir: Path, video: Path, fps: int, workers: int
) -> list[str]:
    return [
        str(node_modules / ".bin" / "hyperframes"),
        "render",
        str(project_dir),
        "--format",
        "mp4",
        "--fps",
        str(fps),
        "--workers",
        str(workers),
        "--low-memory-mode",
        "--quiet",
        "-o",
        str(video),
    ]


def narration(props: dict[str, Any], public: Path, target: Path) -> float:
    """One WAV of the whole video: each scene's voice at the start of the scene, then silence."""
    formats = set()
    for scene in props["scenes"]:
        with wave.open(str(public / scene["audio"])) as clip:
            formats.add((clip.getnchannels(), clip.getsampwidth(), clip.getframerate()))
    if len(formats) != 1:
        raise BundleError("the scenes were not spoken in the same audio format")
    channels, width, rate = formats.pop()
    total = 0.0
    with wave.open(str(target), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(width)
        out.setframerate(rate)
        for scene in props["scenes"]:
            wanted = math.ceil(scene["frames"] / props["fps"] * rate)
            with wave.open(str(public / scene["audio"])) as clip:
                have = clip.getnframes()
                out.writeframes(clip.readframes(min(have, wanted)))
            out.writeframes(b"\x00" * (max(0, wanted - have) * channels * width))
            total += wanted / rate
    return total


def mux(video: Path, audio: Path, target: Path) -> list[str]:
    """FFmpeg argv: the picture as it is, the narration as AAC."""
    return [
        "ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-i", str(audio),
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
        "-shortest", "-movflags", "+faststart", "-y", str(target),
    ]  # fmt: skip
