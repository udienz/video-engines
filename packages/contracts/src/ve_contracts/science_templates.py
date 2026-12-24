"""Parametrized template families for scientific scenes.

A family is a deterministic function from typed parameters to one ``compose@1`` scene, so Remotion
and HyperFrames both draw it without renderer code of its own and no model is called per frame.
One family serves every projection it lists: ``flat`` is 2D, ``layered`` is 2.5D with real depth
between its parts, ``perspective`` is 3D.

Every family is schematic: it shows how a thing works, never a measurement, and says so on screen
unless ``note`` is ``off``. Terrain of a real place comes from ``ve_api.visual_assets.terrain``.

Standard library only: the runner imports a vendored copy beside ``compose_scene.py``.
"""

# Each drawing is a table of coordinates: one object per line reads better than one number per line.
# ruff: noqa: E501, RUF001
# fmt: off

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

try:  # the installed contract package
    from . import compose_scene
except ImportError:  # the vendored runner copy
    import compose_scene  # type: ignore[import-not-found, no-redef]

Json = dict[str, Any]
Pair = tuple[str, str]  # Indonesian, English
XY = tuple[float, float]
PROJECTIONS = ("flat", "layered", "perspective")
DIMENSIONS = {"flat": "2d", "layered": "2.5d", "perspective": "3d"}
PALETTES = {
    "night": ("#101a2e", "#f4f1e8"),
    "dusk": ("#2b2440", "#fff3dc"),
    "sky": ("#bfe0ee", "#14283a"),
    "paper": ("#f3ecdc", "#2a2622"),
}
MAX_OVERRIDES = 60
FLAT_KINDS = ("polygon", "rect", "circle", "sphere", "ellipse")
CAMERA_Z = 12.0  # where a layered scene is seen from


def choice(default: str, *options: str) -> Json:
    return {"type": "string", "enum": list(options), "default": default}


def number(default: float, low: float, high: float) -> Json:
    return {"type": "number", "min": low, "max": high, "default": default}


def integer(default: int, low: int, high: int) -> Json:
    return {"type": "integer", "min": low, "max": high, "default": default}


# Every family takes these. ``palette`` starts at the family's own background.
COMMON: Json = {
    "language": choice("id", "id", "en"),
    "orientation": choice("portrait", "portrait", "landscape"),
    "labels": choice("on", "on", "off"),
    "note": choice("on", "on", "off"),
    "camera": choice("drift", "drift", "push", "still"),
    "build": number(0.45, 0, 0.9),
}


@dataclass(frozen=True)
class Family:
    id: str
    category: str
    title: Pair
    purpose: str
    keywords: tuple[str, ...]
    projections: tuple[str, ...]
    palette: str
    params: Json
    draw: Callable[[Stage, Json], None]

    def spec(self) -> Json:
        """Every parameter with its type, bounds and default, the way a caller must send it."""
        return {
            "projection": choice(self.projections[0], *self.projections),
            "palette": choice(self.palette, *PALETTES),
            **COMMON,
            **self.params,
        }

    def manifest(self) -> Json:
        return {
            "id": self.id,
            "version": 1,
            "category": self.category,
            "title": {"id": self.title[0], "en": self.title[1]},
            "purpose": self.purpose,
            "accuracy": "schematic",
            "keywords": list(self.keywords),
            "projections": list(self.projections),
            "dimensions": [DIMENSIONS[p] for p in self.projections],
            "deterministic": True,
            "params": self.spec(),
        }


class Stage:
    """The drawing of one scene: places parts by depth and collects motions."""

    def __init__(self, values: Json) -> None:
        self.v = values
        self.projection: str = values["projection"]
        self.solid = self.projection == "perspective"
        self.wide = values["orientation"] == "landscape"
        self.half = 8.2 if self.wide else 2.55
        self.font = 0.54 if self.wide else 0.33
        self.back, self.ink = PALETTES[values["palette"]]
        self.build: float = values["build"]
        self.objects: list[Json] = []
        self.motions: list[Json] = []
        self.dist = 11.5 if self.wide else 14.5
        self.height = 2.4
        self.look = 0.0 if self.wide else -0.4

    def text(self, pair: Pair) -> str:
        return pair[0] if self.v["language"] == "id" else pair[1]

    def depth(self, layer: float) -> float:
        return round(layer * {"flat": 0.05, "layered": 0.3, "perspective": 0.3}[self.projection], 3)

    def add(
        self, name: str, kind: str, color: str, at: XY = (0, 0), layer: float = 0, **more: Any
    ) -> str:
        z = more.pop("z", None)
        self.objects.append(
            {
                "id": name,
                "kind": kind,
                "color": color,
                "position": [round(at[0], 3), round(at[1], 3), self.depth(layer) if z is None else z],
                **more,
            }
        )
        return name

    def ball(self, name: str, color: str, at: XY, radius: float, layer: float = 0, **more: Any) -> str:
        return self.add(name, "sphere", color, at, layer, radius=round(radius, 3), **more)

    def area(self, name: str, color: str, points: list[XY], layer: float = 0, **more: Any) -> str:
        flat = [[round(x, 3), round(y, 3)] for x, y in points]
        return self.add(name, "polygon", color, (0, 0), layer, points=flat, **more)

    def band(self, name: str, color: str, top: list[XY], floor: float, layer: float = 0) -> str:
        """A layer of ground: its upper outline, closed at ``floor`` and wider than the frame."""
        return self.area(name, color, [*top, (top[-1][0], floor), (top[0][0], floor)], layer)

    def stroke(
        self, name: str, color: str, start: XY, end: XY, layer: float = 6, kind: str = "arrow",
        width: float = 0.07, **more: Any,
    ) -> str:  # fmt: skip
        z = self.depth(layer)
        ends: Json = {"from": [*_r(start), z], "to": [*_r(end), z], "width": width}
        return self.add(name, kind, color, **ends, **more)

    def label(self, name: str, pair: Pair, at: XY, target: XY | None = None, when: float | None = None) -> None:
        """A name, with an optional pointer from it to the part it explains."""
        if self.v["labels"] == "off":
            return
        text = self.text(pair)
        half = len(text) * self.font * 0.27
        limit = max(0.0, self.half + 0.1 - half)
        x = max(-limit, min(limit, at[0]))
        at = (x, max(at[1], -2.95 if self.wide else -2.3))  # the caption sits below this
        if self.solid:  # under the note
            at = (x, min(at[1], self.dist * (0.3 if self.wide else 0.335) + self.look - 1.5 * self.font))
        front: Json = {"z": 0} if self.solid else {}
        ids = []
        if target is not None:
            drop = self.font * 0.62 * (1 if target[1] > at[1] else -1)
            ids.append(self.stroke(f"{name}-ptr", self.ink, (x, at[1] + drop), target, 7.5, "line", 0.035))
        ids.append(self.add(f"{name}-txt", "label", self.ink, at, 8, text=text, font_size=self.font, **front))
        if when is not None:
            for item in ids:
                self.appear(item, when)

    def move(self, kind: str, target: str, t: tuple[float, float] | None = None, **more: Any) -> None:
        motion = {"type": kind, "target": target, **more}
        if t is not None and t != (0, 1):
            motion["t"] = [round(max(0.0, t[0]), 4), round(min(1.0, t[1]), 4)]
        self.motions.append(motion)

    def keys(self, target: str, prop: str, *pairs: tuple[float, Any]) -> None:
        self.move(
            "keyframes", target, property=prop, ease="smooth",
            keys=[{"t": round(t, 4), "value": v} for t, v in pairs],
        )  # fmt: skip

    def appear(self, target: str, share: float) -> None:
        """Fade a part in at ``share`` of the build-up."""
        if self.build <= 0:
            return
        start = min(0.94, share * self.build)
        end = min(0.99, start + 0.07)
        opacity = next(o for o in self.objects if o["id"] == target).get("opacity", 1)
        if opacity <= 0.15:
            return
        first = [(0.0, 0.15)] if start > 0 else []
        self.keys(target, "opacity", *first, (start, 0.15), (end, opacity), (1, opacity))

    def flow(
        self, name: str, color: str, points: list[XY], count: int, loops: int = 3, radius: float = 0.08,
        layer: float = 7,
    ) -> None:  # fmt: skip
        """Particles that travel a line again and again, evenly spaced along it."""
        z = self.depth(layer)
        line = [[*_r(p), z] for p in points]
        for index in range(count):
            shift = index / (count * loops)
            part = self.ball(f"{name}-{index}", color, points[0], radius, layer)
            for turn in range(loops):
                start, end = shift + turn / loops, shift + (turn + 1) / loops
                if end <= 1.0001:
                    self.move("path", part, (start, end), points=line)

    def settle(self) -> None:
        """Resize each layer for its distance, so depth shows as parallax and not as a new layout.

        A family places its parts as they should look from the resting camera; a part nearer to it
        is drawn smaller by exactly the amount the perspective enlarges it.
        """

        def at(point: list[float]) -> list[float]:
            k = (CAMERA_Z - point[2]) / CAMERA_Z
            return [round(point[0] * k, 3), round(point[1] * k, 3), point[2]]

        share: dict[str, float] = {}
        for obj in self.objects:
            parent = obj.get("parent")
            line = "from" in obj
            z = obj["from"][2] if line else obj["position"][2]
            k = share[obj["id"]] = share[parent] if parent else (CAMERA_Z - z) / CAMERA_Z
            for name in ("position", "from", "to"):
                if name in obj:
                    obj[name] = [round(v * k, 3) for v in obj[name]] if parent else at(obj[name])
            for name in ("radius", "size", "width", "tube", "height", "font_size", "radius_top", "radius_bottom", "points"):
                if name in obj:
                    obj[name] = _times(obj[name], k)
        for motion in self.motions:
            k = share[motion["target"]]
            if motion["type"] == "path":
                motion["points"] = [at(point) for point in motion["points"]]
            elif motion["type"] == "follow":
                motion["offset"] = _times(motion["offset"], k)
            elif motion.get("property") == "position" and motion["type"] == "oscillate":
                motion["amplitude"] = _times(motion["amplitude"], k)
            elif motion.get("property") == "position":
                for key in motion["keys"]:
                    key["value"] = at(key["value"])

    def legible(self) -> None:
        """Give each name the ink that reads on the part it lies over, not on the background."""
        inks = [self.ink, *(ink for _, ink in PALETTES.values())]
        for obj in self.objects:
            if obj["id"].endswith("-txt"):
                at = obj["position"]
            elif obj["id"].endswith("-ptr"):
                at = obj["from"]
            else:
                continue
            under = self.back
            top = -math.inf
            for part in self.objects:
                if "parent" in part or part["kind"] not in FLAT_KINDS:
                    continue
                z = part["position"][2]
                if top <= z < at[2] and _covers(part, at):
                    under, top = part["color"], z
            if _contrast(self.ink, under) < 4.5:
                obj["color"] = max(inks, key=lambda ink: _contrast(ink, under))

    def scene(self) -> Json:
        if self.v["note"] == "on" and not self.solid:
            at = (0, 4.5) if not self.wide else (0, 4.55)
            self.add("note-txt", "label", self.ink, at, 8, text=self.text(("Skema, tidak berskala", "Schematic, not to scale")),
                     font_size=self.font, opacity=0.75)  # fmt: skip
        if self.solid and self.v["note"] == "on":
            top = self.dist * (0.3 if self.wide else 0.335) + self.look
            self.add("note-txt", "label", self.ink, (0, top), z=0, opacity=0.75, font_size=self.font,
                     text=self.text(("Skema, tidak berskala", "Schematic, not to scale")))  # fmt: skip
        if not self.solid:
            self.legible()
        if self.projection == "layered":
            self.settle()
        out: Json = {
            "projection": self.projection,
            "background": self.back,
            "objects": self.objects,
            "motions": self.motions,
        }
        mode = self.v["camera"]  # a push ends at the resting frame, so it never cuts a label off
        if self.projection == "flat":
            if mode == "push":
                out["camera"] = {"move": "zoom", "from": {"center": [0, 0], "zoom": 0.9}, "to": {"center": [0, 0], "zoom": 1}}
        elif self.projection == "layered":
            near = {"pos": [0, 0, 12], "target": [0, 0, 0], "fov": 45}
            if mode == "drift":
                out["camera"] = {
                    "move": "fly",
                    "from": {**near, "pos": [-0.65, 0.2, 12.1]},
                    "to": {**near, "pos": [0.65, 0.05, 11.95]},
                }
            elif mode == "push":
                out["camera"] = {"move": "dolly", "from": {**near, "pos": [0, 0, 13.3]}, "to": near}
        else:
            pose = {"dist": self.dist, "height": self.height, "target": [0, self.look, 0], "fov": 40}
            turn = {"drift": 0.32, "push": 0.0, "still": 0.0}[mode]
            away = 1.16 if mode == "push" else 1
            out["camera"] = {
                "move": "orbit",
                "from": {**pose, "angle": -turn, "dist": self.dist * away},
                "to": {**pose, "angle": turn},
            }
        return out


def _times(value: Any, k: float) -> Any:
    return [_times(v, k) for v in value] if isinstance(value, list) else round(value * k, 4)


def _contrast(one: str, two: str) -> float:
    """The WCAG contrast ratio of two #rrggbb colours."""

    def light(color: str) -> float:
        parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        red, green, blue = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    low, high = sorted((light(one), light(two)))
    return (high + 0.05) / (low + 0.05)


def _covers(part: Json, at: list[float]) -> bool:
    """Whether a flat part lies behind this point."""
    x, y = at[0] - part["position"][0], at[1] - part["position"][1]
    kind = part["kind"]
    if kind == "polygon":
        inside = False
        points = part["points"]
        for (ax, ay), (bx, by) in zip(points, [*points[1:], points[0]], strict=True):
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                inside = not inside
        return inside
    if kind == "rect":
        return bool(abs(x) <= part["size"][0] / 2 and abs(y) <= part["size"][1] / 2)
    if kind in ("circle", "sphere"):
        return math.hypot(x, y) <= float(part["radius"])
    rx, ry = part["radius"]
    return bool((x / rx) ** 2 + (y / ry) ** 2 <= 1)


def _r(point: XY) -> list[float]:
    return [round(point[0], 3), round(point[1], 3)]


def ring(center: XY, rx: float, ry: float, count: int, start: float = 0, sweep: float = 360) -> list[XY]:
    """Points on an ellipse, counter-clockwise from ``start`` degrees."""
    full = abs(sweep) >= 360
    steps = count if full else count - 1
    return [
        (
            center[0] + rx * math.cos(math.radians(start + sweep * i / steps)),
            center[1] + ry * math.sin(math.radians(start + sweep * i / steps)),
        )
        for i in range(count)
    ]


def curve(width: float, count: int, height: Callable[[float], float]) -> list[XY]:
    """An outline from left to right; ``height`` reads -1..1 across ``width``."""
    return [(width * (2 * i / (count - 1) - 1), height(2 * i / (count - 1) - 1)) for i in range(count)]


ROCKS = ("#c9a66b", "#a9744f", "#8a5a44", "#6f4a3f", "#574043", "#43363f", "#352c38")

# --- geology --------------------------------------------------------------------------------------


def volcano(s: Stage, v: Json) -> None:
    w, steep = s.half * 1.7, v["steepness"]
    peak = 2.4
    ground = -0.6
    base = min(peak - ground, 9) / steep
    s.band("country", ROCKS[3], [(-w, ground), (w, ground)], -5.6, -4)
    s.band("deep", ROCKS[5], [(-w, -2.1), (w, -2.0)], -5.6, -3)
    crater = 0.3
    for i in range(v["layers"]):
        k = 1 - i / (v["layers"] + 0.6)
        color = ("#6b4b3e", "#8b6350")[i % 2]
        s.area(f"cone{i}", color, [(-base * k - crater, ground), (-crater, ground + (peak - ground) * k),
                                   (crater, ground + (peak - ground) * k), (base * k + crater, ground)], -2 + i * 0.3)  # fmt: skip
    s.add("chamber", "ellipse", "#e4572e", (0, -2.0), 2, radius=[s.half * 0.42, 0.55])
    s.add("core", "ellipse", "#ffb347", (0, -2.0), 2.4, radius=[s.half * 0.27, 0.3])
    s.area("conduit", "#f07b3a", [(-0.16, -1.9), (0.16, -1.9), (0.13, peak - 0.02), (-0.13, peak - 0.02)], 2.2)
    s.move("oscillate", "core", property="position", axis="y", amplitude=0.08, period_s=2.4)
    s.flow("magma", "#ffe08a", [(0, -1.8), (0.04, 0), (0, peak)], v["magma_flow"], 3, 0.07, 3)
    if v["activity"] == "eruption":
        for i in range(7):
            x = (i - 3) * 0.13
            puff = s.ball(f"ash{i}", "#8f8a8c" if i % 2 else "#a9a3a2", (x, peak + 0.2), 0.34 + 0.05 * (i % 3), 1 + i * 0.2, opacity=0.85)
            top = (x * 5, peak + 0.75 + 0.15 * (3 - abs(i - 3)))
            s.move("path", puff, (0.03 * i, 0.55 + 0.05 * i), points=[[x, peak + 0.2, s.depth(1 + i * 0.2)], [*_r(top), s.depth(1 + i * 0.2)]], ease="out")
            s.keys(puff, "scale", (0, 0.3), (0.55 + 0.05 * i, 1.4))
        for side in (-1, 1):
            s.flow(f"lava{'l' if side < 0 else 'r'}", "#ff6b2c", [(side * 0.25, peak), (side * (base * 0.55), ground + (peak - ground) * 0.47), (side * base, ground + 0.05)], 4, 2, 0.1, 5)
    s.label("chamber", ("Dapur magma", "Magma chamber"), (-s.half * 0.55, -1.02), (-s.half * 0.22, -1.75), 0.2)
    s.label("conduit", ("Saluran magma", "Conduit"), (s.half * 0.62, 1.6 + 0.9), (0.15, 1.1), 0.45)
    if v["activity"] == "quiet":  # an eruption fills that side with ash and lava
        s.label("cone", ("Lapisan lava & abu", "Lava & ash layers"), (-s.half * 0.5, 3.4), (-base * 0.42, 1.0), 0.7)


def earth_interior(s: Stage, v: Json) -> None:
    shells = [
        ("crust", ("Kerak", "Crust"), "#7a5a43", 1.0),
        ("mantle", ("Mantel", "Mantle"), "#c8532b", 0.965),
        ("outer", ("Inti luar (cair)", "Outer core (liquid)"), "#f0932b", 0.546),
        ("inner", ("Inti dalam (padat)", "Inner core (solid)"), "#ffe9a8", 0.192 + 0.02),
    ]
    size = 3.0 if s.wide else 2.35
    center = (-2.2, 0.6) if s.wide else (0, 1.1)
    for i, (name, _, color, share) in enumerate(shells):
        if s.projection == "flat":
            s.add(name, "circle", color, center, i, radius=size * share)
        else:  # an exploded view: each shell steps out of the one around it
            s.add(name, "circle", color, center, i * v["explode"], radius=size * share)
        s.appear(name, i * 0.22)
    if v["convection"] == "on":
        for i, turn in enumerate((35, 125, 215, 305)):
            c = (center[0] + size * 0.75 * math.cos(math.radians(turn)), center[1] + size * 0.75 * math.sin(math.radians(turn)))
            loop = ring(c, size * 0.14, size * 0.14, 9, turn)
            s.flow(f"cell{i}", "#ffd08a", [*loop, loop[0]], 3, 2, 0.06, 4 * v["explode"] + 1)
    for i, (name, pair, _, share) in enumerate(shells):
        inner = shells[i + 1][3] if i < 3 else 0
        mid = size * (share + inner) / 2
        x: float
        y: float
        if s.wide:
            a = math.radians(40 - 22 * i)
            s.label(name, pair, (4.6, 3.2 - 1.45 * i), (center[0] + mid * math.cos(a), center[1] + mid * math.sin(a)), i * 0.22)
        else:
            x = (-1 if i % 2 == 0 else 1) * 1.35
            y = 3.95 if i < 2 else -1.85
            a = math.atan2(y - center[1], x - center[0])
            s.label(name, pair, (x, y), (center[0] + mid * math.cos(a), center[1] + mid * math.sin(a)), i * 0.22)


def fault(s: Stage, v: Json) -> None:
    kind, slip, n = v["kind"], v["slip"], v["layers"]
    w = 3.4 if s.wide else 1.75
    tall = 2.6
    low = -1.7
    step = tall / n
    if s.solid or kind == "strike_slip":
        # A block diagram: two stacks of slabs that slide along the fault plane.
        deep = 2.4
        for side, name in ((-1, "left"), (1, "right")):
            root = s.add(f"{name}-base", "box", ROCKS[-1], (side * w / 2, low), z=0, size=[w - 0.04, 0.12, deep]) if s.projection != "flat" else None
            for i in range(n):
                y = low + step * (i + 0.5)
                color = ROCKS[n - 1 - i]
                if root:
                    s.add(f"{name}{i}", "box", color, (0, y - low), z=0, size=[w - 0.04, step * 0.98, deep], parent=root)
                else:
                    s.add(f"{name}{i}", "rect", color, (side * w / 2, y), i * 0.1, size=[w - 0.04, step * 0.98])
            if root:
                s.add(f"{name}-road", "box", "#e8e2d0", (0, tall + 0.03), z=0, size=[w - 0.04, 0.04, 0.22], parent=root)
                rest = [side * w / 2, low, 0.0]
                if kind == "strike_slip":
                    gone = [rest[0], low, side * slip]
                else:
                    down = -1 if (kind == "normal") == (side > 0) else 1
                    gone = [rest[0], low + down * slip / 2, 0.0]
                s.keys(root, "position", (0, rest), (0.2, rest), (0.8, gone), (1, gone))
        s.height = 6.0
        s.look = -0.2
        name_y = 2.6
    else:
        lean = math.tan(math.radians(90 - v["dip"]))
        hang = -1 if kind == "normal" else 1
        out = s.half * 1.7
        half = tall / 2 + 3
        for i in range(n):
            y0, y1 = low + step * i, low + step * (i + 1)
            floor = -5.8 if i == 0 else y0
            color = ROCKS[n - 1 - i]

            def edge(y: float) -> float:
                return -(y - (low + half / 2)) * lean

            s.area(f"foot{i}", color, [(-out, floor), (edge(floor), floor), (edge(y1), y1), (-out, y1)], 0)
            wall = s.area(f"hang{i}", color, [(edge(floor), floor), (out, floor), (out, y1), (edge(y1), y1)], 0.5)
            dy = hang * slip / 2
            z = s.depth(0.5)
            gone = [round(-dy * lean, 3), round(dy, 3), z]
            s.keys(wall, "position", (0, [0, 0, z]), (0.2, [0, 0, z]), (0.8, gone), (1, gone))
        a, b = low - 0.6, low + tall + 0.5
        s.stroke("plane", "#fff1c9", (edge(a), a), (edge(b), b), 4, "line", 0.06)
        name_y = 2.4
        x = s.half * 0.55
        s.stroke("sense", "#ffd34d", (x, 0.4 if hang < 0 else -0.6), (x, -0.6 if hang < 0 else 0.4), 6, width=0.12)
        pull = kind == "normal"
        for side in (-1, 1):
            far, near = side * s.half * 0.92, side * s.half * 0.45
            s.stroke(f"force{'l' if side < 0 else 'r'}", "#ff8c5a", ((near if pull else far), 1.75), ((far if pull else near), 1.75), 6, width=0.1)
    names = {"normal": ("Sesar turun", "Normal fault"), "reverse": ("Sesar naik", "Reverse fault"), "strike_slip": ("Sesar geser", "Strike-slip fault")}
    s.label("kind", names[kind], (0, name_y + 0.75))


def plates(s: Stage, v: Json) -> None:
    w = s.half * 1.6
    kind = v["boundary"]
    s.band("mantle", "#c8532b", [(-w, 0.6), (w, 0.6)], -5.8, -5)
    if kind == "subduction":
        reach = s.half * 0.9
        s.area("slab", "#4f6272", [(-w, 0.95), (-0.25 * s.half, 0.95), (reach, -2.35), (reach - 0.55, -2.65), (-0.35 * s.half, 0.35), (-w, 0.35)], 0)
        s.area("sea", "#3f8fc4", [(-w, 1.45), (0.05 * s.half, 1.45), (0.05 * s.half, 0.3), (-w, 0.3)], -0.6)
        s.area("land", "#a9744f", [(-0.16 * s.half, 0.9), (0.03 * s.half, 1.5), (0.35 * s.half, 1.75), (w, 1.7), (w, 0.0), (0.33 * s.half, 0.0)], 0.6)
        peak = 0.58 * s.half
        s.area("arc", "#6b4b3e", [(peak - 0.75, 1.7), (peak - 0.1, 2.75), (peak + 0.1, 2.75), (peak + 0.75, 1.7)], 1.2)
        s.flow("melt", "#ffd34d", [(peak, -1.2), (peak - 0.05, 0.2), (peak, 2.7)], 5, 2, 0.09, 3)
        s.flow("sink", "#b9d2e2", [(-s.half, 0.65), (-0.2 * s.half, 0.62), (reach - 0.4, -2.3)], 5, 2, 0.06, 2)
        s.label("ocean", ("Lempeng samudra", "Oceanic plate"), (-s.half * 0.5, 2.4), (-s.half * 0.6, 0.7), 0.1)
        s.label("trench", ("Palung", "Trench"), (s.half * 0.1, 3.3), (-0.09 * s.half, 1.1), 0.35)
        s.label("arc", ("Busur gunung api", "Volcanic arc"), (s.half * 0.5, 3.85), (peak, 2.85), 0.6)
        s.label("melt", ("Magma naik", "Rising magma"), (-s.half * 0.35, -1.7), (peak, -0.5), 0.8)
    elif kind == "collision":
        for side, name in ((-1, "west"), (1, "east")):
            points = [(side * w, 1.2), (side * 0.5 * s.half, 1.2), (0, 1.35), (0, -0.6), (side * 0.4 * s.half, 0.1), (side * w, 0.1)]
            s.area(name, "#a9744f" if side < 0 else "#b98a5e", points, 0.5 * side)
            s.keys(name, "position", (0, [side * 0.6, 0, s.depth(0.5 * side)]), (0.75, [0, 0, s.depth(0.5 * side)]), (1, [0, 0, s.depth(0.5 * side)]))
            s.stroke(f"push-{name}", "#ffd34d", (side * s.half * 0.95, 0.65), (side * s.half * 0.5, 0.65), 6, width=0.12)
        r = s.half * 0.62
        s.area("range", "#7d5a48", [(-r, 1.15), (-r * 0.6, 2.0), (-r * 0.4, 1.8), (-r * 0.05, 2.95), (r * 0.2, 2.3), (r * 0.42, 2.6), (r, 1.15)], 1.2)
        s.area("snow", "#f5f7fa", [(-r * 0.2, 2.5), (-r * 0.05, 2.95), (r * 0.08, 2.6), (-r * 0.05, 2.45)], 1.4)
        for part in ("range", "snow"):
            z = s.depth(1.2 if part == "range" else 1.4)
            s.keys(part, "position", (0, [0, -1.9, z]), (0.8, [0, 0, z]), (1, [0, 0, z]))
        s.label("range", ("Pegunungan terangkat", "Mountains rise"), (0, 3.8), (0, 3.05), 0.8)
        s.label("root", ("Kerak menebal", "Crust thickens"), (0, -1.7), (0, -0.4), 0.95)
    else:
        for side, name in ((-1, "west"), (1, "east")):
            s.area(name, "#4f6272", [(side * w * 1.2, 1.0), (side * 0.12, 1.35), (side * 0.12, 0.7), (side * w * 1.2, 0.2)], 0)
            z = s.depth(0)
            s.keys(name, "position", (0, [0, 0, z]), (1, [side * v["opening"], 0, z]))
            s.stroke(f"pull-{name}", "#ffd34d", (side * s.half * 0.35, 1.75), (side * s.half * 0.85, 1.75), 6, width=0.12)
        s.area("new", "#ff7a3c", [(-1.5, 0.3), (1.5, 0.3), (1.2, 0.95), (0, 1.25), (-1.2, 0.95)], -0.6)
        s.flow("rise", "#ffd34d", [(0, -2.4), (0, 1.3)], 7, 2, 0.12, 2)
        s.label("ridge", ("Punggung tengah samudra", "Mid-ocean ridge"), (0, 2.9), (0, 1.45), 0.4)
        s.label("magma", ("Magma mengisi celah", "Magma fills the gap"), (0, -2.45), None, 0.7)


def folds(s: Stage, v: Json) -> None:
    w, n = s.half * 1.6, v["layers"]
    step = 3.4 / n
    turns = v["waves"]
    for i in range(n):
        base = 1.5 - step * i
        z = -n + i
        def fold(u: float, b: float = base) -> float:
            return float(b + v["amplitude"] * math.cos(math.pi * turns * u * 1.6))

        s.area(f"bed{i}", ROCKS[i % len(ROCKS)], [
            *curve(w, 20, fold), (w, -5.9), (-w, -5.9)], z)  # fmt: skip
        s.keys(f"bed{i}", "position", (0, [0, -0.25 * i, s.depth(z)]), (0.6, [0, 0, s.depth(z)]), (1, [0, 0, s.depth(z)]))
    for side in (-1, 1):
        s.stroke(f"push{'l' if side < 0 else 'r'}", "#ffd34d", (side * s.half * 0.98, -1.0), (side * s.half * 0.55, -1.0), 6, width=0.13)
    trough = w / (turns * 1.6)
    s.label("anticline", ("Antiklin", "Anticline"), (0, 3.6), (0, 1.5 + v["amplitude"]), 0.5)
    if trough < s.half * 1.1:
        s.label("syncline", ("Sinklin", "Syncline"), (trough * 0.95, 2.9), (trough * 0.98, 1.55 - v["amplitude"]), 0.75)


def seismic(s: Stage, v: Json) -> None:
    w = s.half * 1.6
    s.band("crust", ROCKS[1], [(-w, 1.7), (w, 1.7)], -5.8, -4)
    s.band("mid", ROCKS[3], [(-w, 0.2), (w, 0.1)], -5.8, -3)
    s.band("low", ROCKS[5], [(-w, -1.4), (w, -1.5)], -5.8, -2)
    focus = (-s.half * 0.35, 1.7 - v["depth"])
    for i in range(v["fronts"]):
        front = s.add(f"wave{i}", "circle", "#ffd34d", focus, 0.5 + 0.05 * i, radius=1, opacity=0.35)
        start = i / v["fronts"] * 0.75
        first = [(0.0, 0.01)] if start > 0 else []
        s.keys(front, "scale", *first, (start, 0.02), (1, 0.4 + (1 - start) * s.half * 1.1))
        s.keys(front, "opacity", *([(0.0, 0.4)] if start > 0 else []), (start, 0.4), (1, 0.15))
    s.band("skycover", s.back, [(-w, 6), (w, 6)], 1.7, 1.5)
    s.ball("focus", "#ff4d3d", focus, 0.14, 4)
    s.ball("epicentre", "#ff4d3d", (focus[0], 1.72), 0.1, 4)
    s.stroke("up", "#fff1c9", focus, (focus[0], 1.72), 3.5, "line", 0.04)
    home = s.half * 0.6
    house = s.add("house", "rect", "#e7ddc8", (home, 2.05), 3, size=[0.7, 0.6])
    s.area("roof", "#b5533c", [(home - 0.45, 2.35), (home + 0.45, 2.35), (home, 2.8)], 3.1)
    for part in (house, "roof"):
        s.move("oscillate", part, (0.35, 1), property="position", axis="x", amplitude=0.07, period_s=0.35)
    s.label("focus", ("Hiposentrum", "Hypocentre"), (focus[0] + 0.3, focus[1] - 1.0), focus, 0.1)
    s.label("epi", ("Episentrum", "Epicentre"), (focus[0], 3.1), (focus[0], 1.85), 0.3)
    s.label("waves", ("Gelombang gempa", "Seismic waves"), (s.half * 0.4, 3.75), None, 0.6)


def strata(s: Stage, v: Json) -> None:
    n = v["layers"]
    w = s.half * 1.6
    step = 3.5 / n
    names = [("Lapisan tertua", "Oldest layer"), ("Lapisan termuda", "Youngest layer")]
    for i in range(n):
        y = -2.6 + step * i
        color = ROCKS[(n - 1 - i) % len(ROCKS)]
        tilt = v["wobble"]

        def rise(u: float, y: float = y, i: int = i, tilt: float = tilt) -> float:
            return float(y + step + tilt * math.sin(3 * u + i * 1.3))

        top = curve(w, 12, rise)
        floor = -5.8 if i == 0 else y - 0.45
        bed = s.band(f"bed{i}", color, top, floor, n - i)
        z = s.depth(n - i)
        if v["mode"] == "deposition" and i:
            at = i / n * 0.85
            s.keys(bed, "position", (0, [0, -step - 0.6, z]), (at, [0, -step - 0.6, z]), (at + 0.13, [0, 0, z]), (1, [0, 0, z]))
    if v["mode"] == "deposition":
        top_y = -2.6 + step * n
        s.add("water", "rect", "#3f8fc4", (0, (top_y + 3.1) / 2 - 1), -3, size=[w * 2, 3.1 - top_y + 2])
        for i in range(12):
            x = s.half * (((i * 7) % 12) / 6 - 0.92)
            s.flow(f"grain{i}", ROCKS[i % 3], [(x, 2.9), (x + 0.1, 1.0)], 1, 4 + i % 3, 0.06, -1)
    s.label("old", names[0], (0, -2.35), None, 0.1)
    s.label("young", names[1], (0, -2.6 + step * (n - 0.5)), None, 0.95)


def karst(s: Stage, v: Json) -> None:
    w = s.half * 1.6
    s.band("lime", "#cbbf9f", curve(w, 14, lambda u: 2.3 + 0.18 * math.sin(6 * u)), -5.8, -3)
    s.band("soil", "#6f8f4e", curve(w, 14, lambda u: 2.55 + 0.18 * math.sin(6 * u)), 2.0, -2.8)
    rx, ry = s.half * 0.82, 1.75 * v["cave_size"]
    c = (0.0, -0.35)
    s.area("cave", "#2b2a35", ring(c, rx, ry, 22), -1)
    s.keys("cave", "scale", (0, 0.35), (0.45, 1), (1, 1))
    s.add("pool", "ellipse", "#4aa3c9", (0, c[1] - ry * 0.86), 1.4, radius=[rx * 0.55, 0.16])
    n = v["dripstones"]
    for i in range(n):
        u = (i + 0.5) / n * 2 - 1
        x = u * rx * 0.72
        roof = c[1] + ry * math.sqrt(max(0.05, 1 - (x / rx) ** 2))
        floor = c[1] - ry * math.sqrt(max(0.05, 1 - (x / rx) ** 2))
        long = 0.55 + 0.35 * ((i * 3) % 4) / 3
        s.area(f"tite{i}", "#e9dfc4", [(x - 0.17, roof + 0.12), (x + 0.17, roof + 0.12), (x, roof - long)], 0.5)
        s.area(f"mite{i}", "#d8caa6", [(x - 0.22, floor - 0.1), (x + 0.22, floor - 0.1), (x, floor + long * 0.6)], 0.7)
        s.flow(f"drip{i}", "#8fd3ee", [(x, roof - long), (x, floor + long * 0.6)], 1, 5 + i % 2, 0.045, 1)
    for i in range(4):
        x = s.half * (i / 1.5 - 1) * 0.85
        s.flow(f"rain{i}", "#4aa3c9", [(x, 3.6), (x + 0.05, 2.4), (x * 0.6, c[1] + ry * 0.75)], 3, 2, 0.05, 2)
    s.label("rain", ("Air hujan asam lemah", "Weakly acidic rain"), (0, 3.85), None, 0.05)
    s.label("tite", ("Stalaktit", "Stalactite"), (-s.half * 0.45, -0.35), None, 0.7)
    s.label("mite", ("Stalagmit", "Stalagmite"), (s.half * 0.45, -0.95), None, 0.85)


def landslide(s: Stage, v: Json) -> None:
    w = s.half * 1.5
    rise = math.tan(math.radians(v["slope"]))
    left = min(3.1, -0.6 + rise * s.half)
    foot = s.half * 0.25
    s.area("bedrock", ROCKS[4], [(-w, left), (-s.half * 0.75, left), (foot, -1.3), (w, -1.5), (w, -5.8), (-w, -5.8)], -2)
    low = left - (left + 1.3) * 0.63  # the slope at the slab's lower end
    slide = s.area("slab", ROCKS[1], [(-s.half * 0.72, left + 0.45), (-s.half * 0.72, left - 0.05), (-s.half * 0.12, low - 0.05), (-s.half * 0.06, low + 0.4)], 0)
    s.keys(slide, "position", (0, [0, 0, 0]), (0.45, [0, 0, 0]), (0.85, [s.half * 0.32, -(left + 1.3) * 0.32, 0]), (1, [s.half * 0.32, -(left + 1.3) * 0.32, 0]))
    for i in range(4):
        u = (i + 0.5) / 4
        x, y = -s.half * (0.72 - 0.62 * u), left + 0.45 - u * (left - low)
        trunk = s.add(f"trunk{i}", "rect", "#5b4030", (x, y + 0.2), 0.5, size=[0.08, 0.4], parent=slide)
        s.add(f"crown{i}", "sphere", "#4f8a4a", (0, 0.38), 0.1, radius=0.24, parent=trunk)
    for i in range(8):
        x = s.half * (i / 3.5 - 1) * 0.95
        s.flow(f"rain{i}", "#7cc4e8", [(x + 0.25, 4.1), (x, 2.4 - 0.3 * i)], 2, 6, 0.04, 4)
    s.label("rain", ("Hujan menjenuhkan tanah", "Rain soaks the soil"), (0, 3.75), None, 0.1)
    s.label("plane", ("Bidang gelincir", "Slip surface"), (-s.half * 0.45, -2.3), (-s.half * 0.2, (left - 1.3) * 0.38), 0.5)


def cycle(s: Stage, v: Json) -> None:
    """Named stages on a circle, with material travelling between them."""
    stages: dict[str, tuple[Pair, list[tuple[Pair, str]]]] = {
        "rock": (("Siklus batuan", "Rock cycle"), [
            (("Magma", "Magma"), "#e4572e"), (("Batuan beku", "Igneous rock"), "#7c7f8c"),
            (("Sedimen", "Sediment"), "#d9b77a"), (("Batuan sedimen", "Sedimentary rock"), "#b08a57"),
            (("Batuan metamorf", "Metamorphic rock"), "#7a6a9a")]),
        "carbon": (("Siklus karbon", "Carbon cycle"), [
            (("CO2 di udara", "CO2 in air"), "#9fb7c9"), (("Tumbuhan", "Plants"), "#5fa35a"),
            (("Hewan", "Animals"), "#d08a4e"), (("Tanah & fosil", "Soil & fossils"), "#6f4a3f")]),
        "star": (("Hidup bintang seperti Matahari", "Life of a Sun-like star"), [
            (("Nebula", "Nebula"), "#a78bd0"), (("Bintang deret utama", "Main sequence"), "#ffd34d"),
            (("Raksasa merah", "Red giant"), "#e4572e"), (("Nebula planeter", "Planetary nebula"), "#5fc3c9"),
            (("Katai putih", "White dwarf"), "#f2f6ff")]),
    }  # fmt: skip
    title, items = stages[v["subject"]]
    sizes = {"star": [0.6, 0.42, 0.85, 0.6, 0.2]}.get(v["subject"], [0.5] * 5)
    n = len(items)
    c = (0.0, 0.75)
    rx, ry = (4.6, 2.1) if s.wide else (1.5, 2.15)
    spots = ring(c, rx, ry, n, 90, -360)
    track = ring(c, rx, ry, 16, 90, -360 if v["subject"] != "star" else -360 * (n - 1) / n)
    if v["subject"] != "star":
        track = [*track[:15], track[0]]
    names = [(spot[0] * (1 if s.wide else 0.92), spot[1] - sizes[i] - s.font * 0.6) for i, spot in enumerate(spots)]
    for i, spot in enumerate(track[:-1]):
        after = track[i + 1]
        # The line stops at a name instead of running through it.
        if not any(
            min(spot[1], after[1]) - s.font * 0.6 < y < max(spot[1], after[1]) + s.font * 0.6
            and min(spot[0], after[0]) - wide < x < max(spot[0], after[0]) + wide
            for (x, y), wide in zip(names, [s.font * 0.3 * len(s.text(pair)) for (pair, _) in items], strict=True)
        ):
            s.stroke(f"way{i}", s.ink, spot, after, -1, "line", 0.03, opacity=0.4)
    s.flow("go", "#ffd34d", track, 6, 2, 0.07, 1)
    for i, ((name, color), spot) in enumerate(zip(items, spots, strict=True)):
        node = s.ball(f"node{i}", color, spot, sizes[i], 2 + 0.6 * (i % 3))
        s.appear(node, i / n)
        s.label(f"node{i}", name, names[i], None, i / n)
    s.label("title", title, (0, 3.75 if s.wide else 3.9))


# --- geography ------------------------------------------------------------------------------------


def water_cycle(s: Stage, v: Json) -> None:
    w = s.half * 1.6
    s.add("sun", "circle", "#ffd34d", (-s.half * 0.72, 3.4), -8, radius=0.55)
    s.area("far", "#8fa7b0", [(-w * 0.1, -0.4), (s.half * 0.35, 2.1), (s.half * 0.7, 1.1), (s.half * 1.05, 2.5), (w * 1.4, -0.4)], -6)
    s.area("hill", "#6f9a5a", [(-s.half * 0.15, -1.0), (s.half * 0.35, 0.3), (s.half * 0.8, 0.9), (w, 1.1), (w, -5.8), (-s.half * 0.15, -5.8)], -2)
    s.band("sea", "#2f7fb5", [(-w, -0.95), (s.half * 0.1, -0.95)], -5.8, -1)
    s.area("ground", "#a9835a", [(s.half * 0.05, -1.3), (w, -0.2), (w, -5.8), (s.half * 0.05, -5.8)], -1.5)
    cloud = s.ball("cloud", "#ffffff", (s.half * 0.25, 2.75), 0.45, 1)
    for i, (dx, r) in enumerate(((-0.5, 0.33), (0.5, 0.36), (0.15, 0.4))):
        s.ball(f"puff{i}", "#f3f7fa", (dx, 0.05 * i), r, 0.1 * i, parent=cloud)
    s.keys(cloud, "position", (0, [-s.half * 0.25, 2.75, s.depth(1)]), (0.6, [s.half * 0.4, 2.75, s.depth(1)]), (1, [s.half * 0.4, 2.75, s.depth(1)]))
    for i in range(3):
        x = -s.half * (0.75 - 0.25 * i)
        s.flow(f"vapour{i}", "#dff3fb", [(x, -0.8), (x + 0.12, 0.6), (x + 0.3, 2.1)], 4, v["rate"], 0.06, 2)
    for i in range(4):
        x = s.half * (0.16 + 0.13 * i)
        s.flow(f"rain{i}", "#2f7fb5", [(x, 2.3), (x - 0.08, 0.7)], 2, v["rate"] + 2, 0.045, 2)
    s.flow("run", "#7cc4e8", [(s.half * 0.75, 0.8), (s.half * 0.35, 0.2), (s.half * 0.02, -0.85)], 5, v["rate"], 0.07, 2)
    s.flow("seep", "#2f7fb5", [(s.half * 0.95, -0.5), (s.half * 0.5, -1.55), (-s.half * 0.05, -1.7)], 5, 2, 0.06, 2)
    s.label("evap", ("Penguapan", "Evaporation"), (-s.half * 0.5, 1.1), None, 0.1)
    s.label("cond", ("Kondensasi", "Condensation"), (s.half * 0.3, 3.65), None, 0.4)
    s.label("rain", ("Hujan", "Rain"), (s.half * 0.86, 1.6), None, 0.6)
    s.label("ground", ("Air tanah", "Groundwater"), (s.half * 0.5, -2.1), None, 0.85)


def river(s: Stage, v: Json) -> None:
    """A river seen from above: a meander that grows, a delta that spreads, or a branching basin."""
    kind = v["form"]
    s.add("land", "rect", "#7fa35f", (0, -0.6), -6, size=[s.half * 3.4, 13])
    z = 0
    if kind == "delta":
        s.area("sea", "#2f7fb5", [(-s.half * 1.7, -0.6), *curve(s.half * 1.6, 12, lambda u: -0.5 + 0.1 * math.sin(7 * u)), (s.half * 1.7, -5.9), (-s.half * 1.7, -5.9)], -4)
        s.stroke("trunk", "#4aa3d6", (s.half * 1.3, 3.8), (0, 1.8), z, "line", 0.42)
        n = v["branches"]
        fan = s.area("fan", "#c9b27a", [(0, 1.8), *ring((0, 1.4), s.half * 0.95, 3.4, 9, 205, 130)], -2)
        s.keys(fan, "scale", (0, 0.45), (0.7, 1), (1, 1))
        for i in range(n):
            a = math.radians(215 + 110 * (i / (n - 1) if n > 1 else 0.5))
            end = (s.half * 0.9 * math.cos(a), 1.6 + 3.3 * math.sin(a))
            mid = (end[0] * 0.45, 1.8 + (end[1] - 1.8) * 0.5)
            s.stroke(f"arm{i}a", "#4aa3d6", (0, 1.85), mid, z, "line", 0.2)
            s.stroke(f"arm{i}b", "#4aa3d6", mid, end, z, "line", 0.13)
            s.flow(f"silt{i}", "#e8d39a", [(s.half * 1.2, 3.65), (0, 1.8), mid, end], 3, 2, 0.055, 2)
        s.label("river", ("Sungai", "River"), (-s.half * 0.45, 3.6), (s.half * 0.2, 2.2), 0.1)
        s.label("fan", ("Endapan delta", "Delta deposits"), (-s.half * 0.45, 2.3), (-s.half * 0.25, 0.4), 0.5)
        s.label("sea", ("Laut", "Sea"), (s.half * 0.7, -2.3), None, 0.8)
    elif kind == "meander":
        span = 6.6
        amp = v["bend"] * s.half * 0.62
        rows = 13
        points = [(amp * math.sin(2 * math.pi * 1.25 * i / (rows - 1)), 4.2 - span * i / (rows - 1)) for i in range(rows)]
        for i in range(rows - 1):
            s.stroke(f"run{i}", "#3f94c9", points[i], points[i + 1], 0, "line", 0.5)
            s.ball(f"joint{i}", "#3f94c9", points[i], 0.25, 0)
        s.flow("water", "#cfeaf7", points, 8, 2, 0.07, 3)
        crest = max(range(rows), key=lambda i: points[i][0])
        px, py = points[crest]
        s.add("bar", "ellipse", "#e3cf98", (px - 0.62, py), 1, radius=[0.22, 0.6])
        s.add("cut", "ellipse", "#8a5a44", (px + 0.36, py), 1, radius=[0.1, 0.7])
        s.label("cut", ("Erosi: sisi luar", "Erosion: outer bank"), (s.half * 0.2, py + 1.5), (px + 0.36, py + 0.4), 0.4)
        s.label("bar", ("Endapan: sisi dalam", "Deposit: inner bank"), (-s.half * 0.2, py - 1.35), (px - 0.65, py - 0.3), 0.7)
    else:
        s.area("basin", "#93b56f", ring((0, 1.0), s.half * 0.98, 3.3, 20), -4)
        joints = [(0.0, 2.2), (0.1, 0.9), (-0.05, -0.4), (0.0, -2.6)]
        s.stroke("main0", "#3f94c9", (0.15, 3.8), joints[0], 0, "line", 0.1)
        for i in range(3):
            s.stroke(f"main{i + 1}", "#3f94c9", joints[i], joints[i + 1], 0, "line", 0.16 + 0.09 * i)
        for i, (x, y) in enumerate(joints[:3]):
            for side in (-1, 1):
                far = (side * s.half * (0.72 - 0.05 * i), y + 1.15)
                s.stroke(f"trib{i}{'l' if side < 0 else 'r'}", "#3f94c9", far, (x, y), 0, "line", 0.09)
                s.flow(f"drop{i}{'l' if side < 0 else 'r'}", "#e6f6fd", [far, (x, y), *joints[i + 1 :]], 3, 2, 0.055, 2)
        s.label("basin", ("Batas DAS", "Watershed divide"), (-s.half * 0.35, 3.95), (-s.half * 0.55, 3.45), 0.2)
        s.label("trib", ("Anak sungai", "Tributary"), (s.half * 0.55, 0.3), (s.half * 0.4, 1.6), 0.5)
        s.label("mouth", ("Muara", "Outlet"), (s.half * 0.5, -2.2), (0.15, -2.45), 0.85)


def ocean_floor(s: Stage, v: Json) -> None:
    w = s.half * 1.5
    deep = -2.2 if v["trench"] == "on" else -1.7
    s.add("water", "rect", "#1f6fa5", (0, 0.2), -5, size=[w * 2.4, 5.0])
    s.add("deepwater", "rect", "#123f6b", (0, -1.6), -4.5, size=[w * 2.4, 2.6])
    h = s.half
    floor = [(-w, 3.1), (-h * 0.82, 2.9), (-h * 0.68, 2.2), (-h * 0.2, 1.8), (h * 0.08, -0.6), (h * 0.28, -1.15), (h * 0.5, -1.25)]
    floor += [(h * 0.62, deep), (h * 0.72, deep), (h * 0.84, -1.2), (w, -1.1)] if v["trench"] == "on" else [(w, -1.35)]
    s.band("floor", "#a08458", floor, -5.8, 0)
    s.band("rock", "#5d4a3f", [(x, y - 0.7) for x, y in floor], -5.8, 1)
    for i in range(3):
        crest = s.half * (0.1 + 0.3 * i)
        s.add(f"swell{i}", "ellipse", "#8fd0ea", (crest, 2.68), 0.4, radius=[0.42, 0.05])
        s.move("oscillate", f"swell{i}", property="position", axis="x", amplitude=0.18, period_s=3, phase_deg=90 * i)
    s.flow("sink", "#e8d8ae", [(-h * 0.4, 2.1), (-h * 0.05, 1.0), (h * 0.12, -0.35), (h * 0.45, -1.1)], v["sediment"], 2, 0.06, 3)
    s.label("shelf", ("Paparan benua", "Continental shelf"), (-h * 0.3, 3.65), (-h * 0.42, 2.05), 0.1)
    s.label("slope", ("Lereng benua", "Continental slope"), (h * 0.45, 1.5), (-h * 0.02, 0.6), 0.4)
    if v["trench"] == "on":
        s.label("trench", ("Palung", "Trench"), (h * 0.62, 0.05), (h * 0.67, deep + 0.15), 0.8)
    else:
        s.label("plain", ("Dataran abisal", "Abyssal plain"), (h * 0.55, -0.3), (h * 0.6, -1.2), 0.8)


def convection(s: Stage, v: Json) -> None:
    """Fluid heated on one side: sea breeze, ocean overturning, mantle or a pot of water."""
    looks = {
        "sea_breeze": ("#bfe0ee", ("Udara hangat naik", "Warm air rises"), ("Udara sejuk turun", "Cool air sinks"), ("Angin laut", "Sea breeze")),
        "ocean": ("#1f6fa5", ("Arus hangat", "Warm current"), ("Air dingin tenggelam", "Cold water sinks"), ("Sirkulasi laut", "Ocean circulation")),
        "mantle": ("#8c3a22", ("Batuan panas naik", "Hot rock rises"), ("Batuan dingin turun", "Cool rock sinks"), ("Konveksi mantel", "Mantle convection")),
        "pot": ("#2f7fb5", ("Air panas naik", "Hot water rises"), ("Air dingin turun", "Cool water sinks"), ("Konveksi", "Convection")),
    }  # fmt: skip
    fill, up, down, title = looks[v["medium"]]
    c = (0.0, 0.85)
    rx, ry = s.half * 0.72, 1.7
    s.add("fluid", "rect", fill, (0, 0.85), -4, size=[s.half * (3.2 if v["medium"] == "sea_breeze" else 2), 5.0])
    if v["medium"] == "sea_breeze":
        s.add("sea", "rect", "#2f7fb5", (-s.half * 0.8, -2.1), -1, size=[s.half * 1.6, 1.4])
        s.add("land", "rect", "#c9a66b", (s.half * 0.8, -2.0), -1, size=[s.half * 1.6, 1.6])
    elif v["medium"] == "pot" or v["medium"] == "mantle":
        s.add("heat", "rect", "#ff7a3c", (s.half * 0.5, -1.75), -1, size=[s.half * 0.9, 0.22])
        s.move("oscillate", "heat", property="position", axis="y", amplitude=0.04, period_s=1)
    n = v["particles"]
    loop = ring(c, rx, ry, 12)  # counter-clockwise: up on the right, where it is heated
    for i in range(n):
        shift = round(12 * i / n) % 12
        path = [*loop[shift:], *loop[:shift], loop[shift]]
        dot = s.ball(f"dot{i}", "#ffffff", path[0], 0.12, 1 + 2 * (i % 2))
        z = s.depth(1 + 2 * (i % 2))
        for turn in range(2):
            s.move("path", dot, (turn / 2, (turn + 1) / 2), points=[[*_r(p), z] for p in path])
        steps = 9
        s.keys(dot, "color", *[(k / (steps - 1), "#ff8c5a" if path[int(k / (steps - 1) * 24) % 12][0] > c[0] else "#8fd0ff") for k in range(steps)])
    s.stroke("up", "#ff8c5a", (c[0] + rx, 0.2), (c[0] + rx, 1.5), 5, width=0.13)
    s.stroke("down", "#8fd0ff", (c[0] - rx, 1.5), (c[0] - rx, 0.2), 5, width=0.13)
    s.label("up", up, (s.half * 0.4, 3.0), None, 0.2)
    s.label("down", down, (-s.half * 0.4, -1.3), None, 0.5)
    s.label("title", title, (0, 3.75))


def atmosphere(s: Stage, v: Json) -> None:
    rows = [
        (("Troposfer, 0–12 km", "Troposphere, 0–12 km"), "#8fcbe8"), (("Stratosfer, 12–50 km", "Stratosphere, 12–50 km"), "#5a9fd0"),
        (("Mesosfer, 50–85 km", "Mesosphere, 50–85 km"), "#386fa8"), (("Termosfer, 85–600 km", "Thermosphere, 85–600 km"), "#1f4478"),
        (("Eksosfer, di atas 600 km", "Exosphere, above 600 km"), "#101f45"),
    ]  # fmt: skip
    n = v["layers"]
    step = 6.3 / n
    for i, (name, color) in enumerate(rows[:n]):
        y = -2.3 + step * (i + 0.5)
        s.add(f"air{i}", "rect", color, (0, y + (1.5 if i == n - 1 else 0)), -i, size=[s.half * 3.2, step + (3.0 if i == n - 1 else 0.02)])
        s.appear(f"air{i}", i / n)
        s.label(f"air{i}", name, (0, y + step * 0.18), None, i / n)
    s.add("ground", "ellipse", "#5b8f55", (0, -4.6), 1, radius=[s.half * 2.4, 2.45])
    s.ball("cloud", "#ffffff", (-s.half * 0.6, -2.3 + step * 0.35), 0.2, 2)
    s.ball("cloud2", "#ffffff", (-s.half * 0.6 + 0.24, -2.3 + step * 0.3), 0.16, 2)
    s.move("oscillate", "cloud", property="position", axis="x", amplitude=0.25, period_s=8)
    s.move("oscillate", "cloud2", property="position", axis="x", amplitude=0.25, period_s=8)
    if n >= 3:
        y = -2.3 + step * 2.68
        s.stroke("meteor", "#ffe9a8", (0, 0), (0.45, 0.3), 3, "line", 0.05)
        s.move("path", "meteor", (0.3, 0.9), points=[[s.half * 0.9, y - 0.4, s.depth(3)], [-s.half * 0.6, y - 0.75, s.depth(3)]])  # under the name of the layer


def island(s: Stage, v: Json) -> None:
    w = s.half * 1.6
    s.add("sea", "rect", "#2f7fb5", (0, -0.9), -4, size=[w * 2, 4.2])
    s.band("floor", "#4c5a63", [(-w, -1.7), (w, -1.7)], -5.8, 0.5)
    n = v["stages"]
    for i in range(n):
        k = (i + 1) / n
        r = s.half * (0.3 + 0.62 * k)
        top = -1.7 + (1.3 + v["height"]) * k
        part = s.area(f"cone{i}", ("#5b463f", "#775a4c")[i % 2], [(-r, -1.75), (-r * 0.5, (top - 1.7) / 2 - 0.1), (-0.14, top), (0.14, top), (r * 0.5, (top - 1.7) / 2 - 0.1), (r, -1.75)], -0.4 * i)
        z = s.depth(-0.4 * i)
        if i:
            at = 0.75 * i / n
            s.keys(part, "position", (0, [0, -3.6, z]), (at, [0, -3.6, z]), (at + 0.75 / n, [0, 0, z]), (1, [0, 0, z]))
    peak = -1.7 + 1.3 + v["height"]
    s.stroke("pipe", "#ff7a3c", (0, -1.95), (0, peak - 0.1), 1, "line", 0.16)
    s.flow("magma", "#ffd34d", [(0, -1.95), (0, peak)], 5, 3, 0.09, 2)
    for i in range(5):
        puff = s.ball(f"steam{i}", "#dfe5e8", (0, peak), 0.24, 2 + 0.3 * i, opacity=0.8)
        s.move("path", puff, (0.55 + 0.05 * i, 1), points=[[0, peak, s.depth(2 + 0.3 * i)], [0.25 * (i - 2), peak + 0.7 + 0.12 * i, s.depth(2 + 0.3 * i)]])
        s.keys(puff, "scale", (0, 0.01), (0.55 + 0.05 * i, 0.01), (1, 1.2))
    s.label("sea", ("Permukaan laut", "Sea level"), (-s.half * 0.5, 1.95), (-s.half * 0.75, 1.22), 0.1)
    s.label("seamount", ("Gunung api bawah laut", "Submarine volcano"), (0, -2.35), None, 0.2)
    s.label("island", ("Pulau baru", "New island"), (s.half * 0.5, 3.3), (0.25, peak - 0.2), 1.4)


def glacier(s: Stage, v: Json) -> None:
    w = s.half * 1.5
    h = s.half
    bed = [(-w, 3.0), (-h * 0.75, 2.5), (-h * 0.1, 0.3), (h * 0.5, -1.0), (w, -1.45)]
    ice = [(-w, 3.4), (-h * 0.75, 3.15), (-h * 0.1, 1.3), (h * 0.42, 0.05), (h * 0.62, -1.0)]
    s.add("back", "polygon", "#8fa3b8", (0, 0), -8, points=[[-w, 0], [-h * 0.3, 3.2], [h * 0.1, 2.2], [h * 0.5, 2.9], [w * 1.3, 0]])
    s.area("ice", "#d8eef8", [*ice, *reversed(bed[:4])], 0)
    s.band("bed", "#6d5a50", bed, -5.8, 1)
    s.flow("move", "#5fa8cf", [(-h * 0.85, 2.9), (-h * 0.1, 0.85), (h * 0.45, -0.55)], v["speed"] + 4, v["speed"], 0.08, 3)
    s.add("moraine", "ellipse", "#7d6a58", (h * 0.66, -1.05), 2, radius=[0.3, 0.2])
    s.flow("melt", "#4aa3d6", [(h * 0.62, -0.95), (h, -1.2)], 3, 3, 0.06, 3)
    s.label("ice", ("Es bergerak turun", "Ice flows downhill"), (h * 0.35, 2.3), (0.02, 1.0), 0.2)
    s.label("bed", ("Batuan dasar terkikis", "Bedrock is scraped"), (-h * 0.3, -1.6), (-h * 0.12, 0.1), 0.5)
    s.label("moraine", ("Morena", "Moraine"), (h * 0.65, -2.1), (h * 0.66, -1.3), 0.8)


# --- astronomy ------------------------------------------------------------------------------------

PLANETS: list[tuple[Pair, str, float]] = [  # name, colour, radius in Earth radii (NASA planetary fact sheet)
    (("Merkurius", "Mercury"), "#a59c94", 0.383), (("Venus", "Venus"), "#e3c07a", 0.949),
    (("Bumi", "Earth"), "#3f86c9", 1.0), (("Mars", "Mars"), "#c65a35", 0.532),
    (("Jupiter", "Jupiter"), "#d3a878", 11.21), (("Saturnus", "Saturn"), "#e2c98f", 9.45),
    (("Uranus", "Uranus"), "#9fdbe0", 4.01), (("Neptunus", "Neptune"), "#4468c9", 3.88),
]  # fmt: skip


def orbits(s: Stage, v: Json) -> None:
    n, e = v["planets"], v["eccentricity"]
    reach = ((4.0 if s.solid else 5.2) if s.wide else 2.75) / (1 + e)
    c = (0.0, 0.7 if not s.solid else 0.0)
    s.height = 6.5
    s.ball("star", "#ffd34d", c, 0.45, 0)
    first = min(1.2, reach * 0.55)
    steps = 15 if n > 4 else min(15, 48 // n)
    for i in range(n):
        r = first + (reach - first) * (i / (n - 1) if n > 1 else 0.8)
        name, color, _ = PLANETS[i]
        path = []
        for k in range(steps):
            # Kepler: equal steps in time, the star in one focus, so a planet is fastest near it.
            mean = 2 * math.pi * k / steps + i * 1.7
            a = mean
            for _step in range(12):
                a -= (a - e * math.sin(a) - mean) / (1 - e * math.cos(a))
            x, d = r * (math.cos(a) - e), r * math.sqrt(1 - e * e) * math.sin(a)
            path.append([round(c[0] + x, 3), 0.0, round(-d, 3)] if s.solid else [round(c[0] + x, 3), round(c[1] + d * (0.62 if s.wide else 1), 3), s.depth(1)])
        path.append(path[0])
        if s.solid and e == 0:
            s.add(f"o{i}", "torus", s.ink, c, z=0, radius=round(r, 3), tube=0.012, rotation=[-90, 0, 0], opacity=0.35)
        elif n <= 4:
            for k in range(steps):
                s.objects.append({"id": f"o{i}s{k}", "kind": "line", "color": s.ink, "from": path[k], "to": path[k + 1], "width": 0.02, "opacity": 0.35})
        size = 0.18 + 0.04 * (i % 3)
        ball = s.ball(f"planet{i}", color, (path[0][0], path[0][1]), size, z=path[0][2])
        turns = max(1, min(8, round(v["years"] * 2 * (first / r) ** 1.5)))
        for turn in range(turns):
            s.move("path", ball, (turn / turns, (turn + 1) / turns), points=path)
        if n <= 4 and s.v["labels"] == "on":
            tag = s.add(f"tag{i}", "label", s.ink, (path[0][0], path[0][1] + (0.45 if i else -0.45)), z=path[0][2], text=s.text(name), font_size=s.font)
            s.move("follow", tag, leader=ball, offset=[0, (size + 0.25) * (1 if i else -1), 0])  # the first stays clear of the star


def compare_planets(s: Stage, v: Json) -> None:
    order = ["mercury", "venus", "earth", "mars", "jupiter", "saturn", "uranus", "neptune"]
    pair = [PLANETS[order.index(v["first"])], PLANETS[order.index(v["second"])]]
    big = max(p[2] for p in pair)
    room = 2.3 if s.wide else 1.75
    for i, (name, color, radius) in enumerate(pair):
        r = max(0.05, room * radius / big)
        at = ((-3.4, 3.4)[i], 0.6) if s.wide else ((-0.2, 0.2)[i], (2.35, -1.25)[i])
        if not s.wide:
            at = (0, 2.0) if i == 0 else (0, -1.15 if r < 1.3 else -0.95)
            r = r * 0.78
        s.ball(f"body{i}", color, at, r, 2 * i)
        s.keys(f"body{i}", "scale", (0, 0.05), (0.15 + 0.2 * i, 0.05), (0.4 + 0.2 * i, 1), (1, 1))
        side = r + 0.2
        value = f"{radius:g}"
        if v["language"] == "id":
            value = value.replace(".", ",")
        text = (f"{name[0]}: {value} × Bumi", f"{name[1]}: {value} × Earth")
        s.label(f"body{i}", text, (at[0], at[1] - side - s.font * 0.3) if s.wide else (0, at[1] - side - 0.1), None, 0.4 + 0.5 * i)
    s.v = {**s.v, "note": "off"}  # radii are to scale here
    s.label("scale", ("Jari-jari, skala sama", "Radii, same scale"), (0, 4.0 if s.wide else 4.2))


def moon_phases(s: Stage, v: Json) -> None:
    names: list[Pair] = [("Bulan baru", "New moon"), ("Kuartal awal", "First quarter"), ("Purnama", "Full moon"), ("Kuartal akhir", "Last quarter")]
    c = (0.0, 0.8)
    r = (3.0 if s.wide else 1.65)
    ry = 2.0 if s.wide else 1.85
    s.ball("earth", "#3f86c9", c, 0.5, 0)
    for i in range(6):
        y = 3.2 - 1.15 * i
        s.stroke(f"ray{i}", "#ffd34d", (s.half * 1.0, y), (s.half * 0.82, y), 5, width=0.05)
    spots = [(c[0] + r, c[1]), (c[0], c[1] + ry), (c[0] - r, c[1]), (c[0], c[1] - ry)]
    for i, at in enumerate(spots):
        # Sunlight comes from the right, so the right half of every Moon is lit.
        moon = s.add(f"dark{i}", "circle", "#3a3f4d", at, 1, radius=0.36)
        s.area(f"lit{i}", "#f4efdc", [(at[0] + x, at[1] + y) for x, y in ring((0, 0), 0.36, 0.36, 14, -90, 180)], 1.3)
        s.appear(moon, i * 0.25)
        s.appear(f"lit{i}", i * 0.25)
        s.label(f"phase{i}", names[i], (at[0] * 0.95, at[1] - 0.68), None, i * 0.25)
    path = ring(c, r, ry, 15, 0, 360)
    walker = s.ball("moon", "#ffffff", path[0], 0.13, 4)
    s.move("path", walker, points=[[*_r(p), s.depth(4)] for p in [*path, path[0]]])
    s.label("sun", ("Cahaya Matahari dari kanan", "Sunlight from the right"), (0, 3.95))


def eclipse(s: Stage, v: Json) -> None:
    solar = v["kind"] == "solar"
    if s.wide:
        sun, near, far = (-5.6, 0.8), (1.4, 0.8), (5.2, 0.8)
        axis = 0
    else:
        sun, near, far = (0.0, 3.3), (0.0, 0.9), (0.0, -1.35)
        axis = 1
    rs = 1.35 if s.wide else 0.85
    small, large = 0.26, 0.62
    a = small if solar else large
    s.ball("sun", "#ffd34d", sun, rs, 0)

    def across(p: XY, d: float) -> XY:
        return (p[0], p[1] + d) if axis == 0 else (p[0] + d, p[1])

    tip = 0.06 if solar else a * 0.7
    s.area("penumbra", "#8b93a8", [across(near, -a), across(near, a), across(far, a * 2.4), across(far, -a * 2.4)], -2, opacity=0.35)
    s.area("umbra", "#05070d", [across(near, -a), across(near, a), across(far, tip), across(far, -tip)], -1, opacity=0.8)
    moon, earth = (near, far) if solar else (far, near)
    s.ball("earth", "#3f86c9", earth, large, 1)
    s.ball("moon", "#c9c6bd", moon, small, 3)
    z = s.depth(3)
    reach = 1.5 if s.wide else 1.2
    start, end = across(moon, -reach), across(moon, reach)
    s.keys("moon", "position", (0, [*_r(start), z]), (0.45, [*_r(moon), z]), (0.62, [*_r(moon), z]), (1, [*_r(end), z]))
    if not solar:
        s.keys("moon", "color", (0, "#c9c6bd"), (0.3, "#c9c6bd"), (0.45, "#a8452f"), (0.62, "#a8452f"), (0.8, "#c9c6bd"), (1, "#c9c6bd"))
    for side in (-1, 1):
        s.stroke(f"edge{'l' if side < 0 else 'r'}", "#ffe9a8", across(sun, side * rs), across(near, side * a), -0.5, "line", 0.025, opacity=0.6)
    s.label("sun", ("Matahari", "Sun"), (sun[0], sun[1] - rs - 0.45) if s.wide else (1.75, 3.3))
    s.label("moon", ("Bulan", "Moon"), (moon[0], moon[1] - 2.0) if s.wide else (-2.1, moon[1]))
    s.label("earth", ("Bumi", "Earth"), (earth[0], earth[1] - 1.1) if s.wide else (1.7, earth[1]))
    s.label("umbra", ("Umbra", "Umbra"), ((near[0] + far[0]) / 2, 2.3) if s.wide else (1.7, (near[1] + far[1]) / 2), ((near[0] + far[0]) / 2, 0.8) if s.wide else (0.05, (near[1] + far[1]) / 2), 0.9)


def gravity(s: Stage, v: Json) -> None:
    depth, n = v["mass"], v["grid"]
    reach = 4.2 if s.wide else 2.9
    s.height = 5.0
    s.look = -0.5

    def dip(x: float, z: float) -> float:
        return -float(depth) / (0.55 + 0.55 * math.hypot(x, z))

    count = 0
    for i in range(n):
        u = reach * (2 * i / (n - 1) - 1)
        steps = 48 // (2 * n) if n > 4 else 6
        for k in range(steps):
            a, b = reach * (2 * k / steps - 1), reach * (2 * (k + 1) / steps - 1)
            for name, p, q in (("x", (a, u), (b, u)), ("z", (u, a), (u, b))):
                ends = [[round(x, 3), round(dip(x, z), 3), round(z, 3)] for x, z in (p, q)]
                s.objects.append({"id": f"g{name}{i}-{k}", "kind": "rod", "color": "#5fa8cf", "from": ends[0], "to": ends[1], "width": 0.035})
                count += 1
    y = dip(0, 0) + 0.75
    s.ball("mass", "#ffd34d", (0, y), 0.7, z=0)
    r = 1.9
    path = []
    for k in range(15):
        a = 2 * math.pi * k / 15
        x, z = r * math.cos(a), r * math.sin(a)
        path.append([round(x, 3), round(dip(x, z) + 0.2, 3), round(z, 3)])
    ball = s.ball("probe", "#ff8c5a", (path[0][0], path[0][1]), 0.2, z=path[0][2])
    for turn in range(v["orbits"]):
        s.move("path", ball, (turn / v["orbits"], (turn + 1) / v["orbits"]), points=[*path, path[0]])
    s.label("mass", ("Massa melengkungkan ruang-waktu", "Mass curves spacetime"), (0, 2.2))


def impact(s: Stage, v: Json) -> None:
    w = s.half * 1.6
    rim = v["crater"]
    s.band("deep", ROCKS[4], [(-w, -2.0), (w, -2.0)], -5.8, 0.4)
    s.area("ground", ROCKS[1], [(-w, -0.7), (-rim * 1.15, -0.7), (-rim, -0.35), *ring((0, -0.5), rim * 0.9, 1.15, 9, 180, 180), (rim, -0.35), (rim * 1.15, -0.7), (w, -0.7), (w, -2.05), (-w, -2.05)], 0)
    fill = s.area("fill", ROCKS[1], [(-rim * 1.1, -0.7), (rim * 1.1, -0.7), (rim * 0.8, -1.4), (0, -1.85), (-rim * 0.8, -1.4)], 0.2)
    s.keys(fill, "scale", (0, 1), (0.42, 1), (0.52, 0.01), (1, 0.01))
    s.keys(fill, "position", (0, [0, 0, s.depth(0.2)]), (0.42, [0, 0, s.depth(0.2)]), (0.52, [0, -1.9, s.depth(0.2)]), (1, [0, -1.9, s.depth(0.2)]))
    rock = s.ball("rock", "#6b6460", (s.half * 0.85, 4.4), v["size"], 3)
    s.keys(rock, "position", (0, [round(s.half * 0.85, 3), 4.4, s.depth(3)]), (0.42, [0, -0.6, s.depth(3)]), (1, [0, -0.6, s.depth(3)]))
    s.keys(rock, "scale", (0, 1), (0.42, 1), (0.46, 0.01), (1, 0.01))
    flash = s.add("flash", "circle", "#fff1c9", (0, -0.5), 4, radius=1.6)
    s.keys(flash, "scale", (0, 0.01), (0.41, 0.01), (0.47, 1), (0.6, 0.01), (1, 0.01))
    for i in range(14):
        a = math.radians(25 + 130 * i / 13)
        far = 1.6 + 0.35 * (i % 4)
        bit = s.ball(f"bit{i}", ROCKS[i % 3], (0, -0.6), 0.07 + 0.02 * (i % 3), 3)
        x, y = far * math.cos(a) * (2.0 if s.wide else 1.15), far * math.sin(a) * 1.5
        s.move("path", bit, (0.43, 0.95), points=[[0, -0.8, s.depth(3)], [round(x * 0.5, 3), round(y, 3), s.depth(3)], [round(x, 3), round(y * 0.75, 3), s.depth(3)], [round(x * 1.4, 3), -0.75, s.depth(3)]])
    s.label("rock", ("Asteroid", "Asteroid"), (-s.half * 0.3, 3.7))
    s.label("crater", ("Kawah tumbukan", "Impact crater"), (0, -2.35), None, 1.5)


# --- physics, chemistry, biology --------------------------------------------------------------------


def atom(s: Stage, v: Json) -> None:
    z_count, shells = v["protons"], []
    left = z_count
    for room in (2, 8, 8, 2):
        if left <= 0:
            break
        shells.append(min(room, left))
        left -= room
    c = (0.0, 0.7 if not s.solid else 0.0)
    s.height = 4.5
    shown = min(z_count, 10)
    for i in range(shown * 2):
        a, k = i * 2.4, 0.13 * math.sqrt(i + 0.3)
        lift = 0.25 * math.sin(i * 1.9) if s.solid else None
        kwargs: Json = {"z": round(lift, 3)} if lift is not None else {}
        s.ball(f"n{i}", "#e4572e" if i % 2 == 0 else "#8d99ae", (c[0] + k * math.cos(a), c[1] + k * math.sin(a)), 0.16, 1 + i * 0.05, **kwargs)
    for j, held in enumerate(shells):
        r = 1.0 + (1.75 if s.solid or s.wide else 1.45) * (j + 1) / len(shells)
        if s.projection == "flat":
            s.add(f"shell{j}", "circle", "#5fa8cf", c, -4 + j * -1, radius=r, opacity=0.18)
        else:
            tilted: Json = {"rotation": [-68, 0, 0]} if s.solid else {}
            s.add(f"shell{j}", "torus", "#5fa8cf", c, z=0, radius=r, tube=0.02, **tilted)
        for e in range(held):
            if len(s.objects) >= 56:
                break
            dot = s.ball(f"e{j}-{e}", "#ffd34d", (c[0] + r, c[1]), 0.11, 3)
            steps = 15
            points = []
            for k in range(steps):
                a = 2 * math.pi * (k / steps + e / held)
                if s.solid:
                    lean = math.radians(68)
                    points.append([round(r * math.cos(a), 3), round(r * math.sin(a) * math.cos(lean), 3), round(-r * math.sin(a) * math.sin(lean), 3)])
                else:
                    points.append([round(c[0] + r * math.cos(a), 3), round(c[1] + r * math.sin(a), 3), s.depth(3)])
            s.move("path", dot, points=[*points, points[0]])
    top = 3.75 if not s.solid else 3.0
    s.label("nucleus", (f"Inti: {z_count} proton", f"Nucleus: {z_count} protons"), (0, top))
    s.label("electron", (f"{z_count} elektron", f"{z_count} electrons"), (0, -2.35 if not s.solid else -1.9))


# Bond lengths and angles are textbook geometry, scaled together: (element, x, y, z) and bonds.
MOLECULES: dict[str, tuple[Pair, list[tuple[str, float, float, float]], list[tuple[int, int, int]]]] = {
    "water": (("Air, H2O", "Water, H2O"), [("O", 0, 0.25, 0), ("H", -0.757, -0.336, 0), ("H", 0.757, -0.336, 0)], [(0, 1, 1), (0, 2, 1)]),
    "carbon_dioxide": (("Karbon dioksida, CO2", "Carbon dioxide, CO2"), [("C", 0, 0, 0), ("O", -1.16, 0, 0), ("O", 1.16, 0, 0)], [(0, 1, 2), (0, 2, 2)]),
    "methane": (("Metana, CH4", "Methane, CH4"), [("C", 0, 0, 0), ("H", 0.629, 0.629, 0.629), ("H", -0.629, -0.629, 0.629), ("H", -0.629, 0.629, -0.629), ("H", 0.629, -0.629, -0.629)], [(0, 1, 1), (0, 2, 1), (0, 3, 1), (0, 4, 1)]),
    "ammonia": (("Amonia, NH3", "Ammonia, NH3"), [("N", 0, 0.12, 0), ("H", 0.938, -0.26, 0), ("H", -0.469, -0.26, 0.812), ("H", -0.469, -0.26, -0.812)], [(0, 1, 1), (0, 2, 1), (0, 3, 1)]),
    "oxygen": (("Oksigen, O2", "Oxygen, O2"), [("O", -0.604, 0, 0), ("O", 0.604, 0, 0)], [(0, 1, 2)]),
}  # fmt: skip
ELEMENTS = {"H": ("#f2f2f2", 0.26), "C": ("#4a4a4f", 0.36), "N": ("#3f6fd1", 0.36), "O": ("#d9362b", 0.34)}


def molecule(s: Stage, v: Json) -> None:
    title, atoms, bonds = MOLECULES[v["substance"]]
    scale = 1.75 if s.wide else 1.45
    copies = v["count"]
    s.height = 1.8
    spots = [(0.0, 0.0, 0.0), (-1.4, 2.0, -1.2), (1.5, -1.7, -0.8), (-1.5, -1.5, 0.6)][:copies]
    if copies > 1:
        scale *= 0.6
    for m, (cx, cy, cz) in enumerate(spots):
        root = s.add(f"m{m}", "sphere", ELEMENTS[atoms[0][0]][0], (cx + atoms[0][1] * scale, cy + 0.2 + atoms[0][2] * scale), z=cz, radius=ELEMENTS[atoms[0][0]][1] * scale)
        origin = atoms[0]
        for i, (kind, x, y, z) in enumerate(atoms[1:], 1):
            s.add(f"m{m}a{i}", "sphere", ELEMENTS[kind][0], ((x - origin[1]) * scale, (y - origin[2]) * scale), z=round((z - origin[3]) * scale, 3), radius=round(ELEMENTS[kind][1] * scale, 3), parent=root)
        for i, (a, b, order) in enumerate(bonds):
            pa, pb = atoms[a], atoms[b]
            for k in range(order):
                off = (k - (order - 1) / 2) * 0.22 * scale
                ends = [[round((p[1] - origin[1]) * scale, 3), round((p[2] - origin[2]) * scale + off, 3), round((p[3] - origin[3]) * scale, 3)] for p in (pa, pb)]
                s.objects.append({"id": f"m{m}b{i}-{k}", "kind": "rod", "color": "#b9b9bf", "from": ends[0], "to": ends[1], "width": round(0.13 * scale, 3), "parent": root})
        s.move("spin", root, axis="y", turns_per_s=v["spin"])
        if copies > 1:
            s.move("oscillate", root, property="position", axis="xyz"[m % 3], amplitude=0.25, period_s=2.6 + 0.4 * m)
    s.label("name", title, (0, 3.1))


def lattice(s: Stage, v: Json) -> None:
    n = 3
    gap = 1.35
    s.height = 3.2
    root = s.add("hub", "sphere", "#8fd0ff" if v["crystal"] == "metal" else "#5fbf6a", (0, 0), z=0, radius=0.24)
    order = sorted(((x, y, z) for x in range(n) for y in range(n) for z in range(n)), key=lambda p: (sum(abs(c - 1) for c in p), p))
    for i, (x, y, z) in enumerate(order[1:], 1):
        even = (x + y + z) % 2 == 1
        color = "#8fd0ff" if v["crystal"] == "metal" else ("#5fbf6a" if even else "#b48be0")
        radius = 0.24 if v["crystal"] == "metal" or even else 0.36
        atom_id = s.add(f"a{i}", "sphere", color, ((x - 1) * gap, (y - 1) * gap), z=round((z - 1) * gap, 3), radius=radius, parent=root)
        s.keys(atom_id, "scale", (0, 0.01), (max(0.001, i / 27 * max(0.05, s.build)), 0.01), (min(0.99, i / 27 * max(0.05, s.build) + 0.08), 1), (1, 1))
    for i in range(n):
        for j in range(n):
            a, b = (i - 1) * gap, (j - 1) * gap
            for name, p, q in (("x", [-gap, a, b], [gap, a, b]), ("y", [a, -gap, b], [a, gap, b]), ("z", [a, b, -gap], [a, b, gap])):
                s.objects.append({"id": f"r{name}{i}{j}", "kind": "rod", "color": "#9aa3b5", "from": p, "to": q, "width": 0.05, "parent": root})
    s.move("spin", root, axis="y", turns_per_s=v["spin"])
    s.label("name", ("Kisi garam dapur, NaCl", "Table salt lattice, NaCl") if v["crystal"] == "salt" else ("Kisi kubus sederhana", "Simple cubic lattice"), (0, 3.1))


def dna(s: Stage, v: Json) -> None:
    n = v["pairs"]
    r = 1.05
    step = 5.0 / n
    s.height, s.look, s.dist = 0.8, 0.0, s.dist + 1
    root = s.add("axis", "cylinder", "#39435c", (0, 0.2), z=0, radius_top=0.03, radius_bottom=0.03, height=5.0)
    colors = [("#e4572e", "#ffd34d"), ("#4aa3d6", "#5fbf6a")]
    for i in range(n):
        a = math.radians(v["twist"] * i)
        y = round(-2.5 + step * (i + 0.5), 3)
        p = [round(r * math.cos(a), 3), y, round(r * math.sin(a), 3)]
        q = [-p[0], y, -p[2]]
        left, right = colors[(i * 5 // 3) % 2]
        for name, end, color in (("a", p, left), ("b", q, right)):
            s.objects.append({"id": f"r{name}{i}", "kind": "rod", "color": color, "from": [0, y, 0], "to": end, "width": 0.14, "parent": root})
            s.objects.append({"id": f"s{name}{i}", "kind": "sphere", "color": "#c9d3e6" if name == "a" else "#8d99c9", "position": end, "radius": 0.2, "parent": root})
    s.move("spin", root, axis="y", turns_per_s=v["spin"])
    s.label("name", ("Heliks ganda DNA", "DNA double helix"), (0, 3.35))


def cell(s: Stage, v: Json) -> None:
    plant = v["kind"] == "plant"
    c = (0.0, 0.75)
    rx, ry = (4.4, 2.3) if s.wide else (2.3, 2.45)
    if plant:
        s.area("wall", "#4f8a4a", [(-rx - 0.12, c[1] - ry), (rx + 0.12, c[1] - ry), (rx + 0.12, c[1] + ry), (-rx - 0.12, c[1] + ry)], -3)
        s.area("body", "#b9dca0", [(-rx + 0.08, c[1] - ry + 0.18), (rx - 0.08, c[1] - ry + 0.18), (rx - 0.08, c[1] + ry - 0.18), (-rx + 0.08, c[1] + ry - 0.18)], -2)
        s.add("vacuole", "ellipse", "#8fd0ea", (rx * 0.3, c[1] - ry * 0.25), 0, radius=[rx * 0.5, ry * 0.48])
    else:
        s.add("wall", "ellipse", "#d98a6a", c, -3, radius=[rx, ry])
        s.add("body", "ellipse", "#f6d3bd", c, -2, radius=[rx - 0.12, ry - 0.12])
    nucleus = (-rx * 0.38, c[1] + ry * 0.35)
    s.ball("nucleus", "#7a5aa8", nucleus, 0.62, 2)
    s.ball("nucleolus", "#4b3372", (nucleus[0] + 0.12, nucleus[1] + 0.08), 0.22, 4)
    spots = [(-0.55, -0.55), (0.45, 0.62), (-0.05, -0.8), (0.72, 0.25)][: v["organelles"]]
    for i, (u, w) in enumerate(spots):
        at = (rx * u, c[1] + ry * w)
        s.add(f"mito{i}", "ellipse", "#d9623f", at, 1 + i * 0.5, radius=[0.36, 0.19], rotation=[0, 0, 25 * (i - 1)])
        s.move("oscillate", f"mito{i}", property="position", axis="xy"[i % 2], amplitude=0.08, period_s=3 + i)
        if plant:
            s.add(f"chloro{i}", "ellipse", "#3f8a3c", (at[0] + 0.1, at[1] + (0.5 if w < 0 else -0.5)), 1.2 + i * 0.5, radius=[0.32, 0.17])
    for i in range(10):
        a = i * 2.4
        s.ball(f"ribo{i}", "#8a6a4f", (c[0] + rx * 0.8 * math.cos(a) * (0.5 + 0.05 * i), c[1] + ry * 0.8 * math.sin(a) * (0.5 + 0.05 * i)), 0.05, 0.8)
    s.label("nucleus", ("Inti sel", "Nucleus"), (-rx * 0.45, 3.75), nucleus, 0.1)
    s.label("mito", ("Mitokondria", "Mitochondrion"), (-rx * 0.45, -2.2), (rx * spots[0][0], c[1] + ry * spots[0][1]), 0.4)
    if plant:
        s.label("vacuole", ("Vakuola", "Vacuole"), (rx * 0.35, c[1] - ry * 0.25), None, 0.6)
        s.label("wall", ("Dinding sel", "Cell wall"), (rx * 0.5, 3.75), (rx * 0.75, c[1] + ry - 0.05), 0.8)
    else:
        s.label("membrane", ("Membran sel", "Cell membrane"), (rx * 0.45, 3.75), (rx * 0.5, c[1] + ry * 0.85), 0.7)


def magnet(s: Stage, v: Json) -> None:
    c = (0.0, 0.75)
    long = 1.0
    s.add("north", "rect", "#d9362b", (c[0], c[1] + long / 2), 2, size=[0.7, long])
    s.add("south", "rect", "#3f6fd1", (c[0], c[1] - long / 2), 2, size=[0.7, long])
    for i in range(v["lines"]):
        k = (i + 1) / v["lines"]
        for side in (-1, 1):
            rx = (s.half * 0.95 if not s.wide else 4.2) * k / 2
            ry = 0.95 + 1.35 * k
            loop = ring((side * rx, c[1]), rx, ry, 11, 180 - side * 25 if side > 0 else 25, -310 if side > 0 else 310)
            tag = "l" if side < 0 else "r"
            for j in range(len(loop) - 1):
                if len(s.objects) < 50:
                    s.stroke(f"f{tag}{i}-{j}", "#9fb7c9", loop[j], loop[j + 1], -1 - i, "line", 0.03, opacity=0.7)
            s.flow(f"go{tag}{i}", "#ffd34d", loop, 1, 3, 0.07, 1)
    s.add("n-txt", "label", "#ffffff", (c[0], c[1] + 0.5), 4, text="N" if v["language"] == "en" else "U", font_size=0.55)
    s.add("s-txt", "label", "#ffffff", (c[0], c[1] - 0.5), 4, text="S", font_size=0.55)
    s.label("field", ("Garis medan magnet", "Magnetic field lines"), (0, 3.85))


def refraction(s: Stage, v: Json) -> None:
    media = {"water": (("Air", "Water"), 1.333, "#2f7fb5"), "glass": (("Kaca", "Glass"), 1.52, "#8fb8c9"), "diamond": (("Intan", "Diamond"), 2.42, "#b7c9e8")}
    name, index, color = media[v["medium"]]
    a = math.radians(v["angle"])
    b = math.asin(math.sin(a) / index)
    y0 = 0.7
    s.band("dense", color, [(-s.half * 1.6, y0), (s.half * 1.6, y0)], -5.8, -2)
    reach = min(3.1, s.half * 0.95 / max(0.2, math.sin(a)))
    start = (-reach * math.sin(a), y0 + reach * math.cos(a))
    end = (2.9 * math.sin(b), y0 - 2.9 * math.cos(b))
    s.stroke("normal", s.ink, (0, y0 + 2.6), (0, y0 - 2.7), 1, "line", 0.025, opacity=0.6)
    s.stroke("ray-in", "#ffd34d", start, (0, y0), 3, "line", 0.09)
    s.stroke("ray-out", "#ff8c5a", (0, y0), end, 3, "arrow", 0.09)
    s.flow("photon", "#ffffff", [start, (0, y0)], 3, 3, 0.09, 4)
    s.flow("photon2", "#ffffff", [(0, y0), end], 3, 3, 0.09, 4)
    deg = math.degrees(b)
    shown = f"{deg:.1f}°" if v["language"] == "en" else f"{deg:.1f}°".replace(".", ",")
    s.label("in", (f"Sudut datang {v['angle']:g}°", f"Incidence {v['angle']:g}°"), (s.half * 0.42, y0 + 2.3), None, 0.2)
    s.label("out", (f"Sudut bias {shown}", f"Refraction {shown}"), (-s.half * 0.45, y0 - 2.0), None, 0.6)
    s.label("air", ("Udara, n = 1", "Air, n = 1"), (s.half * 0.5, y0 + 0.5))
    n_text = f"{index:g}" if v["language"] == "en" else f"{index:g}".replace(".", ",")
    s.label("dense", (f"{name[0]}, n = {n_text}", f"{name[1]}, n = {n_text}"), (-s.half * 0.5, y0 - 0.6))
    s.v = {**s.v, "note": "off"}  # the angles follow Snell's law


def wave(s: Stage, v: Json) -> None:
    n = 22 if s.wide else 17
    w = s.half * 0.95
    longitudinal = v["kind"] == "longitudinal"
    y = 0.9
    period = 1 / v["frequency"]
    for i in range(n):
        x = w * (2 * i / (n - 1) - 1)
        phase = round((360 - 360 * v["wavelengths"] * i / (n - 1)) % 360, 2)
        if longitudinal:
            for row in range(3 if not s.wide else 2):
                dot = s.ball(f"p{i}-{row}", "#8fd0ff", (x, y + (row - 1) * 0.7), 0.09, row)
                s.move("oscillate", dot, property="position", axis="x", amplitude=round(w / n * 1.6 * v["amplitude"], 3), period_s=period, phase_deg=phase)
        else:
            dot = s.ball(f"p{i}", "#ffd34d" if i == n // 2 else "#8fd0ff", (x, y), 0.13 if i != n // 2 else 0.18, 0)
            s.move("oscillate", dot, property="position", axis="y", amplitude=round(1.5 * v["amplitude"], 3), period_s=period, phase_deg=phase)
    if not longitudinal:
        s.stroke("rest", s.ink, (-w, y), (w, y), -1, "line", 0.02, opacity=0.4)
    s.stroke("travel", "#ff8c5a", (-w * 0.5, -1.35), (w * 0.5, -1.35), 3, width=0.09)
    s.label("travel", ("Arah rambat", "Direction of travel"), (0, -1.95))
    s.label("kind", ("Gelombang longitudinal", "Longitudinal wave") if longitudinal else ("Gelombang transversal", "Transverse wave"), (0, 3.6))


def pendulum(s: Stage, v: Json) -> None:
    n = v["count"]
    s.add("beam", "rect", "#8a6a4f", (0, 3.6), 0, size=[s.half * 1.7, 0.18])
    for i in range(n):
        x = 0.0 if n == 1 else s.half * 1.3 * (i / (n - 1) - 0.5)
        meters = v["length_m"] * (1 if n == 1 else (1 - 0.22 * i))
        period = 2 * math.pi * math.sqrt(meters / 9.81)
        long = 4.4 * meters / v["length_m"]
        pivot = s.ball(f"pivot{i}", "#d8caa6", (x, 3.5), 0.08, 1 + i)
        s.objects.append({"id": f"cord{i}", "kind": "rod", "color": s.ink, "from": [0, 0, 0], "to": [0, round(-long, 3), 0], "width": 0.035, "parent": pivot})
        s.objects.append({"id": f"bob{i}", "kind": "sphere", "color": ("#e4572e", "#ffd34d", "#4aa3d6")[i % 3], "position": [0, round(-long, 3), 0.02], "radius": 0.34 if n == 1 else 0.25, "parent": pivot})
        s.move("oscillate", pivot, property="rotation", axis="z", amplitude=v["swing"], period_s=round(period, 3), phase_deg=90, damping=v["damping"])
        value = f"{period:.1f}" if v["language"] == "en" else f"{period:.1f}".replace(".", ",")
        s.label(f"t{i}", (f"T = {value} s", f"T = {value} s"), (x, 4.0) if n > 1 else (0, -1.85))


def circuit(s: Stage, v: Json) -> None:
    x, top, low = s.half * 0.75, 2.8, -1.1
    corners = [(-x, low), (-x, top), (x, top), (x, low)]
    for i in range(4):
        s.stroke(f"wire{i}", "#c98a4e", corners[i], corners[(i + 1) % 4], 0, "line", 0.09)
    mid = (top + low) / 2
    s.add("cell-hi", "rect", "#e4572e", (-x, mid + 0.25), 2, size=[0.6, 0.5])
    s.add("cell-lo", "rect", "#3a3f4d", (-x, mid - 0.25), 2, size=[0.6, 0.5])
    closed = v["switch"] == "closed"
    n = v["bulbs"]
    for i in range(n):
        at = (x * (2 * (i + 1) / (n + 1) - 1), top)
        if closed:
            s.add(f"glow{i}", "circle", "#ffe9a8", at, 1, radius=0.62, opacity=round(0.6 / n + 0.1, 2))
        s.ball(f"bulb{i}", "#ffd34d" if closed else "#8d99ae", at, 0.32, 2)
    s.add("gap", "rect", s.back, (0, low), 1, size=[0.9, 0.2])
    s.stroke("lever", "#d8dde8", (-0.45, low), (0.45, low) if closed else (0.35, low + 0.5), 2, "line", 0.1)
    if closed:
        path = [(-x, mid), (-x, low), (x, low), (x, top), (-x, top), (-x, mid)]
        s.flow("electron", "#4aa3d6", path, 8, 2, 0.09, 3)
        s.label("flow", ("Elektron mengalir", "Electrons flow"), (0, 0.9), None, 0.4)
    else:
        s.label("flow", ("Arus terputus", "Circuit is open"), (0, 0.9), None, 0.4)
    s.label("cell", ("Baterai", "Battery"), (-x + 0.95, mid + 0.7), None)
    s.label("bulb", ("Lampu", "Bulb"), (0, top + 0.95), None)
    s.label("switch", ("Sakelar", "Switch"), (0, low - 0.6), None)


def pipe_flow(s: Stage, v: Json) -> None:
    w = s.half * 1.2
    y, r = 0.8, 1.15
    neck = r * v["neck"]
    n = s.half * 0.3
    upper = [(-w, y + r), (-n * 2, y + r), (-n, y + neck), (n, y + neck), (n * 2, y + r), (w, y + r)]
    s.area("fluid", "#2f7fb5", [*upper, *[(x, 2 * y - yy) for x, yy in reversed(upper)]], -2)
    for i in range(5):
        for side, tag in ((1, "t"), (-1, "b")):
            a, b = upper[i], upper[i + 1]
            s.stroke(f"wall{tag}{i}", "#c9d3e6", (a[0], y + side * (a[1] - y)), (b[0], y + side * (b[1] - y)), 0, "line", 0.08)
    for k in range(5):
        u = (k - 2) / 2.6
        # Equal spacing in time: the neck gets fewer path points because the flow is faster there.
        path = [(-w, y + u * r), (-w * 0.72, y + u * r), (-n * 2, y + u * r), (n, y + u * neck), (n * 2, y + u * r), (w * 0.72, y + u * r), (w, y + u * r)]
        s.flow(f"dye{k}", "#dff3fb", path, 3, 3, 0.07, 2)
    s.label("slow", ("Lebar: lambat, tekanan tinggi", "Wide: slow, high pressure"), (0, 3.0), (-s.half * 0.75, y + r - 0.1), 0.2)
    s.label("fast", ("Sempit: cepat, tekanan rendah", "Narrow: fast, low pressure"), (0, -1.3), (0, y - neck - 0.05), 0.6)


def heat(s: Stage, v: Json) -> None:
    n = 9
    w = s.half * 0.92
    y = 0.8
    size = 2 * w / n
    ramp = ["#ff5a2c", "#ff7a3c", "#ff9a52", "#f5b57a", "#d9bfa0", "#b9c0c4", "#9ab8d6", "#7fa9dc", "#6a9be0"]
    speed = {"metal": 1.0, "stone": 0.55, "wood": 0.25}[v["material"]]
    for i in range(n):
        bar = s.add(f"bar{i}", "rect", ramp[-1], (-w + size * (i + 0.5), y), 0, size=[round(size * 1.01, 3), 1.1])
        warm = ramp[min(n - 1, round(i / speed))]
        at = min(0.9, 0.08 + 0.75 * i / n)
        first = [(0.0, ramp[-1])]
        s.keys(bar, "color", *first, (at, ramp[-1]), (min(0.99, at + 0.25), warm), (1, warm))
        dot = s.ball(f"atom{i}", "#ffffff", (-w + size * (i + 0.5), y), 0.11, 2)
        s.move("oscillate", dot, property="position", axis="y", amplitude=round(0.3 / (1 + i / (2 * speed)), 3), period_s=0.4)
    for i in range(3):
        flame = s.area(f"flame{i}", ("#ff7a3c", "#ffb347", "#ff5a2c")[i], [(-0.2, 0), (0.2, 0), (0.04, 0.85)], 1 + i)
        z = s.depth(1 + i)
        s.keys(flame, "position", (0, [round(-w + 0.1 + 0.22 * i, 3), -0.75, z]), (1, [round(-w + 0.12 + 0.22 * i, 3), -0.7, z]))
        s.move("oscillate", flame, property="rotation", axis="z", amplitude=7, period_s=0.7 + 0.2 * i)
    s.stroke("go", "#ffd34d", (-w * 0.5, 1.95), (w * 0.6, 1.95), 4, width=0.1)
    s.label("go", ("Panas merambat", "Heat travels"), (0, 2.55), None, 0.2)
    names: dict[str, Pair] = {"metal": ("Logam: konduktor baik", "Metal: good conductor"), "stone": ("Batu: konduktor sedang", "Stone: fair conductor"), "wood": ("Kayu: isolator", "Wood: insulator")}
    s.label("material", names[v["material"]], (0, -1.55), None)


# --- the catalogue ----------------------------------------------------------------------------------

FLAT = ("layered", "flat")
SOLID = ("perspective",)
FAMILIES: dict[str, Family] = {
    f.id: f
    for f in (
        Family("volcano", "geology.volcanology", ("Penampang gunung api", "Volcano cutaway"), "process",
               ("gunung api", "gunung berapi", "volcano", "magma", "lava", "erupsi", "letusan", "eruption", "dapur magma", "magma chamber", "kawah"),
               FLAT, "sky", {"activity": choice("quiet", "quiet", "eruption"), "steepness": number(1.6, 0.8, 2.4), "layers": integer(4, 2, 6), "magma_flow": integer(5, 1, 8)}, volcano),
        Family("earth_interior", "geology.structure", ("Lapisan dalam Bumi", "Earth interior"), "structure",
               ("lapisan bumi", "interior bumi", "earth interior", "inti bumi", "earth core", "mantel", "mantle", "kerak bumi", "crust"),
               FLAT, "night", {"explode": number(1.4, 0.2, 2.5), "convection": choice("on", "on", "off")}, earth_interior),
        Family("fault", "geology.tectonics", ("Pergeseran sesar", "Fault displacement"), "process",
               ("sesar", "patahan", "fault", "normal fault", "reverse fault", "strike-slip", "sesar geser", "gempa tektonik"),
               ("layered", "flat", "perspective"), "sky", {"kind": choice("normal", "normal", "reverse", "strike_slip"), "dip": number(60, 35, 85), "slip": number(1.0, 0.2, 1.8), "layers": integer(5, 3, 7)}, fault),
        Family("plate_boundary", "geology.tectonics", ("Batas lempeng", "Plate boundary"), "process",
               ("lempeng", "tektonik", "tectonic", "plate", "subduksi", "subduction", "tumbukan benua", "continental collision", "pembentukan gunung", "mountain formation", "pemekaran", "palung", "busur gunung api"),
               FLAT, "sky", {"boundary": choice("subduction", "subduction", "collision", "divergent"), "opening": number(0.5, 0.1, 1.2)}, plates),
        Family("folds", "geology.structure", ("Lipatan batuan", "Rock folds"), "process",
               ("lipatan", "fold", "antiklin", "anticline", "sinklin", "syncline"),
               FLAT, "sky", {"amplitude": number(0.6, 0.1, 1.0), "waves": number(0.8, 0.4, 1.6), "layers": integer(6, 3, 7)}, folds),
        Family("seismic_waves", "geology.seismology", ("Gelombang gempa", "Seismic waves"), "process",
               ("gempa", "earthquake", "seismik", "seismic", "episentrum", "epicentre", "hiposentrum"),
               FLAT, "sky", {"depth": number(2.4, 0.8, 3.4), "fronts": integer(5, 2, 8)}, seismic),
        Family("strata", "geology.sedimentology", ("Lapisan sedimen", "Sedimentary layers"), "process",
               ("sedimen", "sedimentary", "strata", "stratigrafi", "lapisan batuan", "pengendapan", "deposition", "fosil"),
               FLAT, "sky", {"mode": choice("deposition", "deposition", "section"), "layers": integer(6, 3, 7), "wobble": number(0.08, 0, 0.25)}, strata),
        Family("karst_cave", "geology.karst", ("Pembentukan gua karst", "Karst cave formation"), "process",
               ("gua", "cave", "karst", "stalaktit", "stalactite", "stalagmit", "stalagmite", "batu gamping", "limestone"),
               FLAT, "sky", {"cave_size": number(0.9, 0.5, 1.1), "dripstones": integer(5, 2, 6)}, karst),
        Family("landslide", "geology.mass_movement", ("Longsor", "Landslide"), "process",
               ("longsor", "landslide", "erosi", "erosion", "lereng", "slope", "pelapukan", "weathering"),
               FLAT, "sky", {"slope": number(38, 20, 55)}, landslide),
        Family("cycle", "geology.petrology", ("Siklus alam", "Natural cycle"), "process",
               ("siklus batuan", "rock cycle", "batuan beku", "igneous", "metamorf", "metamorphic", "siklus karbon", "carbon cycle", "evolusi bintang", "stellar evolution", "star life", "siklus hidup bintang"),
               FLAT, "night", {"subject": choice("rock", "rock", "carbon", "star")}, cycle),
        Family("water_cycle", "geography.hydrology", ("Siklus air", "Water cycle"), "process",
               ("siklus air", "water cycle", "hidrologi", "hydrological", "penguapan", "evaporation", "hujan", "air tanah", "groundwater"),
               FLAT, "sky", {"rate": integer(3, 2, 4)}, water_cycle),
        Family("river", "geography.hydrology", ("Bentuk sungai", "River forms"), "process",
               ("sungai", "river", "meander", "delta", "muara", "daerah aliran sungai", "river basin", "anak sungai"),
               FLAT, "sky", {"form": choice("delta", "delta", "meander", "basin"), "branches": integer(5, 2, 7), "bend": number(1.0, 0.3, 1.2)}, river),
        Family("ocean_floor", "geography.oceanography", ("Penampang dasar laut", "Ocean floor section"), "structure",
               ("dasar laut", "ocean floor", "seafloor", "paparan benua", "continental shelf", "palung laut", "ocean trench", "batimetri", "bathymetry"),
               FLAT, "sky", {"trench": choice("on", "on", "off"), "sediment": integer(5, 1, 8)}, ocean_floor),
        Family("convection", "geography.climatology", ("Sel konveksi", "Convection cell"), "process",
               ("konveksi", "convection", "arus laut", "ocean current", "sirkulasi", "circulation", "angin", "wind", "angin laut", "sea breeze"),
               FLAT, "night", {"medium": choice("sea_breeze", "sea_breeze", "ocean", "mantle", "pot"), "particles": integer(10, 4, 16)}, convection),
        Family("atmosphere", "geography.climatology", ("Lapisan atmosfer", "Atmospheric layers"), "structure",
               ("atmosfer", "atmosphere", "troposfer", "troposphere", "stratosfer", "stratosphere", "ozon", "lapisan udara"),
               FLAT, "night", {"layers": integer(5, 2, 5)}, atmosphere),
        Family("island", "geography.landform", ("Terbentuknya pulau vulkanik", "Volcanic island formation"), "process",
               ("pulau", "island", "kepulauan", "archipelago", "pulau vulkanik", "volcanic island", "gunung api bawah laut", "submarine volcano", "seamount"),
               FLAT, "sky", {"stages": integer(4, 2, 6), "height": number(2.9, 1.8, 3.4)}, island),
        Family("glacier", "geography.cryosphere", ("Gerak gletser", "Glacier movement"), "process",
               ("gletser", "glacier", "es abadi", "morena", "moraine", "zaman es", "ice age"),
               FLAT, "sky", {"speed": integer(2, 1, 4)}, glacier),
        Family("orbits", "science.astronomy", ("Orbit planet", "Planet orbits"), "process",
               ("orbit", "tata surya", "solar system", "planet", "revolusi bumi", "mengelilingi matahari", "kepler"),
               ("perspective", "layered", "flat"), "night", {"planets": integer(3, 1, 8), "eccentricity": number(0.0, 0.0, 0.6), "years": integer(1, 1, 3)}, orbits),
        Family("planet_compare", "science.astronomy", ("Perbandingan ukuran planet", "Planet size comparison"), "comparison",
               ("ukuran planet", "planet size", "perbandingan planet", "jupiter", "saturnus", "mars", "diameter"),
               FLAT, "night", {"first": choice("earth", "mercury", "venus", "earth", "mars", "jupiter", "saturn", "uranus", "neptune"), "second": choice("mars", "mercury", "venus", "earth", "mars", "jupiter", "saturn", "uranus", "neptune")}, compare_planets),
        Family("moon_phases", "science.astronomy", ("Fase Bulan", "Phases of the Moon"), "process",
               ("fase bulan", "moon phase", "lunar phase", "purnama", "full moon", "bulan sabit", "bulan baru"),
               FLAT, "night", {}, moon_phases),
        Family("eclipse", "science.astronomy", ("Gerhana", "Eclipse"), "process",
               ("gerhana", "eclipse", "umbra", "penumbra", "gerhana matahari", "solar eclipse", "gerhana bulan", "lunar eclipse"),
               FLAT, "night", {"kind": choice("solar", "solar", "lunar")}, eclipse),
        Family("gravity_well", "science.physics", ("Kelengkungan ruang-waktu", "Gravity well"), "concept",
               ("gravitasi", "gravity", "ruang-waktu", "spacetime", "relativitas", "relativity", "medan gravitasi", "gravitational field"),
               SOLID, "night", {"mass": number(1.3, 0.3, 1.8), "grid": integer(5, 3, 6), "orbits": integer(3, 1, 5)}, gravity),
        Family("impact", "science.astronomy", ("Tumbukan asteroid", "Asteroid impact"), "process",
               ("asteroid", "meteor", "meteorit", "tumbukan", "impact", "kawah tumbukan", "impact crater"),
               FLAT, "dusk", {"crater": number(1.6, 0.8, 2.1), "size": number(0.34, 0.15, 0.6)}, impact),
        Family("atom", "science.chemistry", ("Struktur atom", "Atomic structure"), "structure",
               ("atom", "elektron", "electron", "proton", "neutron", "inti atom", "nucleus", "kulit atom"),
               ("perspective", "layered", "flat"), "night", {"protons": integer(6, 1, 20)}, atom),
        Family("molecule", "science.chemistry", ("Molekul", "Molecule"), "structure",
               ("molekul", "molecule", "ikatan kimia", "chemical bond", "h2o", "co2", "metana", "methane", "amonia"),
               SOLID, "night", {"substance": choice("water", *MOLECULES), "count": integer(1, 1, 4), "spin": number(0.08, 0, 0.5)}, molecule),
        Family("lattice", "geology.mineralogy", ("Kisi kristal", "Crystal lattice"), "structure",
               ("kristal", "crystal", "mineral", "kisi", "lattice", "garam", "salt", "halit", "pertumbuhan kristal"),
               SOLID, "night", {"crystal": choice("salt", "salt", "metal"), "spin": number(0.05, 0, 0.3)}, lattice),
        Family("dna", "science.biology", ("DNA", "DNA"), "structure",
               ("dna", "genetik", "genetic", "gen", "heliks", "helix", "basa nitrogen", "kromosom", "chromosome"),
               SOLID, "night", {"pairs": integer(13, 6, 13), "twist": number(34.3, 20, 45), "spin": number(0.08, 0, 0.4)}, dna),
        Family("cell", "science.biology", ("Sel dan organelnya", "Cell and organelles"), "structure",
               ("sel hewan", "sel tumbuhan", "animal cell", "plant cell", "organel", "organelle", "mitokondria", "mitochondria", "inti sel", "membran sel"),
               FLAT, "paper", {"kind": choice("animal", "animal", "plant"), "organelles": integer(3, 1, 4)}, cell),
        Family("magnetic_field", "science.physics", ("Medan magnet", "Magnetic field"), "concept",
               ("magnet", "medan magnet", "magnetic field", "kutub magnet", "elektromagnetik", "electromagnetic"),
               FLAT, "night", {"lines": integer(2, 1, 3)}, magnet),
        Family("refraction", "science.physics", ("Pembiasan cahaya", "Light refraction"), "process",
               ("pembiasan", "refraction", "cahaya", "light", "optik", "optics", "indeks bias", "snell"),
               FLAT, "night", {"medium": choice("water", "water", "glass", "diamond"), "angle": number(45, 5, 80)}, refraction),
        Family("wave", "science.physics", ("Rambatan gelombang", "Wave propagation"), "process",
               ("gelombang", "wave", "bunyi", "sound", "frekuensi", "frequency", "amplitudo", "transversal", "longitudinal"),
               FLAT, "night", {"kind": choice("transverse", "transverse", "longitudinal"), "frequency": number(0.5, 0.1, 2), "wavelengths": number(2, 0.5, 4), "amplitude": number(0.7, 0.1, 1)}, wave),
        Family("pendulum", "science.physics", ("Bandul", "Pendulum"), "process",
               ("bandul", "pendulum", "ayunan", "osilasi", "oscillation", "periode ayunan"),
               FLAT, "paper", {"count": integer(1, 1, 3), "length_m": number(1.0, 0.25, 4), "swing": number(20, 3, 30), "damping": number(0, 0, 1)}, pendulum),
        Family("circuit", "science.physics", ("Rangkaian listrik", "Electric circuit"), "process",
               ("listrik", "electric", "rangkaian", "circuit", "arus listrik", "electric current", "baterai", "battery"),
               FLAT, "night", {"switch": choice("closed", "closed", "open"), "bulbs": integer(1, 1, 3)}, circuit),
        Family("fluid_flow", "science.physics", ("Aliran fluida", "Fluid flow"), "process",
               ("fluida", "fluid", "bernoulli", "venturi", "tekanan air", "aliran pipa", "pipe flow"),
               FLAT, "night", {"neck": number(0.45, 0.25, 0.9)}, pipe_flow),
        Family("heat_transfer", "science.physics", ("Rambatan panas", "Heat transfer"), "process",
               ("panas", "heat", "konduksi", "conduction", "kalor", "suhu", "konduktor", "isolator", "insulator"),
               FLAT, "night", {"material": choice("metal", "metal", "stone", "wood")}, heat),
    )
}  # fmt: skip


def check(family: Family, values: Json | None) -> Json:
    """Every parameter of a family with the given values over its defaults, or a ValueError."""
    given = values or {}
    spec = family.spec()
    unknown = sorted(set(given) - set(spec))
    if unknown:
        raise ValueError(f"{family.id}: unknown parameter {unknown[0]!r}; it takes {', '.join(spec)}")
    out: Json = {}
    for name, rule in spec.items():
        value = given.get(name, rule["default"])
        if rule["type"] == "string":
            if value not in rule["enum"] or not isinstance(value, str):
                raise ValueError(f"{family.id}: {name} must be one of {', '.join(rule['enum'])}")
        elif (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not rule["min"] <= value <= rule["max"]
            or (rule["type"] == "integer" and value != int(value))
        ):
            kind = "an integer" if rule["type"] == "integer" else "a number"
            raise ValueError(f"{family.id}: {name} must be {kind} from {rule['min']} to {rule['max']}")
        out[name] = int(value) if rule["type"] == "integer" else value
    return out


def expand(
    template: str,
    values: Json | None = None,
    *,
    hide: list[str] | None = None,
    overrides: dict[str, Json] | None = None,
) -> Json:
    """The validated ``compose@1`` scene of one family.

    ``hide`` drops objects with their children and motions; ``overrides`` replaces fields of one
    object (a label's ``text`` or ``position``, a ``color``). The compose contract still decides.
    """
    family = FAMILIES.get(template)
    if family is None:
        raise ValueError(f"unknown template {template!r}; known: {', '.join(FAMILIES)}")
    checked = check(family, values)
    stage = Stage(checked)
    family.draw(stage, checked)
    scene = stage.scene()
    names = {o["id"] for o in scene["objects"]}
    for name in [*(hide or []), *(overrides or {})]:
        if name not in names:
            raise ValueError(f"{template}: no object {name!r}; it has {', '.join(sorted(names))}")
    if len(overrides or {}) > MAX_OVERRIDES:
        raise ValueError(f"{template}: at most {MAX_OVERRIDES} overrides")
    gone = set(hide or [])
    for obj in scene["objects"]:
        if obj.get("parent") in gone:
            gone.add(obj["id"])
        obj.update((overrides or {}).get(obj["id"], {}))
    scene["objects"] = [o for o in scene["objects"] if o["id"] not in gone]
    scene["motions"] = [
        m for m in scene["motions"] if m["target"] not in gone and m.get("leader") not in gone
    ]
    return compose_scene.validate(scene, projections=set(PROJECTIONS))


def find(text: str, projection: str | None = None, limit: int = 5) -> list[Json]:
    """The families whose words appear in a text, best first. No match gives an empty list."""
    plain = f" {' '.join(re.findall(r'[a-z0-9]+', text.casefold()))} "
    found = []
    for family in FAMILIES.values():
        if projection and projection not in family.projections:
            continue
        hits = [
            word
            for word in family.keywords
            if f" {' '.join(re.findall(r'[a-z0-9]+', word.casefold()))} " in plain
        ]
        if hits:
            # A phrase says more than one of its words.
            found.append((sum(len(word.split()) for word in hits), family, hits))
    found.sort(key=lambda item: (-item[0], item[1].id))
    return [
        {"template": f.id, "score": score, "matched": hits, "title": f.title[1], "projections": list(f.projections)}
        for score, f, hits in found[:limit]
    ]
