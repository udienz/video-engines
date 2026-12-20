#!/usr/bin/env python3
"""Isi gambar tiap adegan dengan ilustrasi AI dari router gambar Studio.

    python3 scripts/scene_images.py videos/<video_id>

Dipakai di dalam task Studio setelah `scenes.json` (dan `storyboard.json` bila ada) ditulis: setiap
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
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_image as gi  # noqa: E402

PICTURE_KEYS = ("compose", "compose2", "scene_deck", "environment", "actors")
MANIFEST_HEADER = (
    "| Ref | File | Bytes | SHA-256 | Kredit | Jenis | Adegan |\n"
    "|---|---|---|---|---|---|---|\n"
)


def prompt_for(scene: dict) -> str:
    """The picture prompt of one scene: its on-screen text, else its narration."""
    text = (scene.get("screen_text") or scene.get("narration") or "").strip()
    return " ".join(text.split())[:600] or scene["id"]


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("video_dir", type=Path, help="videos/<video_id>")
    parser.add_argument("--factuality", choices=("konseptual", "ilustratif"), default="ilustratif")
    args = parser.parse_args(argv)
    url, model, key_file = (os.environ.get(name) for name in gi.ENV)
    if not (url and model and key_file):
        print("router gambar belum dikonfigurasi; tidak ada gambar dibuat", file=sys.stderr)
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
    key = Path(key_file).expanduser().read_text().strip()
    width, height = int(document.get("width", 1080)), int(document.get("height", 1920))
    refs: dict[str, str] = {}
    failed: list[str] = []
    scenes = document["scenes"]
    for index, scene in enumerate(scenes):
        if scene.get("assets"):
            continue
        scene_id = scene["id"]
        name = scene_id.lower()
        try:
            prompt = prompt_for(scene) + gi.STYLE
            raw = gi.request_image(url, model, key, prompt, width, height)
            data = gi.to_jpeg(raw, width, height)
            provenance = {
                "model": model,
                "tanggal": gi.datetime.date.today().isoformat(),
                "prompt": prompt,
            }
            refs[scene_id] = gi.record(manifest, name, data, args.factuality, scene_id, provenance)
            gi.log_cost(os.environ.get("VE_IMAGE_COST_USD"), refs[scene_id])
            gi.log_provenance(data, model, prompt)
            scene["assets"] = [refs[scene_id]]
        except (OSError, KeyError, IndexError, ValueError) as exc:
            print(f"{scene_id}: gambar tidak dibuat: {exc}", file=sys.stderr)
            failed.append(scene_id)
            if "429" in str(exc) or "quota" in str(exc).lower():
                skipped = [late["id"] for late in scenes[index + 1 :] if not late.get("assets")]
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
