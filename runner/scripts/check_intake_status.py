#!/usr/bin/env python3
"""Baca status tiap paket yang sudah diterima engines, catat di ledger, dan laporkan yang perlu perhatian.

Ledger: `production-handoffs/intake/<ID>-r<revisi>.status.json` (status, tahap, kode alasan, waktu cek,
`stages` dan `output` bila engines mengirimnya: render, QC, persetujuan, dan publikasi dicatat terpisah).
Tanda terima (`<ID>-r<revisi>.json`) tidak diubah. Kontrak: video-engines docs/decisions/mvp-intake-status.md.
Hanya jawaban "tidak ada record" (404) yang membolehkan kirim ulang; `send_handoff.py --all` melakukannya.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import send_handoff
import video_manifest
import submit_handoff

ATTENTION = ("hold", "failed", "not_found", "mismatch", "stuck")
STALE_HOURS = 6
HAS_VIDEO = ("awaiting_approval", "done")  # produksi selesai dan lolos QC, jadi videonya ada
NO_VIDEO = ("hold", "failed", "cancelled", "not_found")


def receipts(root: Path) -> list[dict]:
    """Tanda terima revisi yang diterima engines (HTTP 200 atau 201)."""
    out = []
    for path in [p for d in video_manifest.intake_dirs(root) for p in sorted(d.glob("*-r*.json"))]:
        if path.name.endswith(".status.json"):
            continue
        document = json.loads(path.read_text())
        if document.get("intake", {}).get("http_status") in (200, 201):
            out.append(document)
    return out


def engine_not_found(text: str) -> bool:
    """True when a 404 body is the engine's own `{"error": {"code": "intake.not_found", ...}}`."""
    try:
        return json.loads(text)["error"]["code"] == "intake.not_found"
    except (ValueError, KeyError, TypeError):
        return False


def fetch(base: str, token: str, handoff_id: str, revision: str, context=None) -> tuple[str, dict]:
    """(status, isi). `not_found` bila engines tidak punya record untuk paket dan revisi itu."""
    url = f"{base.rstrip('/')}/v1/intake/{quote(handoff_id, safe='')}/{quote(revision, safe='')}"
    code, text = submit_handoff.request("GET", url, token, lambda: None, {}, context)
    if code == 404:
        # Only the engine's own answer means "no record". A 404 from a proxy that does not forward the
        # status route (empty body, or HTML) says nothing about the package, and must never allow a resend.
        if engine_not_found(text):
            return "not_found", {}
        raise submit_handoff.SubmitError(
            f"{handoff_id} r{revision}: HTTP 404 without the engine's intake.not_found body; "
            f"the route is probably not forwarded to the API (video-engines#226): {text[:100]!r}"
        )
    if code != 200:
        raise submit_handoff.SubmitError(f"{handoff_id} r{revision}: HTTP {code}: {text[:200]}")
    body = json.loads(text)
    return body["status"], body


def is_stuck(status: str, updated_at: str | None, now: datetime, stale_hours: float) -> bool:
    """Paket yang masih berjalan tetapi engines tidak mencatat kemajuan selama `stale_hours`."""
    if status not in ("accepted", "in_progress") or not updated_at:
        return False
    moved = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    return (now - moved).total_seconds() > stale_hours * 3600


def video(status: str) -> str:
    """Apakah paket yang diterima sudah punya video: `ada`, `tanpa`, atau `belum` (masih jalan)."""
    if status in HAS_VIDEO:
        return "ada"
    return "tanpa" if status in NO_VIDEO or status == "stuck" else "belum"


def check(root: Path, base: str, token: str, context=None, stale_hours: float = STALE_HOURS) -> list[dict]:
    """Cek semua tanda terima, tulis ledger, kembalikan satu baris laporan per paket."""
    moment = datetime.now(timezone.utc)
    now = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    report = []
    for receipt in receipts(root):
        handoff_id, revision = receipt["handoff_id"], receipt["package_revision"]
        row = {"handoff_id": handoff_id, "package_revision": revision}
        try:
            status, body = fetch(base, token, handoff_id, revision, context)
        except (submit_handoff.SubmitError, ValueError, KeyError) as exc:
            report.append({**row, "status": "error", "detail": str(exc)})
            continue
        received = receipt["intake"]["response"]
        expected = received.get("workflow_instance_id") if isinstance(received, dict) else None
        if body and expected and body.get("workflow_instance_id") != expected:
            status = "mismatch"  # tanda terima dan engines menunjuk produksi yang berbeda
        if is_stuck(status, body.get("updated_at"), moment, stale_hours):
            status = "stuck"
        entry = {
            **row,
            "status": status,
            "stage": body.get("stage"),
            "reason_code": body.get("reason_code"),
            "workflow_instance_id": body.get("workflow_instance_id"),
            "accepted_at": body.get("accepted_at"),
            "updated_at": body.get("updated_at"),
            # Dua bidang tambahan dari engines; None bila engines yang lebih lama tidak mengirimnya.
            "stages": body.get("stages"),
            "output": body.get("output"),
            "video": video(status),
            "checked_at": now,
        }
        target = send_handoff.status_path(root, handoff_id, revision)
        target.write_text(json.dumps(entry, ensure_ascii=False, indent=2) + "\n")
        report.append(entry)
    return report


def render(report: list[dict]) -> str:
    lines = []
    for row in report:
        detail = row.get("stage") or row.get("reason_code") or row.get("detail") or ""
        lines.append(f"{row['handoff_id']} r{row['package_revision']}: {row['status']} {detail}".rstrip())
        if row["status"] == "not_found":
            lines[-1] += " (engines tidak punya record; boleh dikirim ulang)"
        if row["status"] == "stuck":
            lines[-1] += f" (tanpa kemajuan sejak {row.get('updated_at')})"
    counts: dict[str, int] = {}
    for row in report:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    lines.append("ringkasan: " + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "tidak ada tanda terima"))
    published = [r for r in report if (r.get("stages") or {}).get("publication") in send_handoff.ACTIVE_PUBLICATION]
    if published:
        lines.append(
            "sudah atau sedang terbit: "
            + ", ".join(f"{r['handoff_id']} r{r['package_revision']} ({r['stages']['publication']})" for r in published)
            + " (revisi berikutnya tidak dikirim otomatis)"
        )
    without = [r for r in report if r.get("video") == "tanpa"]
    if without:
        lines.append(
            "diterima tanpa video: "
            + ", ".join(f"{r['handoff_id']} r{r['package_revision']} ({r['status']})" for r in without)
        )
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--url", default=os.environ.get("VE_INTAKE_URL"))
    parser.add_argument("--token-file", type=Path, default=os.environ.get("VE_TOKEN_FILE"))
    parser.add_argument("--ca-file", default=os.environ.get("VE_CA_FILE"))
    parser.add_argument(
        "--stale-hours", type=float, default=STALE_HOURS, help="paket berjalan tanpa kemajuan selama ini dianggap macet"
    )
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    if not (args.url and args.token_file and args.token_file.is_file()):
        print("gerbang teknis: VE_INTAKE_URL atau VE_TOKEN_FILE belum tersedia", file=sys.stderr)
        return 2
    context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None
    report = check(args.root, args.url, args.token_file.read_text().strip(), context, args.stale_hours)
    print(render(report))
    return 1 if any(r["status"] in ATTENTION + ("error",) for r in report) else 0


if __name__ == "__main__":
    sys.exit(main())
