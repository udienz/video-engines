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
from full_3d import studio_style, visual_choice
from scene_images import MANIFEST_HEADER, credit

PICTURE_SECONDS = 480  # of the 900 a package task has
REF = "artifact:pending"  # Studio replaces it with the registered artifact
PRODUCTION = ".studio/production.json"
PHOTO_LOOKS = ".studio/photo-looks.json"  # written by studio_client.py photo-looks
FAILURES = ".studio/picture-failures.json"  # why scene_images.py made no picture, by scene id
PHOTO_LOOKS_SHA = ".studio/photo-looks-sha.json"  # sha256 of each picture Studio looked at
FALLBACKS = "package/fallbacks.json"  # where a scene's chosen visual was replaced or left unchecked
REQUIREMENTS = "visual-requirements.json"


class MissingPictureError(build_bundle.BundleError):
    """A scene has no picture of its own and may not borrow one."""


def production_settings(root: Path) -> dict:
    path = root / PRODUCTION
    if path.is_symlink() or not path.is_file():
        return {}
    return json.loads(path.read_text())


def wanted_renderer(root: Path) -> str | None:
    """The renderer Studio asked for in the claim, or None (an older engine, or no setting)."""
    value = production_settings(root).get("renderer")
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


def fallbacks_path(root: Path, video_id: str) -> Path:
    return root / "videos" / video_id / FALLBACKS


def reset_fallbacks(root: Path, video_id: str) -> None:
    """A package reports only the fallbacks of this build, never a previous run's."""
    fallbacks_path(root, video_id).unlink(missing_ok=True)


def record_fallback(root: Path, video_id: str, item: dict) -> None:
    """Write one observable fallback, bounded like the other runner reports."""
    path = fallbacks_path(root, video_id)
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        items = (
            found["items"]
            if isinstance(found, dict) and isinstance(found.get("items"), list)
            else []
        )
    except (OSError, ValueError):
        items = []
    items = [entry for entry in items[:200] if isinstance(entry, dict)]
    items.append(item)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"items": items[:200]}, indent=2) + "\n", encoding="utf-8")


def engine_pictures(root: Path, video_id: str) -> None:
    """Put the drawing of every ``vector`` scene and the still of every ``render`` scene in place.

    Both come from Studio with the package. Without its drawing a ``vector`` scene becomes an
    ``ai_image`` scene; without its still a ``render`` scene turns the model instead. Either way
    the substitution is written to ``package/fallbacks.json`` instead of being only a printed line.
    """
    folder = root / "videos" / video_id
    path = folder / "scenes.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    bindings = []
    if (root / build_bundle.BINDINGS_PATH).is_file():
        bindings = list(build_bundle.bound_images(root).values())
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
            elif choice == "render" and binding.get("format") == "glb":
                still = root / ".studio" / "renders" / f"{key}.png"
                data = still.read_bytes() if still.is_file() else None
            if data:
                break
        if data is None:
            if choice == "vector":
                scene["visual"]["type"], changed = "ai_image", True
                print(f"{scene['id']}: no drawing, asking for a picture instead")
                record_fallback(
                    root, video_id,
                    {"scene_id": scene["id"], "from": "vector", "to": "ai_image",
                     "reason": "fallback.no_drawing"},
                )
            else:
                record_fallback(
                    root, video_id,
                    {"scene_id": scene["id"], "from": "render", "to": "model_or_picture",
                     "reason": "fallback.no_still"},
                )
            continue
        source = "ilustrasi vektor buatan sistem" if choice == "vector" else "render 3D buatan sistem"
        register(folder, scene, f"AST-ENGINE-{scene['id'].upper()}", f"engine-{scene['id'].lower()}.png", data, source)
        changed = True
    if changed:
        path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def register(folder: Path, scene: dict, ref: str, name: str, data: bytes, source: str) -> None:
    """Put one picture Studio sent with the package into the manifest and on the scene."""
    manifest = folder / "assets" / "ASSET-MANIFEST.md"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    (manifest.parent / name).write_bytes(data)
    text = manifest.read_text(encoding="utf-8") if manifest.is_file() else "# Manifest aset\n"
    if "| Ref | File |" not in text:
        text = text.rstrip("\n") + "\n\n" + MANIFEST_HEADER
    # A later picture for the same ref replaces its row, never adds a second one (VID-06).
    lines = [line for line in text.splitlines() if not line.startswith(f"| {ref} |")]
    row = (
        f"| {ref} | `{name}` | {len(data)} | `{hashlib.sha256(data).hexdigest()}` "
        f"| {source} | ilustratif | {scene['id']} |"
    )
    manifest.write_text("\n".join([*lines, row]).rstrip("\n") + "\n", encoding="utf-8")
    scene["assets"] = [ref]
    print(f"{scene['id']}: shows the {source}")


def missing_pictures(root: Path, video_id: str) -> None:
    """Get the pictures the scenes still lack: the library pictures they chose, then the providers.

    A package written by another agent may bring no picture, and a scene that shows a model has
    one behind it when it can. A provider that is slow or refuses costs only its own pictures;
    ``pictures_and_models`` then judges each scene on its own.
    """
    folder = root / "videos" / video_id
    scenes = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))["scenes"]
    lacking = [scene for scene in scenes if not scene.get("assets")]
    chosen = any((scene.get("visual") or {}).get("library_picture") for scene in lacking)
    if not lacking or not (os.environ.get("VE_IMAGE_URL") or chosen):
        return
    script = Path(__file__).with_name("scene_images.py")
    report = root / FAILURES
    report.parent.mkdir(parents=True, exist_ok=True)
    report.unlink(missing_ok=True)
    try:
        subprocess.run(
            [sys.executable, str(script), str(folder), "--failures", str(report)],
            cwd=root, timeout=PICTURE_SECONDS,
        )
    except subprocess.TimeoutExpired:
        print("studio_package: the image providers took too long; some scenes have no picture")


def bound_pictures(root: Path, video_id: str) -> None:
    """Give a scene without a picture the approved one Asset Studio bound to that very scene.

    A ``photo`` scene is left alone: a bound picture may be a drawing.
    """
    if not (root / build_bundle.BINDINGS_PATH).is_file():
        return
    folder = root / "videos" / video_id
    path = folder / "scenes.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    bindings = build_bundle.bound_images(root).values()
    changed = False
    for scene in document["scenes"]:
        if scene.get("assets") or visual_choice(scene) == "photo":
            continue
        for binding in bindings:
            if binding.get("format") not in ("png", "jpg", "jpeg") or scene["id"] not in (
                binding.get("scene_ids") or []
            ):
                continue
            key = binding["requirement_key"]
            _, asset, data = build_bundle.bound_image(root, key, binding)
            register(
                folder, scene, f"AST-BOUND-{scene['id'].upper()}",
                f"bound-{scene['id'].lower()}{Path(asset).suffix}", data, "gambar Asset Studio",
            )
            changed = True
            break
    if changed:
        path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def same_subject(root: Path, video_id: str, scenes: list[dict]) -> list[set[str]]:
    """Groups of scene ids that the Video's own records say show the same thing.

    A requirement or a binding lists the scenes of one object; two scenes may also ask for the
    very same picture. Nothing else is taken as a sign that one picture fits another scene.
    """
    groups: list[set[str]] = []
    path = root / "videos" / video_id / REQUIREMENTS
    if path.is_file():
        for item in json.loads(path.read_text(encoding="utf-8")).get("requirements") or []:
            groups.append(set(item.get("scene_ids") or []))
    if (root / build_bundle.BINDINGS_PATH).is_file():
        groups += [set(b.get("scene_ids") or []) for b in build_bundle.bound_images(root).values()]
    prompts: dict[str, set[str]] = {}
    for scene in scenes:
        text = " ".join(str((scene.get("visual") or {}).get("picture") or "").split()).casefold()
        if text:
            prompts.setdefault(text, set()).add(scene["id"])
    return groups + list(prompts.values())


def lender(index: int, scenes: list[dict], pictured: list[int], groups: list[set[str]]) -> int | None:
    """The nearest pictured scene about the same thing, or None. A photo takes only a photo."""
    scene = scenes[index]
    related = {other for group in groups if scene["id"] in group for other in group}
    fits = [
        other for other in pictured
        if scenes[other]["id"] in related
        and (visual_choice(scene) != "photo" or visual_choice(scenes[other]) == "photo")
    ]
    return min(fits, key=lambda other: (abs(other - index), other), default=None)


def asks_evidence(scene: dict, document: dict) -> bool:
    """Whether a shot of the scene must show the real thing."""
    plan = (document.get("video") or {}).get("visual_plan") or {}
    return any(
        shot.get("evidence_required")
        for item in plan.get("scenes") or [] if item.get("id") == scene["id"]
        for shot in item.get("shots") or []
    )


def neighbour(index: int, document: dict, pictured: list[int]) -> int | None:
    """The nearest pictured scene, for a scene that has nothing else to show.

    A photo, and a scene with a shot that asks for evidence, never takes one: the picture would
    claim something about another place or event.
    """
    scene = document["scenes"][index]
    if asks_evidence(scene, document) or visual_choice(scene) == "photo":
        return None
    return min(pictured, key=lambda other: (abs(other - index), other), default=None)


def why_uncovered(root: Path, scene: dict, failures: dict) -> str:
    """One line for the owner: why this scene has nothing to show."""
    picture = failures.get(scene["id"]) or (
        "no picture was made" if os.environ.get("VE_IMAGE_URL") else "no image provider is configured"
    )
    task = root / ".studio" / "task.json"
    style = studio_style(json.loads(task.read_text())) if task.is_file() else "auto"
    if style.startswith("cartoon-2"):
        model = f"the {style} style shows no 3D model"
    elif visual_choice(scene) in ("photo", "vector"):
        model = f"a {visual_choice(scene)} scene shows no 3D model"
    else:
        model = "no approved 3D model is bound to it"
    return f"{scene['id']}: {picture}; {model}"


def pictures_and_models(root: Path, video_id: str) -> None:
    """Studio videos never show shapes drawn from code: every scene shows a picture or a model.

    Each scene is judged on its own. One without a picture borrows that of the nearest scene about
    the same thing; a scene with an approved model needs none. What is left borrows the picture of
    the nearest scene and is reported in ``package/borrowed.json`` for the owner to look at, unless
    ``studio.package.nearby_picture`` is off. Photos and evidence are refused by name instead.
    A 3D shot of a visual plan is a template drawn from code, so it becomes a shot of its scene's
    picture; the other shots stay. Storyboard drawings are not read. The registered models are
    placed later, by ``library_models.show``.
    """
    path = root / "videos" / video_id / "scenes.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    scenes = document["scenes"]
    pictured = [index for index, scene in enumerate(scenes) if scene.get("assets")]
    models = library_models.wanted(root, scenes)
    groups = same_subject(root, video_id, scenes)
    report = root / FAILURES
    failures = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
    nearby = production_settings(root).get("nearby_picture") is not False
    borrowed_report = root / "videos" / video_id / "package" / "borrowed.json"
    borrowed_report.unlink(missing_ok=True)
    borrowed, uncovered = [], []
    for index, scene in enumerate(scenes):
        if scene.get("assets"):
            continue
        donor = lender(index, scenes, pictured, groups)
        if donor is not None:
            scene["assets"] = list(scenes[donor]["assets"])
            print(f"{scene['id']}: no picture, showing the one of {scenes[donor]['id']} (same subject)")
        elif scene["id"] in models:
            continue
        elif nearby and (donor := neighbour(index, document, pictured)) is not None:
            scene["assets"] = list(scenes[donor]["assets"])
            borrowed.append({"scene_id": scene["id"], "from_scene_id": scenes[donor]["id"]})
            print(f"{why_uncovered(root, scene, failures)}; showing the picture of {scenes[donor]['id']}")
        else:
            uncovered.append(why_uncovered(root, scene, failures))
    if uncovered:
        raise MissingPictureError(
            "no visual for " + " | ".join(uncovered)
            + ". Add a picture to the scene or approve a model for it in Studio, or restore an image "
            "provider, then retry the package"
        )
    if borrowed:
        borrowed_report.parent.mkdir(parents=True, exist_ok=True)
        borrowed_report.write_text(
            json.dumps({"total": len(scenes), "scenes": borrowed}, indent=2) + "\n", encoding="utf-8"
        )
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


def _looked_sha(root: Path) -> dict[str, str]:
    """Which bytes Studio actually looked at, by file name (older reports have none)."""
    try:
        data = json.loads((root / PHOTO_LOOKS_SHA).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _stale_look(folder: Path, name: str, looked: dict[str, str]) -> bool:
    """Whether the refusal of ``name`` describes older bytes than the file now on disk."""
    if name not in looked:
        return False  # an older report without shas still describes its own picture
    data = (folder / "assets" / name).read_bytes()
    return hashlib.sha256(data).hexdigest() != looked[name]


def pictures(root: Path, video_id: str) -> None:
    """Find each scene its picture, first setting aside the photos a look refused.

    Such a photo comes back when nothing else can take its place: it never holds the package.
    A refusal no longer describes a file whose bytes changed since the look; the stale answer is
    cleared and recorded in ``package/fallbacks.json`` so it is not reused.
    """
    folder = root / "videos" / video_id
    path, looks = folder / "scenes.json", root / PHOTO_LOOKS
    problems = json.loads(looks.read_text(encoding="utf-8")) if looks.is_file() else {}
    looked = _looked_sha(root)
    stale: set[str] = set()
    aside: dict[str, tuple[list[str], str]] = {}
    manifest = folder / "assets" / "ASSET-MANIFEST.md"
    if problems and manifest.is_file():
        files = dict(
            re.findall(r"^\| (\S+) \| `([^`]+)` \|", manifest.read_text(encoding="utf-8"), re.M)
        )
        document = json.loads(path.read_text(encoding="utf-8"))
        for scene in document["scenes"]:
            if asks_evidence(scene, document):
                continue  # a drawing cannot stand for it
            for ref in scene.get("assets") or []:
                name = files.get(ref)
                if name is None:
                    continue
                if name in problems:
                    if _stale_look(folder, name, looked):
                        stale.add(name)
                        record_fallback(
                            root, video_id,
                            {"scene_id": scene["id"], "from": "photo", "to": "photo",
                             "reason": "fallback.qa_stale",
                             "detail": "bytes changed after Photo Look; old refusal cleared"},
                        )
                        continue
                    aside[scene["id"]] = (scene.pop("assets"), name)
                    break
        _write(path, document)
    if stale:
        problems = {k: v for k, v in problems.items() if k not in stale}
        looks.write_text(json.dumps(problems) + "\n", encoding="utf-8")
        (root / PHOTO_LOOKS_SHA).write_text(
            json.dumps({k: v for k, v in looked.items() if k not in stale}) + "\n", encoding="utf-8"
        )
    engine_pictures(root, video_id)
    missing_pictures(root, video_id)
    bound_pictures(root, video_id)
    if not aside:
        return
    files = dict(
        re.findall(r"^\| (\S+) \| `([^`]+)` \|", manifest.read_text(encoding="utf-8"), re.M)
    )
    document = json.loads(path.read_text(encoding="utf-8"))
    for scene in document["scenes"]:
        if scene["id"] not in aside:
            continue
        kept, name = aside[scene["id"]]
        if not scene.get("assets"):
            scene["assets"] = kept
            print(f"{scene['id']}: keeps its photo although it shows {problems[name]}; no other picture was found")
            record_fallback(
                root, video_id,
                {"scene_id": scene["id"], "from": "photo", "to": "photo",
                 "reason": "fallback.refused_photo_kept", "detail": str(problems[name])[:300]},
            )
            continue
        print(f"{scene['id']}: photo replaced, it shows {problems[name]}")
        new_name = files.get(scene["assets"][0]) if scene.get("assets") else None
        new_bytes = (folder / "assets" / new_name).read_bytes() if new_name else b""
        new_sha = hashlib.sha256(new_bytes).hexdigest()
        record_fallback(
            root, video_id,
            {"scene_id": scene["id"], "from": "photo", "to": "replacement",
             "reason": "fallback.photo_replaced", "detail": str(problems[name])[:300],
             "looked_at_sha": looked.get(new_name) if new_name else None,
             "replacement_sha": new_sha if new_name else None,
             "checked": bool(new_name and looked.get(new_name) == new_sha)},
        )
        source = folder / "assets" / f"{Path(name).stem}.source.json"
        if source.is_file() and not any(kept == s.get("assets") for s in document["scenes"]):
            line = credit(json.loads(source.read_text(encoding="utf-8")))
            publish = document.get("publish") or {}
            lines = str(publish.get("description") or "").split("\n")
            if line in lines:
                publish["description"] = "\n".join(text for text in lines if text != line)
    _write(path, document)


def _write(path: Path, document: dict) -> None:
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build(root: Path, video_id: str) -> dict:
    out = root / "videos" / video_id / "package"
    out.mkdir(parents=True, exist_ok=True)
    reset_fallbacks(root, video_id)
    pictures(root, video_id)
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
    # Which choreographed scenes move, and why the others stand still.
    (out / "moving.json").write_text(json.dumps(built["moving"], indent=2) + "\n")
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
    """0 built, 3 a scene has no picture, 4 the Video's documents cannot be packaged. The runner
    turns these into reason codes; anything else is a fault of this program."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("workdir", type=Path)
    parser.add_argument("video_id")
    args = parser.parse_args(argv)
    try:
        gates = build(args.workdir, args.video_id)
    except (build_bundle.BundleError, send_handoff.submit_handoff.SubmitError, OSError, ValueError, KeyError) as exc:
        print(f"studio_package: {exc}", file=sys.stderr)
        if isinstance(exc, OSError):
            return 1
        return 3 if isinstance(exc, MissingPictureError) else 4
    print(f"gates: {gates['outcome']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
