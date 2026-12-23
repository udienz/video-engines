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

It reports and always exits 0: a covered object never fails the task.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

# The caption box of both renderers (workers/render/remotion/src/index.tsx and
# workers/render/hyperframes/template.html), as fractions of the frame height, two lines tall.
BANDS = {"portrait": (0.78, 0.85), "landscape": (0.84, 0.95)}
SCENERY = 0.6  # of the frame width
STROKES = ("arrow", "line", "rod")
SOLID = ("box", "rect", "plane", "circle", "ellipse", "polygon", "sphere")
Box = tuple[float, float, float, float]


def outline(obj: dict[str, Any]) -> list[tuple[float, ...]]:
    """Corner points of one object around its own origin."""
    kind = obj["kind"]
    if kind in ("line", "arrow", "rod"):
        return [tuple(p) for p in (obj["from"], obj["to"])]
    if kind == "polygon":
        return [(p[0], p[1]) for p in obj["points"]]
    if kind == "label":  # about the average glyph width of the renderer's font
        w, h = len(obj["text"]) * obj["font_size"] * 0.42, obj["font_size"] * 0.75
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
    rel = [sum(axis) / len(points) - p for axis, p in zip(zip(*points, strict=True), pos, strict=True)]
    depth = max(0.1, rel[0] * fx + rel[1] * fy + rel[2] * fz)
    half = depth * math.tan(math.radians(camera.get("fov", 45) / 2))
    x = 0.5 + sum(a * b for a, b in zip(rel, right, strict=True)) / (2 * half * aspect)
    y = 0.5 - sum(a * b for a, b in zip(rel, up, strict=True)) / (2 * half)
    wide = (max(p[0] for p in points) - min(p[0] for p in points)) / (4 * half * aspect)
    tall = (max(p[1] for p in points) - min(p[1] for p in points)) / (4 * half)
    return x - wide, y - tall, x + wide, y + tall


def stacked(scene: dict[str, Any], width: int, height: int) -> list[str]:
    """Pairs of labels that are written over each other where they rest."""
    camera, aspect = scene.get("camera") or {}, width / height
    if scene["projection"] == "perspective":
        stops: list[Any] = [camera[k] for k in ("from", "to") if k in camera]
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
    camera, aspect = scene.get("camera") or {}, width / height
    perspective = scene["projection"] == "perspective"
    stops: list[Any] = [camera[k] for k in ("from", "to") if k in camera] if perspective else [None]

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
    camera, aspect, names = scene.get("camera") or {}, width / height, []
    for obj in scene["objects"]:
        perspective = scene["projection"] == "perspective"
        if obj["kind"] != "label" and not (perspective and obj["kind"] in STROKES):
            continue
        for place in places(scene, obj["id"]):
            points = world(scene, obj, place)
            if scene["projection"] == "perspective":
                stops = [camera[k] for k in ("from", "to") if k in camera]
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
    camera, solids, names = scene.get("camera") or {}, [], []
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
                sum(any(blocks(camera[k]["pos"], p, *solid) for solid in solids) for p in samples)
                >= 3
                for k in ("from", "to")
                if k in camera
            ):
                names.append(obj["id"])
                break
    return names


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
            over = stacked(drawing, width, height)
            struck = crossed(drawing, width, height)
        except (
            KeyError,
            TypeError,
            ValueError,
            IndexError,
            AttributeError,
            ZeroDivisionError,
        ) as exc:
            names, cut, behind, over, struck, clear = [], [], [], [], [], False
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
            print(f"{scene['id']}: tertutup objek: {', '.join(behind)}. Geser ke depan atau ke samping objek")
        if over:
            clear = False
            print(f"{scene['id']}: label bertumpuk: {', '.join(over)}. Beri jarak vertikal")
        if struck:
            clear = False
            print(f"{scene['id']}: label dilintasi garis atau bentuk: {', '.join(struck)}. Pindahkan salah satunya")
    if clear:
        print(
            "caption: tidak ada objek flat atau layered yang tertutup, tidak ada yang terpotong, bertumpuk, dilintasi, atau tertutup objek"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
