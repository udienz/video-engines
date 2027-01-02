"""Show the registered GLB models of a Video in its scenes.

Studio freezes the approved models a Video needs (``.studio/visual-bindings.json``). Each binding
names the scenes that need it, and those scenes show the model: lit, casting a shadow, in front of
the scene's own picture. This module places the model and the camera, so a session only has to name
the object. Nothing here draws a shape: a scene shows a photo, an AI picture or a registered model.

A scene keeps its picture when its session chose a ``photo``, and whenever its model cannot be
used. The reason is printed and the package goes on. The picture also travels with the model, so
the render worker can still show it (docs/architecture/render-bundle.md).
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
from bisect import bisect_right
from itertools import product
from operator import itemgetter
from pathlib import Path
from typing import Any

import build_bundle
import choreography
from full_3d import studio_style, visual_choice

MAX_MODELS = 12  # the render worker's limits, per bundle
MAX_PICTURES = 24
# About three minutes of speech. A second of 3D takes the worker up to a minute to draw without a
# GPU, and a render that runs out of time would hold the whole Video.
MAX_MODEL_WORDS = 420
MAX_MODEL_SIZE = 20.0
MIN_WORDS = 4  # of one shot, when a scene shows several models
SIZES = ((1080, 1920), (1920, 1080))
CUT = {"type": "cut", "duration_ms": 0}
BACKGROUND = "#1b1e24"
FOV = 32.0
# Where the model may be, as fractions of the frame: below the headline and above the caption
# (``caption_zone.BANDS``).
SAFE = {"portrait": (0.16, 0.75), "landscape": (0.12, 0.81)}
SIDE = 0.9  # of half the frame width
# Slow push-ins, in turn: the shot starts wide and the camera closes in on the model, with a small
# drift to one side for parallax. The model never turns and the angle never sweeps around it, so a
# wide object such as a terrain block keeps its shape on screen. Angle 0 looks at the front of a
# glTF model (+z). The model is sized for the closing end, so the wide start shows it smaller.
MOVES = (
    {"from": {"angle": -0.12, "dist": 28.0, "height": 5.2}, "to": {"angle": 0.08, "dist": 16.4, "height": 3.6}},
    {"from": {"angle": 0.14, "dist": 27.0, "height": 6.0}, "to": {"angle": -0.06, "dist": 16.6, "height": 4.2}},
    {"from": {"angle": -0.2, "dist": 29.0, "height": 4.4}, "to": {"angle": -0.02, "dist": 16.2, "height": 3.0}},
)
FLAT = 0.35  # a model lower than this share of its width is a slab: it is seen from higher up
FLAT_LIFT = 4.0
SAMPLES = 1500  # vertices looked at in one mesh, and in the whole model
POSES = 9  # moments of a model's own clip that must stay inside the frame
Point = tuple[float, float, float]


class ModelError(ValueError):
    pass


def _matrix(node: dict[str, Any]) -> list[list[float]]:
    """The 3x4 local transform of a glTF node."""
    if "matrix" in node:
        m = node["matrix"]
        return [[m[c * 4 + r] for c in range(4)] for r in range(3)]
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    s = node.get("scale", (1, 1, 1))
    t = node.get("translation", (0, 0, 0))
    turn = (
        (1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
        (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
        (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)),
    )
    return [[*(turn[r][c] * s[c] for c in range(3)), t[r]] for r in range(3)]


def _join(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [
        [sum(a[r][k] * b[k][c] for k in range(3)) + (a[r][3] if c == 3 else 0) for c in range(4)]
        for r in range(3)
    ]


def _apply(m: list[list[float]], p: Point) -> Point:
    x, y, z = (sum(m[r][c] * p[c] for c in range(3)) + m[r][3] for r in range(3))
    return x, y, z


def _poses(doc: dict[str, Any], blob: bytes) -> list[dict[int, dict[str, Any]]]:
    """What the model's own clip changes on its nodes at a few moments, from start to end."""
    clip = (doc.get("animations") or [{}])[0]
    tracks = []
    for channel in clip.get("channels") or []:
        sampler, target = clip["samplers"][channel["sampler"]], channel["target"]
        width = {"translation": 3, "scale": 3, "rotation": 4}.get(target["path"])
        times, values = (doc["accessors"][sampler[name]] for name in ("input", "output"))
        plain = all(a["componentType"] == 5126 and "bufferView" in a for a in (times, values))
        if width is None or "node" not in target or not plain:
            continue  # morph targets and packed tracks: the model is framed without them
        cubic = sampler.get("interpolation") == "CUBICSPLINE"
        read = []
        for accessor, size in ((times, 1), (values, width)):
            view = doc["bufferViews"][accessor["bufferView"]]
            start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
            numbers = struct.unpack_from(f"<{accessor['count'] * size}f", blob, start)
            read.append([numbers[n : n + size] for n in range(0, len(numbers), size)])
        keys = read[1][1::3] if cubic else read[1]
        tracks.append((target["node"], target["path"], [t for (t,) in read[0]], keys))
    if not tracks:
        return []
    last = max(times[-1] for _, _, times, _ in tracks)
    poses: list[dict[int, dict[str, Any]]] = []
    for n in range(POSES):
        now = last * n / (POSES - 1)
        pose: dict[int, dict[str, Any]] = {}
        for node, path, times, keys in tracks:
            after = min(bisect_right(times, now), len(times) - 1)
            before = max(0, after - 1)
            gap = times[after] - times[before]
            k = min(1.0, max(0.0, (now - times[before]) / gap)) if gap > 0 else 1.0
            a, b = keys[before], keys[after]
            if path == "rotation" and sum(x * y for x, y in zip(a, b, strict=True)) < 0:
                b = tuple(-x for x in b)
            value = [x + (y - x) * k for x, y in zip(a, b, strict=True)]
            if path == "rotation":
                norm = math.hypot(*value) or 1.0
                value = [x / norm for x in value]
            pose.setdefault(node, {})[path] = value
        poses.append(pose)
    return poses


def outline(data: bytes) -> list[Point]:
    """Points of a GLB the way both renderers show it: centred, its box diagonal one unit long.

    A model with a clip also has the points it reaches while the clip plays: a rod that is pulled
    out of its barrel has to stay in the frame too.
    """
    if data[:4] != b"glTF":
        raise ModelError("the model is not a GLB")
    length = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20 : 20 + length])
    blob = data[28 + length :]
    low, high = [math.inf] * 3, [-math.inf] * 3
    points: list[Point] = []

    def mesh(index: int, world: list[list[float]]) -> None:
        for primitive in doc["meshes"][index]["primitives"]:
            accessor = doc["accessors"][primitive["attributes"]["POSITION"]]
            if accessor["componentType"] != 5126 or accessor["type"] != "VEC3":
                raise ModelError("the model has compressed vertices")
            for corner in product(*zip(accessor["min"], accessor["max"], strict=True)):
                for axis, value in enumerate(_apply(world, corner)):
                    low[axis], high[axis] = min(low[axis], value), max(high[axis], value)
            view = doc["bufferViews"][accessor["bufferView"]]
            start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
            stride = view.get("byteStride") or 12
            for n in range(0, accessor["count"], max(1, accessor["count"] // SAMPLES)):
                points.append(_apply(world, struct.unpack_from("<3f", blob, start + n * stride)))

    def walk(
        index: int, parent: list[list[float]], pose: dict[int, dict[str, Any]] | None = None
    ) -> None:
        node = {**doc["nodes"][index], **(pose or {}).get(index, {})}
        world = _join(parent, _matrix(node))
        if "mesh" in node:
            mesh(node["mesh"], world)
        for child in node.get("children", ()):
            walk(child, world, pose)

    identity = [[1.0, 0, 0, 0], [0, 1.0, 0, 0], [0, 0, 1.0, 0]]
    for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        walk(root, identity)
    span = math.dist(low, high) if points else 0.0
    if not math.isfinite(span) or not span:
        raise ModelError("the model has no visible mesh")
    middle = [(a + b) / 2 for a, b in zip(low, high, strict=True)]
    ends = [pick(points, key=itemgetter(axis)) for axis in range(3) for pick in (min, max)]
    kept = points[:: max(1, len(points) // SAMPLES)] + ends
    for pose in _poses(doc, blob):
        points = []
        for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
            walk(root, identity, pose)
        kept += points[:: max(1, len(points) // (SAMPLES // POSES))]
        kept += [pick(points, key=itemgetter(axis)) for axis in range(3) for pick in (min, max)]
    return [
        ((x - middle[0]) / span, (y - middle[1]) / span, (z - middle[2]) / span)
        for x, y, z in kept
    ]


def _camera(move: dict[str, Any], k: float, drop: float) -> tuple[Point, list[Point]]:
    """The camera at ``k`` (0..1) of a move: where it is, and its right, up and back axes."""
    start, end = move["from"], {**move["from"], **move["to"]}
    angle, dist, height = (start[n] + (end[n] - start[n]) * k for n in ("angle", "dist", "height"))
    away = math.hypot(dist, height)
    back = (math.sin(angle) * dist / away, height / away, math.cos(angle) * dist / away)
    right = (math.cos(angle), 0.0, -math.sin(angle))
    up = (
        back[1] * right[2] - back[2] * right[1],
        back[2] * right[0] - back[0] * right[2],
        back[0] * right[1] - back[1] * right[0],
    )
    return (back[0] * away, back[1] * away + drop, back[2] * away), [right, up, back]


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def frame(points: list[Point], move: dict[str, Any], portrait: bool) -> tuple[float, float]:
    """The largest size that keeps a model in the safe area through the whole move, and the drop.

    ``drop`` lowers the camera and its target together, which lifts the model above the caption.
    """
    aspect = 1080 / 1920 if portrait else 1920 / 1080
    half = math.tan(math.radians(FOV / 2))
    top, bottom = (1 - 2 * f for f in SAFE["portrait" if portrait else "landscape"])
    drop = -(top + bottom) / 2 * half * {**move["from"], **move["to"]}["dist"]
    views = [_camera(move, k / 4, drop) for k in range(5)]

    def fits(size: float) -> bool:
        for eye, (right, up, back) in views:
            for p in points:
                ray = (p[0] * size - eye[0], p[1] * size - eye[1], p[2] * size - eye[2])
                depth = -_dot(ray, back) * half
                if depth <= 0.1 or abs(_dot(ray, right)) > SIDE * depth * aspect:
                    return False
                if not bottom * depth <= _dot(ray, up) <= top * depth:
                    return False
        return True

    low, high = 0.0, MAX_MODEL_SIZE
    for _ in range(12):
        middle = (low + high) / 2
        low, high = (middle, high) if fits(middle) else (low, middle)
    if low < 0.5:
        raise ModelError("the model does not fit the frame")
    return low, drop


def clip_of(data: bytes) -> list[dict[str, Any]] | None:
    """What the model's own clip shows when (``extras.moments``), or None when it has no clip."""
    length = struct.unpack_from("<I", data, 12)[0]
    clips = json.loads(data[20 : 20 + length]).get("animations") or []
    if not clips:
        return None
    extras = clips[0].get("extras")
    moments = extras.get("moments") if isinstance(extras, dict) else None
    return [m for m in moments if isinstance(m, dict)] if isinstance(moments, list) else []


def clip_motions(
    scene: dict[str, Any], words: list[int], moments: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The model's clip played while the narration explains each movement, and still in between.

    A movement with a stretch of its own in the clip plays that stretch once. Any other one plays
    the clip at its own pace for as long as the beat lasts. The pose never jumps: the clip runs on
    to where the next stretch starts before the next beat does.
    """
    beats = choreography.readable_beats(scene)
    spans = choreography.windows(scene["narration"], beats)
    stretches = {m.get("action"): m for m in moments}
    motions: list[dict[str, Any]] = []
    at: float | None = 0.0  # where the clip is, in clip lengths; None once it ran at its own pace
    free = words[0]
    for span, beat in sorted(zip(spans, beats, strict=True), key=lambda item: item[0]):
        start, end = max(span[0], free), min(span[1], words[1])
        if start >= end:
            continue
        play: dict[str, Any] = {"type": "clip", "target": "model", "words": [start, end]}
        stretch = stretches.get(choreography.action_of(beat))
        if stretch is not None and not stretch["repeats"] and at is not None:
            begin = math.floor(at) + stretch["start"]
            begin += begin < at - 0.05
            if motions and begin > at + 0.05 and start > free:
                motions.append(
                    {"type": "clip", "target": "model", "from": at, "to": begin,
                     "words": [free, start], "ease": "smooth"}
                )
            elif motions:
                begin = at
            finish = math.floor(at) + stretch["end"]
            finish += finish <= begin
            play |= {"from": begin, "to": finish, "ease": "smooth"}
            at = finish
        else:
            at = None
        motions.append(play)
        free = end
    return motions


def task_spin_rpm(root: Path) -> float:
    """The default turns per minute of a still model, from the task the server wrote."""
    task = root / ".studio" / "task.json"
    if not task.is_file():
        return choreography.RPM_DEFAULT
    try:
        value = json.loads(task.read_text()).get("spin_rpm", choreography.RPM_DEFAULT)
    except (OSError, ValueError, AttributeError):
        return choreography.RPM_DEFAULT
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not choreography.RPM_MIN <= value <= choreography.RPM_MAX
    ):
        return choreography.RPM_DEFAULT
    return float(value)


def spin_axis(points: list[Point]) -> str:
    """The axis a still model turns about: its thinnest axis when it is clearly a disc or ring,
    otherwise upright."""
    spans = [max(p[a] for p in points) - min(p[a] for p in points) for a in range(3)]
    order = sorted(range(3), key=lambda a: spans[a])
    thinnest, next_one = order[0], order[1]
    return "xyz"[thinnest] if spans[thinnest] <= 0.5 * spans[next_one] else "y"


def _swept(points: list[Point], axis: str, steps: int = 8) -> list[Point]:
    """The points a model covers while it turns a full circle about ``axis``."""
    i, j = {"x": (1, 2), "y": (0, 2), "z": (0, 1)}[axis]
    out: list[Point] = []
    for step in range(steps):
        angle = 2 * math.pi * step / steps
        cos, sin = math.cos(angle), math.sin(angle)
        for p in points:
            a, b = p[i] * cos - p[j] * sin, p[i] * sin + p[j] * cos
            q = [p[0], p[1], p[2]]
            q[i], q[j] = a, b
            out.append((q[0], q[1], q[2]))
    return out


def spin_motions(
    scene: dict[str, Any], words: list[int], axis: str, rpm_default: float
) -> list[dict[str, Any]]:
    """Rigid rotation of a still model during each beat, bounded by the words of the beat.

    A still model has no clip to play: what moves is the whole object, about one axis. Every beat
    must ask for a rotation; a beat that asks for something else is not made up here.
    """
    beats = choreography.readable_beats(scene)
    if not beats or not all(choreography.is_rotation(beat["action"]) for beat in beats):
        return []
    spans = choreography.windows(scene["narration"], beats)
    motions: list[dict[str, Any]] = []
    for span, beat in sorted(zip(spans, beats, strict=True), key=lambda item: item[0]):
        start, end = max(span[0], words[0]), min(span[1], words[1])
        if start >= end:
            continue
        rate = float(beat.get("rpm", rpm_default))
        motions.append(
            {
                "type": "spin", "target": "model", "axis": axis,
                "turns_per_s": rate / 60, "words": [start, end],
            }
        )  # fmt: skip
    return motions


def _is_flat(points: list[Point]) -> bool:
    """Whether the model is a slab, such as a block of terrain: much wider than it is tall."""
    height = max(p[1] for p in points) - min(p[1] for p in points)
    width = max(max(p[a] for p in points) - min(p[a] for p in points) for a in (0, 2))
    return height < FLAT * width


def model_shot(
    name: str, words: list[int], digest: str, points: list[Point], picture: str | None,
    index: int, portrait: bool, motions: list[dict[str, Any]] | None = None,
    spin: str | None = None,
) -> dict[str, Any]:
    """One compose@2 shot of one model, checked by the contract the render worker checks.

    ``spin`` is the axis a still model turns about: the camera is then fixed, and the model is
    framed at every angle it reaches while turning. A flat model with an x axis is seen face-on,
    the way a wheel is seen from its axle side.
    """
    move = MOVES[index % len(MOVES)]
    if spin:
        points = _swept(points, spin)
    if _is_flat(points):
        # A slab seen from a low angle shows only its edge; look down on it instead.
        move = {end: {**pose, "height": pose["height"] + FLAT_LIFT} for end, pose in move.items()}
    if spin:
        # The model turns and the view holds still, so its shapes stay readable on screen.
        pose = {**move["to"]}
        if spin == "x":
            # From the front, a ring turning about x is edge-on and its turn would not show.
            pose["angle"] += math.pi / 2
        move = {"from": pose, "to": pose}
    size, drop = frame(points, move, portrait)
    size = round(size - 0.005, 2)
    target = [0, round(drop, 3), 0]
    stage: dict[str, Any] = {"floor": round(min(p[1] for p in points) * size, 3)}
    if picture:
        stage["picture"] = picture
    camera: dict[str, Any]
    if spin:
        eye, _ = _camera(move, 0.0, drop)
        camera = {
            "move": "static", "ease": "linear",
            "from": {"pos": [round(v, 3) for v in eye], "target": target, "fov": FOV},
        }
    else:
        camera = {
            "move": "orbit", "ease": "linear",
            "from": {**move["from"], "target": target, "fov": FOV},
            "to": {**move["to"], "target": target},
        }
    params = {
        "projection": "perspective",
        "background": BACKGROUND,
        "stage": stage,
        "camera": camera,
        "objects": [{"id": "model", "kind": "model", "model": digest, "size": size}],
        "motions": motions or [],
    }
    assets = [picture] if picture else []
    build_bundle.compose_scene_v2.validate(
        params, projections={"perspective"}, sentence_count=1, assets=assets, models=[digest]
    )
    return {
        "id": name, "template": "compose@2", "words": words, "transition_in": dict(CUT),
        "assets": assets, "models": [digest], "params": params,
    }


def wanted(root: Path, scenes: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """The frozen GLB bindings of every scene that shows a model, by scene id."""
    if not (root / build_bundle.BINDINGS_PATH).is_file():
        return {}
    task = root / ".studio" / "task.json"
    if task.is_file() and studio_style(json.loads(task.read_text())).startswith("cartoon-2"):
        return {}
    bindings = build_bundle.bound_images(root).values()
    found = {}
    for scene in scenes:
        models = [
            b for b in bindings
            if b.get("format") == "glb" and scene["id"] in (b.get("scene_ids") or [])
        ]
        # A scene that shows the Jolteon still of its model has it as its picture.
        still = any(ref.startswith("AST-ENGINE-") for ref in scene.get("assets") or [])
        if models and not still and visual_choice(scene) not in ("photo", "vector"):
            found[scene["id"]] = models
    return found


def _picture_shots(scene: dict[str, Any]) -> list[dict[str, Any]]:
    """The shots of a scene that lists its pictures, as version 6 writes them."""
    words = len(scene["narration"].split())
    images = scene.pop("images")
    return [
        {
            "id": f"{scene['id']}-{n + 1}", "image": image, "motion": "slow_push",
            "words": [words * n // len(images), words * (n + 1) // len(images)],
            "transition_in": dict(CUT),
        }
        for n, image in enumerate(images)
    ]


def _scene(
    scene_id: str, reason: str | None = None, keys: list[str] | None = None
) -> dict[str, Any]:
    entry: dict[str, Any] = {"scene_id": scene_id, "shown": reason is None, "reason": reason}
    # Name the bindings actually shown, so Studio can tell two needs in one scene apart.
    if keys:
        entry["requirement_keys"] = list(dict.fromkeys(keys))[:16]
    return entry


def show(
    root: Path, scenes: dict[str, Any], document: dict[str, Any], files: dict[str, bytes],
    moving: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Replace the picture of every scene that needs a registered model by that model.

    Returns one entry per scene that has a model: whether it is shown, and if not, why. ``moving``
    gets one entry per choreographed scene: whether the parts of its model move as it asks.
    """
    asked = {
        s["id"]: s for s in scenes["scenes"]
        if visual_choice(s) == "model" and (s.get("visual") or {}).get("choreography")
    }
    moves: dict[str, str] = dict.fromkeys(asked, "motion.not_made")
    chosen = wanted(root, scenes["scenes"])
    if not chosen:
        _report(moves, moving)
        return []
    size = document["width"], document["height"]
    if size not in SIZES or document["fps"] != 30:
        print(f"models: {size[0]}x{size[1]} at {document['fps']} fps shows pictures only")
        _report(moves, moving)
        return [_scene(scene_id, "models.size_unsupported") for scene_id in chosen]
    report: list[dict[str, Any]] = []
    outlines: dict[str, list[Point]] = {}
    pictures: list[str] = []
    rpm = task_spin_rpm(root)
    shown = spoken = 0
    for scene in document["scenes"]:
        shots: list[dict[str, Any]] = []
        total = len(scene["narration"].split())
        if scene["id"] in chosen and spoken + total > MAX_MODEL_WORDS:
            print(f"{scene['id']}: keeps its picture, the video already shows its share of 3D")
            report.append(_scene(scene["id"], "models.share_reached"))
            continue
        bindings = chosen.get(scene["id"], [])[: max(1, total // MIN_WORDS)]
        usable: list[tuple[str, str, str, bytes]] = []
        refused = "models.unreadable"
        for binding in bindings:
            key = binding["requirement_key"]
            try:
                digest, name, data = build_bundle.bound_model(root, key, binding)
                if digest not in outlines:
                    if len(outlines) >= MAX_MODELS:
                        refused = "models.limit"
                        raise ModelError(f"a video shows at most {MAX_MODELS} models")
                    outlines[digest] = outline(data)
                usable.append((key, digest, name, data))
            except (build_bundle.BundleError, ValueError, KeyError, IndexError, TypeError, struct.error) as exc:
                print(f"{scene['id']}: keeps its picture, model {key} not shown: {exc}")
        if usable:
            picture = _backdrop(scene, files, pictures)
        try:
            for n, (_, digest, _, data) in enumerate(usable):
                words = [total * n // len(usable), total * (n + 1) // len(usable)]
                motions = []
                spin: str | None = None
                if scene["id"] in asked:
                    if (moments := clip_of(data)) is not None:
                        motions = clip_motions(asked[scene["id"]], words, moments)
                    else:
                        axis = spin_axis(outlines[digest])
                        motions = spin_motions(asked[scene["id"]], words, axis, rpm)
                        spin = axis if motions else None
                    if motions:
                        moves[scene["id"]] = ""
                shots.append(model_shot(
                    f"{scene['id']}-M{n + 1}", words, digest, outlines[digest], picture,
                    shown + n, size[0] < size[1], motions, spin,
                ))
        except ValueError as exc:
            print(f"{scene['id']}: keeps its picture: {exc}")
            report.append(_scene(scene["id"], "models.does_not_fit"))
            continue
        if not shots:
            if scene["id"] in chosen:
                report.append(_scene(scene["id"], refused))
            continue
        report.append(_scene(scene["id"], keys=[key for key, _, _, _ in usable]))
        shown += len(shots)
        spoken += total
        scene.pop("images", None)
        scene["shots"] = shots
        files.update({name: data for _, _, name, data in usable})
        print(f"{scene['id']}: shows {len(shots)} registered model(s)")
    _report(moves, moving)
    if shown:
        to_version_6(document, files)
    return report


def _report(moves: dict[str, str], moving: list[dict[str, Any]] | None) -> None:
    for scene_id, reason in moves.items():
        if reason:
            print(f"{scene_id}: its choreography is not shown ({reason})")
        if moving is not None:
            moving.append({"scene_id": scene_id, "shown": not reason, "reason": reason or None})


def to_version_6(document: dict[str, Any], files: dict[str, bytes]) -> None:
    """Write every other scene as version 6 writes it, and leave out the files nothing names."""
    for scene in document["scenes"]:
        if "images" in scene:
            scene["shots"] = _picture_shots(scene)
        for shot in scene.get("shots", []):  # the bundle builder refuses a scene with none
            if "image" in shot:
                shot.setdefault("motion", "slow_push")
        if not str(scene.get("screen_text") or "").strip():
            scene.pop("screen_text", None)
    document["schema_version"] = 6
    shots = [shot for scene in document["scenes"] for shot in scene.get("shots", [])]
    used = {shot.get("image") for shot in shots}
    kept = {f"assets/{digest}" for shot in shots for digest in shot.get("assets", [])}
    for name in [n for n in files if n.startswith("assets/")]:
        still = Path(name).suffix.lower() in build_bundle.IMAGE_SUFFIXES
        if still and name not in used and str(Path(name).with_suffix("")) not in kept:
            del files[name]


def _backdrop(scene: dict[str, Any], files: dict[str, bytes], pictures: list[str]) -> str | None:
    """The digest of the scene's picture, carried by its content address for the stage."""
    names = scene.get("images") or [s["image"] for s in scene.get("shots", []) if "image" in s]
    name = next((n for n in names if Path(n).suffix.lower() in (".png", ".jpg")), None)
    if name is None:
        return None
    digest = hashlib.sha256(files[name]).hexdigest()
    if digest not in pictures:
        if len(pictures) >= MAX_PICTURES:
            return pictures[-1]
        pictures.append(digest)
        files[f"assets/{digest}{Path(name).suffix.lower()}"] = files[name]
    return digest
