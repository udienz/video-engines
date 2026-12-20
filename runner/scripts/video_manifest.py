#!/usr/bin/env python3
"""Family, Video, dan Series: manifest, validasi, resolver path, dan pembuat scaffold.

Model dan aturannya: docs/video-layout.md. Layout lama (`production-handoffs/PH-*.md` dan
`deliverables/`) tetap terbaca; layout baru ada di `videos/<video_id>/` dan `families/<slug>/`.

    python3 scripts/video_manifest.py validate
    python3 scripts/video_manifest.py new-series --series SER-X-001 --title "…" --topic TOP-X-001
    python3 scripts/video_manifest.py new-family --title "…" --topic TOP-X-001 [--series SER-X-001 --episode 1] [--slug s]
    python3 scripts/video_manifest.py new-video --family <slug> --language id-ID [--format short] [--edition std]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import yaml  # type: ignore[import-untyped]

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"
VIDEO_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*_[a-z]{2,3}_(short|long)_[a-z0-9]{1,8}$")
SLUG_MAX = 40
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
# Direktori kontrak; Git tidak menyimpan direktori kosong, jadi scaffold mengisinya dengan .gitkeep.
FAMILY_DIRS = ("research", "references", "assets")
VIDEO_DIRS = ("assets", "metadata", "handoffs/reviews", "handoffs/intake")


class LayoutError(ValueError):
    pass


# --- dasar -------------------------------------------------------------------------------------


def front_matter(path: Path) -> dict:
    parts = path.read_text(encoding="utf-8").split("---", 2)
    if len(parts) < 3:
        raise LayoutError(f"{path}: tidak ada front matter")
    return yaml.safe_load(parts[1]) or {}


def primary(language: str) -> str:
    return language.split("-")[0]


def new_ulid(now_ms: int | None = None, randomness: bytes | None = None) -> str:
    """ULID: 48 bit waktu milidetik dan 80 bit acak, Crockford base32, 26 huruf."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    value = (now_ms << 80) | int.from_bytes(randomness or os.urandom(10), "big")
    return "".join(CROCKFORD[(value >> (5 * i)) & 31] for i in reversed(range(26)))


def slugify(title: str, limit: int = SLUG_MAX) -> str:
    """Usulan slug dari judul: huruf kecil ASCII dan angka, kata dipisah '-', dipotong di batas kata."""
    ascii_text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", ascii_text.lower())
    slug = ""
    for word in words:
        candidate = f"{slug}-{word}" if slug else word
        if len(candidate) > limit:
            break
        slug = candidate
    return slug or words[0][:limit] if words else ""


def video_id(slug: str, language: str, form: str, edition: str) -> str:
    return f"{slug}_{primary(language)}_{form}_{edition}"


# --- membaca manifest --------------------------------------------------------------------------


@dataclass
class Manifests:
    families: list[tuple[Path, dict]]
    videos: list[tuple[Path, dict]]
    series: list[tuple[Path, dict]]


def load(root: Path) -> Manifests:
    return Manifests(
        families=[(p, front_matter(p)) for p in sorted(root.glob("families/*/FAMILY.md"))],
        videos=[(p, front_matter(p)) for p in sorted(root.glob("videos/*/VIDEO.md"))],
        series=[(p, front_matter(p)) for p in sorted(root.glob("series/SER-*.md"))],
    )


def _schema_errors(path: Path, data: dict, schema: str) -> list[str]:
    import jsonschema  # type: ignore[import-untyped]  # hanya validasi yang butuh; resolver tetap jalan tanpa paket ini

    validator = jsonschema.Draft202012Validator(json.loads((SCHEMAS / schema).read_text()))
    return [
        f"{path}: {'.'.join(str(p) for p in e.absolute_path) or '(root)'}: {e.message}"
        for e in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    ]


def _missing_dirs(base: Path, dirs: tuple[str, ...]) -> list[str]:
    return [f"{base / d}: direktori wajib tidak ada" for d in dirs if not (base / d).is_dir()]


def validate(root: Path) -> list[str]:
    """Semua pelanggaran aturan manifest, kosong bila valid."""
    found = load(root)
    errors: list[str] = []
    seen: dict[tuple, Path] = {}

    def unique(key: tuple, path: Path, what: str) -> None:
        if key in seen:
            errors.append(f"{path}: {what} sudah dipakai {seen[key]}")
        else:
            seen[key] = path

    series_ids = set()
    for path, data in found.series:
        errors += _schema_errors(path, data, "series.schema.json")
        if path.stem != data.get("series_id"):
            errors.append(f"{path}: nama berkas harus {data.get('series_id')}.md")
        unique(("series", data.get("series_id")), path, "series_id")
        series_ids.add(data.get("series_id"))

    families: dict[str, dict] = {}
    for path, data in found.families:
        errors += _schema_errors(path, data, "family.schema.json")
        if path.parent.name != data.get("family_slug"):
            errors.append(f"{path}: direktori harus families/{data.get('family_slug')}/")
        unique(("family_id", data.get("family_id")), path, "family_id")
        unique(("family_slug", data.get("family_slug")), path, "family_slug")
        if data.get("series_id") is not None:
            if data["series_id"] not in series_ids:
                errors.append(f"{path}: series {data['series_id']} tidak ada di series/")
            unique(("episode", data["series_id"], data.get("episode_number")), path, "nomor episode")
        if data.get("topic_id") and not list(root.glob(f"topics/{data['topic_id']}-*.md")):
            errors.append(f"{path}: Topic {data['topic_id']} tidak ada di topics/")
        errors += _missing_dirs(path.parent, FAMILY_DIRS)
        if isinstance(data.get("family_id"), str):
            families[data["family_id"]] = data

    for path, data in found.videos:
        errors += _schema_errors(path, data, "video.schema.json")
        if path.parent.name != data.get("video_id"):
            errors.append(f"{path}: direktori harus videos/{data.get('video_id')}/")
        unique(("video_id", data.get("video_id")), path, "video_id")
        family_id = data.get("family_id")
        family = families.get(family_id) if isinstance(family_id, str) else None
        if family is None:
            errors.append(f"{path}: Family {data.get('family_id')} tidak ada di families/")
        elif all(isinstance(data.get(k), str) for k in ("language", "format", "edition")):
            expected = video_id(family.get("family_slug", ""), data["language"], data["format"], data["edition"])
            if data.get("video_id") != expected:
                errors.append(f"{path}: video_id harus {expected} (family_slug, bahasa, format, edition)")
            key = ("variant", data["family_id"], primary(data["language"]), data["format"], data["edition"])
            unique(key, path, "kombinasi Family, bahasa, format, dan edition")
        audio = data.get("audio_language")
        if isinstance(audio, str) and isinstance(data.get("language"), str):
            if primary(audio) != primary(data["language"]):
                errors.append(f"{path}: audio_language harus sebahasa dengan language")
        for alias in data.get("aliases") or []:
            unique(("alias", alias), path, f"alias {alias}")
        errors += _missing_dirs(path.parent, VIDEO_DIRS)
    return errors


# --- resolver path -----------------------------------------------------------------------------


@dataclass
class Layout:
    """Di mana berkas satu handoff berada, untuk layout lama maupun baru."""

    id: str  # ID handoff lama (PH-…) atau video_id; juga package_id yang dikirim
    handoff: Path
    scenes: Path
    reviews: Path
    intake: Path
    video_dir: Path | None = None  # hanya layout baru
    aliases: tuple[str, ...] = ()  # ID lama yang menamai Video ini; tanda terima lama memakainya
    scene_count: int = 1  # berkas adegan yang cocok; hanya layout lama bisa 0 atau lebih dari 1

    @property
    def ids(self) -> list[str]:
        """Semua ID yang dikenal engine untuk handoff ini: ID sekarang lalu ID lama."""
        return [self.id, *self.aliases]

    @property
    def video(self) -> dict | None:
        return front_matter(self.video_dir / "VIDEO.md") if self.video_dir else None

    def deliverable(self, deliverable_id: str | None = None) -> Path:
        if self.video_dir:
            return self.video_dir / "deliverable.md"
        matches = sorted((self.handoff.parents[1] / "deliverables").glob(f"{deliverable_id}-*.md"))
        if len(matches) != 1:
            raise LayoutError(f"{self.id}: butuh tepat satu deliverables/{deliverable_id}-*.md")
        return matches[0]

    def review(self, revision: str) -> Path:
        return self.reviews / f"{self.id}-r{revision}.md"


def _legacy(root: Path, handoff_id: str) -> Layout:
    scenes = [
        p
        for p in sorted((root / "deliverables").glob("*.scenes.json"))
        if json.loads(p.read_text())["handoff_id"] == handoff_id
    ]
    base = root / "production-handoffs"
    # Tanpa atau dengan lebih dari satu berkas adegan, Layout tetap ada: audit melaporkannya,
    # dan pembaca adegan (build_bundle.handoff) menolaknya.
    where = scenes[0] if len(scenes) == 1 else root / "deliverables" / f"{handoff_id}.scenes.json"
    return Layout(
        handoff_id, base / f"{handoff_id}.md", where, base / "reviews", base / "intake",
        scene_count=len(scenes),
    )


def _new(root: Path, vid: str) -> Layout:
    base = root / "videos" / vid
    if not (base / "VIDEO.md").is_file():
        raise LayoutError(f"{vid}: tidak ada videos/{vid}/VIDEO.md")
    aliases = tuple(front_matter(base / "VIDEO.md").get("aliases") or ())
    return Layout(
        vid, base / "handoff.md", base / "scenes.json", base / "handoffs" / "reviews",
        base / "handoffs" / "intake", base, aliases,
    )


def resolve(root: Path, handoff_id: str) -> Layout:
    """Layout untuk ID handoff lama atau video_id. ID lama yang sudah dipindah dicari lewat alias."""
    if VIDEO_ID.match(handoff_id):
        return _new(root, handoff_id)
    if (root / "production-handoffs" / f"{handoff_id}.md").is_file():
        return _legacy(root, handoff_id)
    for path in sorted(root.glob("videos/*/VIDEO.md")):
        if handoff_id in (front_matter(path).get("aliases") or []):
            return _new(root, path.parent.name)
    raise LayoutError(f"{handoff_id}: tidak ada di production-handoffs/ maupun alias videos/")


def family_of(root: Path, video: dict) -> dict:
    for path in sorted(root.glob("families/*/FAMILY.md")):
        data = front_matter(path)
        if data.get("family_id") == video.get("family_id"):
            return data
    raise LayoutError(f"{video.get('video_id')}: Family {video.get('family_id')} tidak ada")


def handoff_ids(root: Path) -> list[str]:
    """Semua handoff yang punya berkas adegan: ID lama dulu, lalu video_id."""
    legacy = sorted(json.loads(p.read_text())["handoff_id"] for p in (root / "deliverables").glob("*.scenes.json"))
    new = sorted(p.parent.name for p in root.glob("videos/*/scenes.json"))
    return legacy + new


def intake_dirs(root: Path) -> list[Path]:
    return [root / "production-handoffs" / "intake", *sorted(root.glob("videos/*/handoffs/intake"))]


# --- scaffold ----------------------------------------------------------------------------------


def _write(path: Path, data: dict, body: str) -> None:
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    path.write_text(f"---\n{text}---\n\n{body}\n", encoding="utf-8")


def _dirs(base: Path, dirs: tuple[str, ...]) -> None:
    for name in dirs:
        (base / name).mkdir(parents=True, exist_ok=True)
        (base / name / ".gitkeep").touch()


def new_series(root: Path, series_id: str, title: str, topic_id: str) -> Path:
    path = root / "series" / f"{series_id}.md"
    if path.exists():
        raise LayoutError(f"{path} sudah ada")
    path.parent.mkdir(exist_ok=True)
    _write(path, {"series_id": series_id, "title": title, "topic_id": topic_id}, f"# {series_id}: {title}")
    return path


def new_family(
    root: Path, title: str, topic_id: str, *, slug: str | None = None,
    series_id: str | None = None, episode: int | None = None,
) -> Path:
    slug = slug or slugify(title)
    base = root / "families" / slug
    if base.exists():
        raise LayoutError(f"{base} sudah ada")
    if series_id is not None:
        # Diperiksa sebelum menulis, supaya penolakan tidak meninggalkan berkas.
        if not (root / "series" / f"{series_id}.md").is_file():
            raise LayoutError(f"series {series_id} tidak ada di series/")
        for path in sorted(root.glob("families/*/FAMILY.md")):
            other = front_matter(path)
            if (other.get("series_id"), other.get("episode_number")) == (series_id, episode):
                raise LayoutError(f"{series_id} episode {episode} sudah dipakai {path}")
    data: dict = {"family_id": f"fam_{new_ulid()}", "family_slug": slug, "title": title, "topic_id": topic_id}
    if series_id is not None:
        data.update(series_id=series_id, episode_number=episode)
    base.mkdir(parents=True)
    _dirs(base, FAMILY_DIRS)
    _write(base / "FAMILY.md", data, f"# {title}\n\nSlug masih boleh diubah sampai Video pertama di-handoff.")
    return base / "FAMILY.md"


def new_video(root: Path, family_slug: str, language: str, form: str = "short", edition: str = "std") -> Path:
    family = front_matter(root / "families" / family_slug / "FAMILY.md")
    vid = video_id(family_slug, language, form, edition)
    base = root / "videos" / vid
    if base.exists():
        raise LayoutError(f"{base} sudah ada")
    base.mkdir(parents=True)
    _dirs(base, VIDEO_DIRS)
    data = {
        "video_id": vid,
        "family_id": family["family_id"],
        "language": language,
        "format": form,
        "edition": edition,
        "video_revision": 1,
        "status": "DRAFT",
    }
    _write(base / "VIDEO.md", data, f"# {vid}")
    return base / "VIDEO.md"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate", help="periksa semua manifest")
    s = sub.add_parser("new-series")
    s.add_argument("--series", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--topic", required=True)
    f = sub.add_parser("new-family")
    f.add_argument("--title", required=True)
    f.add_argument("--topic", required=True)
    f.add_argument("--slug")
    f.add_argument("--series")
    f.add_argument("--episode", type=int)
    v = sub.add_parser("new-video")
    v.add_argument("--family", required=True, help="family_slug")
    v.add_argument("--language", required=True, help="BCP 47, misalnya id-ID")
    v.add_argument("--format", default="short", choices=("short", "long"))
    v.add_argument("--edition", default="std")
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            errors = validate(args.root)
            for error in errors:
                print(error, file=sys.stderr)
            print(f"manifest: {len(errors)} galat")
            return 1 if errors else 0
        if args.command == "new-series":
            made = new_series(args.root, args.series, args.title, args.topic)
        elif args.command == "new-family":
            if (args.series is None) != (args.episode is None):
                parser.error("--series dan --episode dipakai bersama")
            made = new_family(args.root, args.title, args.topic, slug=args.slug, series_id=args.series, episode=args.episode)
        else:
            made = new_video(args.root, args.family, args.language, args.format, args.edition)
    except (LayoutError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(made.relative_to(args.root))
    errors = validate(args.root)
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
