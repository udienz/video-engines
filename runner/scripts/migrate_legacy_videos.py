#!/usr/bin/env python3
"""Pindahkan video layout lama ke `families/`, `videos/`, dan `series/` dengan `git mv`.

Masukannya peta dari `scripts/map_legacy_videos.py --output`. Tanpa `--apply` skrip hanya mencetak
rencana (dry run) dan tidak menulis apa pun. Aturan dan hasilnya: docs/video-layout.md.

    python3 scripts/map_legacy_videos.py --output /tmp/map.json
    python3 scripts/migrate_legacy_videos.py --map /tmp/map.json            # rencana
    python3 scripts/migrate_legacy_videos.py --map /tmp/map.json --apply    # pindahkan

Per video: `handoff.md`, `scenes.json`, `deliverable.md`, review ke `handoffs/reviews/` (nama diganti
`<video_id>-r<revisi>.md`, isi sama), dan tanda terima intake ke `handoffs/intake/` (nama dan isi
tidak berubah, karena engine mengenalnya dengan ID lama). Hanya `handoff_id` di `handoff.md` dan
`scenes.json` menjadi `video_id`. Tautan Markdown di seluruh repo dihitung ulang dari peta pindah.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

import video_manifest

LINK = re.compile(r"(\]\()([^)\s#]+)((?:#[^)\s]*)?\))")
TEXT_SUFFIXES = (".md",)
MAP_FILE = Path("videos") / "legacy-video-map.json"


def _front(path: Path) -> dict:
    return video_manifest.front_matter(path)


def plan_moves(root: Path, rows: list[dict]) -> dict[Path, Path]:
    """Berkas lama ke berkas baru (path relatif terhadap root)."""
    moves: dict[Path, Path] = {}
    for row in rows:
        old_id, vid = row["aliases"][0], row["video_id"]
        base = Path("videos") / vid
        moves[Path(row["handoff"])] = base / "handoff.md"
        moves[Path(row["deliverable"])] = base / "deliverable.md"
        scenes = [
            p.relative_to(root)
            for p in sorted((root / "deliverables").glob("*.scenes.json"))
            if json.loads(p.read_text())["handoff_id"] == old_id
        ]
        if len(scenes) != 1:
            raise video_manifest.LayoutError(f"{old_id}: butuh tepat satu berkas adegan")
        moves[scenes[0]] = base / "scenes.json"
        reviews = root / "production-handoffs" / "reviews"
        for path in sorted(reviews.glob(f"{old_id}-r*.md")):
            moves[path.relative_to(root)] = base / "handoffs" / "reviews" / path.name.replace(old_id, vid, 1)
        intake = root / "production-handoffs" / "intake"
        for path in sorted(intake.glob(f"{old_id}-r*.json")):
            moves[path.relative_to(root)] = base / "handoffs" / "intake" / path.name
    targets = list(moves.values())
    if len(targets) != len(set(targets)):
        raise video_manifest.LayoutError("dua berkas lama menuju satu berkas baru")
    return moves


def series_files(root: Path, mapped: dict) -> list[tuple[Path, dict, str]]:
    """Berkas Series yang dibuat: (path, front matter, isi)."""
    out = []
    for item in mapped.get("series", []):
        topics = sorted((root / "topics").glob(f"{item['topic_id']}-*.md"))
        title = (_front(topics[0]).get("title") if topics else None) or item["series_id"]
        front = {"series_id": item["series_id"], "title": str(title), "topic_id": item["topic_id"]}
        out.append((Path("series") / f"{item['series_id']}.md", front, f"# {item['series_id']}: {title}"))
    return out


def family_front(root: Path, row: dict) -> dict:
    """Front matter FAMILY.md; concept, treatment, dan riset diambil dari Deliverable dan handoff."""
    deliverable = _front(root / row["deliverable"])
    handoff = _front(root / row["handoff"])
    front: dict = {
        "family_id": row["family_id"],
        "family_slug": row["family_slug"],
        "title": row["title"],
        "topic_id": row["topic_id"],
    }
    if row.get("series_id"):
        front.update(series_id=row["series_id"], episode_number=row["episode_number"])
    for key, source, pattern in (
        ("concept_ids", deliverable.get("concept_id"), "CON-"),
        ("treatment_ids", deliverable.get("treatment_id"), "TRT-"),
        ("research_ids", handoff.get("research_id"), "RES-"),
    ):
        if isinstance(source, str) and source.startswith(pattern):
            front[key] = [source]
    return front


def video_front(root: Path, row: dict) -> dict:
    revision = str(_front(root / row["handoff"]).get("revision", "1.0"))
    return {
        "video_id": row["video_id"],
        "family_id": row["family_id"],
        "language": row["language"],
        "format": row["format"],
        "edition": row["edition"],
        "video_revision": int(revision.split(".")[0]),
        "status": "READY_FOR_HANDOFF",
        "aliases": row["aliases"],
    }


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _rewrite_links(text: str, old_dir: Path, new_dir: Path, moves: dict[Path, Path], root: Path) -> str:
    """Hitung ulang tautan relatif: target dicari dari lokasi lama, ditulis dari lokasi baru."""

    def fix(match: re.Match) -> str:
        target = match.group(2)
        if re.match(r"^[a-z]+:|^/|^#", target):
            return match.group(0)
        resolved = Path(os.path.normpath(old_dir / target))
        resolved = moves.get(resolved, resolved)
        new = os.path.relpath(root / resolved, root / new_dir)
        return f"{match.group(1)}{new}{match.group(3)}"

    return LINK.sub(fix, text)


def apply(root: Path, mapped: dict) -> list[str]:
    rows = mapped["videos"]
    moves = plan_moves(root, rows)
    log: list[str] = []
    for path, front, body in series_files(root, mapped):
        (root / path).parent.mkdir(exist_ok=True)
        video_manifest._write(root / path, front, body)
        log.append(f"buat {path}")
    for row in rows:
        family = root / "families" / row["family_slug"]
        family.mkdir(parents=True)
        video_manifest._dirs(family, video_manifest.FAMILY_DIRS)
        video_manifest._write(
            family / "FAMILY.md", family_front(root, row),
            f"# {row['title']}\n\nDimigrasi dari {row['aliases'][0]}.",
        )
        base = root / "videos" / row["video_id"]
        base.mkdir(parents=True)
        video_manifest._dirs(base, video_manifest.VIDEO_DIRS)
        video_manifest._write(base / "VIDEO.md", video_front(root, row), f"# {row['video_id']}")
        log.append(f"buat families/{row['family_slug']}/ dan videos/{row['video_id']}/")
    texts = {
        path: path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*.md"))
        if ".git" not in path.parts and path.is_file()
    }
    for old, new in moves.items():
        (root / new).parent.mkdir(parents=True, exist_ok=True)
        _git(root, "mv", str(old), str(new))
    by_id = {row["video_id"]: row for row in rows}
    for path, original in texts.items():
        relative = path.relative_to(root)
        current = moves.get(relative, relative)
        if not (root / current).is_file() or current.suffix not in TEXT_SUFFIXES:
            continue
        fixed = _rewrite_links(original, relative.parent, current.parent, moves, root)
        for old, new in moves.items():  # penyebutan path di teks biasa
            if old.suffix in (".md", ".json") and str(old) in fixed:
                fixed = fixed.replace(str(old), str(new))
        if fixed != original:
            (root / current).write_text(fixed, encoding="utf-8")
    for row in rows:
        vid, old_id = row["video_id"], row["aliases"][0]
        base = root / "videos" / vid
        handoff = base / "handoff.md"
        handoff.write_text(
            re.sub(
                rf"^handoff_id: {re.escape(old_id)}$",
                f"handoff_id: {vid}\nlegacy_handoff_id: {old_id}",
                handoff.read_text(encoding="utf-8"), count=1, flags=re.M,
            ),
            encoding="utf-8",
        )
        scenes = json.loads((base / "scenes.json").read_text(encoding="utf-8"))
        scenes["handoff_id"] = vid
        (base / "scenes.json").write_text(json.dumps(scenes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log.append(f"pindah {old_id} ke videos/{vid}/")
    del by_id
    (root / MAP_FILE).write_text(json.dumps(mapped, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log.append(f"tulis {MAP_FILE}")
    return log


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--map", type=Path, required=True, help="keluaran map_legacy_videos.py --output")
    parser.add_argument("--apply", action="store_true", help="pindahkan; tanpa ini hanya rencana")
    args = parser.parse_args(argv)
    mapped = json.loads(args.map.read_text(encoding="utf-8"))
    if mapped.get("conflicts"):
        print("peta punya bentrok: " + "; ".join(mapped["conflicts"]), file=sys.stderr)
        return 1
    try:
        moves = plan_moves(args.root, mapped["videos"])
    except video_manifest.LayoutError as exc:
        print(exc, file=sys.stderr)
        return 1
    if not args.apply:
        for old, new in moves.items():
            print(f"{old} -> {new}")
        print(
            f"rencana: {len(mapped['videos'])} video, {len(mapped.get('series', []))} series, "
            f"{len(moves)} berkas dipindah; tidak ada yang ditulis (dry run)",
            file=sys.stderr,
        )
        return 0
    for line in apply(args.root, mapped):
        print(line)
    errors = video_manifest.validate(args.root)
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
