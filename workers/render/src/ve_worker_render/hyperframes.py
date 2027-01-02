"""The HyperFrames renderer for ``media.render``: the same bundle props as Remotion, drawn by
headless Chrome frame by frame and encoded with FFmpeg (docs/architecture/render-bundle.md).

HyperFrames writes the picture only. The narration is built here from the per-scene WAV files and
muxed in, so the output is the same MP4 as Remotion's: H.264 and AAC at the bundle's frame rate.
Nothing in the bundle is executed: the page is our template and the props are data in it.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import wave
from pathlib import Path
from typing import Any

from ve_contracts import humanoid
from ve_worker_render.bundle import REMOTION_DIR, BundleError

HYPERFRAMES_DIR = Path(
    os.environ.get("VE_RENDER_HYPERFRAMES_DIR")
    or Path(__file__).resolve().parents[2] / "hyperframes"
)

# The scene semantics and the page's 3D layer. They live with the Remotion project because they
# import three, which that project installs; the page gets a copy of them and one import map entry,
# so both renderers run the same motion code (workers/render/README.md).
SHARED_DIR = REMOTION_DIR / "src" / "shared"
THREE_BUILD = REMOTION_DIR / "node_modules" / "three" / "build"
# three.module.js imports three.core.js in this three version; both travel with the page.
THREE_FILES = ("three.module.js", "three.core.js")
SHARED_FILES = (
    "scene-3d.js",
    "scene-3d-rig.js",
    "scene-3d-build.js",
    "scene-3d-label-font.js",
    "scene-3d-page.js",
    "scene-3d-stage.js",
    "scene-deck.js",
)
# The 2.5D story scenes: their rules, and the page layer that draws the landscape and the overlay.
# They need three as well, because a chase scene puts its characters over a 3D landscape.
STORY_FILES = ("scene-story.js", "scene-story-page.js")
# The 3D catalogue: the manifests and the picture of every React/r3f template, and the page layer
# that builds that picture with three. Both need three, like the compose shots.
CATALOGUE_FILES = ("scene-3d-catalogue.js", "scene-3d-catalogue-page.js")
CATALOGUE_IDS = (
    "model_showcase@1",
    "scale_comparison@1",
    "network_graph@1",
    "environment_diorama@1",
    "mechanical_system@1",
    "fractal_growth@1",
    "optics_lab@1",
    "dna_helix@1",
    "biological_cell@1",
    "particle_flow@1",
    "earth_globe@1",
    "molecular_structure@1",
    "terrain_cross_section@1",
    "city_blocks@1",
    "wave_field@1",
    "phone_mockup@1",
    "orbit_object@1",
    "exploded_assembly@1",
    "phyllotaxis@1",
    "solar_system@1",
)
# three's own GLB loader, from the same install, mapped as "three/addons/". A compose scene may name
# a model object and a 3D template is built around one, so the page needs the real loader, not a
# lookalike: the files are copied beside it and the import map points at the copy.
ADDON_DIR = REMOTION_DIR / "node_modules" / "three" / "examples" / "jsm"
ADDON_FILES = (
    "environments/RoomEnvironment.js",
    "loaders/GLTFLoader.js",
    "utils/BufferGeometryUtils.js",
    "utils/SkeletonUtils.js",
)
# `phone_mockup` passes a rounded box as a geometry prop, so the catalogue layer imports the addon
# three keeps beside the core: it travels with the catalogue, not only with a GLB.
CATALOGUE_ADDON = "geometries/RoundedBoxGeometry.js"

# What this page draws, named the way the capability matrix and the adapter talk about it. A feature
# is here only when the page draws it at parity with the Remotion composition; everything else is a
# named gap that the worker reports instead of rendering a different picture (plan §27, review B4).
BASE_FEATURES = ("2d", "captions", "transitions", "clips", "landscape", "scale")
# The deck is SVG the page draws itself, so it needs no three and no assets: only its module.
DECK_FEATURE = "scene-deck@1"
# The declarative 3D shots are drawn by the page's own three runtime, so they need three's build and
# the shared scene modules in the image; without them the worker advertises them as gaps.
COMPOSE_FEATURES = ("compose@1", "compose@2")
# A model object (compose) is a GLB and needs the loader as well as the graphics runtime.
GLB_FEATURE = "glb"
# The story scenes are drawn from the same shared rules as the deck; the landscape needs three.
# A version 5 animation story is what these templates make, so the page advertises that too once
# its story modules are in the image (the same condition as the story templates themselves).
STORY_FEATURES = ("story-run@1", "story-run-2.5d@1")
ANIMATION_FEATURE = "animation-templates"
# The coarse name the parity matrix and the adapter use for the whole 3D catalogue.
TEMPLATES_FEATURE = "3d-templates"
# The catalogue templates built around a GLB, which need three's loader like a compose model does.
MODEL_TEMPLATES = ("model_showcase@1", "scale_comparison@1")


def three_available() -> bool:
    """Whether the page can draw a compose shot at all: its 3D module and three's build files."""
    return all((THREE_BUILD / name).is_file() for name in THREE_FILES) and all(
        (SHARED_DIR / name).is_file() for name in SHARED_FILES
    )


def models_available() -> bool:
    """Whether the page can draw a GLB: three's loader beside it and the shared scene modules."""
    return three_available() and all((ADDON_DIR / name).is_file() for name in ADDON_FILES)


def rigs_available() -> bool:
    """Whether the page can play a rigged humanoid: the GLB path and the shared rig module."""
    return models_available() and (SHARED_DIR / "scene-3d-rig.js").is_file()


def story_available() -> bool:
    """Whether the page can draw a 2.5D story scene: its rules, its layer, and three's build."""
    return three_available() and all((SHARED_DIR / name).is_file() for name in STORY_FILES)


def catalogue_available() -> bool:
    """Whether the page can draw a catalogue template: its manifests, its tree and three's build."""
    return (
        three_available()
        and (ADDON_DIR / CATALOGUE_ADDON).is_file()
        and all((SHARED_DIR / name).is_file() for name in CATALOGUE_FILES)
    )


def deck_available() -> bool:
    """Whether the page carries the deck's own drawing rules."""
    return (SHARED_DIR / "scene-deck.js").is_file()


def features() -> tuple[str, ...]:
    """The features this worker's HyperFrames page draws, for the capability advertisement."""
    drawn = BASE_FEATURES + ((DECK_FEATURE,) if deck_available() else ())
    drawn += COMPOSE_FEATURES if three_available() else ()
    drawn += (*STORY_FEATURES, ANIMATION_FEATURE) if story_available() else ()
    drawn += (TEMPLATES_FEATURE,) if catalogue_available() else ()
    drawn += (GLB_FEATURE,) if models_available() else ()
    return drawn + ((humanoid.FEATURE,) if rigs_available() else ())


def drawn_templates() -> tuple[str, ...]:
    """The catalogue ids the page draws, for the gap check: the advertisement stays coarse."""
    return CATALOGUE_IDS if catalogue_available() else ()


def _has_model(scene: dict[str, Any]) -> bool:
    """Whether a compose scene holds a GLB, which is only drawn when the page carries a loader."""
    return any(obj.get("kind") == "model" for obj in scene.get("objects", ()))


def has_rig(scene: dict[str, Any]) -> bool:
    """Whether a compose scene draws a figure with a registered rigged model."""
    return any("rig" in obj for obj in scene.get("objects", ()))


def gaps(props: dict[str, Any], scale: float) -> tuple[str, ...]:
    """The production features of this bundle the HyperFrames page does not draw yet."""
    drawn = features() + drawn_templates()
    missing: list[str] = []
    if scale != 1.0 and "scale" not in drawn:
        missing.append("scale")
    if props["width"] > props["height"] and "landscape" not in drawn:
        missing.append("landscape")
    for scene in props["scenes"]:
        for shot in scene.get("shots", ()):
            name = "clips" if "clip" in shot else shot.get("template")
            if name and name not in drawn and name not in missing:
                missing.append(name)
            # A compose scene, or a catalogue template, is drawn unless it needs a GLB the page
            # cannot load.
            if (
                name in drawn
                and GLB_FEATURE not in drawn
                and (_has_model(shot.get("params") or {}) or name in MODEL_TEMPLATES)
                and GLB_FEATURE not in missing
            ):
                missing.append(GLB_FEATURE)
            if (
                has_rig(shot.get("params") or {})
                and humanoid.FEATURE not in drawn
                and humanoid.FEATURE not in missing
            ):
                missing.append(humanoid.FEATURE)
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
        # A version 3 clip is already an MP4 the worker prepared; the page only seeks it.
        | {shot["clip"] for s in props["scenes"] for shot in s.get("shots", []) if "clip" in shot}
    ):
        (assets / name).parent.mkdir(exist_ok=True)
        shutil.copy(public / name, assets / name)
    # The verified GLBs a shot names, by content address, as the bundle staged them.
    for scene in props["scenes"]:
        for shot in scene.get("shots", ()):
            named = [*(shot.get("models") or ())]
            named += [
                obj["model"]
                for obj in (shot.get("params") or {}).get("objects") or ()
                if obj.get("kind") == "model" and obj.get("model")
            ]
            if named:
                (target / "models").mkdir(exist_ok=True)
            for digest in named:
                name = f"{digest}.glb"
                shutil.copy(public / "models" / name, target / "models" / name)
    # The verified images of a compose@2 shot, by content address, as the bundle staged them.
    for scene in props["scenes"]:
        for shot in scene.get("shots", ()):
            for file in (shot.get("assets") or {}).values():
                (target / Path(file).parent).mkdir(parents=True, exist_ok=True)
                shutil.copy(public / file, target / file)
    shutil.copy(HYPERFRAMES_DIR / "scene-state.js", target / "scene-state.js")
    # The deck is plain SVG data: no three, no assets, so the page always gets it.
    shutil.copy(SHARED_DIR / "scene-deck.js", target / "scene-deck.js")
    # The scene semantics both renderers share, and three's build for the shots that need it: the
    # page imports "./scene-3d-page.js" (dynamically), which imports "./scene-3d.js" and "three",
    # and the template's import map points three at the copy beside the page. No network, no CDN.
    if three_available():
        for name in SHARED_FILES:
            shutil.copy(SHARED_DIR / name, target / name)
        (target / "vendor").mkdir()
        for name in THREE_FILES:
            shutil.copy(THREE_BUILD / name, target / "vendor" / name)
    # A story scene is drawn from its own module, which the page imports the same way.
    if story_available():
        for name in STORY_FILES:
            shutil.copy(SHARED_DIR / name, target / name)
    # A catalogue template is drawn from its manifests and tree, with the page layer beside them.
    if catalogue_available():
        for name in CATALOGUE_FILES:
            shutil.copy(SHARED_DIR / name, target / name)
    # A GLB is read from the bundle's own bytes by three's loader, so the loader travels too.
    if models_available():
        for name in ADDON_FILES:
            (target / "vendor" / "addons" / Path(name).parent).mkdir(parents=True, exist_ok=True)
            shutil.copy(ADDON_DIR / name, target / "vendor" / "addons" / name)
    if catalogue_available():
        addon = target / "vendor" / "addons" / CATALOGUE_ADDON
        addon.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ADDON_DIR / CATALOGUE_ADDON, addon)
    total = sum(s["frames"] for s in props["scenes"])
    page = (HYPERFRAMES_DIR / "template.html").read_text(encoding="utf-8")
    drawn = {k: props[k] for k in ("title", "width", "height", "fps")}
    drawn["scenes"] = [
        {k: v for k, v in scene.items() if k != "audio"} for scene in props["scenes"]
    ]
    # A scaled render is a smaller page, not a smaller crop: the same picture at the size the
    # inspector then expects (output.inspect takes the bundle size and the scale).
    # The composition's declared size is the video's size: the page is laid out at the bundle size
    # and zoomed, so a scaled render is captured at exactly the width and height the inspector
    # expects (output.inspect takes the bundle size and the scale).
    page = page.replace(
        'data-width="__WIDTH__"', f'data-width="{round(props["width"] * scale)}"'
    ).replace('data-height="__HEIGHT__"', f'data-height="{round(props["height"] * scale)}"')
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


def lock_digest() -> str:
    """sha256 of the renderer's package lock: a rendered scene is reused only under the same one."""
    try:
        return hashlib.sha256((HYPERFRAMES_DIR / "package-lock.json").read_bytes()).hexdigest()
    except OSError:
        return ""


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
    """FFmpeg argv: the picture as it is, the narration as AAC.

    The narration is resampled to the rate Remotion's own encoder writes (48 kHz stereo,
    128 kbit/s): a published video must not depend on which backend drew it, and a 24 kHz mono
    track would be a quieter, narrower copy of the same script.
    """
    return [
        "ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-i", str(audio),
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
        "-ar", "48000", "-ac", "2", "-b:a", "128k",
        "-shortest", "-movflags", "+faststart", "-y", str(target),
    ]  # fmt: skip
