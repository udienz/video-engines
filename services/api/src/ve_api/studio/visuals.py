"""Resolve what a Video must show into assets, or into a demand the owner fulfils.

A session writes ``videos/<video_id>/visual-requirements.json`` beside ``scenes.json``. The
document names needs, never assets: resolving a need is the engine's job. A session that writes no
sidecar stays valid, and its scene ``assets`` become optional requirements derived from the file,
so nothing a Video already declares suddenly blocks packaging.

Every need is made. It is an approved catalog model, or its scenes draw it (``made``), or it is
reported as missing; the engine never turns a need into an optional one.

The order is fixed and deterministic: a locked scene asset, then an exact approved version, then a
verified compatible version, then an existing pending demand, then a new demand. Incompatibility
is never resolved by substituting a lower-quality primitive: the requirement keeps waiting and the
reason is recorded.

Everything here runs inside the caller's transaction, so a requirement, its demand and the audit
event land together. Nothing in this module calls a model.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.studio import animation
from ve_api.visual_assets.names import same_object
from ve_api.visual_assets.settings import VisualAssetSettings
from ve_contracts import choreography
from ve_contracts.visual_requirements import VisualRequirement, VisualRequirementsV1
from ve_orchestrator import app_settings
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_persistence import audit
from ve_shared.config import load_settings

log = logging.getLogger(__name__)

ACTOR = audit.Actor("system", "studio")
SIDECAR_KIND = "visual_requirements"
SIDECAR_PATH = "visual-requirements.json"
# The category of a drawn illustration, followed by the frame it is drawn for.
VECTOR = "vector-"
BINDINGS_PATH = "visual-bindings.json"
BINDINGS_MATERIAL_PATH = ".studio/visual-bindings.json"
ASSET_MATERIAL_DIR = ".studio/visual-assets"
# A compose@2 scene draws images, so a requirement bound as one of its aliases must resolve to a
# raster: the bundle builder substitutes an alias only for a sprite. The registry records a JPEG as
# ``jpeg``; ``jpg`` stays for the assets registered by hand under that name.
COMPOSE2_IMAGE_FORMATS = ("png", "jpg", "jpeg", "webp")

_RESOLVED = ("reusable", "satisfied")
# What a package needs no more work for: an approved version, or a scene that draws the need.
_IN_PLACE = (*_RESOLVED, "made")
# One rigid object under the names a session gives it. The catalog files them all as ``prop``.
_OBJECTS = frozenset({"prop", "object", "subject", "structure", "vehicle", "item"})
_NORMAL = re.compile(r"[^a-z0-9]+")
# The channel an approved asset lacked, as ``_incompatible`` records it (actions:run).
_GAP = re.compile(r"(features|actions|projection|format|style|factuality|category):([^;)]+)")
# What an approved asset needs to have, per channel, so the recovery text names the missing thing.
_NEEDS = {
    "actions": "an approved asset that supports the action {needed}",
    "features": "an approved asset that has {needed}",
    "projection": "an approved asset built for {needed} projection",
    "format": "an approved asset in {needed}",
    "style": "an approved asset in the {needed} style",
    "factuality": "a documentary-accurate asset; the approved one is stylised",
    "category": "an approved asset of the {needed} category",
}
_ASK = "; attach it, or request one in Visual Assets"


def flags() -> tuple[bool, bool]:
    """Whether the visual gate and its demands are on.

    ``VE_VISUAL_ASSETS_ENABLED`` turns the gate itself on, ``VE_VISUAL_ASSET_DEMANDS_ENABLED`` the
    persistent demands it raises; both default on. Registry lookup does not need either switch.
    """
    settings = load_settings(VisualAssetSettings)
    return settings.assets_enabled, settings.asset_demands_enabled


def capability_gap(reason: str | None) -> dict[str, Any] | None:
    """The capability a requirement lacked, and the action that unblocks it, from a reason."""
    found = _GAP.search(reason or "")
    if found is None:
        return None
    channel, needed = found.group(1), [part for part in found.group(2).split(",") if part]
    listing = ", ".join(f"'{item}'" for item in needed) or "the named capability"
    return {
        "channel": channel,
        "needed": needed,
        "recovery": _NEEDS[channel].format(needed=listing) + _ASK,
    }


def normal(value: str) -> str:
    """Case and punctuation folded, so 'Wooden texture' and 'wooden-texture' compare equal."""
    return " ".join(_NORMAL.sub(" ", value.casefold()).split())


# "Narasi bahasa Indonesia" names a language; it does not ask for a map of Indonesia.
_LANGUAGE = re.compile(r"\b(?:ber)?bahasa (?:indonesia|inggris)\b")


def subject(brief: str) -> str:
    """The words of a brief that may name what it is about."""
    return _LANGUAGE.sub(" ", normal(brief))


def rarity(offers: Iterable[Iterable[str]]) -> dict[str, float]:
    """What each word says about a match: one that many assets share says little."""
    counts = Counter(word for words in offers for word in set(words))
    return {word: len(word.split()) / count for word, count in counts.items()}


@dataclass(frozen=True)
class Spec:
    """The compatibility part of a requirement: what an asset must be to satisfy it."""

    concept: str
    category: str
    projection: str
    style: str | None
    features: tuple[str, ...]
    actions: tuple[str, ...]
    factuality: str
    preferred_formats: tuple[str, ...]

    def fingerprint(self) -> str:
        """Stable across Videos and revisions, so one demand serves every compatible requirement."""
        material = json.dumps(
            {
                "concept": normal(self.concept),
                "category": normal(self.category),
                "projection": self.projection,
                "style": normal(self.style or ""),
                "features": sorted(normal(f) for f in self.features),
                "actions": sorted(normal(a) for a in self.actions),
                "factuality": self.factuality,
                "preferred_formats": list(self.preferred_formats),
            },
            sort_keys=True,
        )
        return hashlib.sha256(material.encode()).hexdigest()


def catalog_category(category: str) -> str:
    """The catalog category that answers a requirement's category."""
    name = normal(category)
    return "prop" if name in _OBJECTS else name


def _category(category: str, preferred_formats: Iterable[str]) -> str:
    """A need only a model file can meet is an object, also when it was called a place.

    A mountain slope written as a ``place`` was otherwise never searched or built.
    """
    model_only = [normal(name) for name in preferred_formats] == ["glb"]
    return "prop" if model_only and normal(category) == "place" else category


def is_object(category: str) -> bool:
    """Whether the need is one thing a model can show. The library files its models under a prop
    or under their subject ("science.instruments"), and a requirement may use either."""
    return catalog_category(category) == "prop" or "." in category


def spec_of(row: Any) -> Spec:
    actions = tuple(row.actions or ())
    if (getattr(row, "search", None) or {}).get("still_ok"):
        # Nobody could make the movement: a still model of the object is taken, and a rigid turn
        # of the whole object is all it shows.
        actions = tuple(action for action in actions if choreography.is_rotation(action))
    return Spec(
        concept=row.concept,
        category=row.category,
        projection=row.projection,
        style=row.style,
        features=tuple(row.features or ()),
        actions=actions,
        factuality=row.factuality,
        preferred_formats=tuple(row.preferred_formats or ()),
    )


# --- what a Video needs --------------------------------------------------------------------------


# Patterns the sidecar contract uses, reused when a partly broken sidecar is salvaged.
_KEY = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_CATEGORY = re.compile(r"^[a-z][a-z0-9 ._-]{0,63}$")
_SCENE = re.compile(r"^S[1-9][0-9]{0,3}$")
_SHOT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_FORMAT = re.compile(r"^[a-z0-9][a-z0-9.]{0,15}$")
_PROJECTIONS = frozenset({"flat", "layered", "perspective", "any"})
_FACTUALITY = frozenset({"expressive", "documentary", "illustrative", "any"})
# Bounded audit of a salvaged sidecar: enough to see what was repaired, never a wall of text.
_SALVAGE_NOTES = 20


def _dedupe(items: list[Any], pattern: re.Pattern[str], limit: int) -> list[str]:
    found: list[str] = []
    for item in items:
        if isinstance(item, str) and pattern.fullmatch(item) and item not in found:
            found.append(item)
            if len(found) == limit:
                break
    return found


def _short_list(raw: Any, limit: int) -> list[str]:
    if not isinstance(raw, list):
        return []
    found: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        text = item.strip()[:120]
        if text and text not in found:
            found.append(text)
            if len(found) == limit:
                break
    return found


def _choice(value: Any, allowed: frozenset[str]) -> str:
    return value if isinstance(value, str) and value in allowed else "any"


def _repair_item(raw: Any, index: int) -> tuple[dict[str, Any] | None, list[str]]:
    """Repair one requirement deterministically, or return None and why it could not be kept.

    Every field is bounded by the same limits as the contract. Only safe normalizations are made:
    trimming, truncating long prose, folding case, dropping repeated or malformed identifiers, and
    falling back to a contract default. An item whose subject, key, category or scene scope is
    missing is rejected rather than guessed.
    """
    if not isinstance(raw, dict):
        return None, [f"rejected item {index}: not an object"]
    key = raw.get("requirement_key")
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        return None, [f"rejected item {index}: invalid requirement_key"]
    concept = raw.get("concept")
    if not isinstance(concept, str) or not concept.strip():
        return None, [f"rejected {key}: missing concept"]
    concept = concept.strip()
    notes: list[str] = []
    if len(concept) > 300:
        concept = concept[:300].rstrip()
        notes.append(f"{key}: concept truncated to 300")
    category = raw.get("category")
    if not isinstance(category, str) or not category.strip():
        return None, [f"rejected {key}: missing category"]
    category = "_".join(category.strip().lower().split())
    if len(category) > 64:
        category = category[:64].rstrip(" ._-")
        notes.append(f"{key}: category truncated to 64")
    if not _CATEGORY.fullmatch(category):
        return None, [f"rejected {key}: invalid category"]
    raw_scenes = raw.get("scene_ids")
    scenes = _dedupe(raw_scenes, _SCENE, 64) if isinstance(raw_scenes, list) else []
    if not scenes:
        return None, [f"rejected {key}: no valid scene_ids"]
    if isinstance(raw_scenes, list) and len(raw_scenes) > 64:
        notes.append(f"{key}: scene_ids truncated to 64")
    raw_shots = raw.get("shot_ids")
    shots = _dedupe(raw_shots, _SHOT, 128) if isinstance(raw_shots, list) else []
    features = _short_list(raw.get("features"), 32)
    actions = _short_list(raw.get("actions"), 32)
    raw_formats = raw.get("preferred_formats")
    formats: list[Any] = raw_formats if isinstance(raw_formats, list) else []
    formats = _dedupe(
        [item.strip().lower() for item in formats if isinstance(item, str)], _FORMAT, 8
    )
    if isinstance(raw_formats, list) and len(formats) != len(raw_formats):
        notes.append(f"{key}: preferred_formats filtered")
    for field, limit in (("features", 32), ("actions", 32)):
        value = raw.get(field)
        if isinstance(value, list) and len(value) > limit:
            notes.append(f"{key}: {field} truncated to {limit}")
    item: dict[str, Any] = {
        "requirement_key": key,
        "concept": concept,
        "category": category,
        "scene_ids": scenes,
        "shot_ids": shots,
        "required": raw["required"] if type(raw.get("required")) is bool else True,
        "projection": _choice(raw.get("projection"), _PROJECTIONS),
        "features": features,
        "actions": actions,
        "factuality": _choice(raw.get("factuality"), _FACTUALITY),
        "preferred_formats": formats,
    }
    style = raw.get("style")
    if isinstance(style, str) and style.strip():
        style = style.strip()
        if len(style) > 200:
            style = style[:200].rstrip()
            notes.append(f"{key}: style truncated to 200")
        item["style"] = style
    continuity = raw.get("continuity_key")
    if isinstance(continuity, str) and _KEY.fullmatch(continuity):
        item["continuity_key"] = continuity
    try:
        VisualRequirement.model_validate(item)
    except ValueError as exc:
        return None, [f"rejected {key}: {str(exc)[:200]}"]
    if notes:
        notes.insert(0, f"{key}: repaired")
    return item, notes


def _fact_of(item: Any) -> dict[str, Any]:
    values = item.model_dump() if hasattr(item, "model_dump") else dict(item)
    preferred = list(values.get("preferred_formats") or [])
    category = _category(str(values.get("category") or "prop"), preferred)
    fact: dict[str, Any] = {
        "requirement_key": values["requirement_key"],
        "concept": values["concept"],
        "category": category,
        "scene_ids": list(values["scene_ids"]),
        "shot_ids": list(values["shot_ids"]),
        "required": values["required"],
        "projection": values["projection"],
        "style": values.get("style"),
        "features": list(values["features"]),
        "actions": list(values["actions"]),
        "factuality": values["factuality"],
        "preferred_formats": preferred,
        "continuity_key": values.get("continuity_key"),
        "source": "sidecar",
    }
    return fact


def _invalid_sidecar(conn: Connection, document: Any, error: str) -> None:
    log.warning("visual requirements of %s are not readable: %s", document.scope_id, error)
    audit.record(
        conn,
        actor=ACTOR,
        action="studio.visual_requirements.invalid",
        entity_type="studio_document",
        entity_id=f"video:{document.scope_id}:{SIDECAR_PATH}",
        reason_code="studio.visual_requirements_invalid",
        after={"error": error[:500]},
    )


def _facts(conn: Connection, document: Any) -> list[dict[str, Any]] | None:
    """The requirements of a sidecar, salvaging what can be repaired safely.

    A sidecar that fails the contract is not thrown away whole when its version is known and some
    items still describe a real need. Each item is repaired within the contract's limits and the
    repairs and rejections are recorded in the audit log; an unreadable or wholly unsalvageable
    sidecar keeps the existing invalid record and never fails the session.
    """
    try:
        # Older editorial prompts name the contract instead of its numeric version.
        # Normalize only this exact alias, never overwrite a declared schema version.
        data = json.loads(document.body)
        if isinstance(data, dict) and data.get("contract") == "visual-requirements@1":
            data.pop("contract")
            data.setdefault("schema_version", 1)
    except ValueError as exc:
        _invalid_sidecar(conn, document, str(exc))
        return None
    try:
        parsed = VisualRequirementsV1.model_validate(data)
    except ValueError:
        parsed = None
    if parsed is not None:
        return [_fact_of(item) for item in parsed.requirements]
    if (
        not isinstance(data, dict)
        or data.get("schema_version") != 1
        or not isinstance(data.get("requirements"), list)
    ):
        _invalid_sidecar(conn, document, "expected schema_version 1 with a requirements list")
        return None
    raw_items = list(data["requirements"])
    notes: list[str] = []
    if len(raw_items) > 256:
        notes.append(f"requirements truncated to 256 from {len(raw_items)}")
        raw_items = raw_items[:256]
    facts: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_items, start=1):
        repaired, why = _repair_item(raw, index)
        notes += why
        if repaired is not None:
            facts.append(_fact_of(repaired))
    if not facts:
        _invalid_sidecar(conn, document, "; ".join(notes[:5]) or "no valid requirements")
        return None
    audit.record(
        conn,
        actor=ACTOR,
        action="studio.visual_requirements.repaired",
        entity_type="studio_document",
        entity_id=f"video:{document.scope_id}:{SIDECAR_PATH}",
        reason_code="studio.visual_requirements_repaired",
        after={
            "repaired": len(facts),
            "rejected": sum(1 for note in notes if note.startswith("rejected ")),
            "notes": notes[:_SALVAGE_NOTES],
        },
    )
    return facts


def _from_scenes(document: Any) -> list[dict[str, Any]]:
    """Every scene asset an older session declared, as an optional requirement.

    Optional on purpose: a Video written before the sidecar existed names files that may have
    nothing to do with the catalog, and a requirement the session never asked for must not hold
    its package.
    """
    try:
        scenes = json.loads(document.body)["scenes"]
    except (ValueError, KeyError, TypeError):
        return []
    found: dict[str, dict[str, Any]] = {}
    for scene in scenes:
        for asset in scene.get("assets", []):
            key = normal(asset).replace(" ", "-")[:64] or "asset"
            entry = found.setdefault(
                key,
                {
                    "requirement_key": key,
                    "concept": asset,
                    "category": "scene-asset",
                    "scene_ids": [],
                    "shot_ids": [],
                    "required": False,
                    "projection": "any",
                    "style": None,
                    "features": [],
                    "actions": [],
                    "factuality": "any",
                    "preferred_formats": [],
                    "continuity_key": None,
                    "source": "scenes",
                },
            )
            entry["scene_ids"].append(scene["id"])
    return list(found.values())


def _moves(scene: dict[str, Any]) -> list[str]:
    """The movements a scene is choreographed around, as a requirement names them."""
    return [choreography.action_of(beat) for beat in choreography.readable_beats(scene)]


def _owner(beat: dict[str, str], objects: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one object a beat's mover is named after, or None when no single object fits best.

    "Moon moves along orbit" belongs to the Moon globe and "near-side ocean bulges" to the Earth
    with its ocean, by the words the requirement itself uses for the object.
    """
    mover = {word for word in normal(beat["moves"]).split() if len(word) > 2}
    scores = [
        len(
            mover
            & {
                word
                for text_ in (fact["concept"], fact["requirement_key"], *fact["features"])
                for word in normal(str(text_)).split()
                if len(word) > 2
            }
        )
        for fact in objects
    ]
    best = max(scores, default=0)
    return objects[scores.index(best)] if best and scores.count(best) == 1 else None


def _choreographed(document: Any, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The movements a choreographed scene asks for, given to the object that moves.

    A session that choreographs a scene need not repeat its movements in the sidecar. With one
    object in the scene, it is that object. With several, each beat goes to the object its mover
    is named after; a beat that names none of them, or more than one equally, is added to nothing,
    because only the session knows which one moves. Drawings of a ``vector`` scene carry their
    beats too, so a drawing that cannot move is not mistaken for a still that fulfilled the motion.
    """
    try:
        scenes = json.loads(document.body)["scenes"]
    except (ValueError, KeyError, TypeError):
        return facts
    for scene in scenes if isinstance(scenes, list) else []:
        visual = scene.get("visual") if isinstance(scene, dict) else None
        if not isinstance(visual, dict):
            continue
        kind = visual.get("type")
        scene_id = scene.get("id")
        if kind == "model":
            objects = [
                fact
                for fact in facts
                if scene_id in fact["scene_ids"] and "glb" in fact["preferred_formats"]
            ]
        elif kind == "vector":
            objects = [
                fact
                for fact in facts
                if scene_id in fact["scene_ids"]
                and fact.get("category", "").startswith(VECTOR)
                and "png" in fact["preferred_formats"]
            ]
        else:
            continue
        for beat in choreography.readable_beats(scene):
            owner = objects[0] if len(objects) == 1 else _owner(beat, objects)
            if owner is not None:
                moves = list(dict.fromkeys([*owner["actions"], choreography.action_of(beat)]))
                owner["actions"] = moves[:32]
    return facts


def _from_model_scenes(document: Any, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The object of every ``model`` or ``render`` scene that no requirement covers.

    A package sent without a sidecar still says which scenes want a model and what their picture
    shows, so nothing else has to be written by hand. Optional: the scene has its picture.
    """
    try:
        scenes = json.loads(document.body)["scenes"]
    except (ValueError, KeyError, TypeError):
        return []
    # A scene-asset entry names a picture file, not the model the scene wants, so it covers nothing.
    covered = {
        scene_id
        for fact in facts
        if fact.get("source") != "scenes"
        for scene_id in fact["scene_ids"]
    }
    found: list[dict[str, Any]] = []
    for scene in scenes:
        visual = scene.get("visual") if isinstance(scene, dict) else None
        if not isinstance(visual, dict) or visual.get("type") not in ("model", "render"):
            continue
        scene_id = str(scene.get("id") or "")
        said = (visual.get("picture"), scene.get("screen_text"), scene.get("narration"))
        concept = next((s.strip() for s in said if isinstance(s, str) and s.strip()), "")
        if not scene_id or scene_id in covered or not concept:
            continue
        found.append(
            {
                "requirement_key": f"model-{normal(scene_id).replace(' ', '-')}"[:63],
                "concept": concept[:300],
                "category": "prop",
                "scene_ids": [scene_id],
                "shot_ids": [],
                "required": False,
                "projection": "perspective",
                "style": None,
                "features": [],
                "actions": _moves(scene),
                "factuality": "any",
                "preferred_formats": ["glb"],
                "continuity_key": None,
                "source": "scenes",
            }
        )
    return found


def _from_vector_scenes(document: Any) -> list[dict[str, Any]]:
    """The drawing of every ``vector`` scene: reused when the same one exists, else made."""
    try:
        body = json.loads(document.body)
        frame = (
            "landscape"
            if int(body.get("width", 1080)) > int(body.get("height", 1920))
            else ("portrait")
        )
        scenes = list(body["scenes"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
    found: list[dict[str, Any]] = []
    for scene in scenes:
        visual = scene.get("visual") if isinstance(scene, dict) else None
        if not isinstance(visual, dict) or visual.get("type") != "vector":
            continue
        scene_id = str(scene.get("id") or "")
        said = (visual.get("picture"), scene.get("screen_text"), scene.get("narration"))
        concept = next((s.strip() for s in said if isinstance(s, str) and s.strip()), "")
        if not scene_id or not concept:
            continue
        found.append(
            {
                "requirement_key": f"vector-{normal(scene_id).replace(' ', '-')}"[:63],
                "concept": concept[:200].strip(),
                "category": f"{VECTOR}{frame}",
                "scene_ids": [scene_id],
                "shot_ids": [],
                "required": False,
                "projection": "any",
                "style": None,
                "features": [],
                "actions": _moves(scene),
                "factuality": "any",
                "preferred_formats": ["png"],
                "continuity_key": None,
                "source": "scenes",
            }
        )
    return found


def _latest_document(conn: Connection, video_id: str, kind: str) -> Any:
    return conn.execute(
        text(
            "SELECT scope_id, body FROM studio_document WHERE scope_type = 'video' "
            "AND scope_id = :v AND kind = :k ORDER BY version DESC LIMIT 1"
        ),
        {"v": video_id, "k": kind},
    ).one_or_none()


def scenes_of(conn: Connection, video_id: str) -> dict[str, Any]:
    """The newest ``scenes.json`` of a Video, or an empty one when it cannot be read."""
    row = _latest_document(conn, video_id, "scenes")
    try:
        document = json.loads(row.body) if row is not None else {}
    except ValueError:
        return {}
    if not isinstance(document, dict) or not isinstance(document.get("scenes"), list):
        return {}
    scenes = [scene for scene in document["scenes"] if isinstance(scene, dict)]
    return {**document, "scenes": scenes}


def _storyboards(conn: Connection, video_id: str) -> list[str]:
    """The newest body of each storyboard document a revision has.

    A session writes the storyboard twice: ``storyboard.json`` for the bundle builder and
    ``storyboard.md`` for a reader. Reading only one of them decided by an arbitrary tie is how a
    bound requirement was demoted to advisory while its shot named it.
    """
    rows = conn.execute(
        text(
            "SELECT DISTINCT ON (path) body FROM studio_document WHERE scope_type = 'video' "
            "AND scope_id = :v AND kind = 'storyboard' ORDER BY path, version DESC"
        ),
        {"v": video_id},
    ).all()
    return [row.body for row in rows]


def _bound_keys(bodies: list[str]) -> set[str]:
    """The requirement keys the revision's shots bind as images (``compose2.bindings`` values).

    Only a hard binding requires an external file. The bundle builder substitutes an
    alias it finds in a scene. A Full 3D model can improve a procedural object, but the scene
    always has geometry without the file. The engine reads the storyboard to decide which
    files it must wait for.
    """
    found: set[str] = set()
    for body in bodies:
        try:
            found |= _keys_in(json.loads(body))
        except ValueError:
            continue
    return found


def _keys_in(document: Any) -> set[str]:
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            bindings = node.get("bindings")
            if isinstance(bindings, dict):
                found.update(value for value in bindings.values() if isinstance(value, str))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(document)
    return found


def _narrow_bound(conn: Connection, video_id: str, facts: list[dict[str, Any]]) -> None:
    """Keep only the image formats of a need that a shot binds as a sprite.

    The bundle builder substitutes a ``compose2.bindings`` alias only for a sprite, so a model
    would pass the gate and fail the package after a render was claimed.
    """
    bound = _bound_keys(_storyboards(conn, video_id))
    for fact in facts:
        if fact["requirement_key"] in bound:
            formats = [f for f in fact["preferred_formats"] if f in COMPOSE2_IMAGE_FORMATS]
            fact["preferred_formats"] = formats or list(COMPOSE2_IMAGE_FORMATS)
            fact["bound"] = True


def _drawn(
    conn: Connection, video_id: str
) -> tuple[set[str], set[str], set[str], set[str], set[str]]:
    """What the Video's own records show: scenes, composed objects, and their visual kinds.

    A storyboard composition with an object other than a label draws that object in place. Scene
    ``assets`` and ``photo`` / ``ai_image`` / ``vector`` / ``render`` / ``model`` scenes have their
    own picture. ``vector_scenes`` draws only the layers it was made with, so a still drawing does
    not show requested movement.
    """
    scenes: set[str] = set()
    objects: set[str] = set()
    composed: set[str] = set()
    model_scenes: set[str] = set()
    vector_scenes: set[str] = set()
    for body in _storyboards(conn, video_id):
        try:
            entries = json.loads(body)
        except ValueError:  # the reader's storyboard.md
            continue
        for index, entry in enumerate(entries if isinstance(entries, list) else [], start=1):
            if not isinstance(entry, dict):
                continue
            scene_id = str(entry.get("id") or f"S{index}")
            for name in ("compose", "compose2"):
                composition = entry.get(name)
                drawn = composition.get("objects") if isinstance(composition, dict) else None
                for item in drawn if isinstance(drawn, list) else []:
                    if isinstance(item, dict) and item.get("kind") != "label":
                        scenes.add(scene_id)
                        composed.add(scene_id)
                        objects.add(str(item.get("id")))
    document = _latest_document(conn, video_id, "scenes")
    try:
        listed = json.loads(document.body)["scenes"] if document is not None else []
    except (ValueError, KeyError, TypeError):
        listed = []
    for scene in listed:
        visual = scene.get("visual")
        kind = visual.get("type") if isinstance(visual, dict) else None
        scene_id = str(scene.get("id"))
        if scene.get("assets") or kind in ("photo", "ai_image", "model", "render", "vector"):
            scenes.add(scene_id)
        if kind in ("model", "render"):
            model_scenes.add(scene_id)
        if kind == "vector":
            vector_scenes.add(scene_id)
    return scenes, objects, composed, model_scenes, vector_scenes


def _how_made(
    fact: dict[str, Any],
    scenes: set[str],
    objects: set[str],
    composed: set[str],
    model_scenes: set[str],
    vector_scenes: set[str],
) -> str | None:
    """How the Video itself shows the need, or None when its scenes only hold a placeholder.

    A picture or a storyboard composition is in place. A scene that chose ``model`` or ``render``
    only describes a subject: until its file or still is bound, the need still waits, especially
    when it asks for a GLB. A still picture -- a photo, an AI fallback, or a drawing with no
    layers -- never fulfils a movement: a ``vector`` scene's drawing moves only in the layers it
    was made with. Such a need waits for its generated asset instead of being called made.
    """
    if fact.get("bound") or not fact["scene_ids"] or not set(fact["scene_ids"]) <= scenes:
        return None
    if fact["requirement_key"] in objects:
        return "drawn as an object of its scenes"
    ids = set(fact["scene_ids"])
    still_composition = not (ids <= composed)
    asks_motion = bool(fact["actions"]) and still_composition
    asks_model = "glb" in fact["preferred_formats"] and bool(ids & (model_scenes | vector_scenes))
    if asks_motion or (asks_model and still_composition):
        return None
    return "its scenes have their own drawing or picture"


def _upsert_requirement(
    conn: Connection, video_id: str, revision: int, fact: dict[str, Any], now: datetime
) -> UUID:
    row = conn.execute(
        text(
            "INSERT INTO visual_requirement (video_id, video_revision, requirement_key, concept, "
            "category, scene_ids, shot_ids, required, projection, style, features, actions, "
            "factuality, preferred_formats, continuity_key, source, created_at, updated_at) "
            "VALUES (:v, :r, :k, :concept, :category, :scenes, :shots, :required, :projection, "
            ":style, :features, :actions, :factuality, :formats, :continuity, :source, :n, :n) "
            "ON CONFLICT (video_id, video_revision, requirement_key) DO UPDATE SET "
            # New words for the same key (a revised picture) are resolved again, not kept.
            "resolved_version_id = CASE WHEN visual_requirement.concept = EXCLUDED.concept "
            "THEN visual_requirement.resolved_version_id END, "
            "demand_id = CASE WHEN visual_requirement.concept = EXCLUDED.concept "
            "THEN visual_requirement.demand_id END, "
            "concept = EXCLUDED.concept, category = EXCLUDED.category, "
            "scene_ids = EXCLUDED.scene_ids, shot_ids = EXCLUDED.shot_ids, "
            "required = EXCLUDED.required, projection = EXCLUDED.projection, "
            "style = EXCLUDED.style, features = EXCLUDED.features, actions = EXCLUDED.actions, "
            "factuality = EXCLUDED.factuality, preferred_formats = EXCLUDED.preferred_formats, "
            "continuity_key = EXCLUDED.continuity_key, source = EXCLUDED.source, "
            "updated_at = EXCLUDED.updated_at RETURNING id"
        ),
        {
            "v": video_id,
            "r": revision,
            "k": fact["requirement_key"],
            "concept": fact["concept"],
            "category": fact["category"],
            "scenes": fact["scene_ids"],
            "shots": fact["shot_ids"],
            "required": fact["required"],
            "projection": fact["projection"],
            "style": fact["style"],
            "features": fact["features"],
            "actions": fact["actions"],
            "factuality": fact["factuality"],
            "formats": fact["preferred_formats"],
            "continuity": fact["continuity_key"],
            "source": fact["source"],
            "n": now,
        },
    ).scalar_one()
    return cast(UUID, row)


def sync_requirements(conn: Connection, video_id: str, now: datetime) -> dict[str, int]:
    """Refresh the requirements of the Video's current revision and resolve each one.

    Called after develop, translate and revise. A readable sidecar replaces the revision's
    requirements; without one, the scene assets are the optional set. A requirement the session
    dropped is deleted, and its demand is reconciled rather than resumed.
    """
    # Reuse is useful even when the optional demand/wait workflow is disabled.
    video = conn.execute(
        text("SELECT video_revision FROM studio_video WHERE video_id = :v"), {"v": video_id}
    ).one_or_none()
    if video is None:
        return {"requirements": 0, "resolved": 0, "demands": 0}
    revision = video.video_revision
    sidecar = _latest_document(conn, video_id, SIDECAR_KIND)
    facts = _facts(conn, sidecar) if sidecar is not None else None
    scenes = _latest_document(conn, video_id, "scenes")
    if not facts:
        # No sidecar, an unreadable one, or an empty one: an empty list must not hide the scene
        # assets a session declared, so they are still read as optional needs.
        facts = _from_scenes(scenes) if scenes is not None else []
    if scenes is not None:
        # The 2D and 2.5D styles show no models.
        if not animation.visual_style(conn, video_id).startswith(animation.STYLE_PREFIX):
            facts += _from_model_scenes(scenes, facts)
        facts += _from_vector_scenes(scenes)
        facts = _choreographed(scenes, facts)
    _narrow_bound(conn, video_id, facts)
    drawn = _drawn(conn, video_id)
    keys = [fact["requirement_key"] for fact in facts]
    if len(set(keys)) != len(keys):
        facts = list({fact["requirement_key"]: fact for fact in facts}.values())
        keys = [fact["requirement_key"] for fact in facts]
    removed = conn.execute(
        text(
            "DELETE FROM visual_requirement WHERE video_id = :v AND video_revision = :r "
            "AND NOT (requirement_key = ANY(:keys)) RETURNING demand_id"
        ),
        {"v": video_id, "r": revision, "keys": keys},
    ).all()
    for row in removed:
        if row.demand_id is not None:
            reconcile_demand(conn, row.demand_id, now)
    resolved = 0
    demands = 0
    for fact in facts:
        requirement_id = _upsert_requirement(conn, video_id, revision, fact, now)
        resolution = resolve_requirement(conn, requirement_id, now, _how_made(fact, *drawn))
        if resolution == "demand":
            demands += 1
        resolved += 1
    _release_replaced(conn, video_id, revision)
    return {"requirements": len(facts), "resolved": resolved, "demands": demands}


def _release_replaced(conn: Connection, video_id: str, revision: int) -> None:
    """Unpin a version that the session's new words no longer ask for.

    A Video that passed by itself keeps its revision number when it is revised, so the pin of the
    earlier package would outlive a correction such as "the globe, not the rock". A need that still
    resolves to its pinned version keeps it. A version that is not approved any more never does.
    """
    for row in conn.execute(
        text(
            "DELETE FROM visual_binding d USING (SELECT b.id, r.resolved_version_id "
            "FROM visual_binding b JOIN visual_asset_version x ON x.id = b.version_id "
            "LEFT JOIN visual_requirement r ON r.video_id = b.video_id "
            "AND r.video_revision = b.video_revision AND r.requirement_key = b.requirement_key "
            "WHERE b.video_id = :v AND b.video_revision = :r "
            "AND ((r.requirement_key IS NOT NULL "
            "AND r.resolved_version_id IS DISTINCT FROM b.version_id) "
            "OR x.status <> 'approved')) o "
            "WHERE d.id = o.id RETURNING d.requirement_key, d.version_id, o.resolved_version_id"
        ),
        {"v": video_id, "r": revision},
    ).all():
        audit.record(
            conn,
            actor=ACTOR,
            action="studio.visual_binding.replaced",
            entity_type="studio_video",
            entity_id=video_id,
            before={"requirement_key": row.requirement_key, "version_id": str(row.version_id)},
            after={"version_id": str(row.resolved_version_id) if row.resolved_version_id else None},
        )


# --- the resolver ---------------------------------------------------------------------------------


def _named(brief: str, slug: str) -> bool:
    """Whether the brief names this exact catalog entry, as a standalone token."""
    return (
        bool(slug)
        and re.search(rf"(?<![a-z0-9-]){re.escape(slug)}(?![a-z0-9-])", brief.casefold())
        is not None
    )


def _vocabulary(asset: Any, version: Any) -> set[str]:
    manifest = version.manifest or {}
    words: list[str] = [*list(asset.tags or [])]
    for key in ("tags", "features", "capabilities"):
        value = manifest.get(key)
        if isinstance(value, list):
            words += [str(item) for item in value]
        elif isinstance(value, dict):
            for inner in value.values():
                if isinstance(inner, list):
                    words += [str(item) for item in inner]
    words += [str(item) for item in list(manifest.get("formats") or [])]
    return {normal(word) for word in words if str(word).strip()}


def contains(vocabulary: set[str], needle: str) -> bool:
    wanted = normal(needle)
    if not wanted:
        return True
    if wanted in vocabulary:
        return True
    words = set(wanted.split())
    return any(words <= set(item.split()) for item in vocabulary)


def _actions_of(version: Any) -> set[str]:
    manifest = version.manifest or {}
    capabilities = manifest.get("capabilities")
    raw = capabilities.get("actions") if isinstance(capabilities, dict) else None
    if not isinstance(raw, list):
        raw = manifest.get("actions")
    return {normal(str(item)) for item in raw or []}


def _shows(actions: set[str], needed: str) -> bool:
    """Whether a clip shows a movement: the same words, or a movement of the same part."""
    words = {word for word in normal(needed).split() if len(word) > 3}
    return normal(needed) in actions or any(words & set(action.split()) for action in actions)


def moving_actions(actions: Iterable[str]) -> list[str]:
    """Actions that need parts moving against each other, not the whole object turning rigidly."""
    return [action for action in actions if not choreography.is_rotation(action)]


def _failing_validation(conn: Connection, version_id: UUID) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM visual_asset_validation WHERE version_id = :v AND result = 'fail' "
                "LIMIT 1"
            ),
            {"v": version_id},
        ).first()
        is not None
    )


def _projection_of(version: Any) -> str | None:
    manifest = version.manifest or {}
    value = manifest.get("projection")
    if value is None and isinstance(manifest.get("geometry"), dict):
        value = manifest["geometry"].get("projection")
    return str(value) if isinstance(value, str) else None


def _style_of(version: Any) -> str | None:
    value = (version.manifest or {}).get("style")
    return str(value) if isinstance(value, str) else None


def _stylised(version: Any) -> bool:
    manifest = version.manifest or {}
    return bool(manifest.get("stylised") or manifest.get("stylized"))


@dataclass(frozen=True)
class Candidate:
    row: Any
    score: int
    exact: bool


def _rights_refused(row: Any) -> bool:
    return (
        getattr(row, "verification_status", None) == "rejected"
        or getattr(row, "commercial_use", None) is False
        or getattr(row, "derivative_allowed", None) is False
    )


def _incompatible(spec: Spec, asset: Any, version: Any, named: bool = False) -> str | None:
    """Why this version cannot satisfy the spec, or None when it can.

    ``named``: the caller knows that the asset is the object the need names. The features then only
    describe it ("four strings"), and a catalog's tags seldom repeat such words.
    """
    if _rights_refused(version):
        return "licence"
    # A model filed under its subject (astronomy.planets) is as much an object as a prop is.
    wanted = catalog_category(spec.category)
    model = is_object(spec.category) and version.format == "glb"
    if normal(asset.category) not in (wanted, normal(spec.category)) and not model:
        return f"category:{spec.category}"
    vocabulary = _vocabulary(asset, version)
    # `asset:<slug>` is the only vocabulary the shortlist offers for a migrated legacy
    # model that has no descriptive tags. It names that exact asset, never a capability,
    # so equality is required and rights, category, projection, format, declared actions
    # and validation checks below still apply.
    missing = [
        feature
        for feature in spec.features
        if not (
            # A need for movement that names a still model takes a moving one of the same object.
            feature == f"asset:{asset.slug}"
            or bool(named and model and spec.actions)
            # The model a reviewed recipe made for the object stands in for the rough one pinned.
            or bool(named and model and _reviewed_by(version))
            if feature.startswith("asset:")
            else (named and model) or contains(vocabulary, feature)
        )
    ]
    if missing:
        return f"features:{','.join(missing)}"
    actions = _actions_of(version)
    if model and normal(spec.category) != "character":
        # A need lists movement of parts, or a rigid rotation of the whole object. A still model
        # shows the latter with a spin motion, without moving parts in its clip.
        lacking = [
            action
            for action in spec.actions
            if not (choreography.is_rotation(action) or _shows(actions, action))
        ]
    elif spec.category.startswith(VECTOR):
        # A drawing moves only in the layers it was made with. One whose motion was tried for
        # these very movements and refused serves as a still: another try would end the same way.
        tried = (version.manifest or {}).get("motion_refused") or {}
        given_up = {normal(str(action)) for action in tried.get("actions") or []}
        known = actions | given_up
        lacking = [action for action in spec.actions if normal(action) not in known]
    elif actions or normal(spec.category) == "character":
        lacking = [action for action in spec.actions if normal(action) not in actions]
    else:  # a flat picture has no parts: the composition moves it whole
        lacking = []
    if lacking:
        return f"actions:{','.join(lacking)}"
    declared = _projection_of(version)
    if declared is not None and spec.projection != "any" and declared != spec.projection:
        return f"projection:{declared}"
    if spec.factuality == "documentary" and _stylised(version):
        return "factuality"
    if spec.preferred_formats and version.format not in spec.preferred_formats:
        return f"format:{','.join(spec.preferred_formats)}"
    declared_style = _style_of(version)
    if (
        spec.style
        and declared_style
        and normal(declared_style) != normal(spec.style)
        and not contains(vocabulary, spec.style)
    ):
        return f"style:{declared_style}"
    return None


def _score(spec: Spec, asset: Any, version: Any, position: int) -> Candidate:
    vocabulary = _vocabulary(asset, version)
    score = 100 - position
    if {normal(feature) for feature in spec.features} == {
        normal(word) for word in vocabulary if normal(word)
    }:
        score += 40
    score += 20 * len(spec.features)
    score += 10 * len(spec.actions)
    if spec.preferred_formats and version.format in spec.preferred_formats:
        score += 10 * (len(spec.preferred_formats) - spec.preferred_formats.index(version.format))
    # Several models share a word: "Moon globe with craters" is the globe, not a "Moon-like rock".
    name = set(normal(asset.name or "").split())
    score += round(50 * len(name & set(normal(spec.concept).split())) / max(1, len(name)))
    # Among models of the same object the better looking one is shown (visual_assets.looks).
    score += {"detailed": 30, "low_poly": -30}.get(_look(version).get("detail", ""), 0)
    # A person reviewed the recipe that made this model, which is more than a catalog entry has.
    if _reviewed_by(version):
        score += 30
    exact = all(
        contains({normal(tag) for tag in asset.tags or []}, feature) for feature in spec.features
    )
    return Candidate(version, score, exact)


def _reviewed_by(version: Any) -> str:
    """The reviewed recipe file a generated model was built from, or an empty string."""
    made = (getattr(version, "manifest", None) or {}).get("procedural") or {}
    return str(made.get("reviewed_recipe") or "")


def replaceable(conn: Connection, spec: Spec, row: Any) -> bool:
    """Whether a reviewed recipe should make this object instead of this library model.

    True for a model of an object that has a reviewed recipe, when nobody saw it as detailed (a
    low-poly look, or no look at all: a model of a curated import was never looked at). False once
    a model from that recipe is approved in the library, whatever the look said of it, so that a
    refused one is not made again for every Video.
    """
    from ve_api.visual_assets import generation  # imports this module

    if (
        row.format != "glb"
        or moving_actions(spec.actions)
        or spec.factuality == "documentary"
        or _look(row).get("detail") == "detailed"
        or _reviewed_by(row)
        or not app_settings.model3d(app_settings.stored(conn)).generate
    ):
        return False
    file = generation.reviewed_recipe([spec.concept, row.name])
    return (
        file is not None
        and not conn.execute(
            text(
                "SELECT 1 FROM visual_asset_version WHERE status = 'approved' "
                "AND manifest -> 'procedural' ->> 'reviewed_recipe' = :file LIMIT 1"
            ),
            {"file": file},
        ).scalar()
    )


def _look(version: Any) -> dict[str, Any]:
    """What the visual check wrote about this version; empty before it looked."""
    return dict(getattr(version, "look", None) or {})


# The newest answer of the visual check (visual_assets.looks), which never changes a status.
_LOOK_SQL = (
    "(SELECT t.detail FROM visual_asset_validation t WHERE t.version_id = v.id "
    "AND t.kind = 'visual' AND t.detail ? 'usable' ORDER BY t.created_at DESC LIMIT 1) AS look"
)


def _approved_versions(conn: Connection, category: str) -> list[Any]:
    rows = conn.execute(
        text(
            "SELECT v.id AS version_id, v.asset_id, v.sha256, v.format, v.artifact_id, "  # noqa: S608
            "v.manifest, v.version, a.slug, a.name, a.category, a.tags, a.created_at, "
            "s.commercial_use, s.derivative_allowed, s.redistribution, s.verification_status, "
            f"{_LOOK_SQL} FROM visual_asset_version v JOIN visual_asset a ON a.id = v.asset_id "
            "LEFT JOIN visual_asset_source s ON s.id = v.source_id "
            "JOIN artifact b ON b.id=v.artifact_id AND b.state='PROMOTED' AND b.sha256=v.sha256 "
            "WHERE v.status = 'approved' AND (lower(a.category) IN (lower(:category), :catalog) "
            "OR (:object AND v.format = 'glb')) "
            # An AI picture never answers a requirement: a scene shows it only by choosing it.
            "AND NOT v.manifest ? 'generated' "
            # A model with a skeleton draws a person (visual_assets.humanoids), never a static prop.
            "AND NOT EXISTS (SELECT 1 FROM visual_asset_validation r "
            "WHERE r.version_id = v.id AND r.detail ? 'humanoid') "
            "AND s.verification_status='verified' AND s.commercial_use AND s.derivative_allowed "
            "AND s.license_id IS NOT NULL "
            "ORDER BY a.created_at, a.slug, v.version DESC"
        ),
        {
            "category": category,
            "catalog": catalog_category(category),
            "object": is_object(category),
        },
    ).all()
    return list(rows)


def planning_assets(conn: Connection, brief: str, style: str) -> list[dict[str, Any]]:
    """Shortlist compatible local subjects before either develop path starts authoring.

    Intent matching is word-based, so it misses a model whose tags say nothing (a migrated
    legacy model) and a brief in another language. For full 3D, every other compatible model is
    therefore listed by name, for the session to judge; it is never bound unless the sidecar
    asks for it. The resolver still rechecks the version and freezes the binding, and the editor
    cannot choose an arbitrary object-store key.
    """
    projection = {"full-3d": "perspective", "cartoon-2d": "flat", "cartoon-2.5d": "layered"}
    words = set(subject(brief).split())
    if not words:
        return []
    rows = conn.execute(
        text(
            "SELECT v.id AS version_id, v.format, v.manifest, a.slug, a.name, a.category, a.tags, "  # noqa: S608
            f"{_LOOK_SQL} FROM visual_asset_version v JOIN visual_asset a ON a.id=v.asset_id "
            "JOIN visual_asset_source s ON s.id=v.source_id "
            "JOIN artifact x ON x.id=v.artifact_id AND x.sha256=v.sha256 AND x.state='PROMOTED' "
            "WHERE v.status='approved' AND s.verification_status='verified' "
            "AND NOT v.manifest ? 'generated' "
            "AND s.commercial_use AND s.derivative_allowed AND s.license_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM visual_asset_validation t "
            "WHERE t.version_id=v.id AND (t.result='fail' OR t.detail ? 'humanoid')) "
            "ORDER BY a.slug, v.version DESC"
        )
    )
    matches: list[dict[str, Any]] = []
    catalog: list[tuple[tuple[bool, int], dict[str, Any]]] = []
    seen: set[str] = set()
    for row in rows:
        if row.slug in seen:  # newest compatible version of each asset only
            continue
        if _look(row).get("usable") is False:
            continue
        features = sorted(
            tag for tag in _vocabulary(row, row) if len(tag) > 2 and set(tag.split()) <= words
        )
        named = _named(brief, row.slug)
        # Only full 3D lists the whole catalog. Auto gets a model the brief describes or names.
        by_name = (style == "full-3d" and (named or not features)) or (
            style == "auto" and named and row.format == "glb"
        )
        if by_name or (features and row.format == "glb"):
            # `asset:<slug>` names this exact model; rights, category, projection, format
            # and declared actions still have to pass.
            features = [*features, f"asset:{row.slug}"]
        if not features:
            continue
        # Auto draws each scene its own way: a model in a perspective scene, or an image.
        formats: tuple[str, ...] = ("glb",) if style == "full-3d" else COMPOSE2_IMAGE_FORMATS
        if style == "auto":
            formats = (row.format,) if row.format in ("glb", *COMPOSE2_IMAGE_FORMATS) else ()
        if not formats:
            continue
        spec = Spec(
            brief,
            row.category,
            "perspective"
            if style == "auto" and row.format == "glb"
            else projection.get(style, "any"),
            style if style != "auto" else None,
            tuple(features),
            (),
            "any",
            formats,
        )
        if _incompatible(spec, row, row) is not None:
            continue
        if style == "auto" and row.format != "glb" and "science" in (row.manifest or {}):
            continue  # a photograph of the library: ``library_pictures`` offers it as one
        seen.add(row.slug)
        entry = {
            "category": row.category,
            "features": features[:7] + features[-1:] if len(features) > 8 else features,
            "preferred_formats": [row.format],
            "projection": spec.projection,
        }
        if row.format == "glb":  # empty: the model stands still
            entry["actions"] = sorted(_actions_of(row))
        if not by_name:
            # The name tells apart models that answer to the same word.
            matches.append({**entry, "name": row.name})
            continue
        overlap = len(words & set(normal(row.name).split()))
        catalog.append(((not named, -overlap), {**entry, "name": row.name}))
    weight = rarity(item["features"] for item in matches)
    matches.sort(key=lambda item: -sum(weight[word] for word in item["features"]))
    catalog.sort(key=lambda item: item[0])
    return (matches[:12] + [entry for _, entry in catalog])[:24]


# Pictures a develop session receives with its task: enough to choose from, small enough to look at.
LIBRARY_PICTURES = 8
LIBRARY_DIR = f"{ASSET_MATERIAL_DIR}/library"


def library_pictures(conn: Connection, brief: str) -> list[dict[str, Any]]:
    """Approved pictures of the library whose keywords the brief names, best match first.

    The same brief over the same registry gives the same list. The session looks at the files
    before it searches elsewhere, and is free to use none of them.
    """
    plain = f" {subject(brief)} "
    rows = conn.execute(
        text(
            "SELECT v.id AS version_id, v.artifact_id, v.sha256, v.format, v.manifest->'science' "
            "AS science, a.slug, a.name, a.tags, s.source_url, s.creator, s.license_id, "
            "s.attribution, x.size_bytes "
            "FROM visual_asset_version v JOIN visual_asset a ON a.id = v.asset_id "
            "JOIN visual_asset_source s ON s.id = v.source_id "
            "JOIN artifact x ON x.id = v.artifact_id AND x.sha256 = v.sha256 "
            "AND x.state = 'PROMOTED' "
            "WHERE v.status = 'approved' AND s.verification_status = 'verified' "
            "AND s.commercial_use AND s.derivative_allowed AND s.license_id IS NOT NULL "
            "AND v.manifest ? 'science' AND v.format = ANY(:formats) "
            "AND NOT EXISTS (SELECT 1 FROM visual_asset_validation t "
            "WHERE t.version_id = v.id AND t.result = 'fail') "
            "ORDER BY a.slug, v.version DESC"
        ),
        {"formats": [name for name in COMPOSE2_IMAGE_FORMATS if name != "webp"]},
    )
    found: dict[str, tuple[list[str], dict[str, Any]]] = {}
    for row in rows:
        hits = [tag for tag in row.tags if f" {normal(tag)} " in plain]
        if not hits or row.slug in found:
            continue
        suffix = "jpg" if row.format == "jpeg" else row.format
        found[row.slug] = (
            hits,
            {
                "version_id": str(row.version_id),
                "file": f"{LIBRARY_DIR}/{row.slug}.{suffix}",
                "name": row.name,
                "keywords": list(row.tags),
                "accuracy": row.science.get("accuracy"),
                "limitations": (row.science.get("limitations") or {}).get("en"),
                "source_url": row.source_url,
                "holder": row.creator,
                "license": row.license_id,
                "attribution": row.attribution,
                "sha256": row.sha256,
            },
        )
    weight = rarity(hits for hits, _ in found.values())
    ranked = sorted(
        found.items(), key=lambda item: (-sum(weight[tag] for tag in item[1][0]), item[0])
    )
    return [entry for _, (_, entry) in ranked[:LIBRARY_PICTURES]]


# A picture seen in this many stories is not offered again: a channel must not look repeated. The
# languages and lengths of one Family are one story.
ILLUSTRATION_VIDEOS = 3


def library_illustrations(conn: Connection, brief: str) -> list[dict[str, Any]]:
    """AI pictures Studio made before whose subject the brief names, the least used first.

    They are not ``library_pictures``: a scene that shows a real thing must never get one, so the
    session receives them in a list of their own, with the prompt each was made from.
    """
    plain = f" {subject(brief)} "
    rows = conn.execute(
        text(
            "SELECT * FROM (SELECT v.id AS version_id, v.sha256, v.format, "
            "v.manifest->'generated' AS made, a.slug, a.tags, "
            "(SELECT count(DISTINCT coalesce(w.family_id, u.scope_id)) FROM studio_asset u "
            "LEFT JOIN studio_video w ON w.video_id = u.scope_id "
            "JOIN artifact y ON y.id = u.artifact_id WHERE y.sha256 = v.sha256 "
            "AND u.scope_type = 'video' AND u.superseded_by IS NULL) AS videos "
            "FROM visual_asset_version v JOIN visual_asset a ON a.id = v.asset_id "
            "JOIN visual_asset_source s ON s.id = v.source_id "
            "JOIN artifact x ON x.id = v.artifact_id AND x.sha256 = v.sha256 "
            "AND x.state = 'PROMOTED' "
            "WHERE v.status = 'approved' AND s.verification_status = 'verified' "
            "AND s.commercial_use AND s.derivative_allowed AND s.license_id IS NOT NULL "
            "AND v.manifest ? 'generated' AND v.format = ANY(:formats)) o "
            "WHERE o.videos < :most ORDER BY o.videos, o.slug"
        ),
        {
            "formats": [name for name in COMPOSE2_IMAGE_FORMATS if name != "webp"],
            "most": ILLUSTRATION_VIDEOS,
        },
    )
    found = [(row, [tag for tag in row.tags if f" {normal(tag)} " in plain]) for row in rows]
    weight = rarity(hits for _, hits in found)
    ranked = sorted(  # a stable sort: the least used stays first among equals
        (item for item in found if item[1]), key=lambda item: -sum(weight[tag] for tag in item[1])
    )
    return [
        {
            "version_id": str(row.version_id),
            "file": f"{LIBRARY_DIR}/{row.slug}.{'jpg' if row.format == 'jpeg' else row.format}",
            "shows": row.made["prompt"],
            "model": row.made["model"],
            "width": row.made["width"],
            "height": row.made["height"],
            "sha256": row.sha256,
        }
        for row, _ in ranked[:LIBRARY_PICTURES]
    ]


def _named_object(spec: Spec, asset: Any) -> bool:
    """Whether the need is an object that a model may show only under its own name."""
    return bool(asset.format == "glb" and catalog_category(spec.category) == "prop")


def _is_named(spec: Spec, asset: Any, names: Iterable[str] = ()) -> bool:
    """Whether a model is the object the need names, whatever else the need says about it."""
    return bool(
        asset.format == "glb"
        and is_object(spec.category)
        and same_object([spec.concept, *names], asset.name or "", asset.tags or [])
    )


def _names_the_concept(asset: Any, spec: Spec, names: Iterable[str] = ()) -> bool:
    """Whether the asset's own words appear in what the requirement says it must show.

    A requirement may declare no ``features``. The category alone then decides nothing: every
    approved model of that category would be "compatible", so a wall painting would reuse a chair
    and the gate would report success while the wrong subject was frozen into the package.
    """
    if spec.category.startswith(VECTOR):  # a drawing is reused for the same description only
        return normal(asset.name or "") == normal(spec.concept)
    if _named_object(spec, asset):
        # One shared word is too weak for a model: a wall clock is not the pocket watch.
        return same_object([spec.concept, *names], asset.name or "", asset.tags or [])
    concept = normal(spec.concept)
    if normal(spec.category) != catalog_category(spec.category):
        # The session did not use the catalog's own category, so one shared word is too weak: a
        # wall clock ("jam dinding") is not the pocket watch ("jam saku"). A whole name must match.
        names = {*(normal(tag) for tag in asset.tags or []), normal(asset.name or "")}
        return any(len(name) > 2 and f" {name} " in f" {concept} " for name in names)
    words = {word for word in concept.split() if len(word) > 2}
    if not words:
        return False
    known: set[str] = set()
    for item in (*_vocabulary(asset, asset), normal(asset.name or "")):
        known.update(item.split())
    return bool(words & known)


def unproven_details(spec: Spec, version: Any) -> list[str]:
    """The details a need wants seen on a model that nothing recorded about the model shows.

    A name says which object a model is, not that it has them: a smooth "Red rock" is a rock, but
    not a "fractured rock with open cracks". Such a model is looked at before a Video uses it.
    ``version``: an approved version together with its asset, as ``find_reusable`` returns it.
    """
    if not (is_object(spec.category) and version.format == "glb"):
        return []
    if f"asset:{version.slug}" in spec.features:  # this very model was asked for
        return []
    vocabulary = _vocabulary(version, version)
    return [
        feature
        for feature in spec.features
        if not feature.startswith("asset:") and not contains(vocabulary, feature)
    ]


def find_reusable(
    conn: Connection, spec: Spec, names: Iterable[str] = (), without: Iterable[UUID] = ()
) -> Candidate | None:
    """The best approved version for the spec, exact matches first, or None.

    ``names`` are other names of the same object, which the demand search asks a model for, and
    ``without`` the versions a look already refused for it.

    Automatic reuse needs one positive signal from the requirement itself. An owner attaching or
    approving a version for a demand is an explicit choice and is not filtered by this rule.
    """
    best: Candidate | None = None
    refused = set(without)
    for position, row in enumerate(_approved_versions(conn, spec.category)):
        if row.version_id in refused:
            continue
        named = _is_named(spec, row, names)
        if _incompatible(spec, row, row, named) is not None:
            continue
        chosen = f"asset:{row.slug}" in spec.features
        if _look(row).get("usable") is False:
            continue
        # A rough model stands for an object only when nothing else can: a scene that may also be
        # drawn as an image (`auto`) keeps its picture instead of showing 500 triangles full screen.
        if _look(row).get("detail") == "low_poly" and any(
            fmt != "glb" for fmt in spec.preferred_formats
        ):
            continue
        by_name = not chosen and (_named_object(spec, row) or not spec.features)
        if by_name and not named and not _names_the_concept(row, spec, names):
            continue
        if _failing_validation(conn, row.version_id):
            continue
        candidate = _score(spec, row, row, position)
        if best is None or (candidate.exact, candidate.score) > (best.exact, best.score):
            best = candidate
    return best


def model_could_serve(spec: Spec) -> bool:
    """Whether a 3D catalog model could replace the drawing of this need in a later Video."""
    return (
        is_object(spec.category)
        and spec.projection in ("perspective", "any")
        and (not spec.preferred_formats or "glb" in spec.preferred_formats)
    )


def gap_reason(conn: Connection, spec: Spec) -> str | None:
    """Why the approved assets of this category cannot serve the spec, or None when none exist."""
    reasons = [reason for _, reason in compatible_versions(conn, spec) if reason]
    if not reasons:
        return None
    return max(sorted(set(reasons)), key=reasons.count)


def resolve_requirement(
    conn: Connection, requirement_id: UUID, now: datetime, made: str | None = None
) -> str:
    """Set the resolution of one requirement, reusing what is approved before asking for more.

    ``made`` says how the Video's own scenes show it. Such a need is in place and holds nothing.
    When demands are on and a model or a drawing could serve it, its demand stays open.
    """
    row = conn.execute(
        text("SELECT * FROM visual_requirement WHERE id = :id FOR UPDATE"), {"id": requirement_id}
    ).one()
    spec = spec_of(row)
    if row.resolution in _RESOLVED and row.resolved_version_id is not None:
        still = next(
            (
                v
                for v in _approved_versions(conn, spec.category)
                if v.version_id == row.resolved_version_id
            ),
            None,
        )
        if (
            still is not None
            and _incompatible(spec, still, still, named=True) is None
            and not _failing_validation(conn, still.version_id)
            and not (row.required and all(flags()) and replaceable(conn, spec, still))
        ):
            return str(row.resolution)
    found = find_reusable(conn, spec)
    # A required need whose detail only a look can settle goes to the demand search, which looks.
    # So does one that a model from a reviewed recipe can serve better than the model found.
    look_first = bool(
        found is not None
        and row.required
        and all(flags())
        and (unproven_details(spec, found.row) or replaceable(conn, spec, found.row))
    )
    if found is not None and not look_first:
        conn.execute(
            text(
                "UPDATE visual_requirement SET resolution = 'reusable', "
                "resolved_version_id = :ver, demand_id = NULL, resolution_reason = :why, "
                "updated_at = :n WHERE id = :id"
            ),
            {
                "ver": found.row.version_id,
                "why": "exact approved version" if found.exact else "compatible approved version",
                "n": now,
                "id": requirement_id,
            },
        )
        return "reusable"
    if made is not None:
        # A later Video may show the model or reuse the drawing the engines make for this need.
        wanted = flags()[1] and (model_could_serve(spec) or spec.category.startswith(VECTOR))
        conn.execute(
            text(
                "UPDATE visual_requirement SET resolution = 'made', resolved_version_id = NULL, "
                "demand_id = :d, resolution_reason = :why, updated_at = :n WHERE id = :id"
            ),
            {
                "d": demand_for(conn, spec, now) if wanted else None,
                "why": made,
                "n": now,
                "id": requirement_id,
            },
        )
        return "made"
    if not row.required:
        wanted = flags()[1] and (model_could_serve(spec) or spec.category.startswith(VECTOR))
        conn.execute(
            text(
                "UPDATE visual_requirement SET resolution = 'optional_missing', "
                "resolved_version_id = NULL, demand_id = :d, "
                "resolution_reason = 'optional and nothing compatible', updated_at = :n "
                "WHERE id = :id"
            ),
            {"d": demand_for(conn, spec, now) if wanted else None, "n": now, "id": requirement_id},
        )
        return "optional_missing"
    gap = gap_reason(conn, spec)
    assets, demands = flags()
    if not assets or not demands:
        # Record the unresolved requirement without creating an administrative demand.
        # Only an enabled gate may wait for it.
        conn.execute(
            text(
                "UPDATE visual_requirement SET resolution = 'capability_gap', "
                "resolved_version_id = NULL, demand_id = NULL, resolution_reason = :why, "
                "updated_at = :n WHERE id = :id"
            ),
            {"why": gap or "no compatible approved asset", "n": now, "id": requirement_id},
        )
        return "capability_gap"
    demand_id = demand_for(conn, spec, now)
    conn.execute(
        text(
            "UPDATE visual_requirement SET resolution = 'demand', resolved_version_id = NULL, "
            "demand_id = :d, resolution_reason = :why, "
            "updated_at = :n WHERE id = :id"
        ),
        {
            "d": demand_id,
            "why": f"no compatible approved asset ({gap})"
            if gap
            else "no compatible approved asset",
            "n": now,
            "id": requirement_id,
        },
    )
    audit.record(
        conn,
        actor=ACTOR,
        action="studio.visual.demand_linked",
        entity_type="studio_requirement",
        entity_id=str(requirement_id),
        after={"demand_id": str(demand_id), "video_id": row.video_id},
    )
    return "demand"


# --- demands --------------------------------------------------------------------------------------


def demand_for(conn: Connection, spec: Spec, now: datetime) -> UUID:
    """The pending demand for this fingerprint, or a new one. Never a near match."""
    fingerprint = spec.fingerprint()
    existing = conn.execute(
        text(
            "SELECT id FROM visual_demand WHERE fingerprint = :f "
            "AND state IN ('open', 'paused') FOR UPDATE"
        ),
        {"f": fingerprint},
    ).scalar_one_or_none()
    if existing is not None:
        # A search that found nothing is repeated for a new need, at most once a day: the catalogs
        # grow, and a failed connection or generation says nothing about them.
        conn.execute(
            text(
                "UPDATE visual_demand SET waiting_reason = CASE WHEN waiting_reason = ANY(:over) "
                "AND updated_at < :old THEN :again ELSE waiting_reason END, "
                "search = CASE WHEN waiting_reason = ANY(:over) AND updated_at < :old "
                "THEN search - 'generate_until' - 'still_ok' ELSE search END, "
                "updated_at = CASE WHEN waiting_reason = ANY(:over) AND updated_at >= :old "
                "THEN updated_at ELSE :n END WHERE id = :id"
            ),
            {
                "over": list(RETRY_REASONS),
                "old": now - timedelta(days=1),
                "again": SEARCHING[0],
                "n": now,
                "id": existing,
            },
        )
        return cast(UUID, existing)
    demand_id = uuid4()
    inserted = conn.execute(
        text(
            "INSERT INTO visual_demand (id, fingerprint, concept, category, projection, style, "
            "features, actions, factuality, preferred_formats, state, waiting_reason, created_by, "
            "created_at, updated_at) VALUES (:id, :f, :concept, :category, :projection, :style, "
            ":features, :actions, :factuality, :formats, 'open', 'no_compatible_asset', "
            "'studio-policy', :n, :n) ON CONFLICT DO NOTHING RETURNING id"
        ),
        {
            "id": demand_id,
            "f": fingerprint,
            "concept": spec.concept,
            "category": spec.category,
            "projection": spec.projection,
            "style": spec.style,
            "features": list(spec.features),
            "actions": list(spec.actions),
            "factuality": spec.factuality,
            "formats": list(spec.preferred_formats),
            "n": now,
        },
    ).scalar_one_or_none()
    if inserted is None:  # another transaction created it first
        return cast(
            UUID,
            conn.execute(
                text(
                    "SELECT id FROM visual_demand WHERE fingerprint = :f "
                    "AND state IN ('open', 'paused')"
                ),
                {"f": fingerprint},
            ).scalar_one(),
        )
    audit.record(
        conn,
        actor=ACTOR,
        action="studio.visual.demand_created",
        entity_type="visual_demand",
        entity_id=str(demand_id),
        after={"category": spec.category, "concept": spec.concept},
    )
    return demand_id


def demand(conn: Connection, demand_id: UUID) -> Any:
    row = conn.execute(
        text("SELECT * FROM visual_demand WHERE id = :id"), {"id": demand_id}
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such demand", code="visual.demand_not_found")
    return row


def links_of(conn: Connection, demand_id: UUID) -> list[Any]:
    rows = conn.execute(
        text(
            "SELECT r.*, v.editorial_status, v.video_revision AS current_revision "
            "FROM visual_requirement r "
            "JOIN studio_video v ON v.video_id = r.video_id "
            "WHERE r.demand_id = :d ORDER BY r.video_id, r.requirement_key"
        ),
        {"d": demand_id},
    ).all()
    return list(rows)


def satisfy(
    conn: Connection,
    demand_id: UUID,
    version_id: UUID,
    actor: audit.Actor,
    now: datetime,
    note: str | None = None,
) -> None:
    """Point the demand at one approved version and let every linked requirement continue."""
    row = demand(conn, demand_id)
    if row.state not in ("open", "paused"):
        raise ConflictError(
            f"The demand is {row.state}",
            code="visual.demand_not_open",
            details={"state": row.state},
        )
    version = conn.execute(
        text(
            "SELECT v.id, v.asset_id, v.status, v.format FROM visual_asset_version v "
            "WHERE v.id = :v"
        ),
        {"v": version_id},
    ).one_or_none()
    if version is None:
        raise NotFoundError("No such version", code="visual.version_not_found")
    if version.status != "approved":
        raise UnprocessableError(
            f"The version is {version.status}; approve it first",
            code="visual.version_not_approved",
            details={"status": version.status},
        )
    spec = spec_of(row)
    reason = next(
        (
            why
            for candidate, why in compatible_versions(conn, spec, chosen=True)
            if candidate.version_id == version_id
        ),
        "unverified source, artifact or category",
    )
    if reason is not None:
        raise UnprocessableError(
            f"This asset does not satisfy the demand ({reason})",
            code="visual.asset_incompatible",
            details={"reason": reason},
        )
    conn.execute(
        text(
            "UPDATE visual_demand SET state = 'satisfied', satisfied_asset_id = :a, "
            "satisfied_version_id = :v, waiting_reason = NULL, closed_at = :n, updated_at = :n "
            "WHERE id = :id"
        ),
        {"a": version.asset_id, "v": version_id, "n": now, "id": demand_id},
    )
    conn.execute(
        text(
            "UPDATE visual_demand_candidate SET status = 'approved', decided_by = :by, "
            "decided_at = :n, updated_at = :n WHERE demand_id = :d AND version_id = :v"
        ),
        {"by": f"{actor.type}:{actor.id}", "n": now, "d": demand_id, "v": version_id},
    )
    audit.record(
        conn,
        actor=actor,
        action="studio.visual.demand_satisfied",
        entity_type="visual_demand",
        entity_id=str(demand_id),
        after={"version_id": str(version_id), "note": note},
    )
    reconcile_demand(conn, demand_id, now)


def _search_again(conn: Connection, row: Any, why: str, now: datetime) -> None:
    """Open the demand for one new search. What was tried before is not tried again."""
    kept = ("names", "single_object", "form", "tried", "round")
    search = {k: v for k, v in dict(row.search or {}).items() if k in kept}
    conn.execute(
        text(
            "UPDATE visual_demand SET state = 'open', satisfied_asset_id = NULL, "
            "satisfied_version_id = NULL, closed_at = NULL, updated_at = :n, "
            "waiting_reason = :w, search = CAST(:s AS jsonb) WHERE id = :id"
        ),
        {"n": now, "w": SEARCHING[0], "s": json.dumps({**search, "note": why}), "id": row.id},
    )


def withdrawn(conn: Connection, video_id: str, revision: int) -> set[UUID]:
    """The versions this revision still points at although they are not approved any more."""
    return set(
        conn.execute(
            text(
                "SELECT v.id FROM visual_asset_version v WHERE v.status <> 'approved' AND v.id IN ("
                "SELECT version_id FROM visual_binding WHERE video_id = :v AND video_revision = :r "
                "UNION SELECT resolved_version_id FROM visual_requirement "
                "WHERE video_id = :v AND video_revision = :r)"
            ),
            {"v": video_id, "r": revision},
        ).scalars()
    )


def withdraw(conn: Connection, version_id: UUID, now: datetime) -> None:
    """Take a version that is no longer approved out of all unfinished work, and have it replaced.

    Every demand it satisfied is searched for once more. A Video that is not packaged yet resolves
    its needs again; a package that waits for a runner is made anew. A package a runner is already
    building is replaced when it comes back (``workflow.after_package``), and one that was handed
    off keeps its record.
    """
    videos = conn.execute(
        text(
            "SELECT video_id, video_revision, editorial_status FROM studio_video s "
            "WHERE editorial_status IN ('in_review', 'approved') AND (EXISTS (SELECT 1 FROM "
            "visual_requirement r WHERE r.video_id = s.video_id AND r.resolved_version_id = :x "
            "AND r.video_revision = s.video_revision) OR EXISTS (SELECT 1 FROM visual_binding b "
            "WHERE b.video_id = s.video_id AND b.video_revision = s.video_revision "
            "AND b.version_id = :x)) ORDER BY video_id FOR UPDATE"
        ),
        {"x": version_id},
    ).all()
    for demand_id in conn.execute(
        text(
            "SELECT id FROM visual_demand WHERE satisfied_version_id = :x AND state = 'satisfied' "
            "ORDER BY id"
        ),
        {"x": version_id},
    ).scalars():
        reconcile_demand(conn, demand_id, now)
    for video in videos:
        if video.editorial_status == "in_review":
            sync_requirements(conn, video.video_id, now)
            resume_video(conn, video.video_id, now)
            continue
        queued = conn.execute(
            text(
                "UPDATE studio_task SET status = 'cancelled', updated_at = :n WHERE video_id = :v "
                "AND kind = 'package' AND status = 'queued' RETURNING task_id"
            ),
            {"v": video.video_id, "n": now},
        ).first()
        # A package that waits for the owner's last approval would be sent with the old model.
        waiting = conn.execute(
            text(
                "DELETE FROM studio_gate WHERE video_id = :v AND video_revision = :r "
                "AND gate = 'pre_handoff' AND status = 'pending' RETURNING 1"
            ),
            {"v": video.video_id, "r": video.video_revision},
        ).first()
        if queued or waiting:
            package_again(conn, video.video_id, version_id, now)


def package_again(conn: Connection, video_id: str, version_id: UUID, now: datetime) -> None:
    """Send an approved Video back for a package without the withdrawn version."""
    from ve_api.studio.workflow import enqueue_package  # cycle at import time

    # In review again, so the new package waits for the replacement like the first one did.
    conn.execute(
        text(
            "UPDATE studio_video SET editorial_status = 'in_review', updated_at = :n "
            "WHERE video_id = :v"
        ),
        {"v": video_id, "n": now},
    )
    audit.record(
        conn,
        actor=ACTOR,
        action="studio.visual.package_replaced",
        entity_type="studio_video",
        entity_id=video_id,
        reason_code="visual.version_withdrawn",
        after={"version_id": str(version_id)},
    )
    enqueue_package(conn, video_id, now)


def reconcile_demand(conn: Connection, demand_id: UUID, now: datetime) -> None:
    """Bring every requirement linked to the demand in line with the demand's state.

    A demand whose fulfilling version was quarantined or deprecated reopens and is searched for
    again: the requirements wait instead of pointing at a version the registry no longer trusts.
    """
    row = demand(conn, demand_id)
    reason: str | None = None
    status = None
    if row.satisfied_version_id is not None:
        status = conn.execute(
            text("SELECT status FROM visual_asset_version WHERE id = :v"),
            {"v": row.satisfied_version_id},
        ).scalar_one_or_none()
    if row.state == "satisfied" and status != "approved":
        reason = f"fulfilled version is {status or 'missing'}"
        _search_again(conn, row, reason, now)
        row = demand(conn, demand_id)
        audit.record(
            conn,
            actor=ACTOR,
            action="studio.visual.demand_reopened",
            entity_type="visual_demand",
            entity_id=str(demand_id),
            reason_code="visual.demand_stale_version",
            after={"version_status": status},
        )
    links = links_of(conn, demand_id)
    if not links and row.state in ("open", "paused"):
        conn.execute(
            text(
                "UPDATE visual_demand SET state = 'cancelled', closed_at = :n, updated_at = :n, "
                "waiting_reason = 'no requirement needs it any more' WHERE id = :id"
            ),
            {"n": now, "id": demand_id},
        )
        audit.record(
            conn,
            actor=ACTOR,
            action="studio.visual.demand_cancelled",
            entity_type="visual_demand",
            entity_id=str(demand_id),
            reason="no requirement needs it any more",
        )
        return
    for link in links:
        if link.resolution == "made" and not (
            # Its scenes have a picture, so it waits for nothing. A model that arrives before the
            # package is made still takes the picture's place; a later one serves the next Video.
            row.state == "satisfied"
            and link.editorial_status == "in_review"
            and link.video_revision == link.current_revision
        ):
            continue
        if row.state == "satisfied":
            resolution, version_id, note = "satisfied", row.satisfied_version_id, None
        elif row.state == "cancelled":
            resolution, version_id, note = "cancelled", None, "demand cancelled"
        else:
            if not link.required:
                resolution, version_id, note = "optional_missing", None, "demand waiting"
            else:
                resolution, version_id, note = "demand", None, reason or "demand waiting"
        if (
            link.resolution == resolution
            and link.resolved_version_id == version_id
            and link.resolution_reason == note
        ):
            continue
        conn.execute(
            text(
                "UPDATE visual_requirement SET resolution = :res, resolved_version_id = :ver, "
                "resolution_reason = :why, updated_at = :n WHERE id = :id"
            ),
            {
                "res": resolution,
                "ver": version_id,
                "why": note,
                "n": now,
                "id": link.id,
            },
        )
        if resolution in _RESOLVED:
            resume_video(conn, link.video_id, now)


def resume_video(conn: Connection, video_id: str, now: datetime) -> bool:
    """Package a Video that waited for visuals, when it is ready and the gate allows it.

    A Video whose script gate waits for the owner is not resumed: the owner's decision is still
    missing. A gate that already passed (by itself, or by the owner before the last visual
    arrived) resumes exactly once, because an unfinished package task of the same Video is not
    created twice.
    """
    from ve_api.studio.workflow import enqueue_package, script_auto  # cycle at import time

    video = conn.execute(
        text(
            "SELECT v.video_revision, v.editorial_status, v.mode, v.gate_policy, g.status AS gate "
            "FROM studio_video v LEFT JOIN studio_gate g ON g.video_id = v.video_id "
            "AND g.video_revision = v.video_revision AND g.gate = 'script_review' "
            "WHERE v.video_id = :v"
        ),
        {"v": video_id},
    ).one_or_none()
    if (
        video is None
        or video.editorial_status != "in_review"
        or video.gate
        not in (
            "auto",
            "approved",
        )
    ):
        return False
    if video.gate == "auto" and not script_auto(video.mode, video.gate_policy):
        return False
    ready, _blocked = gate(conn, video_id, video.video_revision)
    if not ready:
        return False
    if waiting := models_pending(conn, video_id, video.video_revision, now):
        hold_for_models(conn, video_id, video.video_revision, waiting, now)
        return False
    if busy_package_task(conn, video_id):
        return False
    enqueue_package(conn, video_id, now)
    audit.record(
        conn,
        actor=ACTOR,
        action="studio.visual.resumed",
        entity_type="studio_video",
        entity_id=video_id,
        after={"revision": video.video_revision},
    )
    return True


def busy_package_task(conn: Connection, video_id: str) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM studio_task WHERE video_id = :v AND kind = 'package' "
                "AND status IN ('queued', 'claimed') LIMIT 1"
            ),
            {"v": video_id},
        ).first()
        is not None
    )


# --- the package gate and the frozen bindings -----------------------------------------------------


def gate(conn: Connection, video_id: str, revision: int) -> tuple[bool, list[dict[str, Any]]]:
    """Whether required visuals are all in place, and what is still waiting.

    On by default. ``VE_VISUAL_ASSETS_ENABLED=0`` switches it off: lookup still reuses compatible
    assets, but missing assets do not hold the Video. On, every waiting requirement
    carries the capability it lacks and the action that unblocks it, so a block is never a dead end.
    """
    assets, _ = flags()
    if not assets:
        return True, []
    rows = conn.execute(
        text(
            "SELECT requirement_key, concept, category, resolution, resolution_reason, demand_id "
            "FROM visual_requirement WHERE video_id = :v AND video_revision = :r "
            "AND required ORDER BY requirement_key"
        ),
        {"v": video_id, "r": revision},
    ).all()
    blocked = []
    for row in rows:
        if row.resolution in _IN_PLACE:
            continue
        reason = row.resolution_reason or row.resolution
        blocked.append(
            {
                "requirement_key": row.requirement_key,
                "concept": row.concept,
                "category": row.category,
                "state": row.resolution,
                "reason": reason,
                "capability_gap": capability_gap(reason),
                "demand_id": str(row.demand_id) if row.demand_id else None,
            }
        )
    return (not blocked), blocked


_MODEL_REASON = re.compile(r"(models|motion)\.[a-z_]{1,40}")
_FALLBACK_REASON = re.compile(r"fallback\.[a-z_]{1,40}")
_FALLBACK_KIND = re.compile(r"[a-z_]{1,32}")
_SCENE_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")
_MODEL_SCENES = frozenset({"model", "render"})
_REPORTED_KEYS = 16


def _reported_keys(raw: Any) -> list[str]:
    """The requirements a shown scene entry names, bounded and validated like any report field."""
    if not isinstance(raw, list) or len(raw) > _REPORTED_KEYS:
        return []
    keys: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not _KEY.fullmatch(item):
            return []
        if item not in keys:
            keys.append(item)
    return keys


def package_models(raw: Any) -> list[dict[str, Any]]:
    """The runner's report of which scenes show their model or move, read as untrusted data.

    A newer report also names the ``requirement_keys`` a shown scene rendered; a report with only
    scene ids stays valid and is treated as scene-level evidence.
    """
    found = []
    for item in raw[:200] if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("shown"), bool):
            continue
        scene_id, reason = item.get("scene_id"), item.get("reason")
        if not isinstance(scene_id, str) or not _SCENE_ID.fullmatch(scene_id):
            continue
        if reason is not None and not _MODEL_REASON.fullmatch(str(reason)):
            continue
        entry: dict[str, Any] = {"scene_id": scene_id, "shown": item["shown"], "reason": reason}
        keys = _reported_keys(item.get("requirement_keys"))
        if keys:
            entry["requirement_keys"] = keys
        found.append(entry)
    return found


def package_fallbacks(raw: Any) -> list[dict[str, Any]]:
    """The runner's report of scenes whose chosen visual was replaced or left unchecked.

    Each entry says which scene changed, why, and for a replaced picture whether Studio ever
    looked at the replacement's bytes. Read as untrusted data, bounded like the other reports.
    """
    items = raw.get("items") if isinstance(raw, dict) else None
    found = []
    for item in items[:200] if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        scene_id, reason = item.get("scene_id"), item.get("reason")
        if not isinstance(scene_id, str) or not _SCENE_ID.fullmatch(scene_id):
            continue
        if not isinstance(reason, str) or not _FALLBACK_REASON.fullmatch(reason):
            continue
        entry: dict[str, Any] = {"scene_id": scene_id, "reason": reason}
        for key in ("from", "to"):
            value = item.get(key)
            if isinstance(value, str) and _FALLBACK_KIND.fullmatch(value):
                entry[key] = value
        detail = item.get("detail")
        if isinstance(detail, str) and detail:
            entry["detail"] = detail[:300]
        if isinstance(item.get("checked"), bool):
            entry["checked"] = item["checked"]
        found.append(entry)
    return found


def _scene_types(conn: Connection, video_id: str) -> dict[str, str]:
    """The visual type each scene declares, so a vector drawing never counts as a model."""
    types: dict[str, str] = {}
    for scene in scenes_of(conn, video_id).get("scenes", []):
        scene_id, visual = scene.get("id"), scene.get("visual")
        kind = visual.get("type") if isinstance(visual, dict) else None
        if isinstance(scene_id, str) and isinstance(kind, str):
            types[scene_id] = kind
    return types


_Evidence = tuple[set[str], set[str], dict[str, set[str]]]


def _package_evidence(entries: list[dict[str, Any]]) -> _Evidence:
    """The shown scenes, keyed scenes, and shown keys of one package report.

    A scene reported only by its id is scene-level evidence; a scene whose entry names
    ``requirement_keys`` is checked by key, so one requirement never vouches for another.
    """
    shown_scenes: set[str] = set()
    keyed_scenes: set[str] = set()
    shown_keys: dict[str, set[str]] = {}
    for entry in entries:
        scene_id = entry["scene_id"]
        keys = entry.get("requirement_keys")
        if keys:
            keyed_scenes.add(scene_id)
            if entry["shown"]:
                shown_keys.setdefault(scene_id, set()).update(keys)
        elif entry["shown"]:
            shown_scenes.add(scene_id)
    return shown_scenes, keyed_scenes, shown_keys


def _delivery(
    scene_id: str,
    key: str,
    needs: dict[str, set[str]],
    evidence: _Evidence,
) -> str:
    """Whether one report delivers a requirement: ``shown``, ``unverified``, or ``missing``."""
    shown_scenes, keyed_scenes, shown_keys = evidence
    if scene_id in keyed_scenes:
        return "shown" if key in shown_keys.get(scene_id, set()) else "missing"
    if scene_id not in shown_scenes:
        return "missing"
    # Scene-level proof cannot tell two needs of the same kind in one scene apart.
    return "unverified" if len(needs.get(scene_id, set())) > 1 else "shown"


def _verdict(*signals: str) -> str:
    """The strongest delivery the reports prove: shown beats unverified beats missing."""
    for step in ("shown", "unverified"):
        if step in signals:
            return step
    return "missing"


def motion_limitations(
    conn: Connection,
    video_id: str,
    revision: int,
    models: Any,
    moving: Any,
    fallbacks: Any = None,
) -> list[dict[str, Any]]:
    """Needs whose bound model or requested movement the package does not show, never blocking.

    Model delivery (``models.json`` shown, or a model/render scene whose moving entry is shown)
    and motion delivery (``moving.json`` shown) are checked separately, so a moving vector drawing
    never stands in for a model that was asked for. A requirement with non-empty ``actions`` asks
    for movement even when it is optional and whatever its resolution; a GLB need is checked when
    it asks for ``glb`` and was bound or made.

    Each finding carries a ``status``: ``limitation`` when the delivery is missing and nothing
    replaced it; ``fallback`` when the scene recorded an explicit replacement in
    ``fallbacks.json``, whose reason is kept as ``substitute``; ``unverified`` when the report
    only describes the scene and more than one requirement in that scene needs the same delivery,
    so the evidence cannot say which one is shown. The report does not block: it is the actionable
    limitation the owner sees, so a planned or bound asset is never taken for one that was
    rendered.
    """
    model_evidence = _package_evidence(package_models(models))
    moving_evidence = _package_evidence(package_models(moving))
    types = _scene_types(conn, video_id)
    fallback_by_scene: dict[str, str] = {}
    for reported in package_fallbacks(fallbacks):
        fallback_by_scene.setdefault(reported["scene_id"], reported["reason"])
    rows = conn.execute(
        text(
            "SELECT requirement_key, scene_ids, actions, preferred_formats, resolution "
            "FROM visual_requirement WHERE video_id = :v AND video_revision = :r "
            "ORDER BY requirement_key"
        ),
        {"v": video_id, "r": revision},
    ).all()
    glb_needs: dict[str, set[str]] = {}
    motion_needs: dict[str, set[str]] = {}
    for row in rows:
        asks_glb = "glb" in (row.preferred_formats or []) and row.resolution in _IN_PLACE
        asks_motion = bool(row.actions)
        for scene_id in row.scene_ids or []:
            if asks_glb:
                glb_needs.setdefault(scene_id, set()).add(row.requirement_key)
            if asks_motion:
                motion_needs.setdefault(scene_id, set()).add(row.requirement_key)
    found: list[dict[str, Any]] = []
    for row in rows:
        asks_glb = "glb" in (row.preferred_formats or []) and row.resolution in _IN_PLACE
        asks_motion = bool(row.actions)
        if not asks_glb and not asks_motion:
            continue
        for scene_id in row.scene_ids or []:
            motion = (
                _delivery(scene_id, row.requirement_key, motion_needs, moving_evidence)
                if asks_motion
                else "shown"
            )
            glb = "shown"
            if asks_glb:
                signals = [_delivery(scene_id, row.requirement_key, glb_needs, model_evidence)]
                # A choreographed model/render scene shows its GLB through its moving entry too.
                if types.get(scene_id) in _MODEL_SCENES:
                    signals.append(
                        _delivery(scene_id, row.requirement_key, glb_needs, moving_evidence)
                    )
                glb = _verdict(*signals)
            if motion == "missing":
                state, reason = "missing", "motion.not_shown"
            elif glb == "missing":
                state, reason = "missing", "models.not_in_render"
            elif motion == "unverified":
                state, reason = "unverified", "motion.scene_level_only"
            elif glb == "unverified":
                state, reason = "unverified", "models.scene_level_only"
            else:
                continue
            substitute = fallback_by_scene.get(scene_id)
            if state == "missing" and substitute is not None:
                entry: dict[str, Any] = {
                    "requirement_key": row.requirement_key,
                    "scene_id": scene_id,
                    "status": "fallback",
                    "reason": reason,
                    "substitute": substitute,
                }
            else:
                entry = {
                    "requirement_key": row.requirement_key,
                    "scene_id": scene_id,
                    "status": "unverified" if state == "unverified" else "limitation",
                    "reason": reason,
                }
            found.append(entry)
    return found


def mismatched_requirements(conn: Connection, video_id: str, revision: int) -> list[dict[str, Any]]:
    """Needs a Video's scenes already show, whose linked demand still waits or ended without one.

    ``made`` is about the scenes at hand; the demand is the search for a better or reusable
    asset. When the search failed or was paused the two records still differ, so the gate report
    names each one instead of hiding the failed demand behind the resolution.
    """
    rows = conn.execute(
        text(
            "SELECT r.requirement_key, r.resolution, r.demand_id, d.state, d.waiting_reason "
            "FROM visual_requirement r JOIN visual_demand d ON d.id = r.demand_id "
            "WHERE r.video_id = :v AND r.video_revision = :r AND r.resolution = ANY(:in_place) "
            "AND (d.state = 'paused' OR (d.state = 'open' AND d.waiting_reason = ANY(:failed))) "
            "ORDER BY r.requirement_key LIMIT 50"
        ),
        {
            "v": video_id,
            "r": revision,
            "in_place": list(_IN_PLACE),
            "failed": list(RETRY_REASONS),
        },
    ).all()
    return [
        {
            "requirement_key": row.requirement_key,
            "resolution": row.resolution,
            "demand_id": str(row.demand_id),
            "demand_state": row.state,
            "demand_reason": row.waiting_reason,
        }
        for row in rows
    ]


# Above this share of borrowed pictures the owner is told to watch the video before publishing.
BORROWED_LIMIT_PERCENT = 20


class BorrowedPictures(BaseModel):
    """The scenes that show the picture of another scene, because they had none of their own."""

    scene_ids: list[str]
    total: int
    look_first: bool


def borrowed_pictures(raw: Any) -> BorrowedPictures | None:
    """The runner's report of borrowed pictures, read as untrusted data."""
    if not isinstance(raw, dict) or type(total := raw.get("total")) is not int:
        return None
    items = raw.get("scenes")
    ids = [
        item["scene_id"]
        for item in (items[:200] if isinstance(items, list) else [])
        if isinstance(item, dict)
        and isinstance(item.get("scene_id"), str)
        and _SCENE_ID.fullmatch(item["scene_id"])
    ]
    if not ids or total < len(ids):
        return None
    return BorrowedPictures(
        scene_ids=ids, total=total, look_first=100 * len(ids) > BORROWED_LIMIT_PERCENT * total
    )


# The states of a demand whose model may still arrive (visual_assets.demand_search).
GENERATING = "model_generating"
SEARCHING = ("no_compatible_asset", "catalog_model_importing", "model_checking", GENERATING)
# Ended without a model for a reason that may have passed: searched again for a new need, at most
# once a day, or when the owner asks (``set_state``).
RETRY_REASONS = (
    "no_catalog_model",
    "catalog_search_failed",
    "model_generation_failed",
    "generation_router_unconfigured",
    "generation_engine_unavailable",
    "generation_rights_unreviewed",  # no longer given; demands that ended with it may retry
)


def models_pending(conn: Connection, video_id: str, revision: int, now: datetime) -> list[str]:
    """The objects whose model or still is being made, while the package may wait for it.

    The wait has an end that is written on the gate when it starts. After it, or when nothing can
    find or make a model here, the scenes keep their pictures: a model never holds a Video.
    """
    from ve_api.visual_assets import stills  # cycle at import time

    settings = load_settings(VisualAssetSettings)
    if not settings.jobs_enabled:
        return []
    stored = app_settings.stored(conn)
    config = app_settings.model3d(stored)
    drawing = stills.pending(conn, video_id, now) if config.wait_minutes else []
    return sorted({*drawing, *_models_searched(conn, video_id, revision, now, settings)})


def _models_searched(
    conn: Connection, video_id: str, revision: int, now: datetime, settings: VisualAssetSettings
) -> list[str]:
    if not settings.asset_demands_enabled:
        return []
    stored = app_settings.stored(conn)
    config = app_settings.model3d(stored)
    acquiring = stored.get("visual.acquire.enabled", settings.acquire_enabled) is True
    if not (acquiring or config.generate):
        return []
    rows = conn.execute(
        text(
            "SELECT r.concept, d.id, d.factuality, d.search->>'generate_until' AS until "
            "FROM visual_requirement r JOIN visual_demand d ON d.id = r.demand_id "
            "WHERE r.video_id = :v AND r.video_revision = :r AND d.state = 'open' "
            "AND d.waiting_reason = ANY(:s) AND d.search->>'released' IS DISTINCT FROM 'true' "
            "ORDER BY r.concept"
        ),
        {"v": video_id, "r": revision, "s": list(SEARCHING)},
    ).all()
    if not rows:
        return []
    wait = conn.execute(
        text(
            "SELECT report->'model_wait' FROM studio_gate WHERE video_id = :v "
            "AND video_revision = :r AND gate = 'script_review'"
        ),
        {"v": video_id, "r": revision},
    ).scalar_one_or_none()
    if not wait or datetime.fromisoformat(wait["until"]) > now:
        return sorted({str(row.concept) for row in rows})
    if wait.get("minutes") == 0:  # the owner chose not to wait at all
        return []
    waiting = set()
    for row in rows:
        until = row.until
        if until is None and config.generate and row.factuality != "documentary":
            # The search used up the wait: generating the model gets its own time, once.
            until = (now + timedelta(minutes=config.generate_minutes)).isoformat()
            conn.execute(
                text(
                    "UPDATE visual_demand SET search = jsonb_set(search, '{generate_until}', "
                    "to_jsonb(CAST(:u AS text))) WHERE id = :id"
                ),
                {"u": until, "id": row.id},
            )
        if until and datetime.fromisoformat(until) > now:
            waiting.add(str(row.concept))
    return sorted(waiting)


def hold_for_models(
    conn: Connection, video_id: str, revision: int, waiting: list[str], now: datetime
) -> None:
    """Record that the package waits for models, and until when. The first end stays."""
    minutes = app_settings.model3d(app_settings.stored(conn)).wait_minutes
    report = {
        "concepts": waiting[:20],
        "until": (now + timedelta(minutes=minutes)).isoformat(),
        "minutes": minutes,
    }
    started = conn.execute(
        text(
            "UPDATE studio_gate SET report = jsonb_set(COALESCE(report, '{}'::jsonb), "
            "'{model_wait}', CAST(:rep AS jsonb)) WHERE video_id = :v AND video_revision = :r "
            "AND gate = 'script_review' AND NOT COALESCE(report, '{}'::jsonb) ? 'model_wait'"
        ),
        {"v": video_id, "r": revision, "rep": json.dumps(report)},
    ).rowcount
    if started:
        audit.record(
            conn,
            actor=ACTOR,
            action="studio.visual.models_waiting",
            entity_type="studio_video",
            entity_id=video_id,
            reason_code="studio.models_pending",
            after={"revision": revision, **report},
        )


def release_waiting(conn: Connection, now: datetime) -> int:
    """Package every Video whose models arrived, could not be had, or took too long."""
    rows = conn.execute(
        text(
            "SELECT v.video_id, v.video_revision FROM studio_video v JOIN studio_gate g "
            "ON g.video_id = v.video_id AND g.video_revision = v.video_revision "
            "WHERE v.editorial_status = 'in_review' AND g.gate = 'script_review' "
            "AND g.status IN ('auto', 'approved') AND g.report ? 'model_wait' "
            "ORDER BY v.video_id LIMIT 50"
        )
    ).all()
    return sum(resume_video(conn, row.video_id, now) for row in rows)


def block_reason(blocked: list[dict[str, Any]]) -> str:
    return "; ".join(
        f"{item['requirement_key']}: {item['reason']}"
        + (f" ({item['capability_gap']['recovery']})" if item.get("capability_gap") else "")
        for item in blocked
    )[:500]


def freeze(conn: Connection, video_id: str, revision: int, now: datetime) -> list[dict[str, Any]]:
    """Pin the exact version each requirement uses, once per Video revision."""
    rows = conn.execute(
        text(
            "SELECT * FROM visual_requirement WHERE video_id = :v AND video_revision = :r "
            "AND resolution IN ('reusable', 'satisfied') AND resolved_version_id IS NOT NULL "
            "ORDER BY requirement_key"
        ),
        {"v": video_id, "r": revision},
    ).all()
    frozen: list[dict[str, Any]] = []
    for row in rows:
        version = conn.execute(
            text(
                "SELECT v.id, v.asset_id, v.artifact_id, v.sha256, v.format, v.status, "
                "v.manifest, a.slug FROM visual_asset_version v "
                "JOIN visual_asset a ON a.id = v.asset_id "
                "JOIN visual_asset_source s ON s.id=v.source_id "
                "JOIN artifact b ON b.id=v.artifact_id AND b.state='PROMOTED' "
                "AND b.sha256=v.sha256 "
                "WHERE v.id=:v AND s.verification_status='verified' AND s.commercial_use "
                "AND s.derivative_allowed AND s.license_id IS NOT NULL"
            ),
            {"v": row.resolved_version_id},
        ).one_or_none()
        if version is None or version.status != "approved":
            raise ConflictError(
                f"{row.requirement_key} points at a version that is not approved",
                code="visual.binding_stale",
                details={"requirement_key": row.requirement_key},
            )
        if _failing_validation(conn, version.id):
            raise ConflictError(
                f"{row.requirement_key} points at a version whose validation failed",
                code="visual.binding_stale",
                details={"requirement_key": row.requirement_key},
            )
        size = conn.execute(
            text("SELECT coalesce(size_bytes, 0) FROM artifact WHERE id = :a"),
            {"a": version.artifact_id},
        ).scalar_one_or_none()
        files = [
            {
                "role": file.role,
                "path": file.relative_path,
                "artifact_id": str(file.artifact_id),
                "sha256": file.sha256,
                "bytes": file.bytes,
            }
            for file in conn.execute(
                text(
                    "SELECT role, relative_path, artifact_id, sha256, bytes "
                    "FROM visual_asset_file WHERE version_id = :v "
                    # An original kept beside its rendition is evidence, not a render input.
                    "AND role NOT IN ('preview', 'source') "
                    "ORDER BY relative_path"
                ),
                {"v": version.id},
            )
        ]
        if not files:
            # A version whose bytes are one file (a .glb, a .png) has no file list, and a preview is
            # not a render input: its own artifact is that file, and the package carries it.
            files = [
                {
                    "role": "primary",
                    "path": f"{version.slug}.{version.format}",
                    "artifact_id": str(version.artifact_id),
                    "sha256": version.sha256,
                    "bytes": int(size or 0),
                }
            ]
        entry = {
            "requirement_key": row.requirement_key,
            "concept": row.concept,
            "asset_id": str(version.asset_id),
            "asset_slug": version.slug,
            "version_id": str(version.id),
            "artifact_id": str(version.artifact_id),
            "sha256": version.sha256,
            "format": version.format,
            "size_bytes": 0,
            "scene_ids": list(row.scene_ids or []),
            "continuity_key": row.continuity_key,
            "files": files,
        }
        entry["size_bytes"] = int(size or 0)
        conn.execute(
            text(
                "INSERT INTO visual_binding (video_id, video_revision, requirement_key, demand_id, "
                "asset_id, version_id, artifact_id, sha256, size_bytes, format, files, scene_ids, "
                "continuity_key) VALUES (:video, :rev, :key, :demand, :asset, :version, :artifact, "
                ":sha, :size, :format, CAST(:files AS jsonb), :scenes, :continuity) "
                "ON CONFLICT (video_id, video_revision, requirement_key) DO UPDATE SET "
                "files = EXCLUDED.files, sha256 = EXCLUDED.sha256, "
                # A revision may show the same subject in more scenes: they get the asset too.
                "scene_ids = EXCLUDED.scene_ids, updated_at = now() "
                "WHERE visual_binding.version_id = EXCLUDED.version_id"
            ),
            {
                "video": video_id,
                "rev": revision,
                "key": row.requirement_key,
                "demand": row.demand_id,
                "asset": version.asset_id,
                "version": version.id,
                "artifact": version.artifact_id,
                "sha": version.sha256,
                "size": entry["size_bytes"],
                "format": version.format,
                "files": json.dumps(entry["files"]),
                "scenes": entry["scene_ids"],
                "continuity": row.continuity_key,
            },
        )
        frozen.append(entry)
    if frozen:
        _store_bindings_document(conn, video_id, revision, frozen, now)
    return frozen


def _store_bindings_document(
    conn: Connection, video_id: str, revision: int, frozen: list[dict[str, Any]], now: datetime
) -> None:
    body = json.dumps(
        {"video_id": video_id, "video_revision": revision, "bindings": frozen},
        sort_keys=True,
        indent=2,
    )
    digest = hashlib.sha256(body.encode()).hexdigest()
    latest = conn.execute(
        text(
            "SELECT version, body_sha256 FROM studio_document WHERE scope_type = 'video' "
            "AND scope_id = :v AND path = :p ORDER BY version DESC LIMIT 1"
        ),
        {"v": video_id, "p": BINDINGS_PATH},
    ).one_or_none()
    if latest is not None and latest.body_sha256 == digest:
        return
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES ('video', :v, :p, :version, 'visual_bindings', "
            "'application/json', :body, :sha, 'system:studio')"
        ),
        {
            "v": video_id,
            "p": BINDINGS_PATH,
            "version": (latest.version if latest else 0) + 1,
            "body": body,
            "sha": digest,
        },
    )
    audit.record(
        conn,
        actor=ACTOR,
        action="studio.visual.bindings_frozen",
        entity_type="studio_video",
        entity_id=video_id,
        after={"revision": revision, "bindings": len(frozen), "sha256": digest},
    )


def bindings(conn: Connection, video_id: str, revision: int) -> list[Any]:
    rows = conn.execute(
        text(
            "SELECT * FROM visual_binding WHERE video_id = :v AND video_revision = :r "
            "ORDER BY requirement_key"
        ),
        {"v": video_id, "r": revision},
    ).all()
    return list(rows)


def verify(conn: Connection, video_id: str, revision: int) -> list[str]:
    """Problems that must stop a handoff: a binding whose bytes or approval no longer hold."""
    problems: list[str] = []
    for binding in bindings(conn, video_id, revision):
        row = conn.execute(
            text(
                "SELECT v.status, v.sha256, a.state AS artifact_state, a.sha256 AS artifact_sha, "
                "s.verification_status, s.license_id, s.commercial_use, s.derivative_allowed "
                "FROM visual_asset_version v LEFT JOIN artifact a "
                "ON a.id=:artifact AND a.id=v.artifact_id "
                "LEFT JOIN visual_asset_source s ON s.id = v.source_id "
                "WHERE v.id = :v"
            ),
            {"v": binding.version_id, "artifact": binding.artifact_id},
        ).one_or_none()
        if row is None:
            problems.append(f"{binding.requirement_key}: version or artifact is gone")
        elif row.status != "approved":
            problems.append(f"{binding.requirement_key}: version is {row.status}")
        elif row.verification_status != "verified" or not (
            row.license_id and row.commercial_use and row.derivative_allowed
        ):
            problems.append(f"{binding.requirement_key}: licence no longer permits use")
        elif _failing_validation(conn, binding.version_id):
            problems.append(f"{binding.requirement_key}: validation failed")
        elif (
            row.artifact_state != "PROMOTED"
            or row.sha256 != binding.sha256
            or row.artifact_sha != binding.sha256
        ):
            problems.append(f"{binding.requirement_key}: artifact bytes changed")
        for file in binding.files or []:
            found = conn.execute(
                text("SELECT sha256 FROM artifact WHERE id = :a"), {"a": UUID(file["artifact_id"])}
            ).scalar_one_or_none()
            if found != file["sha256"]:
                problems.append(f"{binding.requirement_key}: {file['path']} bytes changed")
    return problems


# --- candidates -----------------------------------------------------------------------------------


def attach_candidate(
    conn: Connection,
    demand_id: UUID,
    version_id: UUID,
    actor: audit.Actor,
    now: datetime,
    note: str | None = None,
) -> UUID:
    """Attach an uploaded asset version to a demand for review."""
    row = demand(conn, demand_id)
    if row.state not in ("open", "paused"):
        raise ConflictError(f"The demand is {row.state}", code="visual.demand_not_open")
    version = conn.execute(
        text(
            "SELECT x.id, x.asset_id, a.slug, a.name, a.category, a.tags, x.manifest, x.format, "
            "s.commercial_use, s.derivative_allowed, s.verification_status "
            "FROM visual_asset_version x JOIN visual_asset a ON a.id = x.asset_id "
            "LEFT JOIN visual_asset_source s ON s.id = x.source_id WHERE x.id = :v"
        ),
        {"v": version_id},
    ).one_or_none()
    if version is None:
        raise NotFoundError("No such version", code="visual.version_not_found")
    # The same check the approval runs, done here so a review never starts on a version the
    # demand can never accept. A draft is attached: its bytes may be reviewed before approval.
    incompatible = _incompatible(spec_of(row), version, version, named=True)
    if incompatible is not None:
        raise UnprocessableError(
            f"This asset does not satisfy the demand ({incompatible})",
            code="visual.asset_incompatible",
            details={"reason": incompatible},
        )
    candidate_id = conn.execute(
        text(
            "INSERT INTO visual_demand_candidate (demand_id, asset_id, version_id, note, "
            "created_by) VALUES (:d, :a, :v, :note, :by) "
            "ON CONFLICT (demand_id, version_id) DO UPDATE SET note = EXCLUDED.note, "
            "updated_at = now() RETURNING id"
        ),
        {
            "d": demand_id,
            "a": version.asset_id,
            "v": version_id,
            "note": note,
            "by": f"{actor.type}:{actor.id}",
        },
    ).scalar_one()
    audit.record(
        conn,
        actor=actor,
        action="studio.visual.candidate_attached",
        entity_type="visual_demand",
        entity_id=str(demand_id),
        after={"version_id": str(version_id)},
    )
    return cast(UUID, candidate_id)


def decide_candidate(
    conn: Connection,
    candidate_id: UUID,
    status: str,
    actor: audit.Actor,
    now: datetime,
    reason: str,
) -> None:
    if status not in ("approved", "rejected", "quarantined"):
        raise UnprocessableError(f"{status} is not a decision", code="visual.bad_decision")
    row = conn.execute(
        text("SELECT * FROM visual_demand_candidate WHERE id = :id"), {"id": candidate_id}
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such candidate", code="visual.candidate_not_found")
    conn.execute(
        text(
            "UPDATE visual_demand_candidate SET status = :s, decided_by = :by, decided_at = :n, "
            "updated_at = :n, note = :reason WHERE id = :id"
        ),
        {
            "s": status,
            "by": f"{actor.type}:{actor.id}",
            "n": now,
            "reason": reason,
            "id": candidate_id,
        },
    )
    audit.record(
        conn,
        actor=actor,
        action="studio.visual.candidate_decided",
        entity_type="visual_demand_candidate",
        entity_id=str(candidate_id),
        reason=reason,
        after={"status": status},
    )
    if status == "approved":
        satisfy(conn, row.demand_id, row.version_id, actor, now, note=reason)
    elif status == "quarantined":
        moved = conn.execute(
            text(
                "UPDATE visual_asset_version SET status = 'quarantined', reason = :why "
                "WHERE id = :v AND status IN ('draft', 'approved') RETURNING 1"
            ),
            {"why": reason, "v": row.version_id},
        ).first()
        if moved is not None:
            audit.record(
                conn,
                actor=actor,
                action="visual_asset.version.quarantined",
                entity_type="visual_asset_version",
                entity_id=row.version_id,
                after={"status": "quarantined"},
                reason=reason,
            )
        withdraw(conn, row.version_id, now)
        reconcile_demand(conn, row.demand_id, now)
    if status != "approved":
        # The candidate the demand waited for is refused, so it is searched for again.
        waits = demand(conn, row.demand_id)
        if waits.state == "open" and waits.waiting_reason == "candidate_waits_for_review":
            _search_again(conn, waits, f"candidate {status}", now)


def set_state(
    conn: Connection,
    demand_id: UUID,
    state: str,
    actor: audit.Actor,
    now: datetime,
    reason: str | None,
) -> None:
    if state not in ("open", "paused", "cancelled"):
        raise UnprocessableError(f"{state} is not a demand state", code="visual.bad_state")
    row = demand(conn, demand_id)
    # Opening an open demand that ended without a model searches for it again.
    again = row.state == "open" and row.waiting_reason in RETRY_REASONS
    if state == "open" and row.state not in ("paused", "cancelled") and not again:
        raise ConflictError(f"The demand is {row.state}", code="visual.demand_not_paused")
    if state != "open" and row.state in ("satisfied", "cancelled"):
        raise ConflictError(f"The demand is {row.state}", code="visual.demand_closed")
    conn.execute(
        text(
            "UPDATE visual_demand SET state = :s, waiting_reason = :why, updated_at = :n, "
            "search = CASE WHEN :again THEN "
            "jsonb_set(search - 'generate_until' - 'still_ok', '{released}', 'true') "
            "ELSE search - 'generate_until' - 'still_ok' END, "
            "closed_at = CASE WHEN :s = 'cancelled' THEN :n ELSE NULL END WHERE id = :id"
        ),
        {
            "s": state,
            "again": again,
            "why": reason if state != "open" else "no_compatible_asset",
            "n": now,
            "id": demand_id,
        },
    )
    audit.record(
        conn,
        actor=actor,
        action=f"studio.visual.demand_{state if state != 'open' else 'reopened'}",
        entity_type="visual_demand",
        entity_id=str(demand_id),
        reason=reason,
    )
    reconcile_demand(conn, demand_id, now)


def hold_for_visuals(
    conn: Connection, video_id: str, revision: int, blocked: list[dict[str, Any]], now: datetime
) -> None:
    """Record why a package waits, on the gate the owner already reads, and stay in review."""
    conn.execute(
        text(
            "UPDATE studio_gate SET report = CAST(:rep AS jsonb) "
            "WHERE video_id = :v AND video_revision = :r AND gate = 'script_review'"
        ),
        {
            "v": video_id,
            "r": revision,
            "rep": json.dumps(
                {
                    "visual_wait": {
                        "reason_code": "studio.visuals_pending",
                        "blocked": blocked[:20],
                        "blocked_count": len(blocked),
                    }
                }
            ),
        },
    )
    audit.record(
        conn,
        actor=ACTOR,
        action="studio.visual.package_waiting",
        entity_type="studio_video",
        entity_id=video_id,
        reason_code="studio.visuals_pending",
        reason=block_reason(blocked),
        after={"revision": revision, "blocked": [item["requirement_key"] for item in blocked]},
    )


def material(bindings: list[Any]) -> list[dict[str, Any]]:
    """The bindings as a manifest file entry list, for ``.studio/visual-bindings.json``."""
    return [
        {
            "requirement_key": binding.requirement_key,
            "version_id": str(binding.version_id),
            "sha256": binding.sha256,
            "format": binding.format,
            "scene_ids": list(binding.scene_ids or []),
            "files": binding.files or [],
        }
        for binding in bindings
    ]


def compatible_versions(
    conn: Connection, spec: Spec, chosen: bool = False
) -> list[tuple[Any, str | None]]:
    """Every approved version in the demand's category, with why it cannot serve, or None.

    The owner chooses with the reason in front of them, instead of discovering incompatibility
    after a failed attach. Same rules as the resolver: category, features, actions, projection,
    factuality, format, licence and a failed validation all make a version unusable. ``chosen``:
    somebody picked the version for this object, so its features are not compared again.
    """
    rows: list[tuple[Any, str | None]] = []
    for row in _approved_versions(conn, spec.category):
        reason = _incompatible(spec, row, row, named=chosen or _is_named(spec, row))
        if reason is None and _failing_validation(conn, row.version_id):
            reason = "validation_failed"
        rows.append((row, reason))
    return rows
