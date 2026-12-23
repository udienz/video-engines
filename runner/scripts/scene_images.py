#!/usr/bin/env python3
"""Isi gambar tiap adegan dengan ilustrasi AI dari router gambar Studio.

    python3 scripts/scene_images.py videos/<video_id>

Full 3D, cartoon-2d, dan cartoon-2.5d mempertahankan gambar kode setiap adegan tanpa memanggil router.
Adegan dengan `visual.type` "drawing" atau "photo" juga tidak dibuatkan gambar AI.
Dipakai di dalam task Studio lain setelah `scenes.json` (dan `storyboard.json` bila ada) ditulis: setiap
adegan yang belum punya gambar dibuatkan satu gambar lewat `generate_image.py`, dicatat di
`assets/ASSET-MANIFEST.md`, lalu dirujuk di `assets` adegan itu, dan entri `compose`, `compose2`,
atau `scene_deck` adegan itu dibuang dari `storyboard.json` supaya gambarnya yang dipakai. Tanpa
`VE_IMAGE_URL`/`VE_IMAGE_MODEL`/`VE_IMAGE_KEY_FILE` skrip ini tidak melakukan apa-apa. Adegan yang
gambarnya gagal dibuat (kuota atau batas laju router) tetap memakai gambar kode dan disebutkan di
keluaran skrip; skrip selalu selesai dengan status 0 supaya satu gambar yang gagal tidak menggagalkan
task.
"""

from __future__ import annotations

import argparse
import json
import os

from collections.abc import Mapping
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_image as gi  # noqa: E402
from full_3d import studio_style, visual_choice  # noqa: E402

PICTURE_KEYS = ("compose", "compose2", "scene_deck", "environment", "actors")
DRAWN_STYLES = ("full-3d", "cartoon-2d", "cartoon-2.5d")
MANIFEST_HEADER = (
    "| Ref | File | Bytes | SHA-256 | Kredit | Jenis | Adegan |\n|---|---|---|---|---|---|---|\n"
)


def prompt_for(scene: dict) -> str:
    """The picture prompt of one scene: `visual.picture`, else its on-screen text or narration."""
    visual = scene.get("visual")
    picture = visual.get("picture") if isinstance(visual, dict) else None
    text = str(picture or scene.get("screen_text") or scene.get("narration") or "").strip()
    return " ".join(text.split())[:600] or scene["id"]


def wants_ai_picture(scene: dict) -> bool:
    """Whether this scene still needs an AI picture. No choice, or an unknown one, means yes."""
    if scene.get("assets"):
        return False
    choice = visual_choice(scene)
    if choice is None and scene.get("visual") is not None:
        print(f"{scene['id']}: visual.type tidak dikenal; dianggap kosong", file=sys.stderr)
    return choice not in ("photo", "drawing")


def rewrite_storyboard(path: Path, refs: dict[str, str]) -> bool:
    """Drop the code-drawn picture of every scene that now has one; True when it changed."""
    if not path.is_file():
        return False
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(entries, list):
        return False
    changed = False
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        scene_id = entry.get("id") or f"S{index + 1}"
        if scene_id in refs and any(key in entry for key in PICTURE_KEYS):
            entries[index] = {"narration": entry.get("narration", "")}
            changed = True
    if changed:
        path.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return changed


def image_sources(env: Mapping[str, str]) -> list[dict]:
    """The configured image providers in order: primary first, then the fallback if set."""
    sources = []
    for label, names in (("primary", gi.ENV), ("fallback", gi.FALLBACK_ENV)):
        url, model, key_file = (env.get(name) for name in names)
        if url and model and key_file:
            sources.append({"provider": label, "url": url, "model": model, "key_file": key_file})
    return sources


def prepare_source(source: dict) -> dict:
    """Resolve the key file and the provider's advertised sizes once per provider."""
    key = Path(source["key_file"]).expanduser().read_text().strip()
    sizes = gi.sizes_for(source["url"], source["model"], key)
    return {**source, "key": key, "sizes": sizes}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("video_dir", type=Path, help="videos/<video_id>")
    parser.add_argument("--factuality", choices=("konseptual", "ilustratif"), default="ilustratif")
    args = parser.parse_args(argv)
    task = args.video_dir.resolve().parent.parent / ".studio/task.json"
    if task.is_file() and (style := studio_style(json.loads(task.read_text()))) in DRAWN_STYLES:
        print(f"{style}: pertahankan gambar kode, lewati gambar diam")
        return 0
    configured = image_sources(os.environ)
    if not configured:
        print("router gambar belum dikonfigurasi; tidak ada gambar dibuat", file=sys.stderr)
        return 0
    sources = []
    for source in configured:
        try:
            sources.append(prepare_source(source))
        except OSError as exc:
            # One unreadable key must not cost the other provider's pictures: drop this source
            # and keep going, and say so.
            print(
                f"kunci penyedia {source['provider']} tidak terbaca ({exc}); penyedia dilewati",
                file=sys.stderr,
            )
    if not sources:
        print("tidak ada penyedia gambar yang siap; tidak ada gambar dibuat", file=sys.stderr)
        return 0
    folder = args.video_dir
    scenes_path = folder / "scenes.json"
    if not scenes_path.is_file():
        print(f"tidak ada {scenes_path}", file=sys.stderr)
        return 1
    document = json.loads(scenes_path.read_text(encoding="utf-8"))
    manifest = folder / "assets" / "ASSET-MANIFEST.md"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    if not manifest.is_file() or "| AST-AI-" not in manifest.read_text(encoding="utf-8"):
        text = manifest.read_text(encoding="utf-8") if manifest.is_file() else "# Manifest aset\n\n"
        if "| Ref | File |" not in text:
            text = text.rstrip("\n") + "\n\n" + MANIFEST_HEADER
        manifest.write_text(text, encoding="utf-8")
    width, height = int(document.get("width", 1080)), int(document.get("height", 1920))
    refs: dict[str, str] = {}
    failed: list[str] = []
    scenes = document["scenes"]
    for index, scene in enumerate(scenes):
        if not wants_ai_picture(scene):
            continue
        scene_id = scene["id"]
        name = scene_id.lower()
        prompt = prompt_for(scene) + gi.STYLE
        errors: list[str] = []
        quota = False
        for source in sources:
            try:
                size = gi.choose_size(width, height, source["sizes"])
                raw = gi.request_image(
                    source["url"], source["model"], source["key"], prompt, width, height, size
                )
                data = gi.to_jpeg(raw, width, height)
                provenance = {
                    "model": source["model"],
                    "tanggal": gi.datetime.date.today().isoformat(),
                    "prompt": prompt,
                }
                if size:
                    provenance["size"] = size
                if source["provider"] != "primary":
                    provenance["provider"] = source["provider"]
                refs[scene_id] = gi.record(
                    manifest, name, data, args.factuality, scene_id, provenance
                )
                if source["provider"] == "primary":
                    gi.log_cost(os.environ.get("VE_IMAGE_COST_USD"), refs[scene_id])
                gi.log_provenance(data, source["model"], prompt, source["provider"])
                scene["assets"] = [refs[scene_id]]
                errors = []
                break
            except (OSError, KeyError, IndexError, ValueError) as exc:
                errors.append(f"{source['provider']}: {exc}")
                if "429" in str(exc) or "quota" in str(exc).lower():
                    quota = True
        if errors:
            print(f"{scene_id}: gambar tidak dibuat: " + "; ".join(errors), file=sys.stderr)
            failed.append(scene_id)
            if quota:
                skipped = [late["id"] for late in scenes[index + 1 :] if wants_ai_picture(late)]
                failed.extend(skipped)
                print(
                    "kuota atau batas laju router gambar habis; adegan tersisa tetap digambar dengan kode: "
                    + ", ".join(skipped),
                    file=sys.stderr,
                )
                break
    if refs:
        scenes_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        rewrite_storyboard(folder / "storyboard.json", refs)
    print(f"{len(refs)} gambar dibuat; gagal: {', '.join(failed) or '-'}")
    print(
        "adegan yang gagal tetap memakai gambar kode (entri compose di storyboard); "
        "sebutkan adegan itu dan alasannya di catatan QA, jangan gagalkan task."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
