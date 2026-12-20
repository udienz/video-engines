"""Catalogue of 3D scene templates (templates/scene-3d/<id>/template.json).

The catalogue says what the planner may ask for: template ids with versions, parameter ranges, keywords
for choosing one, and duration limits. The code that draws a template lives in the video-engines repository
(workers/render/local/remotion/src/three/templates/), which keeps a copy of each manifest. The two copies must
stay identical: each side records the SHA256 of its manifests in a SHA256SUMS file and tests it.

Standard library only.
"""

from __future__ import annotations

import json
import re
import zlib
import compose_scene
from functools import lru_cache
from pathlib import Path

CATALOG_DIR = Path(__file__).resolve().parents[1] / "templates" / "scene-3d"
COST_CLASSES = ("low", "medium", "high")
MOVES = ("orbit", "dolly", "fly", "static")


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def manifest_problems(manifest: dict) -> list[str]:
    """Reasons a manifest cannot be used. An empty list means it is valid."""
    out: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest is not an object"]
    for key in ("id", "title"):
        if not isinstance(manifest.get(key), str) or not manifest[key]:
            out.append(f"{key} must be text")
    version = manifest.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        out.append("version must be an integer from 1")
    for key in ("keywords", "kinds"):
        value = manifest.get(key)
        if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
            out.append(f"{key} must be a non-empty list of text")
    lo, hi = manifest.get("min_ms"), manifest.get("max_ms")
    if (
        not isinstance(lo, int)
        or isinstance(lo, bool)
        or not isinstance(hi, int)
        or isinstance(hi, bool)
        or not 0 < lo < hi
    ):
        out.append("min_ms and max_ms must be integers with 0 < min_ms < max_ms")
    priority = manifest.get("priority", 0)
    if not isinstance(priority, int) or isinstance(priority, bool):
        out.append("priority must be an integer (higher wins a tie in prefer mode; default 0)")
    if manifest.get("cost_class") not in COST_CLASSES:
        out.append(f"cost_class must be one of {COST_CLASSES}")
    if not isinstance(manifest.get("concurrency"), int) or manifest.get("concurrency", 0) < 1:
        out.append("concurrency must be an integer from 1")
    if manifest.get("deterministic") is not True:
        out.append("deterministic must be true: a template may not read a clock or a random source")
    params = manifest.get("params")
    if not isinstance(params, dict):
        out.append("params must be an object")
    else:
        for name, spec in params.items():
            kind = spec.get("type") if isinstance(spec, dict) else None
            if kind in ("integer", "number"):
                if not (_number(spec.get("min")) and _number(spec.get("max")) and _number(spec.get("default"))) or not (
                    spec["min"] <= spec["default"] <= spec["max"]
                ):
                    out.append(f"params.{name}: min, max and default must be numbers with min <= default <= max")
            elif kind == "string":
                if not isinstance(spec.get("enum"), list) or spec.get("default") not in spec["enum"]:
                    out.append(f"params.{name}: enum must be a list that contains the default")
            else:
                out.append(f"params.{name}: type must be integer, number or string")
    camera = manifest.get("camera")
    if not isinstance(camera, dict) or camera.get("move") not in MOVES or not isinstance(camera.get("from"), dict):
        out.append("camera needs a move and a from object (the default view of the template)")
    return out


def load(directory: Path | None = None) -> dict[str, dict]:
    """Manifests by `id@version`. Raises ValueError when one is invalid or its folder name differs from its id."""
    directory = directory or CATALOG_DIR
    catalog: dict[str, dict] = {}
    for path in sorted(directory.glob("*/template.json")):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        problems = manifest_problems(manifest)
        if manifest.get("id") != path.parent.name:
            problems.append(f"id {manifest.get('id')!r} differs from the folder name {path.parent.name!r}")
        if problems:
            raise ValueError(f"{path}: " + "; ".join(problems))
        catalog[f"{manifest['id']}@{manifest['version']}"] = manifest
    return catalog


@lru_cache(maxsize=1)
def catalog() -> dict[str, dict]:
    """The catalogue in templates/scene-3d, loaded once per process."""
    return load()


def check_params(manifest: dict, params: dict | None) -> list[str]:
    """Problems with the parameters of one shot, by the same rules the renderer applies. Empty means fine."""
    params = params or {}
    where = f"{manifest['id']}@{manifest['version']}"
    if where == "compose@1":
        try:
            compose_scene.validate(params, projections={"perspective"})
        except ValueError as exc:
            return [str(exc)]
        return []
    out = [f"{where}: unknown parameter {key!r}" for key in params if key not in manifest["params"]]
    for key, spec in manifest["params"].items():
        value = params.get(key, spec["default"])
        if spec["type"] == "string":
            if not isinstance(value, str) or value not in spec["enum"]:
                out.append(f"{where}: {key!r} must be one of {', '.join(spec['enum'])}")
        elif not _number(value) or not spec["min"] <= value <= spec["max"] or (spec["type"] == "integer" and value != int(value)):
            kind = "an integer" if spec["type"] == "integer" else "a number"
            out.append(f"{where}: {key!r} must be {kind} from {spec['min']} to {spec['max']}")
    return out


def score(text: str, manifest: dict) -> int:
    """How many distinct keywords of a template appear in a text (case-insensitive substring)."""
    text = text.lower()
    return sum(1 for word in manifest["keywords"] if word.lower() in text)


def select(concept: str, emphasis: list[str], kind: str, catalog: dict[str, dict], tie_break: bool = False) -> dict | None:
    """The one template whose keywords fit the brief best, or None.

    A keyword counts when it appears in the concept or emphasis text (case-insensitive substring, so "putar"
    also finds "berputar"). The template with the most distinct matches wins. A tie, or no match at all, gives
    None: the planner never guesses, and the shot stays 2D. With `tie_break` (prefer mode) a tie goes to
    the tied template with the highest manifest `priority`, if that is one template.
    """
    text = " ".join([concept, *emphasis]).lower()
    scores = []
    for manifest in catalog.values():
        if manifest["id"] in ("compose", "model_showcase", "scale_comparison") or kind not in manifest["kinds"]:
            continue
        score = sum(1 for word in manifest["keywords"] if word.lower() in text)
        if score:
            scores.append((score, manifest))
    scores.sort(key=lambda item: -item[0])
    if not scores:
        return None
    tied = [m for score, m in scores if score == scores[0][0]]
    if len(tied) == 1:
        return tied[0]
    if tie_break:
        # prefer mode: the tied template with the highest manifest `priority`, if that is one template
        top = max(m.get("priority", 0) for m in tied)
        best = [m for m in tied if m.get("priority", 0) == top]
        return best[0] if len(best) == 1 else None
    return None


def pick(concept: str, emphasis: list[str], kind: str, duration_ms: int, shot_id: str,
         catalog: dict[str, dict], prefer: bool = False, scene_text: str = "") -> dict | None:
    """The template for a shot, or None when it stays 2D.

    Without `prefer` this is `select` plus the duration check. With `prefer`, a shot with no single best keyword
    match (none, or a tie) falls back to the template that best fits the whole scene's narration (`scene_text`),
    among those that take the kind and the duration. If the scene gives no single best match either, the shot stays
    2D: a template that has nothing to do with the narration is worse than a still image. `shot_id` is unused;
    it stays so callers do not change.
    """
    chosen = select(concept, emphasis, kind, catalog, tie_break=prefer)
    fits_duration = chosen is not None and duration_ms <= chosen["max_ms"]
    if not prefer or not scene_text:
        return chosen if fits_duration else None
    fits = {f"{m['id']}@{m['version']}": m for m in catalog.values()
            if kind in m["kinds"] and duration_ms <= m["max_ms"]}
    scene_choice = select(scene_text, [], kind, fits, tie_break=True)
    if fits_duration and chosen is not None:
        # One stray keyword ("putaran" contains "putar") must not beat a scene that clearly names another template.
        weak = score(" ".join([concept, *emphasis]), chosen) == 1
        if weak and scene_choice is not None and scene_choice is not chosen and \
                score(scene_text, scene_choice) > score(scene_text, chosen):
            return scene_choice
        return chosen
    return scene_choice


# Parameter values the narration itself names. Only phrases that fix one picture are listed; anything else keeps the
# template default. Values must pass `check_params`, otherwise they are dropped.
PARAM_HINTS = {
    "phyllotaxis": (
        (re.compile(r"berseling|dua baris|alternate", re.I), {"angle_deg": 180}),
        (re.compile(r"berpasangan|bersilang|decussate|opposite", re.I), {"angle_deg": 90}),
    ),
}
DEGREES = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:°|derajat|degrees?)", re.I)


def hint_params(manifest: dict, text: str) -> dict:
    """Parameters the narration names for this template, or {} when it names none."""
    params: dict = {}
    if manifest["id"] == "phyllotaxis":
        found = DEGREES.search(text)
        if found:
            angle = float(found.group(1).replace(",", "."))
            if 0 < angle < 360:  # 360 degrees is one full turn: every leaf would sit on the same ray
                params["angle_deg"] = angle
    for pattern, values in PARAM_HINTS.get(manifest["id"], ()):
        if pattern.search(text):
            params.update(values)
    return params if not check_params(manifest, params) else {}


def default_render(manifest: dict, shot_id: str, text: str = "") -> dict:
    """The render object for a shot that takes the template as it is. The seed comes from the shot id, so it is stable.

    `text` is the shot's narration: values it names (an angle in degrees, alternate or opposite leaves) become params.
    """
    return {
        "mode": "3d",
        "template": f"{manifest['id']}@{manifest['version']}",
        "params": hint_params(manifest, text),
        "area": "full",
        "seed": zlib.crc32(shot_id.encode("utf-8")) % 10000,
    }
