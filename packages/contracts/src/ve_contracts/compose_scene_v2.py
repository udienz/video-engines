"""Canonical validation for bounded, declarative compose@2 scenes.

compose@2 keeps the compose@1 vocabulary and adds the three things an asset-backed picture needs:
a ``sprite`` object that draws a verified image file, a ``character`` that composes verified image
parts into a reusable figure with named motion tracks, and typed ``parameters`` so one authored
template renders with several input sets without new renderer code.

The document stays declarative: no expression language, no script, no URL. Every image is named by
its SHA-256 and the bundle carries those bytes; the renderer refuses a file whose digest differs.

Party facts a session may not change:

* ``compose@1`` documents keep validating through :mod:`compose_scene`; nothing here rewrites them.
* A sprite or a character part is an image hash, and the caller must supply exactly the hashes the
  document uses (``assets``): a bundle that carries an extra or a missing file is a mistake, not a
  scene to draw.
* Articulation is a named track over known parts, evaluated on the frame clock. There is no
  skeletal playback and no arbitrary transform program.
* A ``clip`` motion plays the clip a model carries itself: a stretch of it (``from`` and ``to`` in
  clip lengths), or its natural pace. Outside its motions such a model stands still.
* A motion may be bounded by ``words`` of its scene's narration. The render worker turns them into
  ``t`` once the voice is known, so a renderer only ever sees ``t`` or ``sentences``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import Any, Never, cast

try:  # the installed contract package
    from . import compose_scene as v1
except ImportError:  # the vendored runner copy, imported beside compose_scene.py
    import compose_scene as v1  # type: ignore[import-not-found, no-redef]

ID = v1.ID
DIGEST = v1.DIGEST
COLOR = v1.COLOR
EASE = v1.EASE
MAX_PARAMETERS = 24
MAX_PARTS = 24
MAX_TRACKS = 16
MAX_ASSETS = 96  # images of one bundle, and so of one shot
MAX_CLIP_LOOPS = 40
PARAMETER_TYPES = ("number", "integer", "string")
TRACK_PROPERTIES = ("rotation", "position", "scale")


def fail(path: str, reason: str) -> Never:
    raise ValueError(f"compose@2 {path}: {reason}")


def fields(value: Any, path: str, allowed: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        fail(path, "expected an object")
    for key in value:
        if key not in allowed.split():
            fail(path, f"unknown field {key!r}")
    return value


def _shared(call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """A compose@1 helper whose error, if any, reads as a compose@2 error."""
    try:
        return call(*args, **kwargs)
    except ValueError as error:
        raise ValueError(str(error).replace("compose@1 ", "compose@2 ", 1)) from None


def number(value: Any, path: str, low: float, high: float, integer: bool = False) -> Any:
    return _shared(v1.number, value, path, low, high, integer)


def choice(value: Any, path: str, options: tuple[str, ...]) -> str:
    return cast("str", _shared(v1.choice, value, path, options))


def match(value: Any, path: str, pattern: Any) -> str:
    return cast("str", _shared(v1.match, value, path, pattern))


def array(value: Any, path: str, low: int, high: int) -> list[Any]:
    return cast("list[Any]", _shared(v1.array, value, path, low, high))


def vector(value: Any, path: str, bounds: tuple[tuple[float, float], ...]) -> list[float]:
    return cast("list[float]", _shared(v1.vector, value, path, bounds))


def camera_params(value: Any, projection: str) -> dict[str, Any]:
    return cast("dict[str, Any]", _shared(v1.camera_params, value, projection))


def placeholder(value: Any) -> str | None:
    """The parameter name a ``{"param": name}`` value stands for, or None."""
    if isinstance(value, dict) and set(value) == {"param"}:
        name = value["param"]
        if not isinstance(name, str):
            fail("parameters", "a parameter reference needs a name")
        return name
    return None


def declarations(raw: Any) -> dict[str, dict[str, Any]]:
    """The declared parameters, checked as a shape; values are resolved separately."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        fail("parameters", "expected an object")
    if len(raw) > MAX_PARAMETERS:
        fail("parameters", f"at most {MAX_PARAMETERS} parameters")
    out: dict[str, dict[str, Any]] = {}
    for name, spec in raw.items():
        path = f"parameters.{name}"
        if not ID.fullmatch(name):
            fail(path, "expected a lowercase identifier")
        if not isinstance(spec, dict) or set(spec) - {"type", "min", "max", "enum", "default"}:
            fail(path, "expected type, optional bounds, and a default")
        kind = spec.get("type")
        if kind not in PARAMETER_TYPES:
            fail(f"{path}.type", f"expected one of {', '.join(PARAMETER_TYPES)}")
        if "default" not in spec:
            fail(path, "a parameter needs a default")
        check_value(spec["default"], spec, path)
        out[name] = spec
    return out


def parameter_type(spec: dict[str, Any]) -> str:
    raw = spec.get("type")
    return raw if isinstance(raw, str) else "number"


def check_value(value: Any, spec: dict[str, Any], path: str) -> Any:
    """One value against its declaration, so a template can be reused with a different set."""
    kind = parameter_type(spec)
    enum = spec.get("enum")
    if kind == "string":
        if not isinstance(enum, list) or not 1 <= len(enum) <= 32:
            fail(f"{path}.enum", "a string parameter needs one to thirty-two choices")
        if any(not isinstance(choice, str) or not 1 <= len(choice) <= 120 for choice in enum):
            fail(f"{path}.enum", "each choice is one to 120 characters")
        if not isinstance(value, str) or value not in enum:
            fail(path, f"expected one of {', '.join(enum)}")
        return value
    if enum is not None:
        fail(f"{path}.enum", "only a string parameter takes choices")
    low = spec.get("min", -1000)
    high = spec.get("max", 1000)
    if kind == "integer":
        low, high = int(low), int(high)
    return number(value, path, low, high, integer=kind == "integer")


def values_of(declared: dict[str, dict[str, Any]], given: Any) -> dict[str, Any]:
    """The parameter values a scene is compiled with: declared defaults, then overrides."""
    if given is None:
        given = {}
    if not isinstance(given, dict):
        fail("values", "expected an object")
    unknown = sorted(set(given) - set(declared))
    if unknown:
        fail("values", f"unknown parameter {unknown[0]!r}")
    out = {name: spec["default"] for name, spec in declared.items()}
    for name, value in given.items():
        out[name] = check_value(value, declared[name], f"values.{name}")
    return out


def resolve(value: Any, params: dict[str, Any], path: str) -> Any:
    """Replace every ``{"param": name}`` placeholder in a document value."""
    name = placeholder(value)
    if name is not None:
        if name not in params:
            fail(path, f"unknown parameter {name!r}")
        return params[name]
    if isinstance(value, dict):
        return {key: resolve(item, params, f"{path}.{key}") for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, params, f"{path}[{index}]") for index, item in enumerate(value)]
    return value


def base_motion(
    raw: Any,
    path: str,
    projection: str,
    count: int | None,
    objects: dict[str, Any],
) -> dict[str, Any]:
    return cast("dict[str, Any]", _shared(v1.motion_params, raw, path, projection, count, objects))


def v1_object(raw: Any, path: str, projection: str) -> dict[str, Any]:
    return cast("dict[str, Any]", _shared(v1.object_params, raw, path, projection))


def base_object(obj: dict[str, Any], path: str, projection: str) -> dict[str, Any]:
    """The transform every compose@2 object shares, checked the compose@1 way."""
    return {
        "id": match(obj.get("id"), f"{path}.id", ID),
        "kind": choice(obj.get("kind"), f"{path}.kind", ("sprite", "character")),
        "position": vector(
            obj.get("position", [0, 0, 0]), f"{path}.position", v1.coordinates(projection)
        ),
        "rotation": vector(obj.get("rotation", [0, 0, 0]), f"{path}.rotation", ((-360, 360),) * 3),
        "scale": number(obj.get("scale", 1), f"{path}.scale", 0.01, 20),
        "opacity": number(obj.get("opacity", 1), f"{path}.opacity", 0.15, 1),
    }


def sprite_params(raw: Any, path: str, projection: str, assets: set[str]) -> dict[str, Any]:
    if projection == "perspective":
        fail(path, "a sprite needs flat or layered projection; use a model in perspective")
    obj = fields(
        raw,
        path,
        "id kind position rotation scale opacity layer anchor asset size tint",
    )
    out = base_object({**obj, "opacity": 1}, path, projection)
    # A picture may wait unseen until its motion brings it in.
    out["opacity"] = number(obj.get("opacity", 1), f"{path}.opacity", 0, 1)
    out["layer"] = number(obj.get("layer", 0), f"{path}.layer", -20, 20, integer=True)
    out["asset"] = match(obj.get("asset"), f"{path}.asset", DIGEST)
    out["size"] = vector(obj.get("size"), f"{path}.size", ((0.01, 50), (0.01, 50)))
    out["anchor"] = vector(obj.get("anchor", [0.5, 0.5]), f"{path}.anchor", ((0, 1), (0, 1)))
    if "tint" in obj:
        out["tint"] = match(obj["tint"], f"{path}.tint", COLOR)
    assets.add(out["asset"])
    return out


def part_params(raw: Any, path: str, seen: dict[str, int], assets: set[str]) -> dict[str, Any]:
    part = fields(raw, path, "id parent image size anchor position rotation scale")
    name = match(part.get("id"), f"{path}.id", ID)
    if name in seen:
        fail(f"{path}.id", f"duplicate part id {name!r}")
    out: dict[str, Any] = {
        "id": name,
        "image": match(part.get("image"), f"{path}.image", DIGEST),
        "size": vector(part.get("size"), f"{path}.size", ((0.01, 50), (0.01, 50))),
        "anchor": vector(part.get("anchor", [0.5, 0.5]), f"{path}.anchor", ((0, 1), (0, 1))),
        "position": vector(part.get("position", [0, 0]), f"{path}.position", ((-50, 50),) * 2),
        "rotation": number(part.get("rotation", 0), f"{path}.rotation", -360, 360),
        "scale": number(part.get("scale", 1), f"{path}.scale", 0.01, 20),
    }
    if "parent" in part:
        parent = match(part["parent"], f"{path}.parent", ID)
        if parent not in seen:
            fail(f"{path}.parent", f"unknown part {parent!r}; parents must appear first")
        out["parent"] = parent
    assets.add(out["image"])
    seen[name] = len(seen)
    return out


def track_params(raw: Any, path: str, part_ids: set[str]) -> dict[str, Any]:
    """One named track: a property and increasing keys for one part."""
    track = fields(raw, path, "property keys ease")
    prop = choice(track.get("property"), f"{path}.property", TRACK_PROPERTIES)
    keys: list[dict[str, Any]] = []
    for index, raw_key in enumerate(array(track.get("keys"), f"{path}.keys", 2, 32)):
        field = f"{path}.keys[{index}]"
        key = fields(raw_key, field, "t value")
        time = number(key.get("t"), f"{field}.t", 0, 1)
        if keys and keys[-1]["t"] >= time:
            fail(field, "key times must increase")
        value = key.get("value")
        if prop == "position":
            value = vector(value, field, ((-50, 50), (0, 50)))
        elif prop == "rotation":
            value = number(value, field, -360, 360)
        else:
            value = number(value, field, 0.01, 20)
        keys.append({"t": time, "value": value})
    return {
        "property": prop,
        "keys": keys,
        "ease": choice(track.get("ease", "linear"), f"{path}.ease", EASE),
    }


def character_params(raw: Any, path: str, projection: str, assets: set[str]) -> dict[str, Any]:
    if projection == "perspective":
        fail(path, "a character needs flat or layered projection; a model is static in perspective")
    obj = fields(
        raw,
        path,
        "id kind parent position rotation scale opacity layer parts actions",
    )
    out = base_object(obj, path, projection)
    if "parent" in obj:
        out["parent"] = match(obj["parent"], f"{path}.parent", ID)
    out["layer"] = number(obj.get("layer", 0), f"{path}.layer", -20, 20, integer=True)
    seen: dict[str, int] = {}
    parts = [
        part_params(part, f"{path}.parts[{index}]", seen, assets)
        for index, part in enumerate(array(obj.get("parts"), f"{path}.parts", 1, MAX_PARTS))
    ]
    out["parts"] = parts
    raw_actions = obj.get("actions", {})
    if not isinstance(raw_actions, dict):
        fail(f"{path}.actions", "expected an object")
    if len(raw_actions) > MAX_TRACKS:
        fail(f"{path}.actions", f"at most {MAX_TRACKS} tracks")
    actions: dict[str, dict[str, dict[str, Any]]] = {}
    for name, tracks in raw_actions.items():
        action_path = f"{path}.actions.{name}"
        if not ID.fullmatch(name):
            fail(action_path, "expected a lowercase track name")
        if not isinstance(tracks, dict) or not 1 <= len(tracks) <= MAX_PARTS:
            fail(action_path, "expected one track per moving part")
        resolved: dict[str, dict[str, Any]] = {}
        for part_name, track in tracks.items():
            if part_name not in seen:
                fail(action_path, f"unknown part {part_name!r}")
            resolved[part_name] = track_params(track, f"{action_path}.{part_name}", set(seen))
        actions[name] = resolved
    out["actions"] = actions
    return out


def object_params(raw: Any, path: str, projection: str, assets: set[str]) -> dict[str, Any]:
    kind = raw.get("kind") if isinstance(raw, dict) else None
    if kind == "sprite":
        return sprite_params(raw, path, projection, assets)
    if kind == "character":
        return character_params(raw, path, projection, assets)
    # compose@1 objects (primitives, figure, label, model) keep their own validator.
    return v1_object(raw, path, projection)


def interval(motion: dict[str, Any], path: str, count: int | None) -> dict[str, Any]:
    """The ``t`` or ``sentences`` bounds of a motion, checked."""
    if "t" in motion and "sentences" in motion:
        fail(path, "choose t or sentences")
    if "t" in motion:
        start, end = vector(motion["t"], f"{path}.t", ((0, 1), (0, 1)))
        if start >= end:
            fail(f"{path}.t", "expected an increasing interval")
        return {"t": [start, end]}
    if "sentences" in motion:
        limit = count if count is not None else 10_000
        span = [
            number(value, f"{path}.sentences", 0, limit, integer=True)
            for value in array(motion["sentences"], f"{path}.sentences", 2, 2)
        ]
        if span[0] >= span[1]:
            fail(f"{path}.sentences", "expected an increasing interval")
        return {"sentences": span}
    return {}


def clip_params(raw: dict[str, Any], path: str, count: int | None) -> dict[str, Any]:
    """A stretch of the clip a model carries, or its natural pace when it names none."""
    motion = fields(raw, path, "type target from to ease sentences t")
    out: dict[str, Any] = {"type": "clip", "target": motion["target"]}
    if ("from" in motion) != ("to" in motion):
        fail(path, "a stretch of the clip needs from and to")
    if "from" in motion:
        out["from"] = number(motion["from"], f"{path}.from", 0, MAX_CLIP_LOOPS)
        out["to"] = number(motion["to"], f"{path}.to", 0, MAX_CLIP_LOOPS)
        if out["to"] <= out["from"]:
            fail(path, "to must be later than from")
        out["ease"] = choice(motion.get("ease", "linear"), f"{path}.ease", EASE)
    return {**out, **interval(motion, path, count)}


def fading(
    raw: dict[str, Any], path: str, projection: str, count: int | None, objects: dict[str, Any]
) -> dict[str, Any]:
    """Keyframes of a picture, which may fade away completely; a shape stays faintly visible."""
    keys = raw.get("keys")
    if raw.get("property") != "opacity" or not isinstance(keys, list):
        return base_motion(raw, path, projection, count, objects)
    values = [
        number(key.get("value") if isinstance(key, dict) else None, f"{path}.keys[{n}]", 0, 1)
        for n, key in enumerate(keys)
    ]
    shown = {**raw, "keys": [{**key, "value": max(0.15, key["value"])} for key in keys]}
    out = base_motion(shown, path, projection, count, objects)
    for key, value in zip(out["keys"], values, strict=True):
        key["value"] = value
    return out


def motion_params(
    raw: Any,
    path: str,
    projection: str,
    count: int | None,
    objects: dict[str, Any],
) -> dict[str, Any]:
    """A compose@1 motion, plus what compose@2 adds: words, a character's action, a clip."""
    if isinstance(raw, dict) and "words" in raw:
        if "t" in raw or "sentences" in raw:
            fail(path, "choose t, sentences or words")
        rest = {key: value for key, value in raw.items() if key != "words"}
        span = [
            number(value, f"{path}.words", 0, 10_000, integer=True)
            for value in array(raw["words"], f"{path}.words", 2, 2)
        ]
        if span[0] >= span[1]:
            fail(f"{path}.words", "expected an increasing interval")
        return {**motion_params(rest, path, projection, count, objects), "words": span}
    kind = raw.get("type") if isinstance(raw, dict) else None
    target = raw.get("target") if isinstance(raw, dict) else None
    obj = objects.get(target) if isinstance(target, str) else None
    if kind == "clip":
        if obj is None or obj["kind"] != "model":
            fail(path, "a clip needs a model")
        return clip_params(raw, path, count)
    if kind == "keyframes" and obj is not None and obj["kind"] == "sprite":
        return fading(raw, path, projection, count, objects)
    if kind == "action" and obj is not None and obj["kind"] == "character":
        motion = fields(raw, path, "type target action speed sentences t")
        name = choice(motion.get("action"), f"{path}.action", tuple(obj["actions"]))
        if not obj["actions"]:
            fail(f"{path}.action", "this character declares no tracks")
        out: dict[str, Any] = {"type": "action", "target": target, "action": name}
        out["speed"] = number(motion.get("speed", 1), f"{path}.speed", 0.25, 3)
        out |= interval(motion, path, count)
        return out
    if kind == "action" and obj is not None and obj["kind"] != "figure":
        fail(path, "action requires a figure or a character")
    return base_motion(raw, path, projection, count, objects)


def spans(motion: dict[str, Any]) -> tuple[str, float, float] | None:
    """The interval a motion occupies: time, a sentence or word range, or the whole shot."""
    if "words" in motion:
        return "words", motion["words"][0], motion["words"][1]
    if "t" in motion:
        return "t", motion["t"][0], motion["t"][1]
    if "sentences" in motion:
        return "sentences", motion["sentences"][0], motion["sentences"][1]
    return None


def overlaps(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Whether two motions on one target and channel draw the same span at the same time.

    A motion without a span runs for the whole shot, so it overlaps anything. Spans in different
    units (time and sentences) cannot be compared here and are left to the renderer.
    """
    first, second = spans(left), spans(right)
    if first is None or second is None:
        return True
    if first[0] != second[0]:
        return False
    return first[1] < second[2] and second[1] < first[2]


def stage_params(raw: Any, projection: str, assets: set[str]) -> dict[str, Any]:
    """The studio a scene of registered models stands in: its light, its picture and its floor.

    ``picture`` is drawn out of focus behind the models, and the worker shows it alone when a model
    cannot be drawn. ``floor`` is the height that catches the models' shadow.
    """
    if projection != "perspective":
        fail("stage", "a stage needs perspective projection")
    stage = fields(raw, "stage", "picture floor")
    output: dict[str, Any] = {}
    if "picture" in stage:
        output["picture"] = match(stage["picture"], "stage.picture", DIGEST)
        assets.add(output["picture"])
    if "floor" in stage:
        output["floor"] = number(stage["floor"], "stage.floor", -400, 400)
    return output


def validate(
    params: dict[str, Any],
    *,
    projections: set[str],
    sentence_count: int | None = None,
    assets: list[str] | None = None,
    models: list[str] | None = None,
    values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the normalized scene, with parameters resolved and asset hashes checked."""
    scene = fields(
        params,
        "params",
        "projection background ground stage camera parameters objects motions",
    )
    declared = declarations(scene.get("parameters"))
    resolved_values = values_of(declared, values)
    if declared:
        scene = resolve(scene, resolved_values, "params")
    projection = choice(scene.get("projection"), "projection", tuple(sorted(projections)))
    output: dict[str, Any] = {
        "projection": projection,
        "background": match(scene.get("background"), "background", COLOR),
    }
    if declared:
        output["parameters"] = scene["parameters"]
    if "ground" in scene:
        if projection == "flat":
            fail("ground", "ground requires layered or perspective projection")
        ground = fields(scene["ground"], "ground", "color")
        output["ground"] = {"color": match(ground.get("color"), "ground.color", COLOR)}
    if "camera" in scene:
        output["camera"] = camera_params(scene["camera"], projection)
    used: set[str] = set()
    if "stage" in scene:
        output["stage"] = stage_params(scene["stage"], projection, used)
    objects: dict[str, Any] = {}
    depth: dict[str, int] = {}
    figures = 0
    for index, raw in enumerate(array(scene.get("objects"), "objects", 1, 60)):
        path = f"objects[{index}]"
        obj = object_params(raw, path, projection, used)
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
        if obj["kind"] == "figure":
            figures += 1
            if figures > 8:
                fail(path, "a scene allows at most eight figures")
    used_models: set[str] = {obj["model"] for obj in objects.values() if obj["kind"] == "model"}
    rigs: set[str] = {obj["rig"] for obj in objects.values() if "rig" in obj}
    if "stage" in output and any(o["kind"] not in ("model", "label") for o in objects.values()):
        fail("stage", "a stage holds only registered models and labels")
    if used_models and projection != "perspective":
        fail("models", "models require perspective projection")
    used_models |= rigs
    if models is not None:
        supplied_models = [
            match(value, "models", DIGEST) for value in array(models, "models", 1, 12)
        ]
        if len(supplied_models) != len(set(supplied_models)) or set(supplied_models) != used_models:
            fail("models", "expected exactly the unique model hashes used by objects")
    elif used_models:
        fail("models", "missing hashes used by model objects")
    if assets is not None:
        supplied = [
            match(value, "assets", DIGEST) for value in array(assets, "assets", 0, MAX_ASSETS)
        ]
        if len(supplied) != len(set(supplied)) or set(supplied) != used:
            fail("assets", "expected exactly the unique image hashes used by objects")
    elif used:
        fail("assets", "missing hashes used by sprite or character objects")
    output["objects"] = list(objects.values())
    motions: list[dict[str, Any]] = []
    exclusive: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    dependencies = {
        name: {obj["parent"]} if "parent" in obj else set() for name, obj in objects.items()
    }
    for index, raw in enumerate(array(scene.get("motions", []), "motions", 0, 120)):
        path = f"motions[{index}]"
        motion = motion_params(raw, path, projection, sentence_count, objects)
        kind, target = motion["type"], motion["target"]
        if reference := motion.get("leader", motion.get("around")):
            if reference not in objects:
                fail(path, f"unknown id {reference!r}")
            dependencies[target].add(reference)
        channel = motion["property"] if kind == "keyframes" else kind
        if kind in ("follow", "orbit", "path"):
            channel = "position constraint"
        if kind in ("keyframes", "follow", "orbit", "path", "clip"):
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
