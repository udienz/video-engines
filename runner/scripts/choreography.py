"""What moves in a scene, why, and at which words (``visual.choreography`` in ``scenes.json``).

A session says what the viewer must see happen: which part moves, how, from which state to which,
for what purpose, and at which words of the narration. It never says where a part is on the canvas
or which file it comes from. Whoever makes the asset knows that:

* a drawing is made in layers, and its maker says how each layer moves for each beat
  (:func:`check_drawing`);
* a 3D model carries one clip, and its maker says which stretch of the clip shows each movement
  (:func:`check_moments`);
* a still 3D model turns rigidly about one axis, at the beat's ``rpm`` or the server's default
  (:func:`is_rotation`).

The package step joins the two and writes ordinary ``compose@2`` motions bounded by words. All of it
is bounded data: no expression, no script, no URL.

This file is the authority. The runner carries a byte-identical copy
(``runner/scripts/choreography.py``) and a parity test compares them.
"""

from __future__ import annotations

import re
from typing import Any

MAX_BEATS = 6
MIN_LAYERS, MAX_LAYERS = 2, 8
MAX_DEPTH = 3
MAX_TIMES = 12
# Every layer is painted this share of the frame past each edge, so that one that moves inward does
# not show where it was cut.
BLEED = 0.15
PATHS = ("straight", "x_first", "y_first")
EASES = ("linear", "smooth", "in", "out")
# Text of a beat and how long it may be. Everything but ``until`` and ``rpm`` is required.
BEAT = {"moves": 40, "action": 75, "from": 120, "to": 120, "purpose": 200, "cue": 120, "until": 120}
BEAT_FIELDS = frozenset(BEAT) | {"rpm"}
# A rigid rotation of the whole object needs no moving parts in the model: the renderer turns it.
# A beat may set its own ``rpm`` (negative turns the other way); otherwise the server's default
# applies. Ambiguous English words such as "turn" (which can mean "becomes") are left out.
RPM_MIN, RPM_MAX, RPM_DEFAULT = 0.1, 30.0, 5.6
ROTATION = frozenset(
    {
        "rotate",
        "rotates",
        "rotating",
        "rotation",
        "spin",
        "spins",
        "spinning",
        "berputar",
        "berputarnya",
        "putar",
        "memutar",
        "diputar",
    }
)
LAYER_NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
SENTENCE_END = re.compile(r"[.!?][\"\u201d\u2019)]*$")
STATE = ("dx", "dy", "turn", "scale", "opacity")
STILL = {"dx": 0.0, "dy": 0.0, "turn": 0.0, "scale": 1.0, "opacity": 1.0}
# The least a beat must change to be seen: a share of the frame, degrees, a factor, a share.
VISIBLE = {"dx": 0.02, "dy": 0.02, "turn": 3.0, "scale": 0.05, "opacity": 0.3}


def _word(raw: str) -> str:
    return re.sub(r"\W+", "", raw).casefold()


def _find(words: list[str], phrase: str, start: int = 0) -> tuple[int, int] | None:
    """The first run of narration words that says ``phrase``, ignoring case and punctuation."""
    wanted = [word for word in map(_word, phrase.split()) if word]
    for at in range(start, len(words) - len(wanted) + 1):
        if wanted and words[at : at + len(wanted)] == wanted:
            return at, at + len(wanted)
    return None


def is_rotation(text: str) -> bool:
    """Whether an action or beat phrase asks for one whole object to turn about an axis."""
    return any(_word(word) in ROTATION for word in str(text).split())


def beats(scene: dict[str, Any]) -> list[dict[str, Any]]:
    """The checked beats of one scene, in order. ``ValueError`` names the first problem."""
    visual = scene.get("visual")
    raw = visual.get("choreography") if isinstance(visual, dict) else None
    if raw is None:
        return []
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_BEATS:
        raise ValueError(f"choreography: expected 1 to {MAX_BEATS} beats")
    words = [_word(word) for word in str(scene.get("narration") or "").split()]
    found: list[dict[str, Any]] = []
    for number, item in enumerate(raw, 1):
        path = f"choreography beat {number}"
        if not isinstance(item, dict):
            raise ValueError(f"{path}: expected an object")
        if unknown := sorted(set(item) - BEAT_FIELDS):
            raise ValueError(f"{path}: unknown field {unknown[0]!r}")
        beat: dict[str, Any] = {}
        for name, longest in BEAT.items():
            value = item.get(name)
            if value is None and name == "until":
                continue
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= longest:
                raise ValueError(f"{path}: {name} needs 1 to {longest} characters")
            beat[name] = " ".join(value.split())
        if "rpm" in item and item["rpm"] is not None:
            if not is_rotation(beat["action"]):
                raise ValueError(f"{path}: rpm belongs to a beat that rotates the object")
            beat["rpm"] = _rpm(item["rpm"], f"{path}.rpm")
        cue = _find(words, beat["cue"])
        if cue is None:
            raise ValueError(f"{path}: the narration does not say its cue {beat['cue']!r}")
        if "until" in beat and _find(words, beat["until"], cue[0]) is None:
            raise ValueError(
                f"{path}: the narration does not say {beat['until']!r} at or after the cue"
            )
        found.append(beat)
    if len({action_of(beat) for beat in found}) != len(found):
        raise ValueError("choreography: two beats name the same movement; describe each one")
    return found


def readable_beats(scene: dict[str, Any]) -> list[dict[str, Any]]:
    """The beats, or none when they do not hold: a scene is never lost over its choreography."""
    try:
        return beats(scene)
    except ValueError:
        return []


def action_of(beat: dict[str, Any]) -> str:
    """The movement as one phrase, the way a visual requirement names it in ``actions``."""
    return f"{beat['moves']} {beat['action']}"


def windows(narration: str, found: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """The words ``[first, last)`` during which each beat moves.

    A beat starts at the first word of its cue. It ends with ``until``, or else with the sentence
    of the cue, or earlier when a later beat starts inside that sentence.
    """
    raw = narration.split()
    words = [_word(word) for word in raw]
    starts = [(_find(words, beat["cue"]) or (0, 1))[0] for beat in found]
    out = []
    for beat, start in zip(found, starts, strict=True):
        until = _find(words, beat["until"], start) if "until" in beat else None
        if until is not None:
            out.append((start, until[1]))
            continue
        end = next(
            (n + 1 for n in range(start, len(raw)) if SENTENCE_END.search(raw[n])),
            len(raw),
        )
        later = [other for other in starts if start < other < end]
        out.append((start, min([end, *later])))
    return out


def margins(width: int, height: int) -> tuple[int, int]:
    """The pixels a layer reaches past the left and right, and the top and bottom, of the frame."""
    return round(width * BLEED), round(height * BLEED)


def _number(value: Any, path: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
        raise ValueError(f"{path}: expected a number from {low:g} to {high:g}")
    return float(value)


def _rpm(value: Any, path: str) -> float:
    """Turns per minute; a negative rate turns the other way around the axis."""
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not RPM_MIN <= abs(value) <= RPM_MAX
    ):
        raise ValueError(
            f"{path}: expected a number from {RPM_MIN:g} to {RPM_MAX:g},"
            " negative turns the other way"
        )
    return float(value)


def _state(raw: dict[str, Any], path: str, width: int, height: int) -> dict[str, float]:
    return {
        "dx": _number(raw.get("dx"), f"{path}.dx", -2 * width, 2 * width),
        "dy": _number(raw.get("dy"), f"{path}.dy", -2 * height, 2 * height),
        "turn": _number(raw.get("turn"), f"{path}.turn", -360, 360),
        "scale": _number(raw.get("scale"), f"{path}.scale", 0.05, 5),
        "opacity": _number(raw.get("opacity"), f"{path}.opacity", 0, 1),
    }


def check_drawing(raw: Any, *, width: int, height: int, count: int) -> dict[str, Any]:
    """The motion of a layered drawing, for ``count`` beats. ``ValueError`` says what to fix.

    ``layers`` are back to front. ``dx``/``dy`` are pixels away from where the layer is drawn (y
    down), ``turn`` is degrees clockwise about ``pivot``. A layer starts in its own state; a motion
    names the state it goes to during its beat and stays in, or goes to and back ``times`` times.
    ``path`` is the way there: straight, or a quarter of an ellipse that leaves along one axis.
    """
    if not isinstance(raw, dict):
        raise ValueError("motion: expected layers and motions")
    layers: list[dict[str, Any]] = []
    listed = raw.get("layers")
    if not isinstance(listed, list) or not MIN_LAYERS <= len(listed) <= MAX_LAYERS:
        raise ValueError(f"layers: expected {MIN_LAYERS} to {MAX_LAYERS} layers")
    for number, item in enumerate(listed, 1):
        path = f"layers[{number}]"
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str) or not LAYER_NAME.fullmatch(name):
            raise ValueError(f"{path}: a name is lower-case letters, digits and hyphens")
        if any(layer["name"] == name for layer in layers):
            raise ValueError(f"{path}: the name {name} is used twice")
        pivot = item.get("pivot")
        if not isinstance(pivot, list) or len(pivot) != 2:
            raise ValueError(f"{path}.pivot: expected [x, y]")
        depth = _number(item.get("depth"), f"{path}.depth", 0, MAX_DEPTH)
        if depth != int(depth):
            raise ValueError(f"{path}.depth: expected a whole number")
        layers.append(
            {
                "name": name,
                "depth": int(depth),
                "pivot": [
                    _number(pivot[0], f"{path}.pivot", 0, width),
                    _number(pivot[1], f"{path}.pivot", 0, height),
                ],
                **_state(item, path, width, height),
            }
        )
    now = {layer["name"]: {key: layer[key] for key in STATE} for layer in layers}
    listed = raw.get("motions")
    if not isinstance(listed, list) or not 1 <= len(listed) <= count * MAX_LAYERS:
        raise ValueError("motions: expected at least one motion per beat")
    motions: list[dict[str, Any]] = []
    seen: set[int] = set()
    for number, item in enumerate(listed, 1):
        path = f"motions[{number}]"
        if not isinstance(item, dict) or item.get("layer") not in now:
            raise ValueError(f"{path}: names an unknown layer")
        beat = int(_number(item.get("beat"), f"{path}.beat", 1, count))
        if motions and beat < motions[-1]["beat"]:
            raise ValueError(f"{path}: list the motions in the order of the beats")
        if any(m["beat"] == beat and m["layer"] == item["layer"] for m in motions):
            raise ValueError(f"{path}: layer {item['layer']} already moves in beat {beat}")
        times = int(_number(item.get("times"), f"{path}.times", 0, MAX_TIMES))
        if item.get("ease") not in EASES:
            raise ValueError(f"{path}.ease: expected one of {', '.join(EASES)}")
        if item.get("path", "straight") not in PATHS:
            raise ValueError(f"{path}.path: expected one of {', '.join(PATHS)}")
        goal = _state(item, path, width, height)
        frame = {"dx": width, "dy": height}
        was = now[item["layer"]]
        if any(abs(goal[k] - was[k]) / frame.get(k, 1) >= VISIBLE[k] for k in STATE):
            seen.add(beat)
        motions.append(
            {
                "beat": beat,
                "layer": item["layer"],
                "ease": item["ease"],
                "path": item.get("path", "straight"),
                "times": times,
                **goal,
            }
        )
        if not times:
            now[item["layer"]] = goal
    if missing := sorted(set(range(1, count + 1)) - seen):
        raise ValueError(f"beat {missing[0]} moves nothing a viewer would notice")
    return {"layers": layers, "motions": motions}


def states(drawing: dict[str, Any]) -> list[dict[str, dict[str, float]]]:
    """The state of every layer at the start and at the height of each beat, for a check by eye."""
    now = {layer["name"]: {key: layer[key] for key in STATE} for layer in drawing["layers"]}
    out = [now]
    for beat in range(1, max(m["beat"] for m in drawing["motions"]) + 1):
        shown = dict(now)
        for motion in drawing["motions"]:
            if motion["beat"] != beat:
                continue
            goal = {key: motion[key] for key in STATE}
            shown[motion["layer"]] = goal
            if not motion["times"]:
                now = {**now, motion["layer"]: goal}
        out.append(shown)
    return out


def check_moments(raw: Any, actions: list[str]) -> list[dict[str, Any]]:
    """Which stretch of a model's clip shows each movement, as shares of the clip."""
    if not isinstance(raw, list) or len(raw) > len(actions):
        raise ValueError("moments: at most one entry per movement")
    out: list[dict[str, Any]] = []
    for number, item in enumerate(raw, 1):
        path = f"moments[{number}]"
        if not isinstance(item, dict):
            raise ValueError(f"{path}: expected an object")
        index = int(_number(item.get("movement"), f"{path}.movement", 1, len(actions)))
        start = _number(item.get("start"), f"{path}.start", 0, 1)
        end = _number(item.get("end"), f"{path}.end", 0, 1)
        if end - start < 0.05:
            raise ValueError(f"{path}: end must be later than start in the clip")
        if any(moment["action"] == actions[index - 1] for moment in out):
            raise ValueError(f"{path}: movement {index} is listed twice")
        out.append(
            {
                "action": actions[index - 1],
                "start": start,
                "end": end,
                "repeats": bool(item.get("repeats")),
            }
        )
    return out
