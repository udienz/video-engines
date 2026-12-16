"""Background music for one Video: `videos/<id>/music.json` and the audio file it names.

The file is small and lives in Git; the audio is a binary and does not (the same rule as engine
clips): it sits in the `--media-dir` folder next to the clips, and `music.json` names it with its
SHA-256 so the Video cannot silently use another track. A Video that has the file gets a version 4
render bundle with a `music` object; a Video without it builds exactly as before.

The platform ships no music. The track and its license come from the owner, and a track without a
license id is refused, because the bundle must say why the track may be used. The limits mirror the
engine (`workers/render/src/ve_worker_render/music.py` in `udienz/video-engines`).

music.json:
    {"file": "theme.mp3", "sha256": "<64 hex>",
     "license": {"id": "CC0-1.0", "holder": "...", "source_url": "https://...", "attribution": "..."},
     "gain_db": -20, "duck": true}
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

MAX_BYTES = 20 * 1024 * 1024
SUFFIXES = (".mp3", ".wav", ".ogg", ".m4a")
GAIN_RANGE = (-40.0, -6.0)
DEFAULT_GAIN = -20.0
MAX_FIELD = 300
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
SHA256 = re.compile(r"[0-9a-f]{64}")


class MusicError(ValueError):
    pass


def _text(value, name, *, required=False):
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_FIELD:
        raise MusicError(f"music.json: {name} harus teks 1 sampai {MAX_FIELD} karakter")
    return value


def parse(raw: object) -> dict:
    """Validate music.json; return the fields the bundle keeps (the file name stays separate)."""
    if not isinstance(raw, dict):
        raise MusicError("music.json: harus berupa objek")
    name = raw.get("file")
    if not isinstance(name, str) or not NAME.fullmatch(name) or Path(name).suffix.lower() not in SUFFIXES:
        raise MusicError(f"music.json: file harus nama berkas {', '.join(SUFFIXES)} tanpa folder")
    digest = raw.get("sha256")
    if not isinstance(digest, str) or not SHA256.fullmatch(digest):
        raise MusicError("music.json: sha256 harus 64 digit heksadesimal huruf kecil")
    license_ = raw.get("license")
    if not isinstance(license_, dict):
        raise MusicError("music.json: license wajib: bundel harus bisa menyebut alasan trek ini boleh dipakai")
    keep = {
        "id": _text(license_.get("id"), "license.id", required=True),
        "holder": _text(license_.get("holder"), "license.holder"),
        "attribution": _text(license_.get("attribution"), "license.attribution"),
        "source_url": _text(license_.get("source_url"), "license.source_url"),
    }
    if keep["source_url"] is not None and not keep["source_url"].startswith("https://"):
        raise MusicError("music.json: license.source_url harus alamat https")
    gain = raw.get("gain_db", DEFAULT_GAIN)
    if isinstance(gain, bool) or not isinstance(gain, (int, float)) or not GAIN_RANGE[0] <= gain <= GAIN_RANGE[1]:
        raise MusicError(f"music.json: gain_db harus angka {GAIN_RANGE[0]} sampai {GAIN_RANGE[1]}")
    duck = raw.get("duck", True)
    if not isinstance(duck, bool):
        raise MusicError("music.json: duck harus true atau false")
    return {
        "name": name,
        "sha256": digest,
        "gain_db": float(gain),
        "duck": duck,
        "license": {k: v for k, v in keep.items() if v is not None},
    }


def load(video_dir: Path | None, media_dir: Path | None) -> tuple[dict, str, bytes] | None:
    """(bundle `music` object, path in the zip, file bytes), or None when the Video has no music.json."""
    if video_dir is None or not (video_dir / "music.json").is_file():
        return None
    try:
        raw = json.loads((video_dir / "music.json").read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise MusicError(f"music.json: bukan JSON: {exc}") from None
    if raw == {}:
        return None  # Studio writes {} when the owner removes the music
    meta = parse(raw)
    if media_dir is None:
        raise MusicError("music.json ada, tetapi tidak ada --media-dir: trek musik tidak ikut Git")
    path = media_dir / meta["name"]
    if not path.is_file():
        raise MusicError(f"trek {meta['name']} tidak ada di folder media")
    if path.stat().st_size > MAX_BYTES:
        raise MusicError(f"trek {meta['name']} lebih besar dari {MAX_BYTES} byte")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != meta["sha256"]:
        raise MusicError(f"trek {meta['name']}: isi tidak cocok dengan sha256 di music.json")
    inside = f"audio/music{path.suffix.lower()}"
    obj = {"file": inside, "gain_db": meta["gain_db"], "duck": meta["duck"], "license": meta["license"]}
    return obj, inside, data
