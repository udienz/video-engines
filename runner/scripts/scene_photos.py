#!/usr/bin/env python3
"""Real photographs for the scenes that chose ``visual.type`` "photo".

    python3 scripts/scene_photos.py search videos/<video_id>
    python3 scripts/scene_photos.py choose videos/<video_id> S1=2 S4=none

``search`` lists the approved library pictures Studio sent with the task, then downloads up to
three candidates per photo scene without ``assets`` to
``.studio/photos/<scene_id>/`` and prints them. The session looks at the files, because a matching
title does not show that the picture is right. ``choose`` registers the chosen file, names it in the
scene's ``assets``, drops the scene's drawing and adds the credit to ``publish.description``.

An unclear or missing licence is recorded and does not reject a photo. A candidate whose source marks
a restriction or copyright is skipped. A scene without a suitable photo keeps its drawing. Both
commands exit 0 when a provider fails, so a missing photo never fails the task.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import discover_footage as df  # noqa: E402
import footage_providers as fp  # noqa: E402
import visual_plan as vp  # noqa: E402
from full_3d import visual_choice  # noqa: E402
from judge_footage import probe_candidate  # noqa: E402
from plan_visuals import PlanError, search_terms  # noqa: E402
from scene_images import MANIFEST_HEADER, rewrite_storyboard  # noqa: E402

KEEP = 3  # candidates the session looks at per scene
TRIES = 8  # downloads attempted per scene
SUFFIXES = {"image/jpeg": ".jpg", "image/png": ".png"}


def picture_area(width: int, height: int) -> tuple[float, float]:
    """The box the renderer crops a picture to (``usePicture`` in the Remotion composition)."""
    return (width * 0.7, height * 0.7) if width > height else (1080, 1180)


def found(terms: list[str], providers: list, cfg: dict, errors: list[str]) -> list[dict[str, Any]]:
    """Usable candidates, clean rights first, then by their rank at the provider."""
    ranked: dict[str, tuple[int, int, dict]] = {}
    for term in terms:
        for provider in providers:
            try:
                results = provider.search(term, "photo")
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                errors.append(f"{provider.name}: {exc}")
                continue
            for rank, item in enumerate(results):
                if item["id"] in ranked or item.get("flags") or not item.get("source_url"):
                    continue
                if not fp.safe_url(str(item.get("download_url", ""))):
                    continue
                if item.get("mime", "image/jpeg") not in SUFFIXES:  # Wikimedia also lists SVG and TIFF
                    continue
                notes = df.verify(item, cfg)
                ranked[item["id"]] = (len(notes) > 0, rank, {**item, "rights_notes": notes})
    return [entry[2] for entry in sorted(ranked.values(), key=lambda entry: entry[:2])]


def fetch(candidates: list[dict], folder: Path, size: tuple[int, int], cfg: dict, errors: list[str]) -> list[dict]:
    """Download candidates until ``KEEP`` of them fit the picture area."""
    limits, kept = cfg["judging"], []
    area, tries, busy = picture_area(*size), 0, set()
    for item in candidates:
        if len(kept) == KEEP or tries == TRIES:
            break
        if item["provider"] in busy:
            continue
        tries += 1
        try:
            data, mime = fp.download(
                item["download_url"], cfg["footage"]["max_photo_bytes"], timeout=30, sleep=lambda _: None
            )
            if mime not in SUFFIXES:
                raise ValueError(f"type {mime} is not a JPEG or PNG")
            digest = hashlib.sha256(data).hexdigest()
            path = folder / f"photo-{digest[:16]}{SUFFIXES[mime]}"
            folder.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            width, height, _ = probe_candidate(path)
            gap = (width / height) / (area[0] / area[1])
            if width < limits["min_width"] or not 1 / limits["max_aspect_gap"] <= gap <= limits["max_aspect_gap"]:
                path.unlink()
                raise ValueError(f"{width}x{height} does not fit the picture area")
        except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as exc:
            errors.append(f"{item['id']}: {exc}")
            if getattr(exc, "code", None) == 429:  # leave the remaining tries to the other providers
                busy.add(item["provider"])
            continue
        local = {k: v for k, v in item.items() if k != "download_url"}
        kept.append({**local, "folder": str(folder), "file": path.name, "sha256": digest,
                     "width": width, "height": height})
    return kept


def library(root: Path, terms: list[str], size: tuple[int, int]) -> list[dict[str, Any]]:
    """The approved library pictures Studio sent with this task that match a scene, best first."""
    try:
        task = json.loads((root / ".studio" / "task.json").read_text(encoding="utf-8"))
        offered = (task.get("input") or {}).get("library_pictures") or []
    except (OSError, ValueError, AttributeError):
        return []
    wanted = set(re.findall(r"[a-z0-9]{3,}", " ".join(terms).casefold()))
    area, limit = picture_area(*size), vp.load_config()["judging"]
    ranked = []
    for item in offered:
        words = set(re.findall(r"[a-z0-9]{3,}", " ".join([item["name"], *item["keywords"]]).casefold()))
        path = root / item["file"]
        if not wanted & words or not path.is_file():
            continue
        width, height, _ = probe_candidate(path)
        gap = (width / height) / (area[0] / area[1])
        if width < limit["min_width"] or not 1 / limit["max_aspect_gap"] <= gap <= limit["max_aspect_gap"]:
            continue
        ranked.append((-len(wanted & words), item["name"], {
            "id": f"library-{item['sha256'][:16]}", "provider": "library", "media_type": "photo",
            "source_url": item["source_url"], "holder": item["holder"], "license": item["license"],
            "attribution": item["attribution"], "access_date": date.today().isoformat(), "rights_notes": [],
            "limitations": item.get("limitations"), "sha256": item["sha256"],
            "folder": str(path.parent), "file": path.name, "width": width, "height": height,
        }))  # fmt: skip
    return [entry[2] for entry in sorted(ranked, key=lambda entry: entry[:2])][:KEEP]


def credit(item: dict) -> str:
    who = item.get("attribution") or item.get("holder") or "pembuat tidak diketahui"
    return f"Foto: {who} ({item.get('license') or 'lisensi tidak disebutkan'}), {item['source_url']}"


def search(video_dir: Path, photos: Path, providers: list) -> int:
    document = json.loads((video_dir / "scenes.json").read_text(encoding="utf-8"))
    size, cfg = (int(document["width"]), int(document["height"])), vp.load_config()
    for scene in document["scenes"]:
        if visual_choice(scene) != "photo" or scene.get("assets"):
            continue
        errors: list[str] = []
        try:
            terms = search_terms({"id": scene["id"], **scene["visual"]})
        except PlanError as exc:
            terms = []
            errors.append(str(exc))
        folder = photos / scene["id"]
        # What the library holds is reviewed already, so it is looked at before anything new.
        kept = library(photos.parent.parent, terms, size)
        kept += fetch(found(terms, providers, cfg, errors), folder, size, cfg, errors)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "candidates.json").write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{scene['id']}: {len(kept)} candidates for {', '.join(terms) or 'no search_terms'}")
        for number, item in enumerate(kept, 1):
            print(f"  {number}. {Path(item['folder']) / item['file']} | {item['width']}x{item['height']} | {credit(item)}")
            if item.get("limitations"):
                print(f"     say or show this limit: {item['limitations']}")
        for problem in errors[:6]:
            print(f"  skipped: {problem}", file=sys.stderr)
    print("Open each file. Choose only a photo that shows the subject itself; otherwise answer none.")
    return 0


def picked(video_dir: Path, photos: Path, answers: list[str]) -> dict[str, dict]:
    """The candidate of every answer, checked before anything is written: a refused answer writes nothing."""
    document = json.loads((video_dir / "scenes.json").read_text(encoding="utf-8"))
    scenes = {scene["id"]: scene for scene in document["scenes"]}
    chosen: dict[str, dict] = {}
    for answer in answers:
        scene_id, _, number = answer.partition("=")
        if scene_id not in scenes:
            raise ValueError(f"{answer}: scenes.json has no scene {scene_id}")
        if number == "none":
            print(f"{scene_id}: no suitable photo; it keeps its drawing. Say so in the QA note.")
            continue
        listing = photos / scene_id / "candidates.json"
        options = json.loads(listing.read_text(encoding="utf-8")) if listing.is_file() else []
        if not number.isdigit() or not 1 <= int(number) <= len(options):
            raise ValueError(f"{answer}: not a listed candidate")
        chosen[scene_id] = options[int(number) - 1]
    return chosen


def choose(video_dir: Path, photos: Path, answers: list[str]) -> int:
    path = video_dir / "scenes.json"
    try:
        chosen = picked(video_dir, photos, answers)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    document = json.loads(path.read_text(encoding="utf-8"))
    scenes = {scene["id"]: scene for scene in document["scenes"]}
    manifest = video_dir / "assets" / "ASSET-MANIFEST.md"
    refs: dict[str, str] = {}
    credits: list[str] = []
    for scene_id, item in chosen.items():
        manifest.parent.mkdir(parents=True, exist_ok=True)
        text = manifest.read_text(encoding="utf-8") if manifest.is_file() else "# Manifest aset\n"
        if "| Ref | File |" not in text:
            manifest.write_text(text.rstrip("\n") + "\n\n" + MANIFEST_HEADER, encoding="utf-8")
        refs[scene_id] = df.store(item, manifest, scene_id, "observasi")
        scenes[scene_id]["assets"] = [refs[scene_id]]
        keep = ("source_url", "holder", "license", "attribution", "access_date", "sha256", "provider", "rights_notes")
        (manifest.parent / f"{Path(item['file']).stem}.source.json").write_text(
            json.dumps({k: item.get(k) for k in keep}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        credits.append(credit(item))
    if refs:
        publish = document.setdefault("publish", {})
        description = str(publish.get("description") or "")
        new = [line for line in dict.fromkeys(credits) if line not in description]
        publish["description"] = "\n".join([description.rstrip(), *new]).strip()
        path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rewrite_storyboard(video_dir / "storyboard.json", refs)
    print(f"{len(refs)} photos registered; their credits are in publish.description, keep them there")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=("search", "choose"))
    parser.add_argument("video_dir", type=Path, help="videos/<video_id>")
    parser.add_argument("answers", nargs="*", help="choose: <scene_id>=<number> or <scene_id>=none")
    args = parser.parse_args(argv)
    photos = args.video_dir.resolve().parent.parent / ".studio" / "photos"
    if args.command == "search":
        return search(args.video_dir, photos, fp.providers_from_names(["all"])[0])
    return choose(args.video_dir, photos, args.answers)


if __name__ == "__main__":
    sys.exit(main())
