"""Show the layered drawings of a Video moving with its narration.

Asset Studio makes the drawing of a choreographed ``vector`` scene in layers and writes beside them
how each layer moves for each beat (``motion.json``). The scene says at which words each beat
happens (``choreography.py``). This module joins the two into one ``compose@2`` shot of verified
pictures. Nothing here draws a shape: every layer is an approved file of the frozen binding.

A scene keeps its still drawing whenever that is not possible. The reason is printed and reported,
and the package goes on.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import build_bundle
import choreography
import library_models
from full_3d import visual_choice

MOTION = "motion.json"
MAX_LAYERS_SHOWN = 60  # of the render worker's images per bundle; the backdrops of models need some
FLAT_HEIGHT = 10.0  # units of a flat frame, in both renderers
DISTANCE, FOV = 12.0, 45.0  # the camera of a layered drawing
STEP = 1.1  # units between two depths
CURVE_KEYS = 17
SWAY = 0.045  # radians the camera sways to each side, so that near and far layers part


def _file(root: Path, key: str, entry: dict[str, Any]) -> bytes:
    data: bytes = (root / build_bundle.ASSET_DIR / key / entry["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ValueError(f"{entry['path']} no longer matches its hash")
    return data


def _drawing(
    root: Path, binding: dict[str, Any], size: tuple[int, int]
) -> tuple[dict[str, Any], list[bytes]] | None:
    """The motion document of a bound drawing and its layers, or None for a still one."""
    key = binding["requirement_key"]
    listed = {e["path"]: e for e in binding.get("files") or [] if isinstance(e, dict)}
    if MOTION not in listed:
        return None
    document = json.loads(_file(root, key, listed[MOTION]))
    if document.get("schema_version") != 1:
        raise ValueError("its motion was written by another version")
    if (document.get("width"), document.get("height")) != size:
        raise ValueError("it was drawn for another frame")
    checked = choreography.check_drawing(
        document, width=size[0], height=size[1], count=len(document["actions"])
    )
    if document.get("bleed") != choreography.BLEED:
        raise ValueError("its layers have other margins")
    layers = [_file(root, key, listed[p]) for p in sorted(listed) if p.startswith("layers/")]
    if len(layers) != len(checked["layers"]):
        raise ValueError("a layer is missing")
    return {**document, **checked}, layers


def _curve(was: list[float], goal: list[float], path: str, ease: str) -> list[dict[str, Any]]:
    """The keys of a quarter of an ellipse: a straight way would cut the corner of an orbit."""
    keys = []
    for n in range(CURVE_KEYS):
        t = n / (CURVE_KEYS - 1)
        # The renderers' own easing (scene-3d.js), over the whole way instead of between two keys.
        k = {"in": t * t, "out": t * (2 - t), "smooth": t * t * (3 - 2 * t)}.get(ease, t)
        early, late = math.sin(k * math.pi / 2), 1 - math.cos(k * math.pi / 2)
        shares = (late, early, k) if path == "y_first" else (early, late, k)
        value = [round(a + (b - a) * s, 4) for a, b, s in zip(was, goal, shares, strict=True)]
        keys.append({"t": t, "value": value})
    return keys


def shot(
    scene: dict[str, Any], drawing: dict[str, Any], digests: list[str], beats: list[dict[str, str]]
) -> dict[str, Any]:
    """The compose@2 shot of one moving drawing, checked by the contract the worker checks."""
    width, height = drawing["width"], drawing["height"]
    farthest = max(layer["depth"] for layer in drawing["layers"])
    seen = 2 * DISTANCE * math.tan(math.radians(FOV / 2)) if farthest else FLAT_HEIGHT
    unit = seen / height
    left, top = choreography.margins(width, height)
    wide, high = width + 2 * left, height + 2 * top
    grow: dict[str, float] = {}

    def place(layer: dict[str, Any], state: dict[str, float]) -> dict[str, Any]:
        """A state of the drawing in the units and axes of the scene (y up, turning left)."""
        k = grow[layer["name"]] * unit
        x = layer["pivot"][0] + state["dx"] - width / 2
        y = height / 2 - layer["pivot"][1] - state["dy"]
        return {
            "position": [round(x * k, 4), round(y * k, 4), -STEP * layer["depth"]],
            "rotation": [0, 0, -state["turn"]],
            "scale": state["scale"],
            "opacity": state["opacity"],
        }

    objects = []
    now: dict[str, dict[str, Any]] = {}
    for number, (layer, digest) in enumerate(zip(drawing["layers"], digests, strict=True)):
        # A far layer is larger, so that it is exactly where it was drawn seen from the camera.
        grow[layer["name"]] = (DISTANCE + STEP * layer["depth"]) / DISTANCE
        now[layer["name"]] = place(layer, layer)
        k = grow[layer["name"]] * unit
        objects.append(
            {
                "id": layer["name"],
                "kind": "sprite",
                "asset": digest,
                "layer": number,
                "size": [round(wide * k, 4), round(high * k, 4)],
                "anchor": [
                    (layer["pivot"][0] + left) / wide, 1 - (layer["pivot"][1] + top) / high
                ],
                **now[layer["name"]],
            }
        )
    order = [choreography.action_of(beat) for beat in beats]
    spans = choreography.windows(scene["narration"], beats)
    named = {layer["name"]: layer for layer in drawing["layers"]}
    # In the order they are spoken, which is the order their states follow each other.
    timed = sorted(
        ((spans[order.index(drawing["actions"][m["beat"] - 1])], m) for m in drawing["motions"]),
        key=lambda item: item[0][0],
    )
    motions = []
    for number, ((start, end), motion) in enumerate(timed):
        # One layer does one thing at a time: a beat that runs into its next one ends there.
        after = [s for (s, _), m in timed[number + 1 :] if m["layer"] == motion["layer"]]
        end = min([end, *(s for s in after if s > start)])
        goal = place(named[motion["layer"]], motion)
        was = now[motion["layer"]]
        swings = 2 * motion["times"] or 1
        for name in ("position", "rotation", "scale", "opacity"):
            if goal[name] == was[name]:
                continue
            keys = [
                {"t": n / swings, "value": goal[name] if n % 2 else was[name]}
                for n in range(swings + 1)
            ]
            ease = motion["ease"]
            if name == "position" and motion["path"] != "straight" and not motion["times"]:
                keys, ease = _curve(was[name], goal[name], motion["path"], ease), "linear"
            motions.append(
                {
                    "type": "keyframes", "target": motion["layer"], "property": name,
                    "keys": keys, "ease": ease, "words": [start, end],
                }
            )
        if not motion["times"]:
            now[motion["layer"]] = goal
    params: dict[str, Any] = {
        "projection": "layered" if farthest else "flat",
        "background": drawing["background"],
        "objects": objects,
        "motions": motions,
    }
    if farthest:
        pose = {"dist": DISTANCE, "height": 0, "target": [0, 0, 0], "fov": FOV}
        params["camera"] = {
            "move": "orbit", "ease": "smooth",
            "from": {**pose, "angle": -SWAY}, "to": {**pose, "angle": SWAY},
        }
    assets = sorted(set(digests))
    params = build_bundle.compose_scene_v2.validate(
        params, projections={"flat", "layered"}, assets=assets
    )
    return {
        "id": f"{scene['id']}-V1", "template": "compose@2",
        "words": [0, len(scene["narration"].split())],
        "transition_in": dict(library_models.CUT), "assets": assets, "params": params,
    }


def show(
    root: Path, scenes: dict[str, Any], document: dict[str, Any], files: dict[str, bytes]
) -> list[dict[str, Any]]:
    """Replace the still of every choreographed ``vector`` scene by the drawing in motion.

    Returns one entry per choreographed scene that is not a model: whether it moves, and if not, why.
    """
    asked = {
        scene["id"]: choreography.readable_beats(scene)
        for scene in scenes["scenes"]
        if visual_choice(scene) != "model" and (scene.get("visual") or {}).get("choreography")
    }
    if not asked:
        return []
    kinds = {scene["id"]: visual_choice(scene) for scene in scenes["scenes"]}
    bindings = []
    if (root / build_bundle.BINDINGS_PATH).is_file():
        bindings = list(build_bundle.bound_images(root).values())
    size = document["width"], document["height"]
    report: list[dict[str, Any]] = []
    shown: set[str] = set()
    moved = False
    for scene in document["scenes"]:
        if scene["id"] not in asked:
            continue
        beats, reason = asked[scene["id"]], "motion.not_made"
        if not beats:
            reason = "motion.choreography_invalid"
        elif kinds[scene["id"]] != "vector":
            reason = "motion.picture_has_no_parts"
        elif size not in library_models.SIZES or document["fps"] != 30:
            reason = "motion.size_unsupported"
        else:
            for binding in bindings:
                if scene["id"] not in (binding.get("scene_ids") or []):
                    continue
                try:
                    found = _drawing(root, binding, size)
                    if found is None:
                        continue
                    drawing, layers = found
                    digests = [hashlib.sha256(data).hexdigest() for data in layers]
                    if len(shown | set(digests)) > MAX_LAYERS_SHOWN:
                        reason = "motion.limit"
                        break
                    scene_shot = shot(scene, drawing, digests, beats)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    print(f"{scene['id']}: keeps its still drawing: {exc}")
                    reason = "motion.unreadable"
                    continue
                scene.pop("images", None)
                scene["shots"] = [scene_shot]
                files.update(
                    {f"assets/{d}.png": data for d, data in zip(digests, layers, strict=True)}
                )
                shown |= set(digests)
                reason, moved = "", True
                print(f"{scene['id']}: {len(layers)} layers move with the narration")
                break
        report.append({"scene_id": scene["id"], "shown": not reason, "reason": reason or None})
        if reason:
            print(f"{scene['id']}: its choreography is not shown ({reason})")
    if moved:
        library_models.to_version_6(document, files)
    return report
