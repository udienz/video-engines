"""The rigged humanoid GLB a compose ``figure`` may be drawn with.

One rule for the import, the default selection, the package and the render worker: what a rigged
model must carry, how its clips are named, and which of its materials take another colour. A rigged
model keeps every bound of the static contract (``model.py``); it may add one skeleton and its
clips. Bones are never retargeted: a model plays only the clips it brings.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from typing import Any

from ve_contracts import model

# The people a storyboard may name, and the action vocabulary of a compose figure.
CHARACTERS = ("man", "woman", "boy", "girl")
ACTIONS = (
    "idle", "walk", "run", "jump", "sit", "point", "wave", "look", "talk", "fall", "carry",
)  # fmt: skip
# An optional second pointing clip, for a person who faces left; without it the model is mirrored.
LEFT_POINT = "point-right"
# Materials with these names take the owner's colours; any other material keeps its own.
SLOTS = ("skin", "hair", "top", "bottom")
# The capability a render worker advertises when its page or composition plays these models.
FEATURE = "humanoid-rig"

MAX_TRIANGLES = model.MAX_RIGGED_TRIANGLES
MAX_JOINTS = 128
MAX_CLIPS = 64
MAX_CLIP_SECONDS = 60


@dataclass(frozen=True)
class Rig:
    triangles: int
    joints: int
    clips: dict[str, float]
    slots: list[str]
    materials: int
    # The model's own colour of each slot, as an owner reads it (``#rrggbb``).
    colours: dict[str, str] = field(default_factory=dict)
    ignored_clips: list[str] = field(default_factory=list)

    @property
    def missing(self) -> list[str]:
        """The actions this model cannot play; a scene that needs one draws the built-in figure."""
        return [name for name in ACTIONS if name not in self.clips]


def clip_name(raw: str) -> str:
    """``Armature|Walk`` and ``walk`` are the same clip. The renderers apply the same rule."""
    return raw.rsplit("|", 1)[-1].strip().lower()


def carries_rig(doc: dict[str, Any]) -> bool:
    return bool(doc.get("skins"))


def _refuse(code: str, message: str) -> ValueError:
    return ValueError(f"humanoid.{code}: {message}")


def inspect(data: bytes) -> Rig:
    """Read one rigged model, or raise ``ValueError`` whose text starts with a stable code."""
    try:
        doc, triangles, buf = model.validate_rigged(data)
    except ValueError:
        raise _refuse(
            "invalid",
            "export glTF 2 with embedded PNG textures, no extensions, no morph targets "
            "and bounded geometry",
        ) from None
    try:
        return _inspect(doc, triangles, buf)
    except (KeyError, TypeError, AttributeError, IndexError, struct.error) as exc:
        raise _refuse("invalid", "the skeleton or a clip of this model is malformed") from exc


def _inspect(doc: dict[str, Any], triangles: int, buf: bytes) -> Rig:
    accessors, nodes = doc["accessors"], doc["nodes"]
    if triangles > MAX_TRIANGLES:
        raise _refuse("too_heavy", f"use at most {MAX_TRIANGLES} triangles, not {triangles}")
    skins = doc.get("skins") or []
    if not skins:
        raise _refuse("no_skeleton", "the model has no skeleton; export the mesh with its armature")
    joints = {joint for skin in skins for joint in skin["joints"]}
    if len(joints) > MAX_JOINTS:
        raise _refuse("too_many_bones", f"use at most {MAX_JOINTS} bones, not {len(joints)}")
    for skin in skins:
        for joint in skin["joints"]:
            model.at(nodes, joint)
        bind = model.at(accessors, skin["inverseBindMatrices"])
        if bind["type"] != "MAT4" or bind["count"] != len(skin["joints"]):
            raise _refuse("invalid", "the bind matrices do not match the bones")
    skinned = [node for node in nodes if "skin" in node and "mesh" in node]
    if not skinned:
        raise _refuse("no_skeleton", "no mesh of this model follows its skeleton")
    for node in skinned:
        model.at(skins, node["skin"])
        for primitive in model.at(doc["meshes"], node["mesh"])["primitives"]:
            if not {"JOINTS_0", "WEIGHTS_0"} <= primitive["attributes"].keys():
                raise _refuse("invalid", "a skinned mesh has no bone weights")

    animations = doc.get("animations") or []
    if len(animations) > MAX_CLIPS:
        raise _refuse("too_many_clips", f"use at most {MAX_CLIPS} clips, not {len(animations)}")
    clips: dict[str, float] = {}
    ignored: list[str] = []
    for animation in animations:
        seconds = _clip_seconds(doc, animation, buf)
        raw = str(animation.get("name") or "")
        name = clip_name(raw)
        if name in ACTIONS and name not in clips and seconds > 0:
            clips[name] = round(seconds, 3)
        elif name != LEFT_POINT:
            ignored.append(raw[:80])
    if "idle" not in clips:
        raise _refuse(
            "no_idle", "name one clip idle; a person stands in that pose when no action plays"
        )
    materials = doc.get("materials") or []
    named = {str(m.get("name") or "").strip().lower(): m for m in materials}
    return Rig(
        triangles=triangles,
        joints=len(joints),
        clips={name: clips[name] for name in ACTIONS if name in clips},
        slots=[slot for slot in SLOTS if slot in named],
        materials=len(materials),
        colours={slot: _hex(named[slot]) for slot in SLOTS if slot in named},
        ignored_clips=ignored,
    )


def _hex(material: dict[str, Any]) -> str:
    """The base colour of a material, from glTF's linear light to the sRGB of a colour field."""
    factor = (material.get("pbrMetallicRoughness") or {}).get("baseColorFactor") or (1, 1, 1, 1)
    linear = [min(1.0, max(0.0, float(value))) for value in factor[:3]]
    srgb = [v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055 for v in linear]
    return "#" + "".join(f"{round(value * 255):02x}" for value in srgb)


def _clip_seconds(doc: dict[str, Any], animation: dict[str, Any], buf: bytes) -> float:
    accessors = doc["accessors"]
    samplers = animation["samplers"]
    longest = 0.0
    times: dict[int, float] = {}
    for channel in animation["channels"]:
        target = channel["target"]
        if target["path"] not in ("translation", "rotation", "scale"):
            raise _refuse("invalid", "a clip may only move, turn or scale bones")
        model.at(doc["nodes"], target["node"])
        sampler = model.at(samplers, channel["sampler"])
        mode = sampler.get("interpolation", "LINEAR")
        if mode not in ("LINEAR", "STEP", "CUBICSPLINE"):
            raise _refuse("invalid", "a clip uses an unknown interpolation")
        source, output = sampler["input"], model.at(accessors, sampler["output"])
        keys = model.at(accessors, source)
        if output["count"] != keys["count"] * (3 if mode == "CUBICSPLINE" else 1):
            raise _refuse("invalid", "a clip has a different number of times and values")
        if source not in times:
            times[source] = _last_time(doc, keys, buf)
        longest = max(longest, times[source])
    if longest > MAX_CLIP_SECONDS:
        raise _refuse("clip_too_long", f"a clip may last at most {MAX_CLIP_SECONDS} seconds")
    return longest


def _last_time(doc: dict[str, Any], keys: dict[str, Any], buf: bytes) -> float:
    """The last key time, after checking that the times only grow."""
    if keys["type"] != "SCALAR" or keys["componentType"] != 5126:
        raise _refuse("invalid", "the key times of a clip are not numbers")
    view = doc["bufferViews"][keys["bufferView"]]
    start = view.get("byteOffset", 0) + keys.get("byteOffset", 0)
    stride = view.get("byteStride", 4)
    previous = -math.inf
    for i in range(keys["count"]):
        value = struct.unpack_from("<f", buf, start + i * stride)[0]
        if value < 0 or value <= previous:
            raise _refuse("invalid", "the key times of a clip do not increase")
        previous = value
    return float(previous)
