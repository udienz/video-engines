"""Map zoom scenes: a scene that names a place shows a zoom from a wide map down to that place.

A scene asks for it in ``scenes.json``, next to its normal picture:

    "visual": {"type": "photo", "map": {"lat": -7.942, "lon": 112.953, "labels": ["Indonesia", "Jawa Timur", "Gunung Bromo"]}}

The packager turns that into a clip (``map_zoom.py``, open data only) and shows the clip in place of
the scene's picture. The picture stays the fallback: when the data cannot be reached, the libraries
are missing, or no clear satellite scene exists, the scene keeps its picture, the reason is printed
and returned, and nothing else waits. Standard library plus what ``map_zoom`` loads on first use.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import map_zoom  # noqa: E402

SIZES = ((1080, 1920), (1920, 1080))
MIN_SECONDS, MAX_SECONDS = 6.0, 20.0  # the bundle keeps at most 20 s of a clip
WORDS_PER_SECOND = 2.4
DEFAULT_START_KM = 600.0  # a region around the place when the scene gives no wider start
MAX_LABEL = 40
LABEL_STAGES = 3
MAX_MAPS = 4  # clips of one video; every clip is up to 40 MB of the bundle


def clean(value: Any) -> dict[str, Any]:
    """The validated ``visual.map`` of a scene. Raises ValueError with the reason."""
    if not isinstance(value, dict):
        raise ValueError("map must be an object with lat and lon")
    unknown = set(value) - {"lat", "lon", "labels", "start_lat", "start_lon", "start_km", "end_km"}
    if unknown:
        raise ValueError(f"map has unknown keys: {sorted(unknown)}")

    def number(key: str, low: float, high: float, required: bool = False) -> float | None:
        item = value.get(key)
        if item is None:
            if required:
                raise ValueError(f"map.{key} is required")
            return None
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
            raise ValueError(f"map.{key} must be a number")
        if not low <= item <= high:
            raise ValueError(f"map.{key} must be from {low} to {high}")
        return float(item)

    out: dict[str, Any] = {
        "lat": number("lat", -80, 80, True),
        "lon": number("lon", -180, 180, True),
    }
    for key, low, high in (
        ("start_lat", -80, 80),
        ("start_lon", -180, 180),
        ("start_km", 5, 12000),
        ("end_km", 1, 500),
    ):
        if (item := number(key, low, high)) is not None:
            out[key] = item
    if (out.get("start_lat") is None) != (out.get("start_lon") is None):
        raise ValueError("map.start_lat and map.start_lon go together")
    labels = value.get("labels", [])
    if (
        not isinstance(labels, list)
        or len(labels) > LABEL_STAGES
        or not all(isinstance(x, str) for x in labels)
    ):
        raise ValueError(f"map.labels must be a list of up to {LABEL_STAGES} texts")
    if any(len(x) > MAX_LABEL for x in labels):
        raise ValueError(f"a map label has at most {MAX_LABEL} characters")
    out["labels"] = [x.strip() for x in labels]
    if out["labels"] and len(out["labels"]) < LABEL_STAGES:
        # one label names the place; two name the region and the place
        out["labels"] = [""] * (LABEL_STAGES - len(out["labels"])) + out["labels"]
    if out.get("start_km", DEFAULT_START_KM) <= out.get("end_km", map_zoom.Site(0, 0).end_km):
        raise ValueError("map.start_km must be wider than map.end_km")
    return out


def wanted(scenes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The map of every scene that asks for one and asks correctly, by scene id."""
    found = {}
    for scene in scenes:
        visual = scene.get("visual")
        raw = visual.get("map") if isinstance(visual, dict) else None
        if raw is None:
            continue
        try:
            found[scene["id"]] = clean(raw)
        except ValueError as exc:
            print(f"{scene['id']}: keeps its picture, map not shown: {exc}")
    return found


def seconds_for(words: int) -> float:
    return round(min(max(words / WORDS_PER_SECOND, MIN_SECONDS), MAX_SECONDS), 1)


def _site(spec: dict[str, Any]) -> map_zoom.Site:
    labels = spec["labels"]
    return map_zoom.Site(
        lon=spec["lon"],
        lat=spec["lat"],
        labels=(labels[0], labels[1], labels[2]) if labels else ("", "", ""),
        start_km=spec.get("start_km", DEFAULT_START_KM),
        end_km=spec.get("end_km", map_zoom.Site(0, 0).end_km),
        start_lon=spec.get("start_lon"),
        start_lat=spec.get("start_lat"),
    )


Renderer = Callable[..., map_zoom.Scene | None]


def clip_for(
    spec: dict[str, Any],
    seconds: float,
    size: tuple[int, int],
    fps: int,
    cache: Path,
    render: Renderer = map_zoom.render,
) -> tuple[bytes, list[str]]:
    """The clip bytes and credit lines of a map; a clip made before is reused, not made again."""
    key = hashlib.sha256(
        json.dumps([spec, seconds, size, fps], sort_keys=True).encode()
    ).hexdigest()[:16]
    clip, note = cache / f"map-{key}.mp4", cache / f"map-{key}.json"
    if not (clip.is_file() and note.is_file()):
        cache.mkdir(parents=True, exist_ok=True)
        look = map_zoom.Look(width=size[0], height=size[1], fps=fps, seconds=seconds)
        partial = clip.with_suffix(".part.mp4")
        scene = render(_site(spec), partial, look=look)
        partial.replace(clip)
        note.write_text(
            json.dumps(
                {"credits": map_zoom.credits(scene), "scene": scene.scene_id if scene else None}
            ),
            encoding="utf-8",
        )
    return clip.read_bytes(), json.loads(note.read_text(encoding="utf-8"))["credits"]


def _entry(scene_id: str, reason: str = "") -> dict[str, Any]:
    return {"scene_id": scene_id, "shown": not reason, "reason": reason}


def show(
    scenes: dict[str, Any],
    document: dict[str, Any],
    files: dict[str, bytes],
    cache: Path,
    render: Renderer = map_zoom.render,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Replace the picture of every scene that asks for a map by the zoom clip.

    Returns one entry per scene that asked (shown, or why not) and the credit lines to publish.
    """
    import library_models

    chosen = wanted(scenes["scenes"])
    if not chosen:
        return [], []
    size = document["width"], document["height"]
    if size not in SIZES or document["fps"] != 30:
        print(f"maps: {size[0]}x{size[1]} at {document['fps']} fps shows pictures only")
        return [_entry(sid, "map.size_unsupported") for sid in chosen], []
    report: list[dict[str, Any]] = []
    credits: list[str] = []
    changed = False
    for scene in document["scenes"]:
        spec = chosen.get(scene["id"])
        if spec is None:
            continue
        if any(
            set(shot) & {"template", "models", "clip", "assets"} for shot in scene.get("shots", [])
        ):
            report.append(_entry(scene["id"], "map.scene_has_other_visual"))
            continue
        if sum(e["shown"] for e in report) >= MAX_MAPS:
            report.append(_entry(scene["id"], "map.limit"))
            continue
        total = len(scene["narration"].split())
        try:
            data, lines = clip_for(spec, seconds_for(total), size, document["fps"], cache, render)
        except map_zoom.MapZoomError as exc:
            print(f"{scene['id']}: keeps its picture, map not shown: {exc}")
            report.append(_entry(scene["id"], exc.reason))
            continue
        name = f"assets/{hashlib.sha256(data).hexdigest()[:16]}.mp4"
        files[name] = data
        scene.pop("images", None)
        scene["shots"] = [
            {
                "id": f"{scene['id']}-MAP",
                "words": [0, total],
                "transition_in": dict(library_models.CUT),
                "clip": name,
            }
        ]
        credits += lines
        changed = True
        report.append(_entry(scene["id"]))
    if changed:
        # Clips need a version with shots; this also drops the pictures nothing shows any more.
        library_models.to_version_6(document, files)
    return report, list(dict.fromkeys(credits))


def add_credits(scenes_path: Path, lines: list[str]) -> None:
    """Put the credit lines into ``publish.description`` of scenes.json, once."""
    if not lines or not scenes_path.is_file():
        return
    document = json.loads(scenes_path.read_text(encoding="utf-8"))
    publish = document.setdefault("publish", {})
    description = str(publish.get("description") or "")
    new = [line for line in lines if line not in description]
    if new:
        publish["description"] = "\n".join([description.rstrip(), *new]).strip()
        scenes_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
