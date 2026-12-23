"""Give the people of a compose bundle their rigged models.

Studio writes the usable models of the four characters into ``.studio/task.json`` (``humanoids``)
and their bytes into ``.studio/models/``. This step runs once per bundle, after every shot is
built, so one object id is the same person with the same model and colours in every scene. A figure
no model can play stays the built-in one; the bundle records which, and why.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import compose_scene
import compose_scene_v2

Json = dict[str, Any]
CONTRACTS = {"compose@1": compose_scene, "compose@2": compose_scene_v2}
PROJECTIONS = {"flat", "layered", "perspective"}
# The render worker permits twelve models across the whole bundle.
MAX_MODELS = 12
# Words of an object id that say who it is, when the storyboard gave no `character`.
WORDS = {
    "girl": {"girl", "gadis", "daughter", "sister", "siswi"},
    "boy": {"boy", "son", "brother", "anak", "bocah", "child", "kid", "adik", "murid", "siswa", "student"},
    "woman": {
        "woman", "mother", "mom", "mum", "wife", "queen", "grandmother", "grandma", "aunt", "lady",
        "ibu", "bunda", "mama", "wanita", "perempuan", "istri", "ratu", "nenek", "bibi", "putri", "nyai",
    },
}


def character_of(name: str) -> str:
    """Who an object id names; a person nobody described is a man, like the built-in figure."""
    words = set(re.split(r"[-_0-9]+", name))
    if words & {"anak", "child", "kid", "adik"} and words & {"perempuan", "girl", "putri"}:
        return "girl"
    return next((who for who, known in WORDS.items() if words & known), "man")


def human(palette: dict[str, str]) -> bool:
    """Whether the skin is a person's: a green giant or a blue robot keeps the built-in figure."""
    red, green, blue = (int(palette.get("skin", "#c08050")[i : i + 2], 16) for i in (1, 3, 5))
    return red >= green >= blue


def people(document: Json) -> list[tuple[Json, Json]]:
    return [
        (shot, obj)
        for scene in document["scenes"]
        for shot in scene.get("shots") or []
        if shot.get("template") in CONTRACTS
        for obj in shot["params"].get("objects") or []
        if obj.get("kind") == "figure" and obj.get("body") == "biped"
    ]


def model_bytes(root: Path, digest: str) -> bytes | None:
    path = root / ".studio" / "models" / f"{digest}.glb"
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or not path.is_file():
        return None
    data = path.read_bytes()
    return data if hashlib.sha256(data).hexdigest() == digest else None


def choose(
    root: Path, offered: list[Json], needed: set[str], room: set[str], spare: int
) -> tuple[Json | None, bytes, str]:
    """The first offered model that plays every action, and why an earlier one was passed over."""
    reason = "" if offered else "no_model"
    for model in offered:
        missing = needed - set(model["clips"])
        if missing:
            reason = reason or "missing_clips:" + ",".join(sorted(missing))
            continue
        if model["sha256"] not in room and spare < 1:
            reason = reason or "too_many_models"
            continue
        data = model_bytes(root, model["sha256"])
        if data is None:
            reason = reason or "model_unreadable"
            continue
        return model, data, reason
    return None, b"", reason


def rigged(shot: Json, who: dict[str, Json]) -> tuple[Json, list[str]]:
    """The shot's params with every cast figure drawn by its model, validated by the contract."""
    objects = []
    for obj in shot["params"]["objects"]:
        if obj.get("body") == "biped" and obj["id"] in who:
            part = who[obj["id"]]
            colours = {**part.get("appearance", {}), **obj.get("appearance", {})}
            obj = {**obj, **part, **({"appearance": colours} if colours else {})}
        objects.append(obj)
    models = sorted({*(shot.get("models") or []), *(o["rig"] for o in objects if "rig" in o)})
    extra = {"assets": shot.get("assets") or []} if shot["template"] == "compose@2" else {}
    params = CONTRACTS[shot["template"]].validate(
        {**shot["params"], "objects": objects}, projections=PROJECTIONS, models=models or None, **extra
    )
    return params, models


def cast(root: Path, document: Json, files: dict[str, bytes]) -> None:
    """Draw the bundle's people with their registered models, and record the cast."""
    found = people(document)
    path = root / ".studio" / "task.json"
    if not found or not path.is_file():
        return
    offer = json.loads(path.read_text(encoding="utf-8")).get("humanoids")
    if not isinstance(offer, dict):  # an older Studio, or a build outside Studio
        return
    roles = offer.get("characters") or {}

    declared: dict[str, Json] = {}
    needed: dict[str, set[str]] = {}
    for shot, obj in found:
        about = declared.setdefault(obj["id"], {"palette": obj.get("palette") or {}})
        for key in ("character", "appearance"):
            if key in obj:
                about.setdefault(key, obj[key])
        needed.setdefault(obj["id"], {"idle"}).update(
            m["action"]
            for m in shot["params"].get("motions") or []
            if m["type"] == "action" and m["target"] == obj["id"]
        )

    record = []
    chosen: dict[str, Json] = {}
    taken: set[str] = set()
    for name, about in declared.items():
        character = about.get("character") or character_of(name)
        used = {n.removeprefix("models/").removesuffix(".glb") for n in files if n.startswith("models/")}
        role = roles.get(character) or {}
        model, data, reason = choose(
            root, role.get("models") or [], needed[name], used, MAX_MODELS - len(used)
        )
        reason = offer.get("reason") or role.get("reason") or reason
        entry = {"id": name, "character": character}
        if "character" not in about and not human(about["palette"]):
            record.append({"id": name, "reason": "not_human"})
            continue
        if model is None:
            record.append({**entry, "reason": reason or "no_model"})
            continue
        colours = dict(role.get("colours") or {})
        if character in taken:
            # A second person with the same model is told apart by the clothes the author gave them.
            for slot, key in (("top", "primary"), ("bottom", "secondary")):
                if key in about["palette"]:
                    colours[slot] = about["palette"][key]
        colours.update(about.get("appearance") or {})
        taken.add(character)
        files[f"models/{model['sha256']}.glb"] = data
        chosen[name] = {"character": character, "rig": model["sha256"]}
        if colours:
            chosen[name]["appearance"] = colours
        entry.update({k: model[k] for k in ("sha256", "asset", "version")})
        record.append({**entry, **({"reason": reason} if reason else {})})

    for shot in {id(shot): shot for shot, _ in found}.values():
        if any(o["id"] in chosen for o in shot["params"]["objects"]):
            shot["params"], shot["models"] = rigged(shot, chosen)
    document["cast"] = record
