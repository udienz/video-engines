#!/usr/bin/env python3
"""Name the drawn objects that the caption will cover.

    python3 scripts/caption_zone.py videos/<video_id>

A drawing fills the whole frame and the renderer paints the caption on top of it. This reads
``storyboard.json``, places every object of a ``flat`` or ``layered`` drawing on the frame, at rest
and at each key of its motion, and prints the ones that enter the caption band. Shapes wider than
most of the frame are scenery and may pass behind the caption. ``perspective`` drawings and an
authored ``layered`` camera are named as not checked. It also prints the labels that the left or right
edge of the frame cuts, in every projection, and in a ``perspective`` drawing also the arrows, lines and
rods that leave the frame and the labels and arrows that a sphere or box hides. It also names labels
written over each other and the labels a line or arrow runs through, and in a flat or layered
drawing those a polygon covers.

The labels are checked along the whole shot, with its motions and camera: also those a shape touches
halfway, those smaller than the caption, and those the ground cuts. It names arrows that touch
nothing, and objects whose ``scale`` keys replace their own ``scale``. It names the subjects a scene
draws as plain shapes although another scene shows them as a library model.

It reports and always exits 0: a covered object never fails the task.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path
from typing import Any

# The caption box of both renderers (workers/render/remotion/src/index.tsx and
# workers/render/hyperframes/template.html), as fractions of the frame height, two lines tall.
BANDS = {"portrait": (0.78, 0.85), "landscape": (0.84, 0.95)}
# The caption font of both renderers, as a fraction of the frame height.
CAPTION_FONT = {"portrait": 46 / 1920, "landscape": 0.043}
SCENERY = 0.6  # of the frame width
STEPS = 12  # moments of a shot that are looked at, besides its start
STROKES = ("arrow", "line", "rod")
SOLID = ("box", "rect", "plane", "circle", "ellipse", "polygon", "sphere")
Box = tuple[float, float, float, float]
FINDINGS = {
    "over": ("label bertumpuk", "Beri jarak vertikal"),
    "struck": ("label dilintasi garis atau bentuk", "Pindahkan salah satunya"),
    "touched": (
        "label tersentuh tepi bentuk",
        "Beri jarak, atau taruh seluruh label di dalam bentuk",
    ),
    "small": ("label lebih kecil dari caption", "Perbesar font_size atau ringkas teksnya"),
    "above": ("label terpotong tepi atas", "Turunkan label atau jauhkan kamera"),
    "captioned": (
        "label tertimpa caption",
        "Naikkan label di atas pita caption, atau jauhkan kamera atau kurangi zoom",
    ),
    "sunk": ("label tenggelam di tanah", "Naikkan y sampai seluruh huruf di atas y = 0"),
    "floating": (
        "panah tidak menyentuh objek",
        "Tempelkan ujungnya pada sasaran; biarkan bila memang aliran bebas seperti angin",
    ),
    "rescaled": (
        "kunci scale menggantikan scale objek",
        "Akhiri di scale objek itu sendiri supaya tidak membesar keluar bentuknya",
    ),
}


def outline(obj: dict[str, Any]) -> list[tuple[float, ...]]:
    """Corner points of one object around its own origin."""
    kind = obj["kind"]
    if kind in ("line", "arrow", "rod"):
        return [tuple(p) for p in (obj["from"], obj["to"])]
    if kind == "polygon":
        return [(p[0], p[1]) for p in obj["points"]]
    if kind == "label":  # about the glyph widths of the renderer's font
        em = sum(
            0.68 if c.isupper() else 0.64 if c.isdigit() else 0.58 if c.isalpha() else 0.36
            for c in obj["text"]
        )
        w, h = em * obj["font_size"] * 0.75, obj["font_size"] * 0.75
    elif kind in ("box", "rect", "plane"):
        w, h = obj["size"][:2]
    elif kind == "figure":
        w, h = obj["height"], obj["height"]
        return [(-w / 2, 0), (w / 2, 0), (-w / 2, h), (w / 2, h)]
    elif kind == "sprite":
        w, h = obj["size"]
    elif kind == "character":
        return [(0, 0)]
    else:
        radius = obj.get("radius", max(obj.get("radius_top", 0), obj.get("radius_bottom", 0)))
        rx, ry = radius if isinstance(radius, list) else (radius, radius)
        w, h = 2 * rx, max(2 * ry, obj.get("height", 0))
    return [(x * w / 2, y * h / 2) for x in (-1, 1) for y in (-1, 1)]


def places(scene: dict[str, Any], name: str) -> list[list[float]]:
    """Where the object's own origin rests: its position, and each key or path point it moves to."""
    objects = {o["id"]: o for o in scene["objects"]}
    out = [objects[name].get("position", [0, 0, 0])]
    for motion in scene.get("motions", []):
        if motion["target"] != name:
            continue
        if motion["type"] == "keyframes" and motion.get("property") == "position":
            out += [key["value"] for key in motion["keys"]]
        elif motion["type"] == "path":
            out += motion["points"]
    return out


def world(scene: dict[str, Any], obj: dict[str, Any], place: list[float]) -> list[list[float]]:
    """The outline in world units, through the resting transforms of the object and its parents."""
    objects = {o["id"]: o for o in scene["objects"]}
    points = [[p[0], p[1], p[2] if len(p) > 2 else 0.0] for p in outline(obj)]
    node: dict[str, Any] | None = obj
    while node:
        turn = math.radians(node.get("rotation", [0, 0, 0])[2])
        scale, at = node.get("scale", 1), place if node is obj else node.get("position", [0, 0, 0])
        points = [
            [
                at[0] + scale * (x * math.cos(turn) - y * math.sin(turn)),
                at[1] + scale * (x * math.sin(turn) + y * math.cos(turn)),
                at[2] + scale * z,
            ]
            for x, y, z in points
        ]
        node = objects.get(node.get("parent", ""))
    return points


def views(scene: dict[str, Any]) -> list[tuple[float, float, float]] | None:
    """Camera centre and zoom at the start and end of the shot, or None when it is not modelled."""
    camera = scene.get("camera") or {}
    if scene["projection"] == "layered":
        return None if camera else [(0, 0, 1)]
    if scene["projection"] != "flat":
        return None
    start = camera.get("from") or {}
    end = start if camera.get("move", "static") == "static" else camera.get("to") or start
    first = (*start.get("center", (0, 0)), start.get("zoom", 1))
    last = (*end.get("center", first[:2]), end.get("zoom", first[2]))
    return [first, last]


def on_frame(
    points: list[list[float]], view: tuple[float, float, float], layered: bool, aspect: float
) -> Box:
    """Left, top, right, bottom as fractions of the frame, measured from its top left corner."""
    cx, cy, zoom = view
    xs, ys = [], []
    for x, y, z in points:
        # A layered scene is seen from z = 12 with a 45 degree lens; flat shows ten units.
        half = max(0.1, 12 - z) * math.tan(math.radians(22.5)) if layered else 5 / zoom
        xs.append(0.5 + (x - cx) / (2 * half * aspect))
        ys.append(0.5 - (y - cy) / (2 * half))
    return min(xs), min(ys), max(xs), max(ys)


def covered(scene: dict[str, Any], width: int, height: int) -> list[str] | None:
    """IDs of the objects inside the caption band, or None when the camera is not modelled."""
    cameras = views(scene)
    if cameras is None:
        return None
    top, bottom = BANDS["landscape" if width > height else "portrait"]
    layered, names = scene["projection"] == "layered", []
    for obj in scene["objects"]:
        for place in places(scene, obj["id"]):
            boxes = [
                on_frame(world(scene, obj, place), v, layered, width / height) for v in cameras
            ]
            if any(
                box[1] < bottom and box[3] > top and box[0] < 0.94 and box[2] > 0.06
                and not (obj["kind"] in SOLID and box[2] - box[0] >= SCENERY)
                for box in boxes
            ):  # fmt: skip
                names.append(obj["id"])
                break
    return names


def depth_box(
    points: list[list[float]], camera: dict[str, Any], aspect: float
) -> tuple[float, float]:
    """Left and right of a label facing a perspective camera, as fractions of the frame width."""
    pos, target = camera["pos"], camera["target"]
    forward = [t - p for p, t in zip(pos, target, strict=True)]
    length = math.hypot(*forward)
    forward = [v / length for v in forward]
    flat = math.hypot(forward[0], forward[2]) or 1
    right = (-forward[2] / flat, 0, forward[0] / flat)
    centre = [sum(axis) / len(points) for axis in zip(*points, strict=True)]
    rel = [c - p for c, p in zip(centre, pos, strict=True)]
    depth = max(0.1, sum(a * b for a, b in zip(rel, forward, strict=True)))
    half = depth * math.tan(math.radians(camera.get("fov", 45) / 2)) * aspect
    x = 0.5 + sum(a * b for a, b in zip(rel, right, strict=True)) / (2 * half)
    wide = (max(p[0] for p in points) - min(p[0] for p in points)) / (4 * half)
    return x - wide, x + wide


def label_box(points: list[list[float]], camera: dict[str, Any], aspect: float) -> Box:
    """A label facing a perspective camera, as fractions of the frame from its top left corner."""
    pos = camera["pos"]
    forward = [t - p for p, t in zip(pos, camera["target"], strict=True)]
    length = math.hypot(*forward)
    fx, fy, fz = (v / length for v in forward)
    flat = math.hypot(fx, fz) or 1
    right = (-fz / flat, 0.0, fx / flat)
    up = (-right[2] * fy, right[2] * fx - right[0] * fz, right[0] * fy)
    rel = [
        sum(axis) / len(points) - p for axis, p in zip(zip(*points, strict=True), pos, strict=True)
    ]
    depth = max(0.1, rel[0] * fx + rel[1] * fy + rel[2] * fz)
    half = depth * math.tan(math.radians(camera.get("fov", 45) / 2))
    x = 0.5 + sum(a * b for a, b in zip(rel, right, strict=True)) / (2 * half * aspect)
    y = 0.5 - sum(a * b for a, b in zip(rel, up, strict=True)) / (2 * half)
    wide = (max(p[0] for p in points) - min(p[0] for p in points)) / (4 * half * aspect)
    tall = (max(p[1] for p in points) - min(p[1] for p in points)) / (4 * half)
    return x - wide, y - tall, x + wide, y + tall


def stacked(scene: dict[str, Any], width: int, height: int) -> list[str]:
    """Pairs of labels that are written over each other where they rest."""
    aspect = width / height
    if scene["projection"] == "perspective":
        stops: list[Any] = camera_ends(scene)
    else:
        stops = views(scene) or []
    labels = [o for o in scene["objects"] if o["kind"] == "label" and o.get("opacity", 1) > 0]
    names = []
    for stop in stops:
        boxes = []
        for obj in labels:
            points = world(scene, obj, obj.get("position", [0, 0, 0]))
            if scene["projection"] == "perspective":
                boxes.append(label_box(points, stop, aspect))
            else:
                boxes.append(on_frame(points, stop, scene["projection"] == "layered", aspect))
        for i, a in enumerate(boxes):
            for j in range(i + 1, len(boxes)):
                b = boxes[j]
                over = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(
                    0, min(a[3], b[3]) - max(a[1], b[1])
                )
                smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
                pair = f"{labels[i]['id']} + {labels[j]['id']}"
                if over > 0.2 * smaller and pair not in names:
                    names.append(pair)
    return names


def inside(point: tuple[float, float], corners: list[tuple[float, float]]) -> bool:
    """Whether the point lies inside the polygon (even-odd rule)."""
    x, y, odd = *point, False
    for (ax, ay), (bx, by) in zip(corners, corners[1:] + corners[:1], strict=True):
        if (ay > y) != (by > y) and x < ax + (bx - ax) * (y - ay) / (by - ay):
            odd = not odd
    return odd


def crossed(scene: dict[str, Any], width: int, height: int) -> list[str]:
    """Labels that a line, arrow, rod or, in a flat or layered drawing, a polygon on top runs through."""
    aspect = width / height
    perspective = scene["projection"] == "perspective"
    stops: list[Any] = camera_ends(scene) if perspective else [None]

    def corners(obj: dict[str, Any]) -> list[list[float]]:
        return world(scene, obj, obj.get("position", [0, 0, 0]))

    def box(points: list[list[float]], stop: Any) -> Box:
        if perspective:
            return label_box(points, stop, aspect)
        xs, ys, _ = zip(*points, strict=True)
        return min(xs), min(ys), max(xs), max(ys)

    drawn = [o for o in scene["objects"] if o.get("opacity", 1) > 0]
    names = []
    for index, label in enumerate(drawn):
        if label["kind"] != "label":
            continue
        for stop in stops:
            left, low, right, high = box(corners(label), stop)
            # The middle of the estimated box, so a line that only touches its edge is not named.
            inner = [
                (
                    left + (right - left) * (0.1 + 0.8 * i / 12),
                    low + (high - low) * (0.25 + 0.25 * j),
                )
                for i in range(13)
                for j in range(3)
            ]
            x0, y0, x1, y1 = *inner[0], *inner[-1]
            for other, obj in enumerate(drawn):
                if obj["kind"] in STROKES:
                    a, b = (box([p], stop)[:2] for p in corners(obj))
                    steps = [
                        (a[0] + (b[0] - a[0]) * k / 200, a[1] + (b[1] - a[1]) * k / 200)
                        for k in range(201)
                    ]
                    hit = any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in steps)
                elif (
                    not perspective
                    and obj["kind"] == "polygon"
                    and (corners(obj)[0][2], other) > (corners(label)[0][2], index)
                ):
                    shape = [(p[0], p[1]) for p in corners(obj)]
                    hit = any(inside(point, shape) for point in inner)
                else:
                    continue
                pair = f"{label['id']} + {obj['id']}"
                if hit and pair not in names:
                    names.append(pair)
    return names


def cut_off(scene: dict[str, Any], width: int, height: int) -> list[str]:
    """IDs of the labels, and in perspective the strokes, that leave the frame sideways."""
    aspect, names = width / height, []
    for obj in scene["objects"]:
        perspective = scene["projection"] == "perspective"
        if obj["kind"] != "label" and not (perspective and obj["kind"] in STROKES):
            continue
        for place in places(scene, obj["id"]):
            points = world(scene, obj, place)
            if scene["projection"] == "perspective":
                stops = camera_ends(scene)
                parts = [points] if obj["kind"] == "label" else [[point] for point in points]
                sides = [depth_box(part, stop, aspect) for part in parts for stop in stops]
            else:
                layered = scene["projection"] == "layered"
                sides = [on_frame(points, v, layered, aspect)[::2] for v in views(scene) or []]
            if any(left < 0 or right > 1 for left, right in sides):
                names.append(obj["id"])
                break
    return names


def blocks(
    eye: list[float], point: list[float], centre: list[float], half: list[float], ball: bool
) -> bool:
    """Whether a sphere or an axis aligned box stands between the camera and the point."""
    ray = [b - a for a, b in zip(eye, point, strict=True)]
    offset = [a - c for a, c in zip(eye, centre, strict=True)]
    if ball:
        a = sum(v * v for v in ray)
        b = 2 * sum(u * v for u, v in zip(offset, ray, strict=True))
        root = b * b - 4 * a * (sum(v * v for v in offset) - half[0] ** 2)
        return root > 0 and 0 < (-b - math.sqrt(root)) / (2 * a) < 0.98
    near, far = 0.0, 0.98
    for o, d, h in zip(offset, ray, half, strict=True):
        if abs(d) < 1e-9:
            if abs(o) > h:
                return False
            continue
        low, high = sorted(((-h - o) / d, (h - o) / d))
        near, far = max(near, low), min(far, high)
    return near < far


def hidden(scene: dict[str, Any]) -> list[str]:
    """IDs of the labels and strokes of a perspective drawing that are mostly behind a sphere or box."""
    if scene["projection"] != "perspective":
        return []
    solids, names = [], []
    for obj in scene["objects"]:
        if obj["kind"] in ("sphere", "box") and obj.get("opacity", 1) >= 0.5:
            points = world(scene, obj, obj.get("position", [0, 0, 0]))
            centre = [sum(axis) / len(points) for axis in zip(*points, strict=True)]
            half = [(max(axis) - min(axis)) / 2 for axis in zip(*points, strict=True)]
            if obj["kind"] == "box":
                half[2] = obj["size"][2] * obj.get("scale", 1) / 2
            solids.append((centre, half, obj["kind"] == "sphere"))
    for obj in scene["objects"]:
        if obj["kind"] != "label" and obj["kind"] not in STROKES:
            continue
        for place in places(scene, obj["id"]):
            points = world(scene, obj, place)
            ends = [min(points), max(points)] if obj["kind"] == "label" else points
            samples = [[a + (b - a) * i / 4 for a, b in zip(*ends, strict=True)] for i in range(5)]
            if any(
                sum(any(blocks(camera["pos"], p, *solid) for solid in solids) for p in samples) >= 3
                for camera in camera_ends(scene)
            ):
                names.append(obj["id"])
                break
    return names


def turned(point: list[float], angles: list[float]) -> list[float]:
    """The point after the renderer's XYZ Euler rotation, in degrees."""
    x, y, z = point
    a, b, c = (math.radians(v) for v in angles)
    x, y = x * math.cos(c) - y * math.sin(c), x * math.sin(c) + y * math.cos(c)
    x, z = x * math.cos(b) + z * math.sin(b), z * math.cos(b) - x * math.sin(b)
    y, z = y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a)
    return [x, y, z]


def eased(t: float, ease: str) -> float:
    return {"smooth": t * t * (3 - 2 * t), "in": t * t, "out": 1 - (1 - t) ** 2}.get(ease, t)


def blend(a: Any, b: Any, t: float) -> Any:
    if isinstance(a, list):
        return [x + (y - x) * t for x, y in zip(a, b, strict=True)]
    return a + (b - a) * t


def camera_at(scene: dict[str, Any], t: float) -> dict[str, Any] | None:
    """The authored camera at one moment, as a static one (``poseAt`` of the renderers)."""
    camera = scene.get("camera")
    if not camera or "from" not in camera:
        return camera
    start, move = camera["from"], camera.get("move", "static")
    end = start if move == "static" else camera.get("to") or start
    k = eased(t, camera.get("ease", "smooth"))

    def value(key: str, default: Any) -> Any:
        first = start.get(key, default)
        return blend(first, end.get(key, first), k)

    if scene["projection"] == "flat":
        return {"from": {"center": value("center", [0, 0]), "zoom": value("zoom", 1)}}
    target = value("target", [0, 0, 0])
    if move == "orbit":
        angle, dist, height = value("angle", 0), value("dist", 8), value("height", 1)
        x, y, z = target
        pos = [x + math.sin(angle) * dist, y + height, z + math.cos(angle) * dist]
    else:
        pos = value("pos", [0, 0, 8])
    return {"from": {"pos": pos, "target": target, "fov": start.get("fov", 32)}}


def camera_ends(scene: dict[str, Any]) -> list[dict[str, Any]]:
    """The poses a perspective camera starts and ends in; an orbit names an angle, not a place."""
    camera = scene.get("camera") or {}
    if camera.get("move") == "orbit":
        return [pose["from"] for t in (0, 1) if (pose := camera_at(scene, t))]
    return [camera[k] for k in ("from", "to") if k in camera]


def frozen(scene: dict[str, Any], narration: str, t: float) -> dict[str, Any]:
    """The scene as it stands at one moment (0..1), without motions.

    The length of the shot is only known after the voice is made, so seconds and sentence bounds are
    estimated from the narration. ``follow``, ``orbit`` and ``bend`` are left out.
    """
    seconds = max(1.0, len(narration.split()) / 2.3)
    sentences = max(1, len(re.findall(r"[.!?](?:\s|$)", narration)))
    objects = {o["id"]: dict(o) for o in scene["objects"]}
    for motion in scene.get("motions", []):
        obj, kind = objects[motion["target"]], motion["type"]
        if "sentences" in motion:
            start, end = (min(1.0, v / sentences) for v in motion["sentences"])
        else:
            start, end = motion.get("t", [0, 1])
        if t < start or end <= start:
            continue
        k = min(1.0, (t - start) / (end - start))
        clock = (min(t, end) - start) * seconds
        if kind == "keyframes":
            keys, prop = motion["keys"], motion["property"]
            if prop == "color":
                continue
            after = next((i for i, key in enumerate(keys) if key["t"] > k), len(keys))
            if after in (0, len(keys)):
                obj[prop] = keys[min(after, len(keys) - 1)]["value"]
            else:
                a, b = keys[after - 1], keys[after]
                part = eased((k - a["t"]) / (b["t"] - a["t"]), motion.get("ease", "linear"))
                obj[prop] = blend(a["value"], b["value"], part)
        elif kind == "oscillate":
            swing = motion["amplitude"] * math.exp(-motion.get("damping", 0) * clock)
            swing *= math.sin(
                2 * math.pi * clock / motion["period_s"] + math.radians(motion.get("phase_deg", 0))
            )
            moved = list(obj.get(motion["property"], [0, 0, 0]))
            moved["xyz".index(motion["axis"])] += swing
            obj[motion["property"]] = moved
        elif kind == "spin":
            turn = list(obj.get("rotation", [0, 0, 0]))
            turn["xyz".index(motion["axis"])] += 360 * motion["turns_per_s"] * clock
            obj["rotation"] = turn
        elif kind == "path":
            points = motion["points"]
            along = eased(k, motion.get("ease", "linear")) * (len(points) - 1)
            i = min(int(along), len(points) - 2)
            obj["position"] = blend(points[i], points[i + 1], along - i)
    out = {**scene, "objects": list(objects.values()), "motions": []}
    if camera := camera_at(scene, t):
        out["camera"] = camera
    return out


def hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The convex outline of the points."""
    ordered = sorted(set(points))
    sides: list[list[tuple[float, float]]] = []
    for run in (ordered, ordered[::-1]):
        side: list[tuple[float, float]] = []
        for x, y in run:
            while len(side) > 1 and (side[-1][0] - side[-2][0]) * (y - side[-2][1]) <= (
                side[-1][1] - side[-2][1]
            ) * (x - side[-2][0]):
                side.pop()
            side.append((x, y))
        sides.append(side[:-1])
    return sides[0] + sides[1]


class Screen:
    """Places a frozen scene on the frame, as fractions of the frame from its top left corner."""

    def __init__(self, scene: dict[str, Any], width: int, height: int) -> None:
        self.scene, self.aspect = scene, width / height
        pose = (scene.get("camera") or {}).get("from") or {}
        self.flat = scene["projection"] == "flat"
        if self.flat:
            self.centre, self.zoom = pose.get("center", [0, 0]), pose.get("zoom", 1)
            return
        # Without a camera a layered scene is seen from z = 12; perspective scenes get one here.
        self.camera = {"pos": [0, 0, 12], "target": [0, 0, 0], "fov": 45, **pose}

    def spot(self, point: list[float]) -> tuple[float, float, float]:
        """x, y and the height of one world unit at that point."""
        if self.flat:
            unit = self.zoom / 10
            return (
                0.5 + (point[0] - self.centre[0]) * unit / self.aspect,
                0.5 - (point[1] - self.centre[1]) * unit,
                unit,
            )
        left, top, right, bottom = label_box([point], self.camera, self.aspect)
        pos, target = self.camera["pos"], self.camera["target"]
        ahead = [b - a for a, b in zip(pos, target, strict=True)]
        depth = sum((p - e) * a for p, e, a in zip(point, pos, ahead, strict=True))
        depth = max(0.1, depth / math.hypot(*ahead))
        half = depth * math.tan(math.radians(self.camera["fov"] / 2))
        return (left + right) / 2, (top + bottom) / 2, 1 / (2 * half)

    def label(self, obj: dict[str, Any]) -> tuple[Box, float]:
        """The box of a label, which always faces the camera, and the height of its letters."""
        x, y, unit = self.spot(self.points(obj, [[0, 0, 0]])[0])
        size = self.size(obj) * unit
        w, h = (abs(v) * size for v in outline(obj)[0])
        return (x - w / self.aspect, y - h, x + w / self.aspect, y + h), h * 2

    def size(self, obj: dict[str, Any]) -> float:
        objects = {o["id"]: o for o in self.scene["objects"]}
        total, node = 1.0, obj
        while node:
            total *= node.get("scale", 1)
            node = objects.get(node.get("parent", ""), {})
        return total

    def points(self, obj: dict[str, Any], local: list[list[float]]) -> list[list[float]]:
        """Local points in world units, through the object and its parents."""
        objects = {o["id"]: o for o in self.scene["objects"]}
        node = obj
        while node:
            at, scale = node.get("position", [0, 0, 0]), node.get("scale", 1)
            angles = node.get("rotation", [0, 0, 0])
            local = [
                [a + scale * v for a, v in zip(at, turned(p, angles), strict=True)] for p in local
            ]
            node = objects.get(node.get("parent", ""), {})
        return local

    def shapes(self, obj: dict[str, Any]) -> list[list[tuple[float, float]]]:
        """The outline of an object on the frame; a ring also has the outline of its hole."""
        kind = obj["kind"]
        turns = [2 * math.pi * i / 24 for i in range(24)]
        if kind == "sphere":
            x, y, unit = self.spot(self.points(obj, [[0, 0, 0]])[0])
            r = obj["radius"] * self.size(obj) * unit
            return [[(x + r * math.cos(a) / self.aspect, y + r * math.sin(a)) for a in turns]]

        def ring(rx: float, ry: float, z: float = 0) -> list[list[float]]:
            return [[rx * math.cos(a), ry * math.sin(a), z] for a in turns]

        if kind == "arrow":  # its head; ``crossed`` looks at the shaft
            tip, long = obj["to"], obj.get("width", 0.1) * 2
            ahead = [b - a for a, b in zip(obj["from"], tip, strict=True)]
            length = math.hypot(*ahead) or 1
            dx, dy, dz = (v / length * long for v in ahead)
            back = [tip[0] - dx, tip[1] - dy, tip[2] - dz]
            loops = [
                [
                    [tip[0] + dx, tip[1] + dy, tip[2] + dz],
                    [back[0] - 0.75 * dy, back[1] + 0.75 * dx, back[2]],
                    [back[0] + 0.75 * dy, back[1] - 0.75 * dx, back[2]],
                ]
            ]
        elif kind == "torus":
            loops = [ring(r, r) for r in (obj["radius"] + obj["tube"], obj["radius"] - obj["tube"])]
        elif kind in ("circle", "ellipse"):
            radius = obj["radius"]
            loops = [ring(*(radius if isinstance(radius, list) else (radius, radius)))]
        elif kind in ("cylinder", "cone", "capsule"):
            low, high = obj.get("radius_bottom", obj.get("radius")), obj.get("radius_top", 0)
            tall = obj["height"] / 2
            if kind == "capsule":
                high, tall = low, tall + low
            loops = [[[x, y, z] for r, y in ((low, -tall), (high, tall)) for x, z, _ in ring(r, r)]]
        elif kind == "box":
            w, h, d = (v / 2 for v in obj["size"])
            loops = [[[x, y, z] for x in (-w, w) for y in (-h, h) for z in (-d, d)]]
        elif kind == "model":  # its size is the diagonal of its bounds
            r = obj["size"] / (2 * math.sqrt(3))
            loops = [[[x, y, z] for x in (-r, r) for y in (-r, r) for z in (-r, r)]]
        else:
            loops = [[[p[0], p[1], 0.0] for p in outline(obj)]]
        drawn = [[self.spot(p)[:2] for p in self.points(obj, loop)] for loop in loops]
        return drawn if kind == "polygon" else [hull(loop) for loop in drawn]


def touched(scene: dict[str, Any], width: int, height: int) -> list[str]:
    """Labels of a frozen scene that the edge of a shape runs through."""
    screen, names = Screen(scene, width, height), []
    solid = [
        (o["id"], screen.shapes(o))
        for o in scene["objects"]
        if o["kind"] not in ("line", "rod", "label", "character", "figure")
        and o.get("opacity", 1) > 0.3
    ]
    for label in scene["objects"]:
        if label["kind"] != "label" or label.get("opacity", 1) < 0.3:
            continue
        (left, top, right, bottom), _ = screen.label(label)
        inner = [
            (left + (right - left) * i / 40, top + (bottom - top) * (0.15 + 0.7 * j / 6))
            for i in range(41)
            for j in range(7)
        ]
        for name, (shape, *hole) in solid:
            xs = [x for x, _ in shape]
            if max(xs) - min(xs) >= SCENERY and not hole:
                continue
            under = sum(inside(p, shape) and not (hole and inside(p, hole[0])) for p in inner)
            if 2 <= under < 0.97 * len(inner):
                names.append(f"{label['id']} + {name}")
    return names


def small(scene: dict[str, Any], width: int, height: int) -> list[str]:
    """Labels of a frozen scene whose letters are clearly smaller than the caption."""
    screen = Screen(scene, width, height)
    least = 0.9 * CAPTION_FONT["landscape" if width > height else "portrait"]
    return [
        o["id"] for o in scene["objects"] if o["kind"] == "label" and screen.label(o)[1] < least
    ]


def above(scene: dict[str, Any], width: int, height: int) -> list[str]:
    """Labels of a frozen scene that the top edge of the frame cuts."""
    screen = Screen(scene, width, height)
    return [o["id"] for o in scene["objects"] if o["kind"] == "label" and screen.label(o)[0][1] < 0]


def captioned(scene: dict[str, Any], width: int, height: int) -> list[str]:
    """Labels of a frozen perspective scene that stand in the caption band, as the camera sees them."""
    if scene["projection"] != "perspective":
        return []  # flat and layered drawings are read by covered()
    top, bottom = BANDS["landscape" if width > height else "portrait"]
    screen, names = Screen(scene, width, height), []
    for obj in scene["objects"]:
        if obj["kind"] != "label" or obj.get("opacity", 1) <= 0:
            continue
        box = screen.label(obj)[0]
        if box[1] < bottom and box[3] > top and box[0] < 0.94 and box[2] > 0.06:
            names.append(obj["id"])
    return names


def sunk(scene: dict[str, Any]) -> list[str]:
    """Labels of a frozen perspective scene that the ground, a plane at y = 0, cuts or hides."""
    if scene["projection"] != "perspective" or not scene.get("ground"):
        return []
    screen, names = Screen(scene, 1, 1), []
    for obj in scene["objects"]:
        if obj["kind"] == "label" and obj.get("opacity", 1) > 0:
            half = abs(outline(obj)[0][1]) * screen.size(obj)
            if screen.points(obj, [[0, 0, 0]])[0][1] < half:
                names.append(obj["id"])
    return names


def floating(scene: dict[str, Any], width: int, height: int) -> list[str]:
    """Arrows of a frozen scene with neither end on or next to a shape or another stroke."""
    screen, near, names = Screen(scene, width, height), 0.02, []

    def gap(p: tuple[float, float], line: list[tuple[float, float]]) -> float:
        best = math.inf
        for (ax, ay), (bx, by) in zip(line, line[1:] + line[:1], strict=True):
            px, qx = (p[0] - ax) * screen.aspect, (bx - ax) * screen.aspect
            py, qy = p[1] - ay, by - ay
            k = max(0.0, min(1.0, (px * qx + py * qy) / ((qx * qx + qy * qy) or 1)))
            best = min(best, math.hypot(px - k * qx, py - k * qy))
        return best

    drawn = {
        o["id"]: [screen.spot(p)[:2] for p in screen.points(o, [o["from"], o["to"]])]
        if o["kind"] in STROKES
        else screen.shapes(o)[0]
        for o in scene["objects"]
        if o["kind"] != "label"
    }
    for obj in scene["objects"]:
        if obj["kind"] != "arrow":
            continue
        ends = [screen.spot(p)[:2] for p in screen.points(obj, [obj["from"], obj["to"]])]
        if not any(
            inside(end, shape) or gap(end, shape) < near
            for end in ends
            for name, shape in drawn.items()
            if name != obj["id"]
        ):
            names.append(obj["id"])
    return names


def rescaled(scene: dict[str, Any]) -> list[str]:
    """Objects whose scale keys never return to their own scale: a key replaces it, not multiplies."""
    own = {o["id"]: o.get("scale", 1) for o in scene["objects"]}
    return [
        m["target"]
        for m in scene.get("motions", [])
        if m["type"] == "keyframes"
        and m.get("property") == "scale"
        and own[m["target"]] != 1
        and max(key["value"] for key in m["keys"]) > 1.05 * own[m["target"]]
    ]


def along(scene: dict[str, Any], narration: str, width: int, height: int) -> dict[str, list[str]]:
    """What goes wrong at any moment of the shot, by kind of finding."""
    found: dict[str, dict[str, None]] = {
        k: {} for k in ("over", "struck", "touched", "small", "above", "sunk", "captioned")
    }
    adrift: set[str] | None = None
    for step in range(STEPS + 1):
        still = frozen(scene, narration, step / STEPS)
        found["over"] |= dict.fromkeys(stacked(still, width, height))
        found["struck"] |= dict.fromkeys(crossed(still, width, height))
        if still["projection"] == "perspective" and not still.get("camera"):
            continue
        found["touched"] |= dict.fromkeys(touched(still, width, height))
        found["small"] |= dict.fromkeys(small(still, width, height))
        found["above"] |= dict.fromkeys(above(still, width, height))
        found["captioned"] |= dict.fromkeys(captioned(still, width, height))
        found["sunk"] |= dict.fromkeys(sunk(still))
        loose = set(floating(still, width, height))
        adrift = loose if adrift is None else adrift & loose
    out = {kind: list(names) for kind, names in found.items()}
    out["touched"] = [pair for pair in out["touched"] if pair not in out["struck"]]
    out["floating"], out["rescaled"] = sorted(adrift or ()), rescaled(scene)
    return out


def redrawn(scenes: list[dict[str, Any]], storyboard: list[Any]) -> dict[str, list[str]]:
    """Per scene, the subjects it names or draws as plain shapes that another scene shows as a model."""
    entries = [e if isinstance(e, dict) else {} for e in storyboard]
    models = {key for e in entries for key in e.get("model_sizes") or {}}
    found = {}
    for scene, entry in zip(scenes, entries, strict=False):
        drawing = entry.get("compose") or (entry.get("compose2") or {}).get("scene") or {}
        objects = drawing.get("objects") or []
        if any(o.get("kind") in SOLID for o in objects):
            texts = [t for o in objects for t in (o.get("id"), o.get("text")) if t]
            words = {tuple(re.findall(r"[a-z0-9]+", str(t).lower())) for t in texts}
            keys = models - set(entry.get("model_sizes") or {})
            plain = sorted(k for k in keys if tuple(re.findall(r"[a-z0-9]+", k)) in words)
            if plain:
                found[scene["id"]] = plain
    return found


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 0
    folder = Path(sys.argv[1])
    scenes = json.loads((folder / "scenes.json").read_text())
    storyboard = json.loads((folder / "storyboard.json").read_text())
    width, height = scenes["width"], scenes["height"]
    orientation = "landscape" if width > height else "portrait"
    lowest = 5 - 10 * BANDS[orientation][0]
    clear = True
    for scene, entry in zip(scenes["scenes"], storyboard, strict=False):
        if not isinstance(entry, dict):
            continue
        drawing = entry.get("compose") or (entry.get("compose2") or {}).get("scene")
        if not drawing:
            continue
        try:
            names, cut = covered(drawing, width, height), cut_off(drawing, width, height)
            behind = hidden(drawing)
            seen = along(drawing, scene.get("narration") or "", width, height)
        except (
            KeyError,
            TypeError,
            ValueError,
            IndexError,
            AttributeError,
            ZeroDivisionError,
        ) as exc:
            names, cut, behind, seen, clear = [], [], [], {}, False
            print(f"{scene['id']}: tidak bisa diperiksa ({type(exc).__name__})")
        else:
            if names is None:
                clear = False
                print(f"{scene['id']}: kamera tidak diperiksa; lihat sendiri jarak ke caption")
        if names:
            clear = False
            print(
                f"{scene['id']}: tertutup caption: {', '.join(names)}. Pindahkan ke atas y = {lowest:.1f}"
            )
        if cut:
            clear = False
            print(
                f"{scene['id']}: label terpotong tepi bingkai: {', '.join(cut)}. Dekatkan ke tengah atau kecilkan"
            )
        if behind:
            clear = False
            print(
                f"{scene['id']}: tertutup objek: {', '.join(behind)}. Geser ke depan atau ke samping objek"
            )
        for kind, advice in FINDINGS.items():
            if seen.get(kind):
                clear = False
                print(f"{scene['id']}: {advice[0]}: {', '.join(seen[kind])}. {advice[1]}")
    for name, subjects in redrawn(scenes["scenes"], storyboard).items():
        clear = False
        print(
            f"{name}: digambar dengan bentuk sederhana padahal ada modelnya: {', '.join(subjects)}. "
            "Pakai model yang sama (perspective, model_sizes, scene_ids)"
        )
    if clear:
        print(
            "caption: tidak ada objek flat atau layered yang tertutup, tidak ada label atau panah yang bermasalah"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
