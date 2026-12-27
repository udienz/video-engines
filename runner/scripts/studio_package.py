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
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml  # type: ignore[import-untyped]

import build_bundle
import evaluate_gates
import library_models
import send_handoff
import thumbnail
import visual_plan
from full_3d import visual_choice
from scene_images import MANIFEST_HEADER

PICTURE_SECONDS = 480  # of the 900 a package task has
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


def engine_pictures(root: Path, video_id: str) -> None:
    """Put the drawing of every ``vector`` scene and the still of every ``render`` scene in place.

    Both come from Studio with the package. Without its drawing a ``vector`` scene becomes an
    ``ai_image`` scene; without its still (or in a landscape Video) a ``render`` scene turns the
    model instead.
    """
    folder = root / "videos" / video_id
    path = folder / "scenes.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    bindings = []
    if (root / build_bundle.BINDINGS_PATH).is_file():
        bindings = list(build_bundle.bound_images(root).values())
    portrait = int(document.get("height", 1920)) > int(document.get("width", 1080))
    changed = False
    for scene in document["scenes"]:
        choice = visual_choice(scene)
        if choice not in ("vector", "render") or scene.get("assets"):
            continue
        data = None
        for binding in bindings:
            key = binding["requirement_key"]
            if scene["id"] not in (binding.get("scene_ids") or []):
                continue
            if choice == "vector" and binding.get("format") == "png":
                data = build_bundle.bound_image(root, key, binding)[2]
            elif choice == "render" and portrait and binding.get("format") == "glb":
                still = root / ".studio" / "renders" / f"{key}.png"
                data = still.read_bytes() if still.is_file() else None
            if data:
                break
        if data is None:
            if choice == "vector":
                scene["visual"]["type"], changed = "ai_image", True
                print(f"{scene['id']}: no drawing, asking for a picture instead")
            continue
        name = f"engine-{scene['id'].lower()}.png"
        ref = f"AST-ENGINE-{scene['id'].upper()}"
        manifest = folder / "assets" / "ASSET-MANIFEST.md"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        (manifest.parent / name).write_bytes(data)
        text = manifest.read_text(encoding="utf-8") if manifest.is_file() else "# Manifest aset\n"
        if "| Ref | File |" not in text:
            text = text.rstrip("\n") + "\n\n" + MANIFEST_HEADER
        source = "ilustrasi vektor buatan sistem" if choice == "vector" else "render 3D buatan sistem"
        row = (
            f"| {ref} | `{name}` | {len(data)} | `{hashlib.sha256(data).hexdigest()}` "
            f"| {source} | ilustratif | {scene['id']} |\n"
        )
        manifest.write_text(text.rstrip("\n") + "\n" + row, encoding="utf-8")
        scene["assets"], changed = [ref], True
        print(f"{scene['id']}: shows the {source}")
    if changed:
        path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def missing_pictures(root: Path, video_id: str) -> None:
    """Ask the image router for the pictures the scenes still lack, when the claim names one.

    A package written by another agent may bring no picture, and a scene that shows a model needs
    one behind it. A router that is slow or refuses costs only its own pictures.
    """
    folder = root / "videos" / video_id
    scenes = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))["scenes"]
    if not os.environ.get("VE_IMAGE_URL") or all(scene.get("assets") for scene in scenes):
        return
    script = Path(__file__).with_name("scene_images.py")
    try:
        subprocess.run([sys.executable, str(script), str(folder)], cwd=root, timeout=PICTURE_SECONDS)
    except subprocess.TimeoutExpired:
        print("studio_package: the image router took too long; the other scenes lend their pictures")


def pictures_and_models(root: Path, video_id: str) -> None:
    """Studio videos never show shapes drawn from code: every scene shows a picture or a model.

    A scene whose picture could not be made shows its neighbour's, so one failed picture does not
    hold the video. A 3D shot of a visual plan is a template drawn from code, so it becomes a shot
    of its scene's picture; the other shots stay. Storyboard drawings are not read. The registered
    models are placed later, by ``library_models.show``.
    """
    path = root / "videos" / video_id / "scenes.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    scenes = document["scenes"]
    pictured = [index for index, scene in enumerate(scenes) if scene.get("assets")]
    if not pictured and not {s["id"] for s in scenes} <= library_models.wanted(root, scenes).keys():
        raise build_bundle.BundleError(
            "no scene has a picture; run scripts/scene_photos.py or scripts/scene_images.py"
        )
    for index, scene in enumerate(scenes):
        if pictured and not scene.get("assets"):
            nearest = min(pictured, key=lambda other: (abs(other - index), other))
            scene["assets"] = list(scenes[nearest]["assets"])
            print(f"{scene['id']}: no picture, showing the one of {scenes[nearest]['id']}")
    video = document.get("video") or {}
    if video.get("visual_plan") and not _pictured_plan(document):
        del video["visual_plan"]
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _pictured_plan(document: dict) -> bool:
    """Show pictures in the 3D shots of the plan. False when the plan does not hold without them."""
    plan = document["video"]["visual_plan"]
    pictures = {s["id"]: s["assets"] for s in document["scenes"] if s.get("assets")}
    changed = False
    for scene in plan.get("scenes", []):
        for shot in scene.get("shots", []):
            brief = shot.get("animation_brief") or {}
            if (brief.get("render") or {}).get("mode") != "3d":
                continue
            if not pictures.get(scene.get("id")):
                return False
            changed = True
            del shot["animation_brief"]
            shot["kind"], shot["motion"] = "still_image", "slow_push"
            shot["asset"] = {
                **(shot.get("asset") or {}), "ref": pictures[scene["id"]][0], "media_type": "graphic",
            }
    return not changed or not (visual_plan.validate(plan) or visual_plan.review(document))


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
    engine_pictures(root, video_id)
    missing_pictures(root, video_id)
    pictures_and_models(root, video_id)
    gates = evaluate_gates.evaluate(root, video_id, drawings=False)
    (out / "gates.json").write_text(json.dumps(gates, ensure_ascii=False, indent=2) + "\n")
    if gates["outcome"] != "AUTO_ACCEPT":
        return gates
    # A Studio Video keeps its music track next to its pictures (the owner uploaded it there).
    music = root / "videos" / video_id / "assets" / "music"
    built = build_bundle.build(
        root, video_id, out / "render-bundle.zip", music if music.is_dir() else None, wanted_renderer(root),
        drawings=False,
    )
    # Which scenes show their model, for the owner to read on the Video.
    (out / "models.json").write_text(json.dumps(built["models"], indent=2) + "\n")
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
