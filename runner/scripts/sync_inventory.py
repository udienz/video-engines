#!/usr/bin/env python3
"""Kirim inventaris Video ke Video Engines: judul, status editorial, Topic, Series, dan Family.

Satu item per Video di layout `videos/<video_id>/`: paket handoff-nya (`package_id` = video_id,
revisi dari front matter `handoff.md`) dengan `video_id`, `topic_id`, judul, dan satu event status.
Hanya Video Editorial yang boleh menulis ini (credential `vei_` milik producer `video_editorial`).
Kirim ulang aman: `event_id` dan `occurred_at` ditentukan oleh commit terakhir yang mengubah berkas,
jadi isi yang sama tidak menggandakan apa pun. `--dry-run` mencetak tanpa menghubungi engine.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import submit_handoff
import video_manifest

# Status artefak editorial (huruf besar di front matter) yang dikenal inventaris (huruf kecil).
STATUSES = {
    "DRAFT",
    "IN_RESEARCH",
    "IN_REVIEW",
    "REVISION_REQUIRED",
    "APPROVED",
    "APPROVED_FOR_HANDOFF",
    "ON_HOLD",
    "REJECTED",
    "SUPERSEDED",
}
MAX_LABELS = 20  # batas `labels` per permintaan (kontrak inventaris schema 2)


def last_commit(root: Path, path: Path) -> tuple[str, datetime] | None:
    """(SHA, waktu) commit terakhir yang mengubah berkas, atau None bila tidak ada riwayatnya."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", "-1", "--format=%H %cI", "--", str(path.relative_to(root))],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split()
    except (subprocess.CalledProcessError, OSError):
        return None
    return (out[0], datetime.fromisoformat(out[1])) if len(out) == 2 else None


def _title(path: Path, key: str = "title") -> str | None:
    try:
        value = video_manifest.front_matter(path).get(key)
    except (OSError, video_manifest.LayoutError):
        return None
    return str(value).strip() or None if value else None


def labels_of(root: Path, family: dict) -> list[dict]:
    """Judul Topic, Series, dan Family dari front matter masing-masing (yang ada saja)."""
    found = []
    for kind, ident, files in (
        ("topic", family.get("topic_id"), sorted(root.glob(f"topics/{family.get('topic_id')}*.md"))),
        ("series", family.get("series_id"), sorted(root.glob(f"series/{family.get('series_id')}*.md"))),
        ("family", family.get("family_id"), sorted(root.glob(f"families/{family.get('family_slug')}/FAMILY.md"))),
    ):
        title = _title(files[0]) if ident and files else None
        if title:
            found.append({"kind": kind, "id": ident, "title": title})
    return found


def build(root: Path, video_id: str, commit=None) -> dict | None:
    """Isi `POST /v1/inventory` untuk satu Video, atau None bila belum bisa dilaporkan."""
    where = video_manifest.resolve(root, video_id)
    front = video_manifest.front_matter(where.handoff)
    video = video_manifest.front_matter(where.video_dir / "VIDEO.md")
    revision = str(front.get("revision") or "")
    if not revision:
        return None
    changed = (commit or last_commit)(root, where.handoff)
    if changed is None:
        return None
    sha, at = changed
    family = video_manifest.family_of(root, video)
    try:
        title = json.loads(where.scenes.read_text(encoding="utf-8")).get("title")
    except (OSError, ValueError):
        title = None
    body: dict = {
        "schema_version": 2,
        "package_id": video["video_id"],
        "package_revision": revision,
        "artifact_type": "handoff",
        "video_id": video["video_id"],
        "topic_id": family["topic_id"],
        "observed_at": at.isoformat(),
        "events": [],
    }
    if title:
        body["title"] = title
    labels = labels_of(root, family)
    if labels:
        body["labels"] = labels[:MAX_LABELS]
    status = str(front.get("status") or "")
    if status in STATUSES:
        body["events"].append(
            {
                "event_id": f"{video['video_id']}:{revision}:{status.lower()}:{sha[:12]}",
                "kind": "editorial.status_changed",
                "occurred_at": at.isoformat(),
                "to_status": status.lower(),
                "detail": {"commit": sha},
            }
        )
    return body


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("video_id", nargs="*", help="batasi ke Video ini; tanpa ini, semua Video")
    parser.add_argument("--dry-run", action="store_true", help="cetak isi permintaan tanpa mengirim")
    parser.add_argument("--url", default=os.environ.get("VE_INVENTORY_URL"))
    parser.add_argument("--token-file", type=Path, default=os.environ.get("VE_INVENTORY_TOKEN_FILE"))
    parser.add_argument("--ca-file", default=os.environ.get("VE_CA_FILE"))
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    ids = args.video_id or sorted(p.parent.name for p in args.root.glob("videos/*/VIDEO.md"))
    if not args.dry_run and not (args.url and args.token_file and Path(args.token_file).is_file()):
        print("gerbang teknis: VE_INVENTORY_URL atau VE_INVENTORY_TOKEN_FILE belum tersedia", file=sys.stderr)
        return 2
    context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None
    token = "" if args.dry_run else Path(args.token_file).read_text().strip()
    failed = sent = skipped = 0
    for video_id in ids:
        try:
            body = build(args.root, video_id)
        except (video_manifest.LayoutError, OSError, KeyError, ValueError) as exc:
            print(f"{video_id}: gagal membaca: {exc}", file=sys.stderr)
            failed += 1
            continue
        if body is None:
            print(f"{video_id}: dilewati (tanpa revisi atau riwayat commit)")
            skipped += 1
            continue
        if args.dry_run:
            print(json.dumps(body, ensure_ascii=False, indent=2))
            sent += 1
            continue
        try:
            status, text = submit_handoff.request(
                "POST",
                f"{args.url.rstrip('/')}/v1/inventory",
                token,
                lambda body=body: json.dumps(body).encode(),
                {"Content-Type": "application/json"},
                context,
            )
        except submit_handoff.SubmitError as exc:
            print(f"{video_id}: gagal: {exc}", file=sys.stderr)
            failed += 1
            continue
        if status in (200, 201):
            print(f"{video_id} r{body['package_revision']}: {json.loads(text).get('result')}")
            sent += 1
        else:
            print(f"{video_id}: ditolak HTTP {status}: {re.sub(r'\s+', ' ', text)[:300]}", file=sys.stderr)
            failed += 1
    print(f"ringkasan: {sent} {'dicetak' if args.dry_run else 'terkirim'}, {skipped} dilewati, {failed} gagal")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
