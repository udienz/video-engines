#!/usr/bin/env python3
"""Ready scene families for science subjects: volcano, plates, orbits, cells and thirty more.

    python3 scripts/science_scene.py list [words of the subject]
    python3 scripts/science_scene.py show <template>
    python3 scripts/science_scene.py apply videos/<video_id>

A storyboard entry names one in place of a drawing:

    {"narration": "...", "compose": {"template": "volcano", "values": {"build": 0.5}}}

``apply`` replaces each of these with the ordinary ``compose@1`` scene it stands for, which the
session may then edit like any other drawing. Language, orientation and projection come from the
Video, so ``values`` holds only what the scene is about. ``hide`` drops objects by id and
``overrides`` replaces fields of one object. ``build_bundle.py`` expands what is left the same way.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import science_templates as st  # noqa: E402

KEYS = {"template", "values", "hide", "overrides"}
STYLE = {"cartoon-2d": "flat", "cartoon-2.5d": "layered", "full-3d": "perspective"}


def named(drawing: Any) -> bool:
    """Whether this ``compose`` value names a family instead of being a scene."""
    return isinstance(drawing, dict) and "template" in drawing


def drawn(drawing: dict[str, Any], scenes: dict[str, Any], style: str) -> dict[str, Any]:
    """The scene a named family stands for in this Video. Raises ``ValueError`` with the reason."""
    extra = sorted(set(drawing) - KEYS)
    if extra:
        raise ValueError(f"a template takes {', '.join(sorted(KEYS))}, not {extra[0]!r}")
    family = st.FAMILIES.get(str(drawing["template"]))
    values = dict(drawing.get("values") or {})
    if family is not None:
        wanted = STYLE.get(style)
        if wanted and wanted not in family.projections:
            raise ValueError(f"{family.id} has no {wanted} form, which this style needs")
        if wanted:
            values["projection"] = wanted
        values.setdefault(
            "language", "id" if str(scenes.get("language", "id")).startswith("id") else "en"
        )
        values.setdefault(
            "orientation", "landscape" if scenes["width"] > scenes["height"] else "portrait"
        )
    scene: dict[str, Any] = st.expand(
        str(drawing["template"]),
        values,
        hide=drawing.get("hide"),
        overrides=drawing.get("overrides"),
    )
    return scene


def apply(video_dir: Path, style: str) -> int:
    path = video_dir / "storyboard.json"
    scenes_path = video_dir / "scenes.json"
    entries = json.loads(path.read_text(encoding="utf-8"))
    document = json.loads(scenes_path.read_text(encoding="utf-8"))
    used, problems = [], []
    for scene, entry in zip(document["scenes"], entries, strict=False):
        drawing = entry.get("compose") if isinstance(entry, dict) else None
        if not isinstance(drawing, dict) or not named(drawing):
            continue
        try:
            entry["compose"] = drawn(drawing, document, style)
        except (ValueError, KeyError, TypeError) as exc:
            problems.append(f"{scene['id']}: {exc}")
            continue
        used.append(f"{scene['id']}={drawing['template']}")
        if isinstance(scene.get("visual"), dict):
            scene["visual"]["template"] = drawing["template"]
    if used:
        path.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        scenes_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(f"templates applied: {', '.join(used) or 'none'}. Name them in the QA note.")
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("command", choices=("list", "show", "apply"))
    parser.add_argument("words", nargs="*")
    args = parser.parse_args(argv)
    if args.command == "list":
        chosen = (
            [st.FAMILIES[hit["template"]] for hit in st.find(" ".join(args.words), limit=10)]
            if args.words
            else list(st.FAMILIES.values())
        )
        for family in chosen:
            print(f"{family.id}: {family.title[1]} ({', '.join(family.projections)})")
        return 0
    if len(args.words) != 1:
        parser.error(f"{args.command} takes one name")
    if args.command == "show":
        family = st.FAMILIES.get(args.words[0])
        if family is None:
            print(f"no template {args.words[0]!r}", file=sys.stderr)
            return 1
        objects = [o["id"] for o in st.expand(family.id)["objects"]]
        print(json.dumps({**family.manifest(), "objects": objects}, ensure_ascii=False, indent=1))
        return 0
    video_dir = Path(args.words[0]).resolve()
    task = video_dir.parent.parent / ".studio" / "task.json"
    from full_3d import studio_style

    style = studio_style(json.loads(task.read_text(encoding="utf-8"))) if task.is_file() else "auto"
    return apply(video_dir, style)


if __name__ == "__main__":
    sys.exit(main())
