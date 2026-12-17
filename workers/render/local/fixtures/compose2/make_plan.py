"""Build a renderer plan from the compose@2 fixtures, the way the render worker builds one.

    python3 make_plan.py --out /tmp/d02 [--only d02-2d-character,d02-25d-depth]

Writes ``<out>/plan.json`` and ``<out>/assets/<digest>.png`` so
``workers/render/local/remotion/render.mjs`` draws them without a network or an asset store.

Each fixture names its images by alias (``images``) and writes the scene with those aliases. This
script substitutes the SHA-256 of the real bytes, validates the scene with the canonical contract
``ve_contracts.compose_scene_v2`` (or ``compose_scene`` for a compose@1 fixture), and copies each
image to ``public/assets/<digest>.png``, so the plan and the files the renderer reads carry exactly
what a production bundle would: content addresses and their bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT / "packages/contracts/src"))

from ve_contracts import compose_scene, compose_scene_v2  # noqa: E402

PROJECTIONS = {"flat", "layered", "perspective"}
FPS = 30
# One scene fills the frame; the plan keeps a caption zone for the shared frame-state helper. The
# same scenes are rendered in both orientations, because the contract carries both.
ORIENTATIONS = {"portrait": (1080, 1920), "landscape": (1920, 1080)}
WIDTH, HEIGHT = ORIENTATIONS["portrait"]


def digest_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# The only fields that name an image. Replacing every string would also rewrite object ids.
IMAGE_FIELDS = ("asset", "image")


def substitute(value: Any, images: dict[str, str]) -> tuple[Any, set[str]]:
    """Replace the alias in every asset field with its digest, and report the hashes used."""
    used: set[str] = set()
    if isinstance(value, list):
        out = []
        for item in value:
            resolved, inner = substitute(item, images)
            out.append(resolved)
            used |= inner
        return out, used
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in IMAGE_FIELDS and isinstance(item, str) and item in images:
                out[key] = images[item]
                used.add(images[item])
                continue
            resolved, inner = substitute(item, images)
            out[key] = resolved
            used |= inner
        return out, used
    return value, used


def words_of(narration: str, frames: int, chunk: int = 0) -> list[dict[str, Any]]:
    tokens = [token for token in narration.split() if token]
    step = max(1, frames // max(1, len(tokens)))
    return [
        {"word": token, "start": min(frames - 1, index * step), "chunk": chunk}
        for index, token in enumerate(tokens)
    ]


def load_fixture(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def images_of(fixture: dict[str, Any]) -> dict[str, str]:
    """The alias → digest map of one fixture, read from the real files beside it."""
    out: dict[str, str] = {}
    for alias, relative in fixture.get("images", {}).items():
        data = (HERE / relative).read_bytes()
        out[alias] = digest_of(data)
    return out


def build(
    fixture: dict[str, Any], files: dict[str, bytes], name: str | None = None
) -> dict[str, Any]:
    """One plan scene: the shot a bundle would carry, with its verified images."""
    scene_id = fixture["id"] if name is None else f"{fixture['id']}-{name}"
    frames = int(fixture.get("frames", 150))
    images = images_of(fixture)
    for alias, relative in fixture.get("images", {}).items():
        files[images[alias]] = (HERE / relative).read_bytes()

    if fixture.get("template") == "compose@1":
        params = compose_scene.validate(fixture["params"], projections=PROJECTIONS)
        shot = {
            "id": scene_id,
            "template": "compose@1",
            "params": params,
            "assets": {},
            "from": 0,
            "frames": frames,
            "area": "full",
            "transition_in": {"type": "cut", "duration_ms": 0},
        }
    else:
        scene, used = substitute(fixture["scene"], images)
        values = fixture.get("values")
        params = compose_scene_v2.validate(
            scene,
            projections=PROJECTIONS,
            sentence_count=None,
            assets=sorted(used),
            values=values,
        )
        shot = {
            "id": scene_id,
            "template": "compose@2",
            "params": params,
            "assets": {digest: f"assets/{digest}.png" for digest in sorted(used)},
            "from": 0,
            "frames": frames,
            "area": "full",
            "transition_in": {"type": "cut", "duration_ms": 0},
        }

    hash_name = digest_of(
        json.dumps(
            {"scene": shot["params"], "values": fixture.get("values")}, sort_keys=True
        ).encode()
    )[:12]
    return {
        "id": scene_id,
        "hash": hash_name,
        "start_frame": 0,  # set by main()
        "frames": frames,
        "images": [],
        "screen_text": fixture.get("title", ""),
        "words": words_of(fixture["narration"], frames),
        "shots": [shot],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="directory for plan.json and public/")
    parser.add_argument("--only", default="", help="comma separated scene ids")
    parser.add_argument("--fps", type=int, default=FPS)
    parser.add_argument(
        "--orientation",
        choices=sorted(ORIENTATIONS),
        default="portrait",
        help="frame size; the scenes are the same, only the canvas turns",
    )
    options = parser.parse_args(argv)
    width, height = ORIENTATIONS[options.orientation]

    out = Path(options.out).resolve()
    # Remotion serves staticFile() under /public from the folder it is given as its public dir, and
    # render.mjs passes the plan's folder. So the images live beside plan.json in assets/.
    public = out / "assets"
    public.mkdir(parents=True, exist_ok=True)
    only = {part for part in options.only.split(",") if part}

    scenes: list[dict[str, Any]] = []
    files: dict[str, bytes] = {}
    for path in sorted((HERE / "scenes").glob("*.json")):
        fixture = load_fixture(path)
        if only and fixture["id"] not in only:
            continue
        variants = fixture.get("variants") or [None]
        for variant in variants:
            scoped = dict(fixture)
            if variant is not None:
                scoped["values"] = variant["values"]
            scene = build(scoped, files, variant["name"] if variant else None)
            scenes.append(scene)

    start = 0
    for scene in scenes:
        scene["start_frame"] = start
        start += scene["frames"]

    for digest, data in files.items():
        (public / f"{digest}.png").write_bytes(data)

    plan = {
        "width": width,
        "height": height,
        "fps": options.fps,
        "total_frames": start,
        "layout": {
            "image": {"x": 0, "y": 0, "w": width, "h": height},
            "text": {"x": 0, "y": height - 300, "w": width, "h": 300},
        },
        "scenes": scenes,
    }
    (out / "plan.json").write_text(json.dumps(plan, indent=1, sort_keys=True))
    print(f"plan: {len(scenes)} scene(s), {start} frames, {len(files)} image file(s) in {public}")
    for scene in scenes:
        shot = scene["shots"][0]
        print(f"  {scene['id']:28s} {shot['template']:10s} {scene['frames']} frames")
    return plan


def main_with(argv: list[str] | None = None) -> dict[str, Any]:
    """Build the plan and return it, so a caller can render and record it without a second run."""
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--out", required=True)
    out = Path(parser.parse_known_args(argv)[0].out).resolve()
    main(argv)
    return json.loads((out / "plan.json").read_text())


if __name__ == "__main__":
    main()
    raise SystemExit(0)
