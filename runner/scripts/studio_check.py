#!/usr/bin/env python3
"""Check one Studio Video in a single run: python3 scripts/studio_check.py <video_id>

Prints one line per problem, for every scene, and ends with OK or the number of problems. It runs
the same checks as the package step, so a session does not have to read them or repeat them.
Lines that start with "look:" are advice. They never keep the result from being OK.

``--root DIR`` checks a Video in another folder and ``--json`` prints the result as one JSON object.
Video Engines uses both to check an external submission with these same rules.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import resource
import sys
from pathlib import Path

import build_bundle
import caption_zone
import compose_scene
import evaluate_gates
import science_scene
import send_handoff
import video_manifest


def drawings(folder: Path, scenes: dict, style: str) -> list[str]:
    """Every invalid drawing and mismatched narration; the builder stops at the first."""
    storyboard = json.loads((folder / "storyboard.json").read_text(encoding="utf-8"))
    if not isinstance(storyboard, list) or len(storyboard) != len(scenes["scenes"]):
        return ["storyboard.json: needs a list with one entry per scene"]
    problems = []
    projections = build_bundle.STYLE_PROJECTIONS.get(style, build_bundle.STYLE_PROJECTIONS["auto"])
    for scene, entry in zip(scenes["scenes"], storyboard, strict=True):
        if not isinstance(entry, dict) or entry.get("narration") != scene["narration"]:
            problems.append(f"{scene['id']}: storyboard.json narration differs from scenes.json")
            continue
        drawing = entry.get("compose")
        if drawing is None:
            continue
        try:
            if science_scene.named(drawing):
                drawing = science_scene.drawn(drawing, scenes, style)
            sentences = len(re.split(r"(?<=[.!?])\s+", scene["narration"].strip()))
            compose_scene.validate(drawing, projections=projections, sentence_count=sentences)
        except (ValueError, KeyError, TypeError) as exc:
            problems.append(f"{scene['id']}: {exc}")
    return problems


def check(root: Path, video_id: str) -> tuple[list[str], list[str]]:
    """What must be fixed, and advice."""
    folder = root / "videos" / video_id
    advice: list[str] = []
    problems = [f"manifest: {error}" for error in video_manifest.validate(root)]
    try:
        scenes = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))
        build_bundle.validate_scenes(scenes)
        brief = (folder / "deliverable.md").read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        return [*problems, str(exc)], advice
    problems += [
        f"{scene['id']}: deliverable.md lacks the exact narration between “ and ”"
        for scene in scenes["scenes"]
        if f"“{scene['narration']}”" not in brief
    ]
    if (folder / "storyboard.json").is_file():
        try:
            task = json.loads((root / ".studio" / "task.json").read_text(encoding="utf-8"))
            broken = drawings(folder, scenes, build_bundle.studio_style(task))
        except (OSError, ValueError) as exc:
            broken = [f"storyboard.json: {exc}"]
        problems += broken
        if not broken:
            advice = captions(folder)
    if not problems:  # the package checks stop at the first problem, so they come last
        gates = evaluate_gates.evaluate(root, video_id)["gates"]
        problems += [f"{g['gate']}: {g['reason']}" for g in gates if g["result"] != "PASS"]
    if not problems:
        problems += [f"missing: {name}" for name in send_handoff.incomplete_fields(root, video_id)]
    return problems, advice


def captions(folder: Path) -> list[str]:
    """What caption_zone names. Some of it cannot be fixed: an arrow that shows a free flow may
    stay, and the camera of a perspective scene is never checked."""
    out, argv = io.StringIO(), sys.argv
    sys.argv = ["caption_zone.py", str(folder)]
    try:
        with contextlib.redirect_stdout(out):
            caption_zone.main()
    finally:
        sys.argv = argv
    return [
        f"look: {line}" for line in out.getvalue().splitlines() if not line.startswith("caption:")
    ]


def diagnostic(problem: str, root: Path, video_id: str) -> dict:
    """One problem with a stable code and the place to fix. Paths are relative to the root."""
    message = problem.replace(f"{root}/", "")
    name, _, rest = message.partition(": ")
    video = f"videos/{video_id}"
    if name == "manifest":
        path, _, message = rest.partition(": ")
        return {"code": "check.manifest", "path": path, "message": message}
    if name == "missing":
        return {"code": "check.missing", "path": f"{video}/handoff.md", "message": rest}
    if name in ("contract", "handoff", "qa", "completeness", "visual_plan"):
        return {"code": f"check.gate.{name}", "path": f"{video}/handoff.md", "message": rest}
    if name in ("scenes.json", "storyboard.json"):
        return {"code": f"check.{name.split('.')[0]}", "path": f"{video}/{name}", "message": rest}
    if "deliverable.md lacks" in rest:
        return {"code": "check.narration", "path": f"{video}/deliverable.md", "field": name, "message": rest}
    if rest:
        return {"code": "check.scene", "path": f"{video}/storyboard.json", "field": name, "message": rest}
    return {"code": "check.files", "path": video, "message": message}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("video_id", nargs="?")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.video_id is None:
        print(__doc__)
        return 0
    if args.json:  # the files came from outside: a document that expands without end stops here
        resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    problems, advice = check(args.root, args.video_id)
    if args.json:
        found = [diagnostic(problem, args.root, args.video_id) for problem in problems]
        print(json.dumps({"problems": found, "advice": advice}, ensure_ascii=False))
        return 1 if problems else 0
    print("\n".join([*problems, *advice]))
    print(f"{len(problems)} to fix" if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
