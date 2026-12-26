#!/usr/bin/env python3
"""Nilai gerbang, bangun bundel atau ambil master MP4, daftarkan, kirim handoff ke intake, lalu catat jawabannya.

Cara pakai: docs/workflows/kirim-intake.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import ssl
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import build_bundle
import evaluate_gates
import submit_handoff
import video_manifest

BUNDLE_ASSET = "AST-RENDER-BUNDLE"
SCRIPT_ASSET = "AST-NARRATION-SCRIPT"  # what Video Engines speaks, once (role narration-script)
THUMBNAIL_ASSET = "AST-THUMBNAIL"
POLICY = evaluate_gates.POLICY
# Metadata publikasi opsional dari blok `publish` pada berkas adegan; nama dan bentuknya mengikuti schema handoff.
PUBLISH_KEYS = (
    "description",
    "tags",
    "license",
    "embeddable",
    "public_stats_viewable",
    "contains_synthetic_media",
    "category_id",
    "localizations",
)
CONTRACT = "0.2.1-draft"
# Semua field ini wajib ada sebelum pengiriman; tanpa salah satunya paket tidak dikirim.
LICENSES = ("standard", "creative_commons")
FLAGS = ("embeddable", "public_stats_viewable", "contains_synthetic_media")
ID_PREFIXES = {"topic_id": "TOP-", "concept_id": "CON-", "treatment_id": "TRT-"}


def missing_fields(built: dict) -> list[str]:
    """Nama field handoff yang kosong atau salah bentuk. Daftar kosong berarti paket lengkap."""
    scenes, deliverable = built["scenes"], built.get("deliverable", {})
    publish = scenes.get("publish", {})
    missing = []
    if not str(publish.get("description", "")).strip():
        missing.append("publish.description")
    tags = publish.get("tags")
    if not (isinstance(tags, list) and tags and all(isinstance(x, str) and x.strip() for x in tags)):
        missing.append("publish.tags")
    if publish.get("license") not in LICENSES:
        missing.append("publish.license")
    missing += [f"publish.{flag}" for flag in FLAGS if not isinstance(publish.get(flag), bool)]
    if not str(deliverable.get("topic_id", "")).startswith(ID_PREFIXES["topic_id"]):
        missing.append("topic_id")  # concept_id dan treatment_id opsional
    if not scenes.get("language"):
        missing.append("language")
    taxonomy = built.get("taxonomy") or {}
    if not str(taxonomy.get("primary_domain", "")).strip():
        missing.append("taxonomy.primary_domain")
    missing += [f"taxonomy.{key}" for key in ("themes", "editorial_lenses") if not taxonomy.get(key)]
    return missing


def incomplete_fields(
    root: Path, handoff_id: str, drawings: bool = True, pictures_later: bool = False
) -> list[str]:
    """Field handoff yang kosong menurut `missing_fields`, dihitung lokal tanpa kirim. Galat build dikembalikan sebagai satu butir."""
    try:
        with tempfile.TemporaryDirectory() as directory:
            built = build_bundle.build(
                root, handoff_id, Path(directory) / "check.zip",
                drawings=drawings, pictures_later=pictures_later,
            )
    except Exception as exc:  # audit tidak boleh berhenti karena satu handoff
        return [f"build failed: {exc}"]
    built["front"].setdefault("handoff_id", handoff_id)
    return missing_fields(built)


def require_complete(built: dict) -> None:
    missing = missing_fields(built)
    if missing:
        handoff_id = built["front"].get("handoff_id", "?")
        raise submit_handoff.SubmitError(
            f"{handoff_id}: field handoff belum lengkap, tidak dikirim: {', '.join(missing)} "
            "(blok publish pada berkas adegan; topic_id pada front matter Deliverable; blok taxonomy pada Topic)"
        )


def master_asset(deliverable_id: str, master: Path, artifact_ref: str) -> dict:
    """Aset video jadi (role `master`), dengan checksum dan ukuran berkas yang dikirim."""
    return {
        "asset_id": f"AST-{deliverable_id}-MASTER",
        "role": "master",
        "required": True,
        "artifact_ref": artifact_ref,
        "rights": "milik proyek, hak dilindungi",
        "sha256": hashlib.sha256(master.read_bytes()).hexdigest(),
        "size_bytes": master.stat().st_size,
    }


def optional_metadata(publish: dict) -> dict:
    """The publish block without optional values the intake schema would refuse the package for."""
    clean = dict(publish)
    if not re.fullmatch(r"[0-9]{1,3}", str(clean.get("category_id", ""))):
        clean.pop("category_id", None)
    texts = clean.pop("localizations", None)
    kept = {}
    for language, item in (texts.items() if isinstance(texts, dict) else []):
        if not isinstance(item, dict) or not re.fullmatch(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})*", language):
            continue
        title, description = item.get("title"), item.get("description", "")
        if isinstance(title, str) and 0 < len(title) <= 100 and isinstance(description, str):
            kept[language] = {"title": title, "description": description[:5000]}
    if kept:
        clean["localizations"] = dict(list(kept.items())[:10])
    return clean


def documents(
    built: dict,
    artifact_ref: str,
    asset: dict | None = None,
    script_ref: str | None = None,
    thumbnail_ref: str | None = None,
) -> tuple[dict, dict]:
    """Paket dan decision record. Aset sudah terdaftar, jadi gerbang registrasi terpenuhi.

    Tanpa `asset`, paketnya membawa bundel render; dengan `asset` (lihat `master_asset`), video jadi.
    Dengan `script_ref`, paket membawa juga naskah suara (`narration-script`) yang disuarakan Video Engines sekali.
    """
    front, scenes, passed = built["front"], built["scenes"], built["review"]
    handoff_id, revision = front["handoff_id"], front["revision"]
    decision_id = f"DEC-{handoff_id}-{revision}"
    targets = front["target_platforms"].strip("[]").strip()
    package = {
        "id": handoff_id,
        "revision": revision,
        "package_revision": revision,
        "status": submit_handoff.APPROVED,
        "title": scenes["title"],
        "brand_id": front["brand_id"],
        "target_platforms": [p.strip() for p in targets.split(",")] if targets else [],
        "language": scenes["language"],
        "audio_language": scenes["language"],
        "assets": [
            asset
            or {
                "asset_id": BUNDLE_ASSET,
                "role": "render-bundle",
                "required": True,
                "artifact_ref": artifact_ref,
                "rights": "milik proyek, hak dilindungi",
            }
        ],
        "decision": {"outcome": "AUTO_ACCEPT", "decision_id": decision_id, "policy_version": POLICY},
    }
    if script_ref:
        package["assets"].append(
            {
                "asset_id": SCRIPT_ASSET,
                "role": "narration-script",
                "required": True,
                "artifact_ref": script_ref,
                "rights": "milik proyek, hak dilindungi",
            }
        )
    if thumbnail_ref:
        package["assets"].append(
            {
                "asset_id": THUMBNAIL_ASSET,
                "role": "thumbnail",
                "required": False,
                "artifact_ref": thumbnail_ref,
                "rights": "milik proyek, hak dilindungi",
            }
        )
    publish = optional_metadata(scenes.get("publish", {}))
    package.update({key: publish[key] for key in PUBLISH_KEYS if key in publish})
    package.update({key: built["deliverable"][key] for key in ID_PREFIXES if key in built.get("deliverable", {})})
    if built.get("taxonomy"):
        package["taxonomy"] = built["taxonomy"]
    if built.get("video"):
        package = as_v2(package, built["video"], built["family"])
        handoff_id = package["id"]
    else:
        package["deliverable_id"] = scenes["deliverable_id"]
    decision = {
        "decision_id": decision_id,
        "package_id": handoff_id,
        "package_revision": revision,
        "contract_version": CONTRACT,
        "policy_version": POLICY,
        "rubric_version": passed["decision_id"],
        "outcome": "AUTO_ACCEPT",
        "decided_at": f"{passed['date']}T00:00:00Z",
        "decided_by": "policy-evaluator",
    }
    return package, decision


def as_v2(package: dict, video: dict, family: dict) -> dict:
    """Paket versi 2 untuk Video di layout baru (schemas/production-handoff.v2.schema.json).

    `id` menjadi video_id, bahasa diambil dari VIDEO.md, dan deliverable_id tidak dikirim.
    """
    package = {k: v for k, v in package.items() if k != "deliverable_id"}
    package.update(
        id=video["video_id"],
        video_revision=video["video_revision"],
        family_id=family["family_id"],
        family_slug=family["family_slug"],
        topic_id=family["topic_id"],
        language=video["language"],
        audio_language=video.get("audio_language", video["language"]),
        format=video["format"],
        edition=video["edition"],
    )
    if family.get("series_id"):
        package.update(series_id=family["series_id"], episode_number=family["episode_number"])
    if int(package["package_revision"].split(".")[0]) != video["video_revision"]:
        raise ValueError(
            f"revisi {package['package_revision']} harus diawali video_revision {video['video_revision']}"
        )
    return package


def write_lock(built: dict, package: dict) -> Path | None:
    """Catat artifact_ref yang dikirim per revisi paket di videos/<id>/artifacts.lock.json.

    Hanya untuk Video di layout baru; revisi yang sudah tercatat tidak ditimpa.
    """
    where = built.get("layout")
    if not built.get("video") or where is None or where.video_dir is None:
        return None
    path = where.video_dir / "artifacts.lock.json"
    lock = json.loads(path.read_text()) if path.is_file() else {"video_id": package["id"], "revisions": {}}
    lock["revisions"].setdefault(
        package["package_revision"], {a["asset_id"]: a["artifact_ref"] for a in package["assets"]}
    )
    path.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n")
    return path


def _submit(built: dict, package: dict, decision: dict, url, token, context):
    status, text = submit_handoff.submit(url, token, package, decision, {}, None, context)
    if status in (200, 201):
        write_lock(built, package)
    return status, text


def send(root, handoff_id, url, token, context=None, media_dir=None):
    with tempfile.TemporaryDirectory() as directory:
        bundle = Path(directory) / f"{handoff_id}.zip"
        built = build_bundle.build(
                root, handoff_id, bundle, media_dir)
        built["front"].setdefault("handoff_id", handoff_id)
        require_complete(built)  # sebelum unggahan apa pun
        ref = submit_handoff.upload_asset(url.rstrip("/"), token, bundle, context)
        script = Path(directory) / "narration-script.json"
        script.write_bytes(built["script"])
        script_ref = submit_handoff.upload_asset(url.rstrip("/"), token, script, context, "narration.script")
    package, decision = documents(built, ref, script_ref=script_ref)
    return _submit(built, package, decision, url, token, context)


def send_master(root, handoff_id, master, url, token, context=None):
    """Video jadi, bukan bundel. Isi editorial tetap diperiksa lewat build_bundle (adegan, narasi, aset, review)."""
    if master.suffix.lower() != ".mp4" or not master.is_file():
        raise submit_handoff.SubmitError(f"{master}: master harus berkas .mp4 yang ada")
    with tempfile.TemporaryDirectory() as directory:
        built = build_bundle.build(
                root, handoff_id, Path(directory) / "check.zip")  # bundelnya dibuang
    built["front"].setdefault("handoff_id", handoff_id)
    require_complete(built)
    voice = master.parent.parent / "audio" / "voice.json"  # <work>/<engine>/master.mp4 beside <work>/audio
    origin = json.loads(voice.read_text(encoding="utf-8")).get("origin") if voice.is_file() else None
    if origin != "engines":
        raise submit_handoff.SubmitError(
            f"{master}: suara master harus dari Video Engines (voice.json origin engines, dapat {origin!r}); "
            "impor dengan audio.py import-narration, jangan kirim master dari suara draft lokal"
        )
    ref = submit_handoff.upload_asset(url.rstrip("/"), token, master, context)
    package, decision = documents(built, ref, master_asset(built["scenes"].get("deliverable_id") or built["layout"].id, master, ref))
    return _submit(built, package, decision, url, token, context)


def record_path(root: Path, handoff_id: str, revision: str) -> Path:
    """Catatan untuk revisi yang sudah diterima. Sekali ditulis, tidak diubah."""
    try:
        where = video_manifest.resolve(root, handoff_id)
    except video_manifest.LayoutError:
        return root / "production-handoffs" / "intake" / f"{handoff_id}-r{revision}.json"
    # Tanda terima yang sudah ada dipakai apa adanya, walau bernama ID lama (engine mengenalnya begitu).
    for name in dict.fromkeys([handoff_id, *where.ids]):
        existing = where.intake / f"{name}-r{revision}.json"
        if existing.exists():
            return existing
    return where.intake / f"{where.id}-r{revision}.json"


def status_path(root: Path, handoff_id: str, revision: str) -> Path:
    """Status terakhir dari engines (`check_intake_status.py`). Ditulis ulang tiap pengecekan."""
    return record_path(root, handoff_id, revision).with_suffix(".status.json")


def engine_lost(root: Path, handoff_id: str, revision: str) -> bool:
    """Engines menjawab tidak ada record untuk revisi ini: satu-satunya alasan mengirim ulang."""
    path = status_path(root, handoff_id, revision)
    try:
        return json.loads(path.read_text()).get("status") == "not_found"
    except (OSError, ValueError):
        return False


ACTIVE_PUBLICATION = ("queued", "uploading", "retrying", "published")


def earlier_revisions(root: Path, handoff_id: str, revision: str) -> list[tuple[str, str]]:
    """Revisi lain dari video ini yang pernah diterima intake: (package_id, revisi).

    Tanda terima HTTP 200 atau 201, dengan ID yang dipakai saat dikirim: ID lama untuk revisi
    sebelum migrasi, `video_id` sesudahnya. Statusnya ditanyakan ke engine dengan ID itu.
    """
    try:
        ids = video_manifest.resolve(root, handoff_id).ids
    except video_manifest.LayoutError:
        ids = [handoff_id]
    out = []
    for name in dict.fromkeys([handoff_id, *ids]):
        for path in sorted(record_path(root, handoff_id, "").parent.glob(f"{name}-r*.json")):
            if path.name.endswith(".status.json"):
                continue
            try:
                document = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            other = document.get("package_revision")
            sent_as = document.get("handoff_id")
            accepted = document.get("intake", {}).get("http_status") in (200, 201)
            if sent_as in ids and accepted and other and other != revision:
                out.append((sent_as, other))
    return list(dict.fromkeys(out))


def publication_block(root: Path, handoff_id: str, revision: str, url: str, token: str, context=None) -> str | None:
    """Alasan untuk tidak mengirim revisi ini, atau None.

    Video yang sudah terbit itu final: revisi berikutnya tidak boleh diproduksi ulang. Yang dihitung adalah
    publikasi yang terbit atau sedang berjalan pada revisi lain yang sudah diterima intake. Bila status itu
    tidak bisa dipastikan (engines tidak menjawab untuk revisi itu, tidak melaporkan tahap publikasi, atau
    galat), revisi ini juga tidak dikirim.
    """
    import check_intake_status  # check_intake_status mengimpor modul ini

    for package_id, other in earlier_revisions(root, handoff_id, revision):
        try:
            state, body = check_intake_status.fetch(url, token, package_id, other, context)
        except (submit_handoff.SubmitError, ValueError, KeyError) as exc:
            return f"r{other}: status publikasi tidak pasti ({exc})"
        if state == "not_found":
            return f"r{other}: engines tidak menjawab untuk revisi ini, status publikasi tidak pasti"
        step = (body.get("stages") or {}).get("publication")
        if step is None:
            return f"r{other}: engines tidak melaporkan tahap publikasi, status publikasi tidak pasti"
        if step in ACTIVE_PUBLICATION:
            return f"r{other}: publikasi {step}"
    return None


def finality_block(root: Path, handoff_id: str, url: str, token: str, context=None) -> str | None:
    """Alasan untuk tidak mengirim karena Video-nya sudah final di engine, atau None.

    Hanya untuk Video di layout baru (`videos/<video_id>/`). Engine menolak pengiriman Video final
    dengan 409; pemeriksaan ini menghindari unggahan aset yang akan ditolak. 404 berarti engine belum
    mengenal Video itu. Jawaban lain tidak pasti, jadi tidak dikirim.
    """
    try:
        where = video_manifest.resolve(root, handoff_id)
    except video_manifest.LayoutError:
        return None
    if where.video_dir is None:
        return None
    link = f"{url.rstrip('/')}/v1/videos/{quote(where.id, safe='')}"
    try:
        code, text = submit_handoff.request("GET", link, token, lambda: None, {}, context)
    except submit_handoff.SubmitError as exc:
        return f"status Video tidak pasti ({exc})"
    if code == 404:
        return None
    if code != 200:
        return f"status Video tidak pasti (HTTP {code})"
    try:
        finalized = json.loads(text).get("finalized_at")
    except ValueError:
        return "status Video tidak pasti (jawaban bukan JSON)"
    return f"Video {where.id} final sejak {finalized}" if finalized else None


def _plain_file(path: Path, base: Path) -> bool:
    """A regular file that is not a symlink and lies under `base` once every parent is resolved."""
    try:
        return stat.S_ISREG(path.lstat().st_mode) and path.resolve().is_relative_to(base)
    except OSError:
        return False


def find_master(work: Path, deliverable_id: str, revision: str) -> Path | None:
    """Master MP4 hasil render untuk revisi ini di folder kerja, atau None.

    Letaknya `<work>/<DELIVERABLE-ID>/r<revisi>/<engine>/master.mp4` (konvensi skill /video). Dipakai
    hanya bila laporan QA di sebelahnya ada tanpa satu pun cek FAIL, dan yang terbaru menang.
    """
    found = []
    base = work.resolve()
    for master in (work / deliverable_id / f"r{revision}").glob("*/master.mp4"):
        report = master.parent / "qa" / "report.json"
        # The work folder belongs to another user (the scheduler): a symlink or a path that leaves it
        # could make the sender upload a file it can read but the scheduler cannot.
        if not (_plain_file(master, base) and _plain_file(report, base)):
            continue
        try:
            checks = json.loads(report.read_text(encoding="utf-8")).get("checks", [])
        except (OSError, ValueError):
            continue
        if checks and not any(c.get("status") == "FAIL" for c in checks):
            found.append(master)
    return max(found, key=lambda m: m.stat().st_mtime, default=None)


def record(root: Path, decision: dict, status: int, text: str) -> Path | None:
    """Simpan hasil gerbang dan jawaban intake. Penolakan mendapat berkas sendiri."""
    accepted = record_path(root, decision["handoff_id"], decision["package_revision"])
    now = datetime.now(timezone.utc)
    target = accepted
    if status not in (200, 201):
        target = accepted.with_name(f"{accepted.stem}-{now:%Y%m%dT%H%M%SZ}.json")
    if target.exists():
        return None
    try:
        response = json.loads(text)
    except ValueError:
        response = text[:2000]
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {
        **decision,
        "sent_at": f"{now:%Y-%m-%dT%H:%M:%SZ}",
        "intake": {"http_status": status, "response": response},
    }
    target.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    return target



def audit(root: Path) -> list[dict]:
    """Audit every top-level handoff, including those with no scenes file.

    This is local/read-only: it never contacts intake or sends anything. Run
    check_intake_status.py first when a fresh engine status is needed.
    """
    reports = []
    handoff_dir = root / "production-handoffs"
    legacy = sorted(p.stem for p in handoff_dir.glob("PH-*.md"))
    for handoff_id in dict.fromkeys([*legacy, *video_manifest.handoff_ids(root)]):
        where = video_manifest.resolve(root, handoff_id)
        text = where.handoff.read_text()
        parts = text.split("---", 2)
        front = {}
        if len(parts) == 3:
            front = {
                key: value.strip().strip('"')
                for key, value in re.findall(r"^([a-z_]+): *(.+?) *$", parts[1], re.M)
            }
        revision = front.get("revision", "")
        scene_paths = []
        scene_errors = []
        candidates = [where.scenes] if where.video_dir else sorted((root / "deliverables").glob("*.scenes.json"))
        for scene_path in candidates:
            try:
                if scene_path.is_file() and json.loads(scene_path.read_text()).get("handoff_id") == handoff_id:
                    scene_paths.append(scene_path)
            except (OSError, ValueError) as exc:
                scene_errors.append(f"{scene_path.name}: {exc}")

        gate_outcome = "NOT_EVALUATED"
        gate_reasons = []
        if scene_errors:
            gate_outcome = "REJECT"
            gate_reasons.extend(scene_errors)
        elif not scene_paths:
            gate_reasons.append("missing scenes file")
        elif len(scene_paths) > 1:
            gate_outcome = "REJECT"
            gate_reasons.append(f"multiple scenes files ({len(scene_paths)})")
        else:
            decision = evaluate_gates.evaluate(root, handoff_id)
            gate_outcome = decision["outcome"]
            gate_reasons = [
                f"{gate['gate']}: {gate['reason']}"
                for gate in decision["gates"]
                if gate["result"] != "PASS"
            ]

        receipt_file = record_path(root, handoff_id, revision) if revision else None
        accepted_receipt = False
        receipt_status = None
        if receipt_file and receipt_file.is_file():
            try:
                receipt = json.loads(receipt_file.read_text())
                receipt_status = receipt.get("intake", {}).get("http_status")
                accepted_receipt = receipt_status in (200, 201)
            except (OSError, ValueError):
                pass

        current_status = None
        if revision:
            status_file = status_path(root, handoff_id, revision)
            if status_file.is_file():
                try:
                    current_status = json.loads(status_file.read_text()).get("status")
                except (OSError, ValueError):
                    current_status = "invalid_status_file"

        attempts = []
        if revision:
            attempts = [
                attempt
                for name in dict.fromkeys(where.ids)
                for attempt in sorted(where.intake.glob(f"{name}-r{revision}-*.json"))
                if not attempt.name.endswith(".status.json")
            ]

        unsent_reason = None
        if accepted_receipt:
            if current_status == "not_found":
                unsent_reason = "receipt exists but engine record is missing; safe retry is allowed"
            elif current_status in ("hold", "failed", "stuck", "mismatch", "cancelled", "invalid_status_file"):
                unsent_reason = f"engine status needs attention: {current_status}"
            elif current_status is None:
                unsent_reason = "accepted receipt; engine status has not been refreshed"
        elif scene_errors:
            unsent_reason = "invalid scenes file: " + "; ".join(scene_errors)
        elif not scene_paths:
            unsent_reason = "missing scenes file"
        elif gate_outcome != "AUTO_ACCEPT":
            unsent_reason = f"gate {gate_outcome}: " + ("; ".join(gate_reasons) or "not eligible")
        elif attempts:
            unsent_reason = "AUTO_ACCEPT but previous intake attempt(s) were not accepted"
        else:
            incomplete = incomplete_fields(root, handoff_id)
            if incomplete:
                unsent_reason = "AUTO_ACCEPT but handoff fields incomplete: " + ", ".join(incomplete)
            else:
                unsent_reason = "AUTO_ACCEPT but no accepted receipt; never attempted"

        reports.append(
            {
                "handoff_id": handoff_id,
                "revision": revision or None,
                "frontmatter_status": front.get("status"),
                "frontmatter_decision": front.get("handoff_decision"),
                "scenes_count": len(scene_paths),
                "gate_outcome": gate_outcome,
                "gate_reasons": gate_reasons,
                "accepted_receipt": accepted_receipt,
                "receipt_http_status": receipt_status,
                "intake_attempt_count": len(attempts),
                "engine_status": current_status,
                "unsent_reason": unsent_reason,
            }
        )
    return reports


def render_audit(reports: list[dict]) -> str:
    """Human-readable audit summary."""
    lines = []
    for row in reports:
        engine = row["engine_status"] or "not_checked"
        receipt = "accepted" if row["accepted_receipt"] else "none"
        reason = row["unsent_reason"] or "no outstanding issue"
        lines.append(
            f"{row['handoff_id']} r{row['revision'] or '?'}: "
            f"gate={row['gate_outcome']}, scenes={row['scenes_count']}, "
            f"receipt={receipt}, engine={engine}; {reason}"
        )
    counts: dict[str, int] = {}
    for row in reports:
        key = row["unsent_reason"] or "clear"
        counts[key] = counts.get(key, 0) + 1
    lines.append("summary: " + (", ".join(f"{key}={value}" for key, value in sorted(counts.items())) or "no handoffs"))
    return "\n".join(lines)

def pending(root: Path) -> list[str]:
    """Handoff yang punya berkas adegan dan revisinya belum tercatat diterima."""
    out = []
    for handoff_id in video_manifest.handoff_ids(root):
        revision = build_bundle.handoff(root, handoff_id)[1]["revision"]
        if not record_path(root, handoff_id, revision).exists() or engine_lost(root, handoff_id, revision):
            out.append(handoff_id)
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("handoff_id", nargs="*")
    parser.add_argument("--all", action="store_true", help="semua yang belum tercatat diterima")
    parser.add_argument("--audit", action="store_true", help="laporkan semua handoff dan status receipt tanpa mengirim")
    parser.add_argument("--master", type=Path, help="kirim video jadi (.mp4) sebagai aset master, bukan bundel; satu handoff")
    parser.add_argument(
        "--find-master",
        type=Path,
        metavar="WORK",
        help="folder kerja render (<WORK>/<DELIVERABLE>/r<revisi>/<engine>/master.mp4); handoff yang punya master dengan QA lolos dikirim sebagai video jadi",
    )
    parser.add_argument("--media-dir", type=Path, help="folder klip video dari engines; shot dengan klip membuat bundel versi 3")
    parser.add_argument(
        "--allow-after-publication",
        action="store_true",
        help="kirim walau revisi lain sudah atau sedang terbit, atau statusnya tidak pasti; dicatat di tanda terima",
    )
    parser.add_argument("--url", default=os.environ.get("VE_INTAKE_URL"))
    parser.add_argument("--token-file", type=Path, default=os.environ.get("VE_TOKEN_FILE"))
    parser.add_argument("--ca-file", default=os.environ.get("VE_CA_FILE"))
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    if args.allow_after_publication and args.all:
        parser.error("--allow-after-publication hanya untuk handoff yang disebut satu per satu, bukan --all")
    if args.audit:
        if args.all or args.handoff_id or args.master or args.media_dir:
            parser.error("--audit tidak dapat digabung dengan pengiriman")
        print(render_audit(audit(args.root)))
        return 0
    if bool(args.handoff_id) == args.all:
        parser.error("sebut handoff atau pakai --all")
    if args.master and (args.all or len(args.handoff_id) != 1):
        parser.error("--master berlaku untuk tepat satu handoff")
    if args.master and args.find_master:
        parser.error("pilih --master atau --find-master")
    if not (args.url and args.token_file and args.token_file.is_file()):
        print("gerbang teknis: VE_INTAKE_URL atau VE_TOKEN_FILE belum tersedia", file=sys.stderr)
        return 2
    context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None
    failed = 0
    for handoff_id in pending(args.root) if args.all else args.handoff_id:
        decision = evaluate_gates.evaluate(args.root, handoff_id)
        if decision["outcome"] != "AUTO_ACCEPT":
            reasons = "; ".join(
                f"{g['gate']}: {g['reason']}" for g in decision["gates"] if g["result"] != "PASS"
            )
            print(f"{handoff_id}: {decision['outcome']}, tidak dikirim ({reasons})")
            failed += not args.all  # pada --all, paket yang belum lolos bukan kegagalan run
            continue
        token = args.token_file.read_text().strip()
        block = publication_block(args.root, handoff_id, decision["package_revision"], args.url, token, context)
        if block and not args.allow_after_publication:
            print(f"{handoff_id}: tidak dikirim, video sudah atau sedang terbit ({block})")
            failed += not args.all  # pada --all, video yang sudah terbit bukan kegagalan run
            continue
        if block:
            decision = {**decision, "override": {"after_publication": block}}
        final = finality_block(args.root, handoff_id, args.url, token, context)
        if final:
            print(f"{handoff_id}: tidak dikirim, {final}")
            failed += not args.all  # pada --all, Video final bukan kegagalan run
            continue
        master = args.master
        if args.find_master and not master:
            scenes = build_bundle.handoff(args.root, handoff_id)[1]
            master = find_master(args.find_master, scenes["deliverable_id"], decision["package_revision"])
        try:
            if master:
                status, text = send_master(args.root, handoff_id, master, args.url, token, context)
            else:
                status, text = send(args.root, handoff_id, args.url, token, context, args.media_dir)
        except (
            build_bundle.BundleError,
            submit_handoff.SubmitError,
            OSError,
            KeyError,
            StopIteration,
            ValueError,
        ) as exc:
            print(f"{handoff_id}: gagal: {exc}", file=sys.stderr)
            failed += 1
            continue
        print(f"{handoff_id}: HTTP {status}: {text}")
        if written := record(args.root, decision, status, text):
            print(f"{handoff_id}: dicatat di {written.relative_to(args.root)}")
        if status in (200, 201):  # status "not_found" lama sudah tidak berlaku
            status_path(args.root, handoff_id, decision["package_revision"]).unlink(missing_ok=True)
        failed += status not in (200, 201)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
