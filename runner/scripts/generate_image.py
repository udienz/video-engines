#!/usr/bin/env python3
"""Buat satu gambar ilustrasi lewat router kompatibel OpenAI dan catat di manifest aset.

Hanya ilustrasi konseptual, tidak pernah bukti (DEC-2026-12-10-001). Diatur lewat VE_IMAGE_URL
(mis. http://127.0.0.1:20128/v1), VE_IMAGE_MODEL, dan VE_IMAGE_KEY_FILE. Panggilan ini berbayar atau
memakai kuota, dan prompt dikirim ke penyedia model. Di dalam task Studio, runner mengisi variabel itu
dari klaim (pengaturan "Studio: Produksi" di dashboard), dan model serta prompt tiap gambar dicatat di
`.studio/image-provenance.jsonl` supaya Studio menyimpannya pada opsi gambar.
"""

from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ENV = ("VE_IMAGE_URL", "VE_IMAGE_MODEL", "VE_IMAGE_KEY_FILE")
RECOMMENDED_PER_MANIFEST = 8
STYLE = (
    " Clearly an illustration, flat editorial art style, not a photograph and not photorealistic. "
    "No text, no letters, no logo, no watermark, no real identifiable person."
)


class ImageError(ValueError):
    pass


def request_image(url: str, model: str, key: str, prompt: str, width: int, height: int) -> bytes:
    # Some providers reject an explicit size/aspect_ratio for this model (HTTP 400: width/height
    # not allowed); to_jpeg() already scales and crops to the scene's exact size afterward, so the
    # request omits them and lets the provider pick its own default resolution.
    payload = {"model": model, "prompt": prompt, "n": 1, "response_format": "b64_json"}
    base = url.rstrip("/")
    if base.endswith("/images/generations"):
        base = base[: -len("/images/generations")]
    request = urllib.request.Request(
        base + "/images/generations", data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=300) as response:
        image = json.load(response)["data"][0]
    if image.get("b64_json"):
        return base64.b64decode(image["b64_json"])
    if not str(image.get("url", "")).startswith("https://"):
        raise ImageError("router tidak mengembalikan gambar")
    with urllib.request.urlopen(image["url"], timeout=120) as response:
        return response.read(32 * 1024 * 1024)


def to_jpeg(data: bytes, width: int, height: int) -> bytes:
    """Potong tengah ke ukuran adegan; JPEG kecil supaya layak masuk Git."""
    crop = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
    result = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-vf", crop, "-frames:v", "1",
         "-q:v", "4", "-f", "mjpeg", "pipe:1"], input=data, capture_output=True)
    if result.returncode or not result.stdout:
        raise ImageError("ffmpeg tidak bisa membaca gambar")
    return result.stdout


def record(manifest: Path, name: str, data: bytes, factuality: str, scene_id: str, provenance: dict) -> str:
    ref = "AST-AI-" + name.upper()
    file = f"ai-{name.lower()}.jpg"
    (manifest.parent / file).write_bytes(data)
    (manifest.parent / f"ai-{name.lower()}.prompt.json").write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    row = (f"| {ref} | `{file}` | {len(data)} | `{hashlib.sha256(data).hexdigest()}` "
           f"| gambar buatan AI | {factuality} | {scene_id} |\n")
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(text.rstrip("\n") + "\n" + row, encoding="utf-8")
    return ref


def log_cost(per_image: str | None, ref: str) -> None:
    """Append the price of one image to ``.studio/image-costs.jsonl`` for the Studio cost ledger.

    ``VE_IMAGE_COST_USD`` is the owner's price per image; the router reports none. Outside a Studio
    task there is no ``.studio`` folder and nothing is written.
    """
    folder = Path(".studio")
    try:
        usd = float(per_image) if per_image else None
    except ValueError:
        usd = None
    if usd is None or usd < 0 or not folder.is_dir():
        return
    with (folder / "image-costs.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"asset": ref, "usd": usd}) + "\n")


def log_provenance(data: bytes, model: str, prompt: str) -> None:
    """Append the model and prompt of one image to ``.studio/image-provenance.jsonl``.

    ``studio_client.py collect`` sends these lines to Studio, which stores them on the asset with the
    same SHA-256 (also after the session copies the file into a candidates folder). Outside a Studio
    task there is no ``.studio`` folder and nothing is written.
    """
    folder = Path(".studio")
    if not folder.is_dir():
        return
    line = {"sha256": hashlib.sha256(data).hexdigest(), "model": model, "prompt": prompt}
    with (folder / "image-provenance.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(line, ensure_ascii=False) + "\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--manifest", type=Path, required=True, help="ASSET-MANIFEST.md paket ini")
    parser.add_argument("--name", required=True, help="huruf, angka, dan '-'")
    parser.add_argument("--scene", required=True)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--width", type=int, default=1080)
    parser.add_argument("--height", type=int, default=1920)
    parser.add_argument("--factuality", choices=("konseptual", "ilustratif"), default="ilustratif")
    args = parser.parse_args(argv)
    url, model, key_file = (os.environ.get(n) for n in ENV)
    try:
        if not (url and model and key_file):
            raise ImageError(", ".join(ENV) + " belum diisi; pakai diagram buatan kode")
        if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", args.name):
            raise ImageError("--name hanya huruf, angka, dan '-'")
        text = args.manifest.read_text(encoding="utf-8")
        if f"| AST-AI-{args.name.upper()} |" in text:
            raise ImageError(f"AST-AI-{args.name.upper()} sudah ada; pakai nama lain")
        ai_image_count = text.count("| AST-AI-")
        if ai_image_count >= RECOMMENDED_PER_MANIFEST:
            print(
                f"peringatan: anggaran rekomendasi {RECOMMENDED_PER_MANIFEST} gambar AI per manifest "
                f"sudah tercapai ({ai_image_count} tercatat); tetap melanjutkan",
                file=sys.stderr,
            )
        key = Path(key_file).expanduser().read_text().strip()
        prompt = args.prompt + STYLE
        data = to_jpeg(request_image(url, model, key, prompt, args.width, args.height), args.width, args.height)
        provenance = {"model": model, "tanggal": datetime.date.today().isoformat(), "prompt": prompt}
        ref = record(args.manifest, args.name, data, args.factuality, args.scene, provenance)
        log_cost(os.environ.get("VE_IMAGE_COST_USD"), ref)
        log_provenance(data, model, prompt)
    except (OSError, KeyError, IndexError, ValueError) as exc:
        print(f"gambar tidak dibuat: {exc}", file=sys.stderr)
        return 1
    print(f"{ref} {args.manifest.parent / ('ai-' + args.name.lower() + '.jpg')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
