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
import json
import resource
import sys
from pathlib import Path

import build_bundle
import choreography
import evaluate_gates
import send_handoff
import video_manifest
from full_3d import visual_choice

# Studio never shows storyboard drawings, and asks for missing pictures when it packages.
STUDIO = {"drawings": False, "pictures_later": True}


def storyboard(folder: Path, scenes: dict) -> tuple[list[str], list[str]]:
    """Every mismatched narration, and the scenes with a drawing, which nothing shows."""
    entries = json.loads((folder / "storyboard.json").read_text(encoding="utf-8"))
    if not isinstance(entries, list) or len(entries) != len(scenes["scenes"]):
        return ["storyboard.json: needs a list with one entry per scene"], []
    problems, drawn = [], []
    for scene, entry in zip(scenes["scenes"], entries, strict=True):
        if not isinstance(entry, dict) or entry.get("narration") != scene["narration"]:
            problems.append(f"{scene['id']}: storyboard.json narration differs from scenes.json")
        elif set(entry) - {"narration"}:
            drawn.append(scene["id"])
    return problems, [f"look: {', '.join(drawn)}: the drawing is not shown"] if drawn else []


# Libra speaks about this many words a second (measured median for Indonesian: 1.8).
WORDS_PER_SECOND = {"id": 1.8, "en": 2.4}


def length(root: Path, scenes: dict) -> tuple[list[str], list[str]]:
    """What must be fixed: a narration the render will refuse for its length. Running well past the
    asked length is only advice."""
    try:
        task = json.loads((root / ".studio" / "task.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], []
    rate = WORDS_PER_SECOND.get(str(scenes.get("language", ""))[:2], 1.8)
    words = sum(len(str(scene["narration"]).split()) for scene in scenes["scenes"])
    seconds = words / rate
    limit = task.get("limit_seconds")
    # The 10% is the error of the estimate: only a narration that is surely too long is refused.
    if limit and seconds > 1.1 * limit:
        return [
            f"scenes.json: the narration takes about {seconds:.0f} s and the render stops at "
            f"{limit:.0f} s; shorten it to {round(limit * rate)} words or fewer (now {words})"
        ], []
    try:
        wanted = float(task["input"]["visual_plan"]["seconds"])
    except (ValueError, KeyError, TypeError):
        return [], []
    if wanted <= 0 or 0.75 * wanted <= seconds <= 1.1 * wanted:
        return [], []
    return [], [
        f"look: the narration takes about {seconds:.0f} s, {wanted:.0f} s was asked; "
        f"aim for {round(wanted * rate)} words (now {words})"
    ]


def movement(scenes: dict) -> tuple[list[str], list[str]]:
    """What is wrong with the choreography of each scene, and scenes whose picture cannot do it."""
    problems, advice = [], []
    for scene in scenes["scenes"]:
        try:
            beats = choreography.beats(scene)
        except ValueError as exc:
            problems.append(f"{scene['id']}: scenes.json {exc}")
            continue
        choice = visual_choice(scene)
        if beats and choice not in ("vector", "model"):
            advice.append(
                f"look: {scene['id']}: a {choice or 'chosen'} picture has no parts that move; "
                "use vector or model for a movement the narration explains"
            )
    return problems, advice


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
    wrong, still = movement(scenes)
    long, length_note = length(root, scenes)
    problems += wrong + long
    if (folder / "storyboard.json").is_file():
        try:
            broken, advice = storyboard(folder, scenes)
        except (OSError, ValueError) as exc:
            broken = [f"storyboard.json: {exc}"]
        problems += broken
    advice += still
    if not problems:  # the package checks stop at the first problem, so they come last
        gates = evaluate_gates.evaluate(root, video_id, **STUDIO)["gates"]
        problems += [f"{g['gate']}: {g['reason']}" for g in gates if g["result"] != "PASS"]
        bare = [scene["id"] for scene in scenes["scenes"] if not scene.get("assets")]
        if bare:
            advice.append(f"look: {', '.join(bare)}: no picture yet; Studio makes it when it packages")
    advice += length_note
    if not problems:
        problems += [f"missing: {name}" for name in send_handoff.incomplete_fields(root, video_id, **STUDIO)]
    return problems, advice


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
    if rest.startswith("scenes.json "):
        return {"code": "check.choreography", "path": f"{video}/scenes.json", "field": name, "message": rest}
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
    # The package steps print what they decide; the answer on stdout stays one JSON object.
    with contextlib.redirect_stdout(sys.stderr if args.json else sys.stdout):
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
