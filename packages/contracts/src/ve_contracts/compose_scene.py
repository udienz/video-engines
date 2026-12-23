"""Canonical validation for bounded, declarative compose@1 scenes."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any, Never

ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
DIGEST = re.compile(r"[0-9a-f]{64}")
EASE = ("linear", "smooth", "in", "out")


def fail(path: str, reason: str) -> Never:
    raise ValueError(f"compose@1 {path}: {reason}")


def fields(value: Any, path: str, allowed: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        fail(path, "expected an object")
    for key in value:
        if key not in allowed.split():
            fail(path, f"unknown field {key!r}")
    return value


def number(value: Any, path: str, low: float, high: float, integer: bool = False) -> Any:
    if (
        type(value) not in (int, float)
        or (integer and type(value) is not int)
        or not low <= value <= high
        or not math.isfinite(value)
    ):
        fail(path, f"expected {'an integer' if integer else 'a number'} from {low} to {high}")
    return value


def choice(value: Any, path: str, options: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in options:
        fail(path, f"expected one of {', '.join(options)}")
    return value


def match(value: Any, path: str, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        fail(path, f"expected {pattern.pattern}")
    return value


def boolean(value: Any, path: str) -> bool:
    if type(value) is not bool:
        fail(path, "expected a boolean")
    return value


def array(value: Any, path: str, low: int, high: int) -> list[Any]:
    if not isinstance(value, list) or not low <= len(value) <= high:
        fail(path, f"expected an array with {low} to {high} entries")
    return value


def vector(value: Any, path: str, bounds: tuple[tuple[float, float], ...]) -> list[float]:
    return [
        number(v, f"{path}[{i}]", *bounds[i])
        for i, v in enumerate(array(value, path, len(bounds), len(bounds)))
    ]


def coordinates(projection: str) -> tuple[tuple[float, float], ...]:
    depth = {"flat": (-10, 10), "layered": (-30, 5), "perspective": (-50, 50)}
    return ((-50, 50), (-50, 50), depth[projection])


SIZES = {
    "box": "size segments",
    "sphere": "radius",
    "cylinder": "radius_top radius_bottom height segments",
    "cone": "radius height",
    "torus": "radius tube",
    "capsule": "radius height segments",
    "rect": "size",
    "plane": "size",
    "circle": "radius",
    "ellipse": "radius",
    "polygon": "points",
    "line": "from to width",
    "arrow": "from to width",
    "rod": "from to width",
    "label": "text font_size",
    "figure": "body height palette face accessory facing character appearance rig",
    "model": "model size",
}


# A biped may name who it is and carry other colours than the approved ones. `rig` is the digest of
# the registered model that draws it; the package builder writes it, an author never does.
OPTIONAL = ("character", "appearance", "rig")
CHARACTERS = ("man", "woman", "boy", "girl")
APPEARANCE = ("skin", "hair", "top", "bottom")


def object_params(raw: Any, path: str, projection: str) -> dict[str, Any]:
    kind = choice(raw.get("kind") if isinstance(raw, dict) else None, f"{path}.kind", tuple(SIZES))
    if (kind == "torus" and projection == "flat") or (
        kind == "model" and projection != "perspective"
    ):
        fail(path, f"{kind} is unavailable for {projection}")
    common = "id kind parent position rotation scale color opacity edges"
    obj = fields(raw, path, f"{common} {SIZES[kind]}")
    bounds = coordinates(projection)
    out = {
        "id": match(obj.get("id"), f"{path}.id", ID),
        "kind": kind,
        "position": vector(obj.get("position", [0, 0, 0]), f"{path}.position", bounds),
        "rotation": vector(obj.get("rotation", [0, 0, 0]), f"{path}.rotation", ((-360, 360),) * 3),
        "scale": number(obj.get("scale", 1), f"{path}.scale", 0.01, 20),
        "opacity": number(obj.get("opacity", 1), f"{path}.opacity", 0.15, 1),
        "edges": boolean(obj.get("edges", False), f"{path}.edges"),
    }
    if "parent" in obj:
        out["parent"] = match(obj["parent"], f"{path}.parent", ID)
    if kind not in ("figure", "model") or "color" in obj:
        out["color"] = match(obj.get("color"), f"{path}.color", COLOR)
    for key in SIZES[kind].split():
        val = obj.get(key)
        field = f"{path}.{key}"
        if key in OPTIONAL and key not in obj:
            continue
        if key in OPTIONAL and out["body"] != "biped":
            fail(field, "only a biped figure takes this field")
        if key == "size" and kind != "model":
            val = vector(val, field, ((0.01, 50),) * (3 if kind == "box" else 2))
        elif key == "radius" and kind == "ellipse":
            val = vector(val, field, ((0.01, 50),) * 2)
        elif key == "points":
            val = [vector(p, field, bounds[:2]) for p in array(val, field, 3, 24)]
        elif key in ("from", "to"):
            val = vector(val, field, bounds)
        elif key == "segments":
            val = number(obj.get(key, 1), field, 1, 32, integer=True)
        elif key == "text":
            if not isinstance(val, str) or not 1 <= len(val) <= 80 or not val.isprintable():
                fail(field, "expected 1 to 80 printable characters")
        elif key in ("model", "rig"):
            val = match(val, field, DIGEST)
        elif key == "character":
            val = choice(val, field, CHARACTERS)
        elif key == "appearance":
            colours = fields(val, field, " ".join(APPEARANCE))
            val = {name: match(c, f"{field}.{name}", COLOR) for name, c in colours.items()}
        elif key == "palette":
            palette = fields(val, field, "primary secondary skin")
            val = {
                name: match(palette.get(name), f"{field}.{name}", COLOR)
                for name in ("primary", "secondary", "skin")
            }
        elif key == "face":
            val = boolean(obj.get(key, True), field)
        elif key == "body":
            val = choice(val, field, ("biped", "quadruped", "bird", "blob"))
        elif key == "accessory":
            val = choice(
                obj.get(key, "none"), field, ("none", "hat", "cape", "backpack", "glasses")
            )
        elif key == "facing":
            val = choice(obj.get(key, "right"), field, ("left", "right"))
        else:
            low, high = {
                "width": (0.01, 2),
                "font_size": (0.2, 3),
                "radius_top": (0, 50),
                "radius_bottom": (0, 50),
                "size": (0.01, 20),
            }.get(key, (0.01, 50))
            if key == "height" and kind == "figure":
                low, high = 0.5, 6
            val = number(val, field, low, high)
        out[key] = val
    return out


MOTIONS = {
    "keyframes": "property keys ease",
    "oscillate": "property axis amplitude period_s phase_deg damping",
    "spin": "axis turns_per_s",
    "orbit": "center around radius period_s axis",
    "path": "points ease orient",
    "bend": "axis amplitude profile period_s phase_deg damping",
    "follow": "leader point offset",
    "action": "action speed",
}


def motion_params(
    raw: Any, path: str, projection: str, count: int | None, objects: dict[str, Any]
) -> dict[str, Any]:
    kind = choice(
        raw.get("type") if isinstance(raw, dict) else None, f"{path}.type", tuple(MOTIONS)
    )
    motion = fields(raw, path, f"type target sentences t {MOTIONS[kind]}")
    target = match(motion.get("target"), f"{path}.target", ID)
    if target not in objects:
        fail(f"{path}.target", f"unknown id {target!r}")
    obj = objects[target]
    bounds = coordinates(projection)
    out: dict[str, Any] = {"type": kind, "target": target}
    if "t" in motion and "sentences" in motion:
        fail(path, "choose t or sentences")
    if "t" in motion:
        start, end = vector(motion["t"], f"{path}.t", ((0, 1),) * 2)
        if start >= end:
            fail(f"{path}.t", "expected an increasing interval")
        out["t"] = [start, end]
    if "sentences" in motion:
        span = [
            number(v, f"{path}.sentences", 0, count if count is not None else 10_000, True)
            for v in array(motion["sentences"], f"{path}.sentences", 2, 2)
        ]
        if span[0] >= span[1]:
            fail(f"{path}.sentences", "expected an increasing interval")
        out["sentences"] = span

    if kind in ("keyframes", "oscillate"):
        options = ("position", "rotation", "scale", "opacity", "color")
        prop = choice(
            motion.get("property"),
            f"{path}.property",
            options if kind == "keyframes" else options[:2],
        )
        out["property"] = prop
    if kind == "keyframes":
        keys: list[dict[str, Any]] = []
        for i, raw_key in enumerate(array(motion.get("keys"), f"{path}.keys", 2, 32)):
            field = f"{path}.keys[{i}]"
            key = fields(raw_key, field, "t value")
            time = number(key.get("t"), f"{field}.t", 0, 1)
            if keys and keys[-1]["t"] >= time:
                fail(field, "key times must increase")
            val = key.get("value")
            if prop in ("position", "rotation"):
                val = vector(val, field, bounds if prop == "position" else ((-360, 360),) * 3)
            elif prop == "color":
                val = match(val, field, COLOR)
            else:
                val = number(val, field, *((0.01, 20) if prop == "scale" else (0.15, 1)))
            keys.append({"t": time, "value": val})
        out.update(keys=keys, ease=choice(motion.get("ease", "linear"), f"{path}.ease", EASE))
    if kind in ("oscillate", "spin", "orbit", "bend"):
        out["axis"] = choice(
            motion.get("axis"), f"{path}.axis", ("x", "z") if kind == "bend" else ("x", "y", "z")
        )
    if kind in ("oscillate", "orbit", "bend"):
        out["period_s"] = number(motion.get("period_s"), f"{path}.period_s", 0.1, 30)
    if kind in ("oscillate", "bend"):
        ceiling = 20 if motion.get("property") == "position" else 180
        if kind == "bend":
            if obj["kind"] not in ("box", "cylinder", "capsule") or obj["segments"] < 4:
                fail(path, "bend requires a box, cylinder, or capsule with at least four segments")
            ceiling = 0.5 * (obj["size"][1] if obj["kind"] == "box" else obj["height"])
            out["profile"] = choice(
                motion.get("profile", "linear"), f"{path}.profile", ("linear", "quadratic")
            )
        out["amplitude"] = number(motion.get("amplitude"), f"{path}.amplitude", 0, ceiling)
        out["phase_deg"] = number(motion.get("phase_deg", 0), f"{path}.phase_deg", 0, 360)
        out["damping"] = number(motion.get("damping", 0), f"{path}.damping", 0, 5)
    if kind == "spin":
        out["turns_per_s"] = number(motion.get("turns_per_s"), f"{path}.turns_per_s", -5, 5)
    if kind == "orbit":
        if ("center" in motion) == ("around" in motion):
            fail(path, "choose center or around")
        if "center" in motion:
            out["center"] = vector(motion["center"], f"{path}.center", bounds)
        else:
            out["around"] = match(motion["around"], f"{path}.around", ID)
        out["radius"] = number(motion.get("radius"), f"{path}.radius", 0, 50)
    if kind == "path":
        out["points"] = [
            vector(p, f"{path}.points", bounds)
            for p in array(motion.get("points"), f"{path}.points", 2, 16)
        ]
        out["ease"] = choice(motion.get("ease", "linear"), f"{path}.ease", EASE)
        out["orient"] = boolean(motion.get("orient", False), f"{path}.orient")
    if kind == "follow":
        out["leader"] = match(motion.get("leader"), f"{path}.leader", ID)
        out["point"] = choice(motion.get("point", "center"), f"{path}.point", ("top", "center"))
        out["offset"] = vector(motion.get("offset", [0, 0, 0]), f"{path}.offset", bounds)
    if kind == "action":
        if obj["kind"] != "figure":
            fail(path, "action requires a figure")
        out["action"] = choice(
            motion.get("action"),
            f"{path}.action",
            (
                "idle",
                "walk",
                "run",
                "jump",
                "wave",
                "point",
                "look",
                "talk",
                "sit",
                "fall",
                "carry",
            ),
        )
        out["speed"] = number(motion.get("speed", 1), f"{path}.speed", 0.25, 3)
    return out


def camera_params(raw: Any, projection: str) -> dict[str, Any]:
    flat = projection == "flat"
    camera = fields(raw, "camera", "move from to ease")
    moves = ("static", "pan", "zoom") if flat else ("orbit", "dolly", "fly", "static")
    out: dict[str, Any] = {
        "move": choice(camera.get("move", "static"), "camera.move", moves),
        "ease": choice(camera.get("ease", "smooth"), "camera.ease", ("linear", "smooth")),
    }
    for endpoint in ("from", "to"):
        if endpoint not in camera:
            continue
        path = f"camera.{endpoint}"
        pose = fields(
            camera[endpoint], path, "center zoom" if flat else "pos target fov angle dist height"
        )
        resolved: dict[str, Any] = {}
        for key, val in pose.items():
            if key in ("center", "pos", "target"):
                resolved[key] = vector(val, f"{path}.{key}", ((-400, 400),) * (2 if flat else 3))
            else:
                low, high = {"zoom": (0.5, 3), "fov": (10, 100), "dist": (0.01, 400)}.get(
                    key, (-400, 400)
                )
                resolved[key] = number(val, f"{path}.{key}", low, high)
        if (
            not flat
            and out["move"] != "orbit"
            and "pos" not in resolved
            and {"angle", "dist", "height"} & resolved.keys()
        ):
            x, y, z = resolved.get("target", [0, 0, 0])
            angle = resolved.get("angle", 0)
            distance = resolved.get("dist", 8)
            resolved["pos"] = [
                x + math.sin(angle) * distance,
                y + resolved.get("height", 1),
                z + math.cos(angle) * distance,
            ]
        out[endpoint] = resolved
    return out


def overlaps(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if ("sentences" in a) != ("sentences" in b):
        # Allocation of sentences in wall time is only known after alignment.
        return True
    start_a, end_a = a.get("sentences", a.get("t", [0, 1]))
    start_b, end_b = b.get("sentences", b.get("t", [0, 1]))
    return bool(max(start_a, start_b) < min(end_a, end_b))


def validate(
    params: dict[str, Any],
    *,
    projections: set[str],
    sentence_count: int | None = None,
    models: list[str] | None = None,
) -> dict[str, Any]:
    """Return normalized scene data without modifying the input."""
    scene = fields(params, "params", "projection background ground camera objects motions")
    projection = choice(scene.get("projection"), "projection", tuple(sorted(projections)))
    output: dict[str, Any] = {
        "projection": projection,
        "background": match(scene.get("background"), "background", COLOR),
    }
    if "ground" in scene:
        if projection == "flat":
            fail("ground", "ground requires layered or perspective projection")
        ground = fields(scene["ground"], "ground", "color")
        output["ground"] = {"color": match(ground.get("color"), "ground.color", COLOR)}
    if "camera" in scene:
        output["camera"] = camera_params(scene["camera"], projection)
    objects: dict[str, Any] = {}
    depth: dict[str, int] = {}
    needed_models = set()
    rigged = False
    figure_count = 0
    for i, raw in enumerate(array(scene.get("objects"), "objects", 1, 60)):
        path = f"objects[{i}]"
        obj = object_params(raw, path, projection)
        name = obj["id"]
        if name in objects:
            fail(f"{path}.id", f"duplicate id {name!r}")
        if parent := obj.get("parent"):
            if parent not in objects:
                fail(f"{path}.parent", f"unknown id {parent!r}; parents must appear first")
            depth[name] = depth[parent] + 1
            if depth[name] > 4:
                fail(f"{path}.parent", "parent depth exceeds four")
        else:
            depth[name] = 0
        objects[name] = obj
        if obj["kind"] == "model":
            needed_models.add(obj["model"])
        if obj["kind"] == "figure":
            if "rig" in obj:
                needed_models.add(obj["rig"])
                rigged = True
            figure_count += 1
            if figure_count > 8:
                fail(path, "a scene allows at most eight figures")
    if models is not None:
        if projection != "perspective" and not rigged:
            fail("models", "models require perspective projection")
        supplied = [match(v, "models", DIGEST) for v in array(models, "models", 1, 12)]
        if len(supplied) != len(set(supplied)) or set(supplied) != needed_models:
            fail("models", "expected exactly the unique model hashes used by objects")
    elif needed_models:
        fail("models", "missing hashes used by model objects")
    output["objects"] = list(objects.values())
    motions = []
    exclusive: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    dependencies = {
        name: {obj["parent"]} if "parent" in obj else set() for name, obj in objects.items()
    }
    for i, raw in enumerate(array(scene.get("motions", []), "motions", 0, 120)):
        path = f"motions[{i}]"
        motion = motion_params(raw, path, projection, sentence_count, objects)
        kind, target = motion["type"], motion["target"]
        if reference := motion.get("leader", motion.get("around")):
            if reference not in objects:
                fail(path, f"unknown id {reference!r}")
            dependencies[target].add(reference)
        channel = motion["property"] if kind == "keyframes" else kind
        if kind in ("follow", "orbit", "path"):
            channel = "position constraint"
        if kind in ("keyframes", "follow", "orbit", "path"):
            if any(overlaps(motion, previous) for previous in exclusive[target, channel]):
                fail(path, f"overlapping {channel} motions for {target!r}")
            exclusive[target, channel].append(motion)
        motions.append(motion)

    visited: set[str] = set()
    visiting: set[str] = set()

    def visit(name: str) -> None:
        if name in visiting:
            fail("motions", f"cyclic scene dependency at {name!r}")
        if name in visited:
            return
        visiting.add(name)
        for dependency in sorted(dependencies[name]):
            visit(dependency)
        visiting.remove(name)
        visited.add(name)

    for name in objects:
        visit(name)
    output["motions"] = motions
    return output
