#!/usr/bin/env python3
"""Susun bundel render (zip) satu handoff: bundle.json dan aset yang dipakai adegannya.

Cara pakai dan formatnya: docs/workflows/kirim-intake.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

import casting
import compose_scene
import compose_scene_v2
import music
import science_scene
import template_catalog
import video_manifest
import visual_plan
from full_3d import studio_style, template_only, visual_choice
from lexicon import apply as lexicon_apply
from lexicon import load as load_lexicon

IMAGE_SUFFIXES = (".svg", ".png", ".jpg")
# Gambar compose@2 yang dipakai sebagai tekstur sprite atau bagian karakter.
SPRITE_SUFFIXES = (".png", ".jpg", ".webp")
BINDINGS_PATH = Path(".studio") / "visual-bindings.json"
ASSET_DIR = Path(".studio") / "visual-assets"
DIGEST = re.compile(r"^[0-9a-f]{64}$")
# Batas klip bundel versi 3. Nilainya harus sama dengan workers/render di video-engines; tes
# tests/test_build_bundle_v3.py mengunci angkanya dan memakai fixture yang sama dengan sana.
MAX_CLIPS = 20
MAX_CLIP_BYTES = 40 * 1024 * 1024
MAX_MODEL_BYTES = 100 * 1024 * 1024  # ve_contracts.model; this script runs without it
# The render worker validates 3D models against the face budget the owner set; the default keeps
# the top-level bundle.json field out, so every existing bundle stays byte-identical.
DEFAULT_MODEL_TRIANGLES = 50_000
MIN_MODEL_TRIANGLES = 50_000
MAX_MODEL_TRIANGLES = 500_000
CLIP_REF = re.compile(r"^AST-(PEXELS|PIXABAY)-([0-9A-F]{16})$")
ROW = re.compile(r"^\| (AST-\S+) \| `([^`]+)` \| (\d+) \| `([0-9a-f]{64})` \|", re.M)
# Renderer yang boleh diminta bundel (field `renderer`, render-bundle.md di video-engines). Both
# backends draw every production feature (plan §27), so the builder never swaps a request for the
# other backend; `auto` lets the worker pick the first enabled backend that draws the bundle, and a
# bundle no backend covers fails by name (`render.capability_gap`) instead of being downgraded.
RENDERERS = ("hyperframes", "remotion", "auto")


class BundleError(Exception):
    pass


MAX_STORY_SCENES = 40
# The projections each Studio visual style may draw; a scene declares one of them. ``auto`` has no
# style of its own, so it accepts whatever projection the storyboard declares.
STYLE_PROJECTIONS = {
    "auto": {"flat", "layered", "perspective"},
    "cartoon-2d": {"flat"},
    "cartoon-2.5d": {"layered"},
    "full-3d": {"perspective"},
}
STORY_ENVIRONMENTS = {
    "forest",
    "rice-fields",
    "river",
    "riverbank",
    "village",
    "yard",
    "kitchen",
    "trail",
    "field",
    "hill",
    "lake",
}
STORY_ACTIONS = {
    "timun-mas": {"walk", "run", "look-back", "reach", "carry"},
    "buto-ijo": {"walk", "run", "look-back"},
    "toba": {"fish", "listen", "look", "nod", "shout", "smile", "watch"},
    "ikan-emas": {"jump", "swim"},
    "putri": {"give", "listen", "point", "smile", "speak", "transform", "watch"},
    "samosir": {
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
    },
}
SCENE_DECK_TYPES = {
    "rect",
    "circle",
    "ellipse",
    "line",
    "arrow",
    "label",
    "layer",
    "flow",
}
SCENE_DECK_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
SCENE_DECK_ID = re.compile(r"^[A-Za-z0-9_-]{1,48}$")


def validate_scene_deck(params: dict, narration: str) -> dict:
    """Validate the bounded scene-deck@1 parameters shared with Video Engines."""
    if not isinstance(params, dict) or set(params) != {
        "background",
        "camera",
        "elements",
    }:
        raise BundleError("scene-deck@1 needs background, camera, and elements only")
    if not isinstance(params["background"], str) or not SCENE_DECK_COLOR.fullmatch(
        params["background"]
    ):
        raise BundleError("scene-deck@1 background must be a six-digit hex color")
    camera = params["camera"]
    if (
        not isinstance(camera, dict)
        or set(camera) != {"move"}
        or camera["move"]
        not in ("static", "pan-left", "pan-right", "zoom-in", "zoom-out")
    ):
        raise BundleError("scene-deck@1 camera move is unsupported")
    elements = params["elements"]
    if not isinstance(elements, list) or not 1 <= len(elements) <= 40:
        raise BundleError("scene-deck@1 needs 1 to 40 elements")
    sentence_count = len(
        [part for part in re.split(r"(?<=[.!?])\s+", narration.strip()) if part]
    )
    seen = set()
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
    for element in elements:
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
            or identity in seen
        ):
            raise BundleError("scene-deck@1 element ids must be unique simple names")
        seen.add(identity)
        if not isinstance(kind, str) or kind not in SCENE_DECK_TYPES:
            raise BundleError("scene-deck@1 element type is unsupported")
        if "depth" in element and (
            isinstance(element["depth"], bool)
            or not isinstance(element["depth"], (int, float))
            or not 0 <= element["depth"] <= 1
        ):
            raise BundleError("scene-deck@1 depth must be from 0 to 1")
        for key, maximum in (("x", 360), ("width", 360), ("y", 640), ("height", 640)):
            value = element[key]
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
            ):
                raise BundleError(f"scene-deck@1 {key} must be a finite number")
            if not 0 <= value <= maximum:
                raise BundleError(f"scene-deck@1 {key} is outside the 360x640 canvas")
        if (
            element["x"] + element["width"] > 360
            or element["y"] + element["height"] > 640
        ):
            raise BundleError("scene-deck@1 element is outside the 360x640 canvas")
        for key in ("fill", "stroke", "text_color"):
            if key in element and (
                not isinstance(element[key], str)
                or not SCENE_DECK_COLOR.fullmatch(element[key])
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
        if kind in {"circle", "ellipse"} and (
            element["width"] <= 0 or element["height"] <= 0
        ):
            raise BundleError(f"scene-deck@1 {kind} needs positive width and height")
        if "font_size" in element and (
            isinstance(element["font_size"], bool)
            or not isinstance(element["font_size"], int)
            or not 12 <= element["font_size"] <= 64
        ):
            raise BundleError("scene-deck@1 font_size must be from 12 to 64")
        tween = element.get("tween")
        if tween is not None:
            fields = {"property", "from", "to", "from_sentence", "to_sentence"}
            if not isinstance(tween, dict) or set(tween) != fields:
                raise BundleError("scene-deck@1 tween fields are invalid")
            prop = tween["property"]
            if not isinstance(prop, str) or prop not in {"x", "y", "opacity", "scale"}:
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
            low, high = {
                "x": (0, 360),
                "y": (0, 640),
                "opacity": (0, 1),
                "scale": (0.1, 4),
            }[prop]
            for key in ("from", "to"):
                value = tween[key]
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not low <= value <= high
                ):
                    raise BundleError(
                        f"scene-deck@1 tween {prop} values are out of range"
                    )
    return params


def keep_deck_labels_in_frame(params: dict) -> None:
    """A camera move that would push a label past the frame edge is dropped: the deck stays still.

    The camera zooms to 1.18 around the middle or pans 12 units (cameraAt in scene-deck.js), so a
    label nearer the edge than that is cut off by the end of the scene.
    """
    move = params["camera"]["move"]
    if move == "static":
        return
    for element in params["elements"]:
        if element["type"] != "label":
            continue
        left, right = element["x"], element["x"] + element["width"]
        top, bottom = element["y"], element["y"] + element["height"]
        if move.startswith("zoom"):
            left, right = (left - 180) * 1.18 + 180, (right - 180) * 1.18 + 180
            top, bottom = (top - 320) * 1.18 + 320, (bottom - 320) * 1.18 + 320
        else:
            left, right = left - 12, right + 12
        if left < 0 or right > 360 or top < 0 or bottom > 640:
            params["camera"]["move"] = "static"
            return


def bound_images(root: Path) -> dict[str, dict]:
    """The frozen images of this package, by requirement key, read from the bindings manifest.

    Studio materializes the exact approved versions with it, each file already pinned by its
    SHA-256. This module never reaches an external source: a compose@2 scene names an alias, the
    alias names a requirement, and the requirement's bytes are here in ``.studio/visual-assets``.
    """
    path = root / BINDINGS_PATH
    if not path.is_file():
        raise BundleError(
            "compose@2 needs the frozen visual bindings this package was built with "
            "(.studio/visual-bindings.json)"
        )
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BundleError(f"visual bindings are invalid: {exc}") from None
    bindings = manifest.get("bindings") if isinstance(manifest, dict) else None
    if not isinstance(bindings, list):
        raise BundleError("visual bindings need a 'bindings' list")
    return {
        str(binding["requirement_key"]): binding
        for binding in bindings
        if isinstance(binding, dict) and isinstance(binding.get("requirement_key"), str)
    }


def bound_image(root: Path, requirement_key: str, binding: dict) -> tuple[str, str, bytes]:
    """The one image file of a binding: its hash, its bundle name, and its verified bytes.

    The layers of a moving drawing are parts of its picture, not pictures (``moving_drawings``).
    """
    files = [
        entry
        for entry in binding.get("files") or []
        if isinstance(entry, dict)
        and isinstance(entry.get("path"), str)
        and entry["path"].lower().endswith((*SPRITE_SUFFIXES, ".jpeg"))
        and not entry["path"].startswith("layers/")
    ]
    if len(files) != 1:
        raise BundleError(
            f"{requirement_key}: a compose@2 scene needs exactly one image file "
            f"(.png, .jpg or .webp) and this version has {len(files)}"
        )
    entry = files[0]
    digest = entry.get("sha256")
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise BundleError(f"{requirement_key}: {entry['path']} has no sha256")
    source = root / ASSET_DIR / requirement_key / entry["path"]
    if not source.is_file():
        raise BundleError(f"{requirement_key}: {entry['path']} is missing from this package")
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise BundleError(f"{requirement_key}: {entry['path']} no longer matches its hash")
    # The registry records a JPEG as ``jpeg``; a bundle names it the one way the workers read.
    suffix = Path(entry["path"]).suffix.lower().replace(".jpeg", ".jpg")
    return digest, f"assets/{digest}{suffix}", data


def bound_model(root: Path, requirement_key: str, binding: dict) -> tuple[str, str, bytes]:
    """The one GLB file of a binding: its hash, its bundle name, and its verified bytes."""
    files = [
        entry
        for entry in binding.get("files") or []
        if isinstance(entry, dict)
        and isinstance(entry.get("path"), str)
        and entry["path"].lower().endswith(".glb")
    ]
    if len(files) != 1:
        raise BundleError(
            f"{requirement_key}: a compose@2 scene needs exactly one .glb model file, this "
            f"version has {len(files)}"
        )
    entry = files[0]
    digest = entry.get("sha256")
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise BundleError(f"{requirement_key}: {entry['path']} has no sha256")
    source = root / ASSET_DIR / requirement_key / entry["path"]
    if not source.is_file():
        raise BundleError(f"{requirement_key}: {entry['path']} is missing from this package")
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise BundleError(f"{requirement_key}: {entry['path']} no longer matches its hash")
    return digest, f"models/{digest}.glb", data


def resolve_scene_images(
    root: Path, scene: dict, bindings: dict[str, str], files: dict[str, bytes]
) -> tuple[dict, list[str], list[str]]:
    """Replace every image or model alias with the digest of its frozen file.

    The scene never carries a URL or a filesystem path: an alias is resolved here, once, into a
    content address, and the renderer only ever sees hashes. Images land under ``assets/`` and
    models under ``models/``, the two folders the render worker reads.
    """
    frozen = bound_images(root)
    digests: set[str] = set()
    models: set[str] = set()

    def substitute(item):
        if isinstance(item, dict):
            for key in ("asset", "image", "model"):
                value = item.get(key)
                if isinstance(value, str) and not DIGEST.fullmatch(value):
                    if value not in bindings:
                        raise BundleError(
                            f"compose@2 asset {value!r} is not bound to a requirement"
                        )
                    key_name = bindings[value]
                    if key_name not in frozen:
                        raise BundleError(
                            f"compose@2 asset {value!r}: requirement {key_name!r} has no binding"
                        )
                    if key == "model":
                        digest, name, data = bound_model(root, key_name, frozen[key_name])
                        models.add(digest)
                    else:
                        digest, name, data = bound_image(root, key_name, frozen[key_name])
                        digests.add(digest)
                    files[name] = data
                    item[key] = digest
            for value in item.values():
                substitute(value)
        elif isinstance(item, list):
            for value in item:
                substitute(value)

    substitute(scene)
    return scene, sorted(digests), sorted(models)


def _compose2_shot(
    root: Path,
    scene: dict,
    spec: dict,
    style: str,
    files: dict[str, bytes] | None,
) -> dict:
    """A compose@2 shot: a parameterized scene whose images are frozen bindings of this package."""
    if not isinstance(spec, dict) or set(spec) - {"bindings", "scene", "values", "template"}:
        raise BundleError(
            f"{scene['id']}: compose2 needs a scene, and optionally its bindings and values"
        )
    named = spec.get("template")
    if named is not None and named != "compose@2":
        raise BundleError(
            f"{scene['id']}: compose2 names template {named!r}; a compose2 entry is 'compose@2'"
        )
    aliases = spec.get("bindings") or {}
    if not isinstance(aliases, dict) or any(
        not isinstance(alias, str) or not isinstance(key, str) for alias, key in aliases.items()
    ):
        raise BundleError(f"{scene['id']}: compose2 bindings must map an alias to a requirement")
    raw = spec.get("scene")
    if not isinstance(raw, dict):
        raise BundleError(f"{scene['id']}: compose2 needs a scene object")
    if files is None:
        raise BundleError(f"{scene['id']}: compose2 needs the bundle files")
    params, hashes, model_hashes = resolve_scene_images(
        root, json.loads(json.dumps(raw)), aliases, files
    )
    sentence_count = len(re.split(r"(?<=[.!?])\s+", scene["narration"].strip()))
    values = spec.get("values")
    try:
        params = compose_scene_v2.validate(
            params,
            projections=STYLE_PROJECTIONS[style],
            sentence_count=sentence_count,
            assets=hashes,
            models=model_hashes or None,
            values=values,
        )
    except ValueError as exc:
        raise BundleError(f"{scene['id']}: {exc}") from None
    shot = {
        "id": f"{scene['id']}-A",
        "template": "compose@2",
        "words": [0, len(scene["narration"].split())],
        "transition_in": {"type": "cut", "duration_ms": 0},
        "assets": hashes,
        "params": params,
    }
    if model_hashes:
        shot["models"] = model_hashes
    return shot


def story_kind(entry: Any) -> str | None:
    """The shot kind of a storyboard entry, ignoring the scene id a session may repeat.

    Entries carry ``id`` in older storyboards; the position already ties an entry to its scene, so
    a matching id is redundant and a different one is refused by the builder.
    """
    if not isinstance(entry, dict):
        return None
    keys = set(entry) - {"id"}
    if keys == {"narration", "compose", "model_sizes"}:
        return "compose"
    for kind in ("compose", "compose2", "scene_deck"):
        if keys == {"narration", kind}:
            return kind
    if keys == {"environment", "narration", "actors"}:
        return "actors"
    return None


def without_parts(params, key, frozen):
    """Objects and motions once the model stands for ``key``: its procedural parts go with it.

    A part is a primitive parented (directly or not) to the bound object. Figures, labels and
    other bound subjects only sit on it, so they stay and move up to ``key``.
    """
    parents = {o["id"]: o.get("parent") for o in params["objects"]}

    def under(name):
        seen = set()
        while (name := parents.get(name)) and name not in seen:
            if name == key:
                return True
            seen.add(name)
        return False

    parts = {
        o["id"]
        for o in params["objects"]
        if o["kind"] not in ("figure", "label") and o["id"] not in frozen and under(o["id"])
    }
    objects = [
        {**o, "parent": key} if o.get("parent") in parts else o
        for o in params["objects"]
        if o["id"] not in parts
    ]
    return objects, [m for m in params.get("motions", []) if m["target"] not in parts]


def prefer_models(root, scene, sizes, files, frozen):
    """Upgrade rigid objects only. The complete procedural scene has already validated."""
    shot = scene["shots"][0]
    if not isinstance(sizes, dict) or not sizes or shot["template"] != "compose@1":
        return
    sentence_count = len(re.split(r"(?<=[.!?])\s+", scene["narration"].strip()))
    params = shot["params"]
    models: set[str] = set()
    for key in [o["id"] for o in params["objects"]]:
        obj = next((o for o in params["objects"] if o["id"] == key), None)
        if obj is None:  # already dropped as a part of another subject
            continue
        binding = frozen.get(key)
        if key not in sizes or not binding or binding.get("format") != "glb":
            continue
        if scene["id"] not in (binding.get("scene_ids") or []):
            continue
        if obj["kind"] in ("label", "figure") or any(
            m["type"] == "bend" and m["target"] == key for m in params.get("motions", [])
        ):
            continue
        candidates = [f for f in binding.get("files", []) if str(f.get("path", "")).lower().endswith(".glb")]
        if len(candidates) != 1 or not (root / ASSET_DIR / key / candidates[0]["path"]).is_file():
            continue
        digest, name, data = bound_model(root, key, binding)
        # The render worker permits twelve models across the whole bundle.
        if name not in files and sum(k.startswith("models/") for k in files) >= 12:
            continue
        model = {k: obj[k] for k in ("id", "parent", "position", "rotation", "scale", "opacity") if k in obj}
        model.update(kind="model", model=digest, size=sizes[key])
        objects, motions = without_parts(params, key, frozen)
        objects[next(i for i, o in enumerate(objects) if o["id"] == key)] = model
        hashes = sorted(models | {digest})
        try:
            candidate = compose_scene.validate(
                {**params, "objects": objects, "motions": motions}, projections={"perspective"},
                sentence_count=sentence_count, models=hashes,
            )
        except ValueError:
            # A model incompatible with a motion, size or scene limit cannot replace geometry.
            continue
        models.add(digest)
        files[name] = data
        shot["models"] = hashes
        shot["params"] = params = candidate


def check_compose_size(scenes: dict, task: dict) -> None:
    """A code-drawn bundle has one of two sizes, and the one the Studio task asked for."""
    size = scenes.get("width"), scenes.get("height")
    if size not in ((1080, 1920), (1920, 1080)) or scenes.get("fps") != 30:
        raise BundleError("compose@1 bundles require 1080x1920 or 1920x1080 at 30 fps")
    task_input = task.get("input") or {}
    settings = task_input.get("visual_plan") or {}
    expected: tuple[object, object] | None = (settings.get("width"), settings.get("height"))
    if expected == (None, None):
        video_format = task_input.get("format") or task.get("format")
        expected = {"short": (1080, 1920), "long": (1920, 1080)}.get(str(video_format))
    if expected is not None and size != expected:
        raise BundleError("compose@1 bundle orientation must match the Studio task format")


def manifest_picture(manifest: Path, rows: dict, ref: str) -> tuple[str, bytes]:
    """The bundle path and bytes of a registered picture whose file still matches its row."""
    name, size, sha = rows[ref]
    data = (manifest.parent / name).read_bytes()
    if len(data) != int(size) or hashlib.sha256(data).hexdigest() != sha:
        raise BundleError(f"{ref}: berkas tidak cocok dengan checksum manifest")
    return f"assets/{Path(name).name}", data


def chosen_visuals(storyboard: list, scenes: dict) -> list:
    """The storyboard of an Auto Video without the drawings its scenes do not use.

    A scene can hold a picture and a leftover drawing. ``visual.type`` decides; without it the
    picture wins, except in a storyboard that draws every scene, which is how both were read before.
    """
    drawn = [story_kind(e) in ("compose", "compose2", "scene_deck") for e in storyboard]
    out = []
    for scene, entry, draws in zip(scenes["scenes"], storyboard, drawn, strict=True):
        choice = visual_choice(scene)
        pictured = choice in ("photo", "ai_image", "render", "vector") or (
            choice != "drawing" and not all(drawn)
        )
        unused = draws and scene.get("assets") and pictured
        out.append({"narration": entry["narration"]} if unused else entry)
    return out


def mixed_story(storyboard: list) -> bool:
    """Whether an Auto storyboard needs a version 6 bundle: pictures beside drawings, or 3D."""
    drawn = [e for e in storyboard if story_kind(e) in ("compose", "compose2")]
    if not drawn:
        return False
    if len(drawn) < len(storyboard):
        return all(story_kind(e) in ("compose", "compose2", None) for e in storyboard)
    projections = {
        (e.get("compose") or (e.get("compose2") or {}).get("scene") or {}).get("projection")
        for e in drawn
    }
    return "perspective" in projections or len({story_kind(e) for e in drawn}) > 1


def auto_document(
    root: Path, video_dir: Path, scenes: dict, storyboard: list, renderer: str | None,
    files: dict[str, bytes], task: dict,
) -> dict:
    """One version 6 bundle whose scenes are pictures, 2D, 2.5D or 3D drawings."""
    check_compose_size(scenes, task)
    manifest, rows = None, {}
    if any(story_kind(entry) is None for entry in storyboard):
        manifest = asset_manifest(root, scenes, video_dir)
        rows = {row[0]: row[1:] for row in ROW.findall(manifest.read_text())}
    frozen = bound_images(root) if (root / BINDINGS_PATH).is_file() else {}
    out = []
    for scene, entry in zip(scenes["scenes"], storyboard, strict=True):
        if not isinstance(entry, dict) or entry.get("narration") != scene["narration"] or entry.get("id", scene["id"]) != scene["id"]:
            raise BundleError(f"{scene['id']}: the storyboard entry does not belong to this scene")
        words = len(scene["narration"].split())
        cut = {"type": "cut", "duration_ms": 0}
        kind = story_kind(entry)
        sentences = len(re.split(r"(?<=[.!?])\s+", scene["narration"].strip()))
        if kind == "compose2":
            shots = [_compose2_shot(root, scene, entry["compose2"], "auto", files)]
        elif kind == "compose":
            try:
                params = compose_scene.validate(
                    entry["compose"], projections=STYLE_PROJECTIONS["auto"], sentence_count=sentences
                )
            except ValueError as exc:
                raise BundleError(f"{scene['id']}: {exc}") from None
            shot = {"id": f"{scene['id']}-A", "words": [0, words], "transition_in": cut, "params": params}
            # Version 6 reads flat and layered drawings as compose@2, which accepts the same params.
            if params["projection"] == "perspective":
                shot["template"] = "compose@1"
            else:
                shot.update(template="compose@2", assets=[])
            shots = [shot]
        else:
            refs = scene.get("assets") or []
            if manifest is None or not refs:
                raise BundleError(f"{scene['id']}: no picture and no drawing")
            if len(refs) > words:
                raise BundleError(f"{scene['id']}: more pictures than words")
            shots = []
            for n, ref in enumerate(refs):
                if ref not in rows:
                    raise BundleError(f"{ref} tidak ada di manifest")
                target, data = manifest_picture(manifest, rows, ref)
                files[target] = data
                # A drawing with labels is made at the frame's own size: a push-in or a pan would cut
                # its labels at the edges and carry them into the caption.
                motion = "none" if visual_choice(scene) == "vector" else "slow_push"
                shots.append({
                    "id": f"{scene['id']}-{n + 1}", "image": target, "motion": motion,
                    "words": [words * n // len(refs), words * (n + 1) // len(refs)], "transition_in": cut,
                })
        built = {"id": scene["id"], "narration": scene["narration"], "shots": shots}
        if scene.get("screen_text"):
            built["screen_text"] = scene["screen_text"]
        if frozen and kind == "compose" and shots[0]["template"] == "compose@1":
            prefer_models(root, built, entry.get("model_sizes"), files, frozen)
        out.append(built)
    document = {
        "schema_version": 6, "title": scenes["title"], "language": scenes["language"],
        "width": scenes["width"], "height": scenes["height"], "fps": 30,
        "renderer": renderer or "remotion", "scenes": out,
    }
    studio_visuals(root, document, files)
    return document


def studio_story_document(
    root: Path,
    video_dir: Path | None,
    scenes: dict,
    renderer: str | None = None,
    files: dict[str, bytes] | None = None,
) -> dict | None:
    """Build Studio storyboard bundles for animation and declarative Full 3D."""
    task_path = root / ".studio" / "task.json"
    if not task_path.is_file():
        return None
    try:
        task = json.loads(task_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BundleError(f"Studio task metadata is invalid: {exc}") from None
    if not isinstance(task, dict):
        raise BundleError("Studio task metadata must be an object")
    task_input = task.get("input") or {}
    if not isinstance(task_input, dict):
        raise BundleError("Studio task input must be an object")
    if not isinstance(task_input.get("visual_plan") or {}, dict):
        raise BundleError("Studio visual plan must be an object")
    if not isinstance(task.get("overrides") or {}, dict):
        raise BundleError("Studio task overrides must be an object")
    style = studio_style(task)
    if style not in ("auto", "cartoon-2d", "cartoon-2.5d", "full-3d"):
        raise BundleError(f"unsupported Studio visual style: {style!r}")
    if style == "full-3d" and video_dir is None:
        return None
    if video_dir is None:
        if style == "auto":
            return None
        raise BundleError(f"Studio {style} needs a Video storyboard")
    path = video_dir / "storyboard.json"
    try:
        storyboard = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if style == "full-3d":
            return None
        raise BundleError(
            f"Studio {style} needs videos/<video_id>/storyboard.json"
        ) from None
    except (OSError, json.JSONDecodeError) as exc:
        raise BundleError(f"Studio storyboard is invalid: {exc}") from None
    if style == "full-3d" and not (
        isinstance(storyboard, list)
        and any(isinstance(entry, dict) and "compose" in entry for entry in storyboard)
    ):
        return None
    if renderer is not None and renderer not in RENDERERS:
        raise BundleError(f"renderer tidak dikenal: {renderer!r}")
    if not isinstance(storyboard, list) or len(storyboard) != len(scenes["scenes"]):
        raise BundleError("Studio storyboard must have one story entry per scene")
    for scene, entry in zip(scenes["scenes"], storyboard, strict=True):
        # A science family the session named and did not expand (scripts/science_scene.py apply).
        if isinstance(entry, dict) and science_scene.named(entry.get("compose")):
            try:
                entry["compose"] = science_scene.drawn(entry["compose"], scenes, style)
            except (ValueError, KeyError, TypeError) as exc:
                raise BundleError(f"{scene['id']}: {exc}") from None

    if style == "auto" and files is not None:
        storyboard = chosen_visuals(storyboard, scenes)
        if mixed_story(storyboard):
            return auto_document(root, video_dir, scenes, storyboard, renderer, files, task)
    if style == "auto":
        # A develop session can draw a story as code (compose/compose@2/scene-deck) while the
        # Video declares no style. Build it from what the storyboard actually draws instead of
        # falling back to a version 1 bundle that carries no images and no shots.
        if not all(
            story_kind(entry) in ("compose", "compose2", "scene_deck") for entry in storyboard
        ):
            return None

    size = scenes.get("width"), scenes.get("height")
    kinds = [story_kind(entry) for entry in storyboard]
    all_compose = all(kind in ("compose", "compose2") for kind in kinds)
    if not all_compose and any(kind in ("compose", "compose2") for kind in kinds):
        raise BundleError(
            "a Studio animation bundle must use one template throughout; write every scene as "
            "compose@1 or compose@2"
        )
    if all_compose:
        check_compose_size(scenes, task)
    elif size != (1080, 1920) or scenes.get("fps") != 30:
        raise BundleError(f"{style} story bundles require 1080x1920 at 30 fps")

    output_scenes = []
    templates = set()
    story_template = "story-run-2.5d@1" if style == "cartoon-2.5d" else "story-run@1"
    for scene, story in zip(scenes["scenes"], storyboard, strict=True):
        if not isinstance(story, dict) or not isinstance(story.get("narration"), str):
            raise BundleError("each Studio storyboard entry needs narration text")
        if story["narration"] != scene["narration"]:
            raise BundleError(
                f"{scene['id']}: storyboard narration differs from the scene"
            )
        if story.get("id", scene["id"]) != scene["id"]:
            raise BundleError(
                f"{scene['id']}: the storyboard entry names {story['id']!r}; the entry sits in "
                f"the slot of {scene['id']}"
            )
        kind = story_kind(story)
        if kind == "compose":
            projections = STYLE_PROJECTIONS[style]
            sentence_count = len(re.split(r"(?<=[.!?])\s+", scene["narration"].strip()))
            try:
                params = compose_scene.validate(
                    story["compose"], projections=projections, sentence_count=sentence_count
                )
            except ValueError as exc:
                raise BundleError(f"{scene['id']}: {exc}") from None
            shot = {
                "id": f"{scene['id']}-A",
                "template": "compose@1",
                "words": [0, len(scene["narration"].split())],
                "transition_in": {"type": "cut", "duration_ms": 0},
                "params": params,
            }
            templates.add("compose@1")
        elif kind == "compose2":
            shot = _compose2_shot(root, scene, story["compose2"], style, files)
            templates.add("compose@2")
        elif kind == "scene_deck":
            params = validate_scene_deck(story["scene_deck"], scene["narration"])
            if style == "cartoon-2.5d":
                if params["camera"]["move"] not in {"pan-left", "pan-right"}:
                    params["camera"]["move"] = "pan-right"
                elements = params["elements"]
                for index, element in enumerate(elements):
                    if "depth" not in element:
                        element["depth"] = (
                            index / (len(elements) - 1) if len(elements) > 1 else 1
                        )
            keep_deck_labels_in_frame(params)
            shot = {
                "id": f"{scene['id']}-A",
                "template": "scene-deck@1",
                "words": [0, len(scene["narration"].split())],
                "transition_in": {"type": "cut", "duration_ms": 0},
                "params": params,
            }
            templates.add("scene-deck@1")
        elif kind == "actors":
            shot = None
        else:
            raise BundleError(
                "each Studio storyboard entry needs environment/actors, a scene_deck spec, or compose"
            )
        if shot is not None:
            output_scene = {
                "id": scene["id"],
                "narration": scene["narration"],
                "shots": [shot],
            }
            if scene.get("screen_text"):
                output_scene["screen_text"] = scene["screen_text"]
            output_scenes.append(output_scene)
            continue
        if (
            not isinstance(story["environment"], str)
            or story["environment"] not in STORY_ENVIRONMENTS
            or not isinstance(story["actors"], dict)
            or not story["actors"]
        ):
            raise BundleError(
                f"{scene['id']}: a story needs a supported environment and at least one actor"
            )
        sentence_count = len(
            [
                part
                for part in re.split(r"(?<=[.!?])\s+", story["narration"].strip())
                if part
            ]
        )
        if any(
            not isinstance(actor, str)
            or actor not in STORY_ACTIONS
            or not isinstance(actions, list)
            or len(actions) != sentence_count
            or (actor in {"timun-mas", "buto-ijo"})
            != (story["environment"] in {"forest", "rice-fields"})
            or any(
                not isinstance(action, str)
                or action not in STORY_ACTIONS.get(actor, set())
                for action in actions
            )
            for actor, actions in story["actors"].items()
        ):
            raise BundleError(
                f"{scene['id']}: each actor needs one action per narration sentence using a "
                "supported actor, action, and environment pairing"
            )
        if style == "cartoon-2.5d" and (
            story["environment"] not in {"forest", "rice-fields"}
            or any(actor not in {"timun-mas", "buto-ijo"} for actor in story["actors"])
        ):
            raise BundleError(
                f"{scene['id']}: story-run-2.5d@1 supports Timun Mas and Buto Ijo in forest or rice-fields"
            )
        shot = {
            "id": f"{scene['id']}-A",
            "template": story_template,
            "words": [0, len(scene["narration"].split())],
            "transition_in": {"type": "cut", "duration_ms": 0},
        }
        if style == "cartoon-2.5d":
            shot["params"] = {
                "environment": story["environment"],
                "actors": story["actors"],
            }
        else:
            shot["environment"] = story["environment"]
            shot["actors"] = story["actors"]
        templates.add(story_template)
        output_scene = {
            "id": scene["id"],
            "narration": scene["narration"],
            "shots": [shot],
        }
        if scene.get("screen_text"):
            output_scene["screen_text"] = scene["screen_text"]
        output_scenes.append(output_scene)
    if len(templates) != 1:
        raise BundleError(
            "a Studio animation bundle must use one template throughout; write every scene as "
            "compose@1 or compose@2"
        )
    if not output_scenes or len(output_scenes) > MAX_STORY_SCENES:
        raise BundleError(f"a story bundle holds 1 to {MAX_STORY_SCENES} scenes")
    document = {
        "schema_version": 6 if style == "full-3d" else 5,
        "title": scenes["title"],
        "language": scenes["language"],
        "width": size[0],
        "height": size[1],
        "fps": 30,
        # The requested renderer is written as asked (plan §27). Both backends draw the story
        # templates this builder writes (story-run@1, story-run-2.5d@1, compose@2), so the builder
        # does not refuse a backend it cannot see: a template the page does not carry is named at
        # render (`render.capability_gap`), and `auto` is resolved by the worker.
        "renderer": renderer or "remotion",
        "scenes": output_scenes,
    }
    if style == "full-3d" and files is not None:
        studio_visuals(root, document, files)
        if (root / BINDINGS_PATH).is_file():
            frozen = bound_images(root)
            for scene, entry in zip(output_scenes, storyboard, strict=True):
                prefer_models(root, scene, entry.get("model_sizes"), files, frozen)
    return document


def task_model_triangles(root: Path) -> int:
    """The face budget Studio set for the render, from ``.studio/task.json``; default otherwise."""
    path = root / ".studio" / "task.json"
    try:
        task = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return DEFAULT_MODEL_TRIANGLES
    value = task.get("model_triangles") if isinstance(task, dict) else None
    if type(value) is int and MIN_MODEL_TRIANGLES <= value <= MAX_MODEL_TRIANGLES:
        return value
    return DEFAULT_MODEL_TRIANGLES


def _write_bundle(
    target: Path, document: dict, files: dict[str, bytes], root: Path | None = None
) -> None:
    limit = task_model_triangles(root) if root is not None else DEFAULT_MODEL_TRIANGLES
    if limit != DEFAULT_MODEL_TRIANGLES:
        document = {**document, "model_triangles": limit}
    files["bundle.json"] = json.dumps(document, ensure_ascii=False, indent=2).encode()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            # waktu tetap, supaya isi yang sama menghasilkan zip dengan checksum yang sama
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, files[name])


def layout(root: Path, handoff_id: str) -> video_manifest.Layout:
    """Letak berkas handoff, di layout lama maupun baru (scripts/video_manifest.py)."""
    try:
        return video_manifest.resolve(root, handoff_id)
    except video_manifest.LayoutError as exc:
        raise BundleError(str(exc)) from None


def handoff(root: Path, handoff_id: str) -> tuple[dict, dict]:
    """Baca scenes.json dan front matter handoff."""
    where = layout(root, handoff_id)
    if where.scene_count != 1:
        raise BundleError(f"{handoff_id}: butuh tepat satu berkas deliverables/*.scenes.json")
    front = front_matter(where.handoff.read_text())
    return json.loads(where.scenes.read_text()), {k: v.strip('"') for k, v in front.items()}


def front_matter(text: str) -> dict[str, str]:
    """Flat front matter fields. A YAML null means the field is absent, not the word "null"."""
    fields = re.findall(r"^([a-z_]+): *(.+?) *$", text.split("---")[1], re.M)
    return {key: value for key, value in fields if value not in ("null", "~")}


def review(root: Path, handoff_id: str, revision: str) -> dict:
    """Catatan QA ringan untuk revisi ini: `- **QA:** PASS` dan storyboard per adegan (DEC-2026-12-10-002).

    Catatan review lama (tabel putaran) tetap dibaca: yang berlaku hasil putaran terakhir, tanpa ambang skor.
    """
    where = layout(root, handoff_id)
    path = where.review(revision)
    if not path.is_file():
        raise BundleError(f"tidak ada catatan QA {path.name}")
    text = path.read_text()
    qa = re.search(r"^- \*\*QA:\*\* (PASS|FAIL)\b", text, re.M)
    rounds = re.findall(r"^\| \d+ \| " + re.escape(revision) + r" \| \d+ \| (PASS|FAIL)", text, re.M)
    decision = re.search(r"\*\*Decision ID:\*\* (\S+)", text)
    date = re.search(r"\*\*Tanggal:\*\* (\d{4}-\d\d-\d\d)", text)
    verdict = qa[1] if qa else rounds[-1] if rounds else None
    if not (verdict == "PASS" and decision and date):
        raise BundleError(f"{path.name}: revisi {revision} belum lolos QA (Decision ID, Tanggal, dan QA: PASS)")
    if qa:
        _storyboard(where, handoff(root, handoff_id)[0])
    return {"decision_id": decision[1], "date": date[1]}


def _storyboard(where: video_manifest.Layout, scenes: dict) -> None:
    """Video baru wajib punya storyboard.md dengan satu baris tabel `| <id adegan> |` per adegan."""
    if where.video_dir is None:
        raise BundleError("QA ringan hanya untuk Video di videos/<video_id>/")
    path = where.video_dir / "storyboard.md"
    text = path.read_text() if path.is_file() else ""
    missing = [s["id"] for s in scenes["scenes"] if not re.search(rf"^\| {re.escape(s['id'])} \|", text, re.M)]
    if missing:
        raise BundleError(f"storyboard.md belum memuat adegan: {', '.join(missing)}")


def clip_files(plan: dict, assets: dict, media_dir: Path | None) -> dict[str, Path]:
    """Klip engines untuk shot rencana: ref yang bukan gambar manifest dan berkas `<id>.mp4` di media-dir.

    Id berkas dari id kandidat engines (`pexels-<16 huruf hash>`), jadi ref `AST-PEXELS-<hash>` menunjuk
    ke `pexels-<hash>.mp4`.
    """
    if media_dir is None:
        return {}
    found = {}
    for _, shot in visual_plan.shots_of(plan):
        ref = shot["asset"].get("ref")
        match = CLIP_REF.fullmatch(ref or "")
        if match and ref not in assets:
            path = media_dir / f"{match[1].lower()}-{match[2].lower()}.mp4"
            if path.is_file():
                found[ref] = path
    return found


def plan_for_bundle(scenes: dict, assets: dict, clips: dict[str, Path] | None = None) -> dict | None:
    """Rencana visual yang semua shot-nya dapat disediakan sebagai gambar, klip, atau template 3D.

    Rencana yang tidak lolos visual_plan.review (aturan, cakupan narasi, aset belum beres) menghentikan
    penyusunan bundel.
    """
    plan = visual_plan.plan_of(scenes)
    if plan is None or visual_plan.validate(plan):
        return None
    three_d = [shot for _, shot in visual_plan.shots_of(plan)
               if ((shot.get("animation_brief") or {}).get("render") or {}).get("mode") == "3d"]
    refs = [shot["asset"].get("ref") for _, shot in visual_plan.shots_of(plan)
            if ((shot.get("animation_brief") or {}).get("render") or {}).get("mode") != "3d"]
    clips = clips or {}
    if not all(
        ref in clips or (ref in assets and Path(assets[ref][0]).suffix.lower() in IMAGE_SUFFIXES)
        for ref in refs
    ):
        if three_d:
            raise BundleError("shot non-3D pada rencana Full 3D butuh gambar atau klip yang sudah resolved")
        return None
    problems = visual_plan.review(scenes)
    if problems:
        raise BundleError(f"rencana visual: {problems[0]}")
    return plan


def validate_scenes(scenes: dict) -> None:
    """Check ``scenes.json`` against schemas/scenes.v1.schema.json and that scene IDs are unique."""
    schema = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "scenes.v1.schema.json").read_text())
    errors = sorted(Draft202012Validator(schema).iter_errors(scenes), key=lambda e: list(e.path))
    if errors:
        first = errors[0]
        where = "/".join(map(str, first.path)) or "<root>"
        raise BundleError(f"scenes.json: {where}: {first.message}")
    ids = [s["id"] for s in scenes["scenes"]]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise BundleError(f"scenes.json: duplicate scene IDs: {', '.join(duplicates)}")


def spoken_lexicon(root: Path, scenes: dict, video: dict | None, family: dict | None) -> list:
    """The pronunciation entries of this Video's language and Family (empty when there are none)."""
    slug = (family or {}).get("family_slug")
    return load_lexicon(root, scenes["language"], slug)


def narration_script(scenes: dict, lexicon: list | None = None) -> bytes:
    """The `narration.script` Video Engines speaks once: language and the narration of each scene, nothing visual.

    The same narration gives the same bytes, so a visual-only revision keeps the script hash and Video Engines
    reuses the audio it already made. Narration is the only content here; colours, layout and captions are not.
    A pronunciation lexicon respells words for the voice only (`scripts/lexicon.py`); no lexicon gives the same bytes as before.
    """
    document = {
        "schema_version": 1,
        "language": scenes["language"],
        "scenes": [{"id": s["id"], "narration": lexicon_apply(s["narration"], lexicon or [])} for s in scenes["scenes"]],
    }
    return json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")


def choose_renderer(document: dict, wanted: str | None) -> None:
    """Tulis renderer pilihan Studio (`studio.render.renderer`) ke bundle.json.

    Tanpa pilihan, bundel tidak berubah (Remotion, seperti sebelumnya). Pilihan eksplisit ditulis
    apa adanya: kedua backend menggambar seluruh fitur produksi, jadi builder tidak menurunkan
    permintaan. `auto` diselesaikan worker dari capability yang benar-benar terpasang, dengan
    backend dan alasannya dicatat sebagai provenance.
    """
    if wanted is None:
        return
    if wanted not in RENDERERS:
        raise BundleError(f"renderer tidak dikenal: {wanted!r}")
    document["renderer"] = wanted


def studio_visuals(
    root: Path, document: dict, files: dict[str, bytes], models_only: bool = False
) -> None:
    """Apply owner selections materialized by Studio during packaging.

    ``models_only`` leaves out the templates that show no registered model: they are drawn shapes.
    """
    config = root / ".studio/scene-visuals.json"
    if not config.is_file():
        return
    selected = json.loads(config.read_bytes())
    if not selected:
        return
    catalog = template_catalog.catalog()
    if not selected.keys() <= {scene["id"] for scene in document["scenes"]}:
        raise BundleError("Studio visual refers to a missing scene")
    for scene in document["scenes"]:
        selection = selected.get(scene["id"])
        if selection is None:
            continue
        if models_only and not selection.get("models"):
            print(f"{scene['id']}: keeps its picture, {selection['template']} shows no model")
            continue
        scene.pop("images", None)
        words = [0, len(scene["narration"].split())]
        shot = {"id": f"studio:{scene['id']}", "words": words,
                "transition_in": {"type": "cut", "duration_ms": 0}}
        template = selection["template"]
        params = selection.get("params", {})
        if template not in catalog or template_catalog.check_params(catalog[template], params):
            raise BundleError(f"Studio visual settings invalid for {template}")
        shot.update(template=template, params=params)
        models = selection.get("models", [])
        count = {"model_showcase@1": 1, "scale_comparison@1": 2}.get(template, 0)
        if len(models) != count:
            raise BundleError(f"Studio visual needs {count} registered models")
        if models:
            shot["models"] = models
        for digest in models:
            if not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise BundleError("Invalid registered model digest")
            name = f"models/{digest}.glb"
            path = root / ".studio" / name
            if not path.is_file() or not 0 < path.stat().st_size <= MAX_MODEL_BYTES:
                raise BundleError("Registered model missing or too large")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise BundleError("Registered model checksum changed")
            files[name] = data
        scene["shots"] = [shot]
        document["schema_version"] = 6


def asset_manifest(root: Path, scenes: dict, video_dir: Path | None) -> Path:
    """The manifest of the pictures this handoff uses.

    ``scenes.json`` names it in ``asset_manifest``; a Studio Video keeps it beside its own assets
    (``videos/<video_id>/assets/ASSET-MANIFEST.md``), so that path is the default when the key is
    absent. A handoff that wires no picture at all cannot be bundled: say so, instead of failing on
    a missing key.
    """
    named = scenes.get("asset_manifest")
    if isinstance(named, str) and named.strip():
        path = root / named
        if not path.is_file():
            raise BundleError(f"asset_manifest: {named} tidak ada")
        return path
    if video_dir is not None:
        beside = video_dir / "assets" / "ASSET-MANIFEST.md"
        if beside.is_file():
            return beside
    raise BundleError(
        "scenes.json tidak menamai asset_manifest dan tidak punya rencana visual (video.visual_plan); "
        "setiap adegan butuh gambar yang terdaftar di manifest"
    )


def build(
    root: Path, handoff_id: str, target: Path, media_dir: Path | None = None, renderer: str | None = None,
    drawings: bool = True, pictures_later: bool = False,
) -> dict:
    scenes, front = handoff(root, handoff_id)
    validate_scenes(scenes)
    passed = review(root, handoff_id, front["revision"])
    where = layout(root, handoff_id)
    try:
        brief = where.deliverable(scenes.get("deliverable_id")).read_text()
    except video_manifest.LayoutError as exc:
        raise BundleError(str(exc)) from None
    files: dict[str, bytes] = {}
    story_document = (
        studio_story_document(root, where.video_dir, scenes, renderer, files) if drawings else None
    )
    if story_document is not None:
        for scene in scenes["scenes"]:
            if f"“{scene['narration']}”" not in brief:
                raise BundleError(f"{scene['id']}: narasi berbeda dari Deliverable Brief")
        try:
            track = music.load(where.video_dir, media_dir)
        except music.MusicError as exc:
            raise BundleError(str(exc)) from None
        if track is not None:
            story_document["music"], files[track[1]] = track[0], track[2]
        casting.cast(root, story_document, files)
        _write_bundle(target, story_document, files, root)
        return _bundle_result(root, scenes, front, passed, where, brief)
    visual = visual_plan.plan_of(scenes)
    assets = {}
    pictured = any(scene.get("assets") for scene in scenes["scenes"])
    if pictured or (drawings and (
            not visual or visual_plan.validate(visual) or not template_only(visual))):
        manifest = asset_manifest(root, scenes, where.video_dir)
        assets = {row[0]: row[1:] for row in ROW.findall(manifest.read_text())}
    used: dict[str, str] = {}
    for scene in scenes["scenes"]:
        if f"“{scene['narration']}”" not in brief:
            raise BundleError(f"{scene['id']}: narasi berbeda dari Deliverable Brief")
        for asset_id in scene.get("assets", []):
            if asset_id not in assets:
                raise BundleError(f"{asset_id} tidak ada di manifest")
            used[asset_id], data = manifest_picture(manifest, assets, asset_id)
            files[used[asset_id]] = data
    clips = clip_files(visual or {"scenes": []}, assets, media_dir)
    plan = plan_for_bundle(scenes, assets, clips)
    if plan is not None:
        used, files = {}, {}  # versi 2 dan 3: hanya gambar dan klip yang dipakai shot
        if len(clips) > MAX_CLIPS:
            raise BundleError(f"{len(clips)} klip; bundel menerima paling banyak {MAX_CLIPS}")
        for ref, path in sorted(clips.items()):
            data = path.read_bytes()
            if len(data) > MAX_CLIP_BYTES:
                raise BundleError(f"{ref}: klip lebih besar dari {MAX_CLIP_BYTES} byte")
            match = CLIP_REF.fullmatch(ref)
            if match is None or not hashlib.sha256(data).hexdigest().startswith(match[2].lower()):
                raise BundleError(f"{ref}: isi klip tidak cocok dengan hash di namanya")
            used[ref] = f"assets/{path.name}"
            files[used[ref]] = data
        for _, shot in visual_plan.shots_of(plan):
            ref = shot["asset"]["ref"]
            render = (shot.get("animation_brief") or {}).get("render") or {}
            if render.get("mode") == "3d" or ref in clips:
                continue
            used[ref], data = manifest_picture(manifest, assets, ref)
            files[used[ref]] = data
    has_three_d = bool(plan and any(
        ((shot.get("animation_brief") or {}).get("render") or {}).get("mode") == "3d"
        for _, shot in visual_plan.shots_of(plan)
    ))
    document = _document_v2(scenes, front, plan, used, set(clips), has_three_d) if plan is not None else {
        "schema_version": 1,
        "handoff_id": handoff_id,
        "revision": front["revision"],
        "title": scenes["title"],
        "language": scenes["language"],
        "width": scenes["width"],
        "height": scenes["height"],
        "fps": scenes["fps"],
        "scenes": [
            {
                "id": s["id"],
                "narration": s["narration"],
                "screen_text": s.get("screen_text", ""),
                "images": [used[a] for a in s.get("assets", [])],
            }
            for s in scenes["scenes"]
        ],
    }
    # Version 1 requires a caption. A single still needs no timing guesses in version 2.
    if plan is None and any(not s["screen_text"].strip() for s in document["scenes"]):
        document["schema_version"] = 2
        for scene in document["scenes"]:
            images = scene.pop("images")
            if not images:
                continue  # named below, unless a registered model fills the scene
            if len(images) != 1:
                raise BundleError(f"{scene['id']}: specify a visual plan for multiple images without captions")
            if not scene["screen_text"].strip():
                del scene["screen_text"]
            scene["shots"] = [{
                "id": scene["id"], "image": images[0], "words": [0, len(scene["narration"].split())],
                "transition_in": {"type": "cut", "duration_ms": 0},
            }]
    models: list = []
    moving: list = []
    maps: list = []
    if not drawings:
        import library_models
        import moving_drawings

        moving = moving_drawings.show(root, scenes, document, files)
        models = library_models.show(root, scenes, document, files, moving)
        import scene_maps

        if where.video_dir is not None:
            maps, map_credits = scene_maps.show(scenes, document, files, where.video_dir / "package" / "maps")
            if where.scenes is not None:
                scene_maps.add_credits(where.scenes, map_credits)
    if plan is None and not pictures_later:
        # A version 1/2 bundle carries its pictures per scene; a scene with neither images nor
        # shots is refused here (the render worker reports render.bundle_invalid after the claim).
        hidden = {entry["scene_id"]: entry["reason"] for entry in models if not entry["shown"]}
        for scene in document["scenes"]:
            if not scene.get("images") and not scene.get("shots"):
                if scene["id"] in hidden:
                    raise BundleError(
                        f"{scene['id']}: no picture, and its 3D model is not shown ({hidden[scene['id']]}); "
                        "add a picture to the scene or replace its model, then retry the package"
                    )
                raise BundleError(
                    f"{scene['id']}: no image or visual plan; register an asset or draw the scene"
                )
    try:
        track = music.load(where.video_dir, media_dir)
    except music.MusicError as exc:
        raise BundleError(str(exc)) from None
    if track is not None:
        if plan is None and document["schema_version"] != 6:
            raise BundleError("music.json ada, tetapi bundel ini tidak memakai rencana visual; musik butuh bundel versi 4")
        document["schema_version"] = 6 if has_three_d or document["schema_version"] == 6 else 4
        document["music"], files[track[1]] = track[0], track[2]
    studio_visuals(root, document, files, models_only=not drawings)
    keep_drawings_still(document, scenes)
    choose_renderer(document, renderer)
    casting.cast(root, document, files)
    _write_bundle(target, document, files, root)
    return {**_bundle_result(root, scenes, front, passed, where, brief), "models": models, "moving": moving, "maps": maps}


def keep_drawings_still(document: dict, scenes: dict) -> None:
    """A picture the session drew as a labelled diagram is shown without a push-in.

    Every path that lists a scene's pictures ends with slow_push, which crops a 1.06 to 1.25 times
    larger view by the end of the shot and carries the labels past the frame edge.
    """
    vector = {s["id"] for s in scenes["scenes"] if visual_choice(s) == "vector"}
    for scene in document["scenes"]:
        if scene["id"] in vector:
            for shot in scene.get("shots", []):
                if "image" in shot and shot.get("motion") == "slow_push":
                    shot["motion"] = "none"


def _bundle_result(
    root: Path,
    scenes: dict,
    front: dict,
    passed: dict,
    where: video_manifest.Layout,
    brief: str,
) -> dict:
    deliverable = front_matter(brief)
    deliverable = {k: v.strip('"') for k, v in deliverable.items()}
    video = where.video
    family = video_manifest.family_of(root, video) if video else None
    return {
        "front": front,
        "scenes": scenes,
        "review": passed,
        "layout": where,
        "video": video,
        "family": family,
        "script": narration_script(scenes, spoken_lexicon(root, scenes, video, family)),
        "deliverable": deliverable,
        "taxonomy": topic_taxonomy(root, deliverable.get("topic_id", "")),
    }


def topic_taxonomy(root: Path, topic_id: str) -> dict:
    """Klasifikasi taxonomy milik Topic (hanya Topic yang menyimpannya; turunannya mewarisi lewat relasi)."""
    for path in (root / "topics").glob(f"{topic_id}-*.md") if topic_id else ():
        return (yaml.safe_load(path.read_text().split("---")[1]) or {}).get("taxonomy") or {}
    return {}


def _document_v2(
    scenes: dict, front: dict, plan: dict, used: dict,
    clips: set[str] | frozenset[str] = frozenset(), three_d: bool = False,
) -> dict:
    """Bundle v2, v3 for clips, v4 for music, or v6 for versioned 3D template shots.
    (docs/architecture/render-bundle di video-engines)."""
    by_id = {s["id"]: s for s in scenes["scenes"]}
    out = []
    for planned in plan["scenes"]:
        source = by_id[planned["id"]]
        scene = {"id": source["id"], "narration": source["narration"]}
        if source.get("screen_text"):
            scene["screen_text"] = source["screen_text"]
        scene["shots"] = []
        for shot in planned["shots"]:
            anchor = shot["timing"]["sync"]["anchor"]
            render = (shot.get("animation_brief") or {}).get("render") or {}
            if render.get("mode") == "3d":
                item = {
                    "id": shot["id"],
                    "words": [anchor["word_from"], anchor["word_to"]],
                    "transition_in": {"type": "cut", "duration_ms": 0},
                    "template": render["template"],
                    "params": render.get("params", {}),
                }
                if item["template"] != "compose@1":
                    item.update(kind=shot["kind"], area=render.get("area", "full"), seed=render.get("seed", 0))
                    if "camera" in render:
                        item["camera"] = render["camera"]
                    if shot.get("screen_text"):
                        item["screen_text"] = shot["screen_text"]
                scene["shots"].append(item)
                continue
            item = {
                "id": shot["id"],
                "kind": shot["kind"],
                ("clip" if shot["asset"]["ref"] in clips else "image"): used[shot["asset"]["ref"]],
                "words": [anchor["word_from"], anchor["word_to"]],
                "transition_in": shot["transition_in"],
                "motion": shot["motion"],
            }
            if shot.get("screen_text"):
                item["screen_text"] = shot["screen_text"]
            scene["shots"].append(item)
        out.append(scene)
    return {
        "schema_version": 6 if three_d else 3 if clips else 2,
        "handoff_id": scenes["handoff_id"],
        "revision": front["revision"],
        "title": scenes["title"],
        "language": scenes["language"],
        "width": scenes["width"],
        "height": scenes["height"],
        "fps": scenes["fps"],
        "scenes": out,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("handoff_id")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--media-dir", type=Path, help="folder klip video engines (di luar Git); memberi bundel versi 3")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    try:
        build(args.root, args.handoff_id, args.out, args.media_dir)
    except (BundleError, OSError, KeyError, StopIteration, ValueError) as exc:
        print(f"gagal: {exc}", file=sys.stderr)
        return 1
    print(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
