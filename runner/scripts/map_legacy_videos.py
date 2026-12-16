#!/usr/bin/env python3
"""Peta video layout lama ke Family, Video, Series, dan alias. Hanya membaca; tidak ada berkas dipindah.

Satu handoff `production-handoffs/PH-*.md` menjadi satu Family (Episode) dengan satu Video. Aturannya
di docs/video-layout.md. Hasilnya JSON ke stdout, atau ke berkas dengan `--output`; berkas itu yang
dipakai migrasi (tahap T5). Bentrok ID membuat skrip keluar dengan kode 1.

    python3 scripts/map_legacy_videos.py [--output legacy-video-map.json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

import video_manifest

DELIVERABLE = re.compile(r"^DEL-(?P<code>[A-Z]+(?:-[A-Z]+)*)-\d{3}-(?P<seq>\d{3})-(?P<suffix>[A-Z0-9]+(?:-[A-Z0-9]+)*)$")
EDITION = "std"


def _deliverable(root: Path, deliverable_id: str) -> Path | None:
    matches = sorted((root / "deliverables").glob(f"{deliverable_id}-*.md"))
    return matches[0] if len(matches) == 1 else None


def build_map(root: Path) -> dict:
    rows, skipped = [], []
    for path in sorted((root / "production-handoffs").glob("PH-*.md")):
        handoff = video_manifest.front_matter(path)
        deliverable_id = handoff.get("deliverable_id", "")
        brief = _deliverable(root, deliverable_id)
        if brief is None:
            skipped.append({"handoff": path.stem, "reason": f"tidak ada tepat satu berkas {deliverable_id}-*.md"})
            continue
        name = DELIVERABLE.match(brief.stem)
        front = video_manifest.front_matter(brief)
        if name is None or not front.get("topic_id"):
            skipped.append({"handoff": path.stem, "reason": f"{brief.name}: nama atau topic_id tidak terbaca"})
            continue
        language = str(handoff.get("language") or front.get("language") or "")
        form = "short" if str(handoff.get("aspect_ratio", "")) == "9:16" else "long"
        slug = f"{name['code']}-{name['suffix']}".lower()
        rows.append(
            {
                "video_id": video_manifest.video_id(slug, language, form, EDITION),
                "family_slug": slug,
                "family_id": f"fam_{video_manifest.new_ulid()}",
                "title": front.get("title", ""),
                "topic_id": front["topic_id"],
                "series_id": front.get("series_id"),
                "episode_number": int(name["seq"]),
                "language": language,
                "format": form,
                "edition": EDITION,
                "aliases": [path.stem, deliverable_id],
                "handoff": str(path.relative_to(root)),
                "deliverable": str(brief.relative_to(root)),
            }
        )
    # Topic dengan dua episode atau lebih menjadi Series bila Deliverable belum menyebutnya;
    # episode tunggal tidak punya Series (DM4).
    per_topic = Counter(row["topic_id"] for row in rows)
    for row in rows:
        if row["series_id"] is None and per_topic[row["topic_id"]] > 1:
            row["series_id"] = "SER-" + row["topic_id"].removeprefix("TOP-")
        if row["series_id"] is None:
            row["episode_number"] = None
    for brief in sorted((root / "deliverables").glob("DEL-*.md")):
        if not any(row["deliverable"] == str(brief.relative_to(root)) for row in rows):
            skipped.append({"deliverable": brief.stem, "reason": "tidak punya handoff (arsip)"})
    series = sorted({(row["series_id"], row["topic_id"]) for row in rows if row["series_id"]})
    return {
        "videos": rows,
        "series": [{"series_id": s, "topic_id": t} for s, t in series],
        "skipped": skipped,
        "conflicts": conflicts(rows),
    }


def conflicts(rows: list[dict]) -> list[str]:
    found = []
    for key in ("video_id", "family_slug", "family_id"):
        found += [f"{key} {v} dipakai {n} kali" for v, n in Counter(r[key] for r in rows).items() if n > 1]
    episodes = Counter((r["series_id"], r["episode_number"]) for r in rows if r["series_id"])
    found += [f"{s} episode {e} dipakai {n} kali" for (s, e), n in episodes.items() if n > 1]
    aliases = Counter(a for r in rows for a in r["aliases"])
    found += [f"alias {a} dipakai {n} kali" for a, n in aliases.items() if n > 1]
    for row in rows:
        if not video_manifest.VIDEO_ID.match(row["video_id"]) or len(row["video_id"]) > 64:
            found.append(f"{row['video_id']}: bukan video_id yang sah")
        if len(row["family_slug"]) > video_manifest.SLUG_MAX:
            found.append(f"{row['family_slug']}: slug lebih dari {video_manifest.SLUG_MAX} huruf")
    return found


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, help="tulis peta ke berkas ini, bukan stdout")
    args = parser.parse_args(argv)
    mapped = build_map(args.root)
    text = json.dumps(mapped, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    print(
        f"{len(mapped['videos'])} video, {len(mapped['series'])} series, "
        f"{len(mapped['skipped'])} dilewati, {len(mapped['conflicts'])} bentrok",
        file=sys.stderr,
    )
    for problem in mapped["conflicts"]:
        print(problem, file=sys.stderr)
    return 1 if mapped["conflicts"] else 0


if __name__ == "__main__":
    sys.exit(main())
