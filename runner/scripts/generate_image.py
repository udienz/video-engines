#!/usr/bin/env python3
"""Buat satu gambar ilustrasi lewat penyedia kompatibel OpenAI dan catat di manifest aset.

Hanya ilustrasi konseptual, tidak pernah bukti (DEC-2026-12-10-001). Diatur lewat VE_IMAGE_URL
(mis. http://127.0.0.1:20129/v1 atau http://image-local:8080/v1), VE_IMAGE_MODEL, dan
VE_IMAGE_KEY_FILE. Panggilan ini berbayar atau memakai kuota, dan prompt dikirim ke penyedia model.
Di dalam task Studio, runner mengisi variabel itu dari klaim (pengaturan "Studio: Produksi" di
dashboard), dan model serta prompt tiap gambar dicatat di `.studio/image-provenance.jsonl` supaya
Studio menyimpannya pada opsi gambar.

Orientasi: `sizes_for` membaca `capabilities.sizes` dari `GET {url}/models` (penyedia lokal
mengumumkannya), dan `choose_size` memilih ukuran dengan rasio terdekat dari ukuran adegan, jadi
adegan portrait diminta portrait, bukan persegi yang lalu dipotong. Penyedia yang menolak `size`
(HTTP 400) dicoba ulang sekali tanpa `size`, seperti sebelumnya.

Penyedia kedua: VE_IMAGE_FALLBACK_URL/_MODEL/_KEY_FILE dipakai bila penyedia pertama gagal
(kebijakan lokal/lokal-awan diatur owner di dashboard).
"""

from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENV = ("VE_IMAGE_URL", "VE_IMAGE_MODEL", "VE_IMAGE_KEY_FILE")
FALLBACK_ENV = ("VE_IMAGE_FALLBACK_URL", "VE_IMAGE_FALLBACK_MODEL", "VE_IMAGE_FALLBACK_KEY_FILE")
RECOMMENDED_PER_MANIFEST = 8
RETRY_STATUS = (429, 503)
BLACK_LEVEL = 24  # brightest of 64x64 averaged pixels below this: nothing to see
RETRY_AFTER_CAP = 120
MAX_RETRIES = 3
STYLE = (
    " Clearly an illustration, flat editorial art style, not a photograph and not photorealistic. "
    "No text, no letters, no logo, no watermark, no real identifiable person."
)
# Proven provider sizes for the OpenAI image models, used when the provider does not advertise
# `capabilities.sizes`. A model not listed here is asked without `size`, as before.
DASHSCOPE_PATH = "/api/v1/services/aigc/multimodal-generation/generation"
KNOWN_SIZES: dict[str, tuple[tuple[int, int], ...]] = {
    "dall-e-3": ((1024, 1024), (1792, 1024), (1024, 1792)),
    "dall-e-2": ((256, 256), (512, 512), (1024, 1024)),
    "gpt-image-1": ((1024, 1024), (1536, 1024), (1024, 1536)),
    "gpt-image-1-mini": ((1024, 1024), (1536, 1024), (1024, 1536)),
}


class ImageError(ValueError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _base(url: str) -> str:
    base = url.rstrip("/")
    if base.endswith("/images/generations"):
        base = base[: -len("/images/generations")]
    return base


def _retry_after(error: urllib.error.HTTPError) -> int:
    """Seconds from ``Retry-After``, capped; a header the provider omits means 5 seconds."""
    raw = error.headers.get("Retry-After", "") if error.headers is not None else ""
    try:
        return max(1, min(int(str(raw).strip()), RETRY_AFTER_CAP))
    except (TypeError, ValueError):
        return 5


def _out_of_budget(error: urllib.error.HTTPError) -> bool:
    try:
        text = error.read(2000).decode("utf-8", "replace").lower()
    except (OSError, AttributeError):
        return False
    return "budget has been exceeded" in text or "insufficient balance" in text


def choose_size(width: int, height: int, sizes) -> str | None:
    """The advertised size closest in aspect ratio to ``width``x``height``, or None."""
    pairs = [(w, h) for w, h in sizes if w > 0 and h > 0]
    if not pairs:
        return None
    target = math.log(width / height)

    def distance(pair: tuple[int, int]) -> tuple[float, int]:
        # Ratio distance, then area distance, so a 9:16 scene prefers 512x896 over 576x1024 only
        # when both fit; equal ratios resolve to the size closest to the scene's pixel count.
        return (
            round(abs(math.log(pair[0] / pair[1]) - target), 3),
            abs(pair[0] * pair[1] - width * height),
        )

    return "%dx%d" % min(pairs, key=distance)


def sizes_for(url: str, model: str, key: str, timeout: int = 30) -> tuple[tuple[int, int], ...]:
    """Sizes the provider advertises for this model; the known cloud list when it advertises none."""
    try:
        request = urllib.request.Request(
            _base(url) + "/models", headers={"Authorization": f"Bearer {key}"}
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            document = json.load(response)
        for entry in document.get("data") or []:
            if entry.get("id") != model:
                continue
            advertised = ((entry.get("capabilities") or {}).get("sizes")) or []
            parsed = []
            for value in advertised:
                match = re.fullmatch(r"(\d{2,4})x(\d{2,4})", str(value))
                if match:
                    parsed.append((int(match.group(1)), int(match.group(2))))
            if parsed:
                return tuple(parsed)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    for name, sizes in KNOWN_SIZES.items():
        if model == name or model.endswith("/" + name) or model.startswith(name + ":"):
            return sizes
    return ()


def _is_dashscope(url: str) -> bool:
    """QwenCloud/DashScope compatible-mode has no ``/images/generations`` (it answers 404)."""
    parts = urllib.parse.urlsplit(_base(url))
    host = parts.hostname or ""
    return parts.path == "/compatible-mode/v1" and host.endswith(
        (".qwencloudapi.com", ".aliyuncs.com")
    )


def _picture(reply: dict) -> dict:
    """``{"b64_json"|"url": ...}`` from either reply shape."""
    if "data" in reply:
        return reply["data"][0]
    for part in reply["output"]["choices"][0]["message"]["content"]:
        if "image" in part:
            return {"url": part["image"]}
    return {}


def request_image(
    url: str,
    model: str,
    key: str,
    prompt: str,
    width: int,
    height: int,
    size: str | None = None,
    retries: int = MAX_RETRIES,
) -> bytes:
    """One generated image as bytes.

    ``size`` is omitted when the provider did not advertise one; a provider that rejects it anyway
    (HTTP 400) is asked again without it. 429 and 503 are transient: the wait is ``Retry-After``
    (capped) and the attempt repeats, so a 503 ``busy`` from a serialized local engine does not
    become a permanent HOLD for the task.
    """
    base = _base(url)
    if _is_dashscope(url):
        # The provider's own API: the picture comes back as a link, sizes are written W*H.
        endpoint = base.removesuffix("/compatible-mode/v1") + DASHSCOPE_PATH
        parameters: dict[str, object] = {"n": 1, "watermark": False, "size": f"{width}*{height}"}
        message = {"role": "user", "content": [{"text": prompt}]}
        payload: dict[str, object] = {"model": model, "input": {"messages": [message]}}
        payload["parameters"] = parameters
        options = parameters
    else:
        endpoint = base + "/images/generations"
        payload = {"model": model, "prompt": prompt, "n": 1, "response_format": "b64_json"}
        if size:
            payload["size"] = size
        options = payload
    attempt = 0
    while True:
        attempt += 1
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                image = _picture(json.load(response))
            break
        except urllib.error.HTTPError as error:
            if error.code == 400 and "size" in options:
                options.pop("size")
                attempt -= 1
                continue
            if error.code in RETRY_STATUS and attempt < retries:
                time.sleep(_retry_after(error) + random.uniform(0, 1))
                continue
            # Some providers report a spent budget with another status; it is a payment refusal.
            code = 402 if _out_of_budget(error) else error.code
            raise ImageError(f"penyedia gambar menjawab HTTP {code}", code) from None
    if image.get("b64_json"):
        return base64.b64decode(image["b64_json"])
    if not str(image.get("url", "")).startswith("https://"):
        raise ImageError("router tidak mengembalikan gambar")
    with urllib.request.urlopen(image["url"], timeout=120) as response:
        return response.read(32 * 1024 * 1024)


def is_black(data: bytes) -> bool:
    """Whether a picture is black all over: an image model can return one and call it done."""
    small = "scale=64:64:flags=area,format=gray"
    result = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-vf", small, "-frames:v", "1"]
        + ["-f", "rawvideo", "pipe:1"],
        input=data,
        capture_output=True,
    )
    return bool(result.stdout) and max(result.stdout) < BLACK_LEVEL


def to_jpeg(data: bytes, width: int, height: int) -> bytes:
    """Potong tengah ke ukuran adegan; JPEG kecil supaya layak masuk Git."""
    crop = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
    result = subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-vf",
            crop,
            "-frames:v",
            "1",
            "-q:v",
            "4",
            "-f",
            "mjpeg",
            "pipe:1",
        ],
        input=data,
        capture_output=True,
    )
    if result.returncode or not result.stdout:
        raise ImageError("ffmpeg tidak bisa membaca gambar")
    if is_black(result.stdout):
        raise ImageError("gambar yang dikembalikan hitam seluruhnya")
    return result.stdout


def record(
    manifest: Path, name: str, data: bytes, factuality: str, scene_id: str, provenance: dict
) -> str:
    ref = "AST-AI-" + name.upper()
    file = f"ai-{name.lower()}.jpg"
    (manifest.parent / file).write_bytes(data)
    (manifest.parent / f"ai-{name.lower()}.prompt.json").write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    row = (
        f"| {ref} | `{file}` | {len(data)} | `{hashlib.sha256(data).hexdigest()}` "
        f"| gambar buatan AI | {factuality} | {scene_id} |"
    )
    # A replaced picture for the same ref replaces its row, never adds a second one (VID-06).
    kept = [
        line for line in manifest.read_text(encoding="utf-8").splitlines()
        if not line.startswith(f"| {ref} |")
    ]
    manifest.write_text("\n".join([*kept, row]) + "\n", encoding="utf-8")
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


def log_provenance(data: bytes, model: str, prompt: str, provider: str = "primary") -> None:
    """Append the model and prompt of one image to ``.studio/image-provenance.jsonl``.

    ``studio_client.py collect`` sends these lines to Studio, which stores them on the asset with the
    same SHA-256 (also after the session copies the file into a candidates folder). Outside a Studio
    task there is no ``.studio`` folder and nothing is written.
    """
    folder = Path(".studio")
    if not folder.is_dir():
        return
    line = {
        "sha256": hashlib.sha256(data).hexdigest(),
        "model": model,
        "prompt": prompt,
        "provider": provider,
    }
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
    providers = [
        (label, *values)
        for label, names in (("primary", ENV), ("fallback", FALLBACK_ENV))
        if all(values := [os.environ.get(n, "") for n in names])
    ]
    try:
        if not providers:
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
        prompt = args.prompt + STYLE
        for index, (provider, url, model, key_file) in enumerate(providers):
            try:
                key = Path(key_file).expanduser().read_text().strip()
                size = choose_size(args.width, args.height, sizes_for(url, model, key))
                data = to_jpeg(
                    request_image(url, model, key, prompt, args.width, args.height, size),
                    args.width,
                    args.height,
                )
                break
            except (OSError, KeyError, IndexError, ValueError) as exc:
                if index == len(providers) - 1:
                    raise
                print(f"penyedia {provider} gagal ({exc}); mencoba cadangan", file=sys.stderr)
        provenance = {
            "model": model,
            "tanggal": datetime.date.today().isoformat(),
            "prompt": prompt,
        }
        if size:
            provenance["size"] = size
        ref = record(args.manifest, args.name, data, args.factuality, args.scene, provenance)
        log_cost(os.environ.get("VE_IMAGE_COST_USD"), ref)
        log_provenance(data, model, prompt, provider)
    except (OSError, KeyError, IndexError, ValueError) as exc:
        print(f"gambar tidak dibuat: {exc}", file=sys.stderr)
        return 1
    print(f"{ref} {args.manifest.parent / ('ai-' + args.name.lower() + '.jpg')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
