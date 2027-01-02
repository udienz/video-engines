#!/usr/bin/env python3
"""Isi gambar tiap adegan dengan ilustrasi AI dari router gambar Studio.

    python3 scripts/scene_images.py videos/<video_id>

Setiap adegan tanpa gambar, pada gaya apa pun, dibuatkan gambar; bentuk dari kode tidak dipakai.
Adegan yang menyebut `visual.library_picture` memakai gambar AI pustaka itu tanpa memanggil router.
Dipakai di dalam task Studio lain setelah `scenes.json` (dan `storyboard.json` bila ada) ditulis: setiap
adegan yang belum punya gambar dibuatkan satu gambar lewat `generate_image.py`, dicatat di
`assets/ASSET-MANIFEST.md`, lalu dirujuk di `assets` adegan itu, dan entri `compose`, `compose2`,
atau `scene_deck` adegan itu dibuang dari `storyboard.json` supaya gambarnya yang dipakai. Tanpa
`VE_IMAGE_URL`/`VE_IMAGE_MODEL`/`VE_IMAGE_KEY_FILE` skrip ini tidak melakukan apa-apa. Adegan yang
gambarnya gagal dibuat (kuota atau batas laju router) disebutkan di
keluaran skrip; skrip selalu selesai dengan status 0 supaya satu gambar yang gagal tidak menggagalkan
task.
"""

from __future__ import annotations

import argparse
import json
import os

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_image as gi  # noqa: E402
from full_3d import studio_style  # noqa: E402

PICTURE_KEYS = ("compose", "compose2", "scene_deck", "environment", "actors")
NO_SHAPES = (
    " No diagrams, no flat geometric shapes, no stick figures. No text, no letters, no logo, "
    "no watermark, no real identifiable person."
)
LOOKS = {
    "cartoon-2d": " Richly painted 2D illustration with detailed characters and backgrounds.",
}
# The provider refused the account, not this picture: no balance, or a key it does not accept.
PROVIDER_REFUSED = {401, 402, 403}
PARALLEL = 3  # pictures asked for at the same time
CINEMATIC = (
    " Cinematic 3D animated feature film still, volumetric light, soft shadows, detailed textures. "
    "An illustration, not a photograph."
)
MANIFEST_HEADER = (
    "| Ref | File | Bytes | SHA-256 | Kredit | Jenis | Adegan |\n|---|---|---|---|---|---|---|\n"
)


def credit(item: dict) -> str:
    """The line of ``publish.description`` that names a photo's maker and source."""
    who = item.get("attribution") or item.get("holder") or "pembuat tidak diketahui"
    return (
        f"Foto: {who} ({item.get('license') or 'lisensi tidak disebutkan'}), {item['source_url']}"
    )


def prompt_for(scene: dict) -> str:
    """The picture prompt of one scene: `visual.picture`, else what its photo was to show, its
    on-screen text or narration. A picture with on-screen text must make that claim visible."""
    visual = scene.get("visual")
    choice = visual if isinstance(visual, dict) else {}
    picture = choice.get("picture") or ", ".join(choice.get("search_terms") or [])
    screen_text = " ".join(str(scene.get("screen_text") or "").split())
    if choice.get("picture") and screen_text:
        claim = f"The picture must make this claim visible: {screen_text}."
        prefix = " ".join(str(picture).split())
        room = 600 - len(claim) - 1
        if room > 0 and prefix:
            return f"{prefix[:room].rstrip()} {claim}"
        return claim[:600]
    text = str(picture or scene.get("screen_text") or scene.get("narration") or "").strip()
    return " ".join(text.split())[:600] or scene["id"]


def wants_ai_picture(scene: dict) -> bool:
    """Whether this scene still needs an AI picture. No choice, or an unknown one, means yes.

    A ``vector`` scene gets its drawing from Studio when it is packaged.
    """
    visual = scene.get("visual")
    if scene.get("assets") or (isinstance(visual, dict) and visual.get("type") == "vector"):
        return False
    return True


def photo_looks(root: Path) -> dict[str, str]:
    """Why Studio refused a picture of this claim, by file name; empty without an answer."""
    try:
        data = json.loads((root / ".studio/photo-looks.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def photo_looks_sha(root: Path) -> dict[str, str]:
    """Which bytes of each refused picture Studio actually looked at (older reports have none)."""
    try:
        data = json.loads((root / ".studio/photo-looks-sha.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def from_library(
    scene: dict, offered: dict[str, dict], root: Path, size: tuple[int, int]
) -> dict | None:
    """The AI picture of the library this scene chose in `visual.library_picture`, or None with a reason.

    Only a file Studio sent with the task counts, unchanged and in the shape of the frame. A
    refusal written for other bytes no longer describes this file.
    """
    visual = scene.get("visual")
    name = visual.get("library_picture") if isinstance(visual, dict) else None
    if not name:
        return None
    item = offered.get(str(name))
    path = root / str(name)
    data = path.read_bytes() if path.is_file() else None
    digest = gi.hashlib.sha256(data).hexdigest() if data is not None else None
    refused = photo_looks(root).get(Path(str(name)).name)
    looked = photo_looks_sha(root).get(Path(str(name)).name)
    if refused and (looked is None or looked == digest):
        problem = f"ditolak saat dilihat: {refused}"
    elif item is None or data is None:
        problem = "tidak ada di input.library_illustrations"
    elif digest != item["sha256"]:
        problem = "isinya berubah"
    elif not 0.8 <= (item["width"] / item["height"]) / (size[0] / size[1]) <= 1.25:
        problem = "bentuknya tidak cocok dengan bingkai video"
    else:
        return {**item, "path": path}
    print(f"{scene['id']}: {name} tidak dipakai: {problem}", file=sys.stderr)
    return None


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


def kept_picture(root: Path, name: str, prompt: str) -> tuple[bytes, dict] | None:
    """The picture an earlier, failed attempt made from this very prompt, or None."""
    folder = root / ".studio" / "kept-pictures"
    try:
        provenance = json.loads((folder / f"ai-{name}.prompt.json").read_text(encoding="utf-8"))
        data = (folder / f"ai-{name}.jpg").read_bytes()
    except (OSError, ValueError):
        return None
    if not isinstance(provenance, dict) or provenance.get("prompt") != prompt:
        return None
    return None if not data.startswith(b"\xff\xd8") or gi.is_black(data) else (data, provenance)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("video_dir", type=Path, help="videos/<video_id>")
    parser.add_argument("--factuality", choices=("konseptual", "ilustratif"), default="ilustratif")
    parser.add_argument("--failures", type=Path, help="write why each scene got no picture here")
    args = parser.parse_args(argv)
    root = args.video_dir.resolve().parent.parent
    task_path = root / ".studio/task.json"
    task = json.loads(task_path.read_text()) if task_path.is_file() else {}
    look = LOOKS.get(studio_style(task) if task else "auto", CINEMATIC) + NO_SHAPES
    offered = {
        item["file"]: item for item in (task.get("input") or {}).get("library_illustrations") or []
    }
    configured = image_sources(os.environ)
    if not configured and not offered:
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
    if not sources and not offered:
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

    def save() -> None:  # after every picture, so a run that is stopped keeps the ones it has
        scenes_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    failed: list[str] = []
    reasons: dict[str, str] = {}
    refused: dict[str, str] = {}  # providers not asked again in this run
    scenes = document["scenes"]
    for scene in scenes:  # a picture that exists costs nothing, so it goes before any new one
        if not wants_ai_picture(scene):
            continue
        kept = from_library(scene, offered, root, (width, height))
        if kept is None:
            continue
        offered.pop(kept["file"])  # one scene per picture
        data = kept["path"].read_bytes()
        provenance = {"model": kept["model"], "prompt": kept["shows"], "library": kept["file"]}
        refs[scene["id"]] = gi.record(
            manifest, scene["id"].lower(), data, args.factuality, scene["id"], provenance
        )
        gi.log_provenance(data, kept["model"], kept["shows"], "library")
        scene["assets"] = [refs[scene["id"]]]
    reused = len(refs)
    todo = []
    for scene in scenes if sources else []:
        if not wants_ai_picture(scene):
            continue
        prompt = prompt_for(scene) + look
        if made := kept_picture(root, scene["id"].lower(), prompt):
            data, provenance = made
            refs[scene["id"]] = gi.record(
                manifest, scene["id"].lower(), data, args.factuality, scene["id"], provenance
            )
            gi.log_provenance(data, str(provenance.get("model")), prompt, "kept")
            scene["assets"] = [refs[scene["id"]]]
            save()
        else:
            todo.append((scene, prompt))
    spent = threading.Event()  # a quota or rate limit: no new picture is asked for

    def ask(prompt: str) -> tuple[bytes, dict[str, str]] | list[str] | None:
        """The picture, the reasons there is none, or None when nobody was asked any more."""
        if spent.is_set():
            return None
        errors = [f"{provider}: {why}" for provider, why in list(refused.items())]
        for source in sources:
            if source["provider"] in refused:
                continue
            try:
                size = gi.choose_size(width, height, source["sizes"])
                raw = gi.request_image(
                    source["url"], source["model"], source["key"], prompt, width, height, size
                )
                provenance = {
                    "model": source["model"],
                    "tanggal": gi.datetime.date.today().isoformat(),
                    "prompt": prompt,
                }
                if size:
                    provenance["size"] = size
                if source["provider"] != "primary":
                    provenance["provider"] = source["provider"]
                return gi.to_jpeg(raw, width, height), provenance
            except (OSError, KeyError, IndexError, ValueError) as exc:
                errors.append(f"{source['provider']}: {exc}")
                if getattr(exc, "status", None) in PROVIDER_REFUSED:
                    refused[source["provider"]] = str(exc)
                if "429" in str(exc) or "quota" in str(exc).lower():
                    spent.set()
        return errors

    skipped: list[str] = []

    def keep(
        scene: dict, prompt: str, answer: tuple[bytes, dict[str, str]] | list[str] | None
    ) -> None:
        scene_id = scene["id"]
        if answer is None:
            skipped.append(scene_id)
            failed.append(scene_id)
            reasons[scene_id] = "image provider quota or rate limit reached"
        elif isinstance(answer, list):
            print(f"{scene_id}: gambar tidak dibuat: " + "; ".join(answer), file=sys.stderr)
            failed.append(scene_id)
            reasons[scene_id] = "; ".join(answer)[:300]
        else:
            data, provenance = answer
            provider = provenance.get("provider", "primary")
            refs[scene_id] = gi.record(
                manifest, scene_id.lower(), data, args.factuality, scene_id, provenance
            )
            if provider == "primary":
                gi.log_cost(os.environ.get("VE_IMAGE_COST_USD"), refs[scene_id])
            gi.log_provenance(data, provenance["model"], prompt, provider)
            scene["assets"] = [refs[scene_id]]
            save()

    # The first picture runs alone: a provider that refuses is then asked once, not once per worker.
    for scene, prompt in todo[:1]:
        keep(scene, prompt, ask(prompt))
    with ThreadPoolExecutor(PARALLEL) as pool:
        asked = {pool.submit(ask, prompt): (scene, prompt) for scene, prompt in todo[1:]}
        for done in as_completed(asked):  # files are written here only, one at a time
            keep(*asked[done], done.result())
    if skipped:
        print(
            "kuota atau batas laju router gambar habis; adegan tersisa belum bergambar: "
            + ", ".join(skipped),
            file=sys.stderr,
        )
    if refs:
        save()
        rewrite_storyboard(folder / "storyboard.json", refs)
    if args.failures:
        args.failures.write_text(json.dumps(reasons, ensure_ascii=False) + "\n", encoding="utf-8")
    if reused:
        print(f"{reused} gambar AI dari pustaka dipakai lagi, tanpa membuat gambar baru")
    print(f"{len(refs) - reused} gambar dibuat; gagal: {', '.join(failed) or '-'}")
    print(
        "saat dikemas, adegan yang gagal memakai model 3D-nya, atau gambar adegan lain yang membahas "
        "hal yang sama; sebutkan adegan itu dan alasannya di catatan QA, jangan gagalkan task."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
