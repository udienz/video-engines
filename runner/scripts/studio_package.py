#!/usr/bin/env python3
"""Build the package of one Video inside a Studio workdir, without AI.

    studio_package.py WORKDIR VIDEO_ID

Runs the existing gates and builders on the files Studio materialized and writes, under
``videos/<VIDEO_ID>/package/``: ``render-bundle.zip``, ``narration-script.json``,
``gates.json`` (the ``evaluate_gates`` result), ``package.json`` and ``decision.json`` (the intake
package and its decision record, built by ``send_handoff.documents``). Studio then fixes what it
must own (revision, artifact references, the decision maker) before it sends the package.
The renderer the bundle asks for comes from ``.studio/production.json``, which ``studio_client.py
materialize`` writes from the claim (the setting ``studio.render.renderer``); without it the
bundle does not name one.
Exit 0 even when the gates hold: the outcome is in ``gates.json`` and Studio decides.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml  # type: ignore[import-untyped]

import build_bundle
import evaluate_gates
import send_handoff
import thumbnail

REF = "artifact:pending"  # Studio replaces it with the registered artifact
PRODUCTION = ".studio/production.json"


def wanted_renderer(root: Path) -> str | None:
    """The renderer Studio asked for in the claim, or None (an older engine, or no setting)."""
    path = root / PRODUCTION
    if path.is_symlink() or not path.is_file():
        return None
    value = json.loads(path.read_text()).get("renderer")
    return value if isinstance(value, str) else None


def infer_theme(root: Path, built: dict) -> None:
    """Fill only an absent theme with one active, domain-compatible match in the narration."""
    taxonomy = built.get("taxonomy") or {}
    registry = root / "taxonomy/themes.yaml"
    if taxonomy.get("themes") or not registry.is_file():
        return
    domains = {taxonomy.get("primary_domain"), *(taxonomy.get("secondary_domains") or [])}
    narration = " ".join(s["narration"] for s in built["scenes"]["scenes"])
    matches = [
        theme["id"] for theme in yaml.safe_load(registry.read_text())["themes"]
        if theme["status"] == "active" and domains.intersection(theme["domain_ids"])
        and any(re.search(r"\b" + re.escape(term) + r"\b", narration, re.I)
                for term in [theme["label"], *theme.get("aliases", [])])
    ]
    if len(matches) == 1:
        taxonomy["themes"] = matches


def pictures_only(root: Path, video_id: str) -> None:
    """Studio videos never show shapes drawn from code: every scene shows a picture.

    A scene whose picture could not be made shows its neighbour's, so one failed picture does not
    hold the video. Template shots of a visual plan are dropped; storyboard drawings are not read.
    """
    path = root / "videos" / video_id / "scenes.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    scenes = document["scenes"]
    pictured = [index for index, scene in enumerate(scenes) if scene.get("assets")]
    if not pictured:
        raise build_bundle.BundleError(
            "no scene has a picture; run scripts/scene_photos.py or scripts/scene_images.py"
        )
    for index, scene in enumerate(scenes):
        if not scene.get("assets"):
            nearest = min(pictured, key=lambda other: (abs(other - index), other))
            scene["assets"] = list(scenes[nearest]["assets"])
            print(f"{scene['id']}: no picture, showing the one of {scenes[nearest]['id']}")
    video = document.get("video") or {}
    shots = [shot for scene in (video.get("visual_plan") or {}).get("scenes", [])
             for shot in scene.get("shots", [])]
    if any(((shot.get("animation_brief") or {}).get("render") or {}).get("mode") == "3d" for shot in shots):
        del video["visual_plan"]
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def align_revision(built: dict) -> None:
    """The handoff revision decides; a revise session that also raised VIDEO.md holds nothing."""
    if built.get("video"):
        built["video"]["video_revision"] = int(built["front"]["revision"].split(".")[0])


def make_thumbnail(root: Path, video_id: str, out: Path) -> bool:
    """A thumbnail never holds a video: a failure is printed and the package goes without one."""
    target = out / "thumbnail.jpg"
    target.unlink(missing_ok=True)
    try:
        return thumbnail.make(root, video_id, target)
    except (OSError, ValueError, KeyError, build_bundle.BundleError, subprocess.SubprocessError) as exc:
        print(f"studio_package: no thumbnail: {exc}", file=sys.stderr)
        target.unlink(missing_ok=True)
        return False


def build(root: Path, video_id: str) -> dict:
    out = root / "videos" / video_id / "package"
    out.mkdir(parents=True, exist_ok=True)
    pictures_only(root, video_id)
    gates = evaluate_gates.evaluate(root, video_id)
    (out / "gates.json").write_text(json.dumps(gates, ensure_ascii=False, indent=2) + "\n")
    if gates["outcome"] != "AUTO_ACCEPT":
        return gates
    # A Studio Video keeps its music track next to its pictures (the owner uploaded it there).
    music = root / "videos" / video_id / "assets" / "music"
    built = build_bundle.build(
        root, video_id, out / "render-bundle.zip", music if music.is_dir() else None, wanted_renderer(root),
        drawings=False,
    )
    built["front"].setdefault("handoff_id", video_id)
    align_revision(built)
    infer_theme(root, built)
    missing = send_handoff.missing_fields(built)
    if missing:
        gates["outcome"] = "HOLD"
        gates["gates"].append(evaluate_gates.gate("handoff_fields", "HOLD", ", ".join(missing)))
        (out / "gates.json").write_text(json.dumps(gates, ensure_ascii=False, indent=2) + "\n")
        return gates
    (out / "narration-script.json").write_bytes(built["script"])
    package, decision = send_handoff.documents(
        built, REF, script_ref=REF, thumbnail_ref=REF if make_thumbnail(root, video_id, out) else None
    )
    (out / "package.json").write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n")
    (out / "decision.json").write_text(json.dumps(decision, ensure_ascii=False, indent=2) + "\n")
    return gates


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("workdir", type=Path)
    parser.add_argument("video_id")
    args = parser.parse_args(argv)
    try:
        gates = build(args.workdir, args.video_id)
    except (build_bundle.BundleError, send_handoff.submit_handoff.SubmitError, OSError, ValueError, KeyError) as exc:
        print(f"studio_package: {exc}", file=sys.stderr)
        return 1
    print(f"gates: {gates['outcome']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
