#!/usr/bin/env python3
"""Nilai kandidat footage dari engines terhadap narasi shot, tanpa manusia, dan catat keputusannya.

Alurnya (video-engines#183, video-editorial#63):

1. `candidates`: minta foto (dengan `--clips`, klip video untuk shot yang direncanakan video) dari engines untuk shot yang belum beres, periksa kandidat secara
   deterministik (lisensi, provenance, ukuran, rasio, pemakaian ulang), unduh yang lolos ke folder
   kerja, dan tulis `brief-rN.json`.
2. Penilai independen (agen `video-footage-judge`, konteks terpisah dari yang menulis kueri) melihat
   gambarnya (untuk klip: tiga bingkai pratinjau yang diambil ffmpeg), membandingkan dengan narasi shot, dan mengembalikan skor dan alasan per kandidat
   (`judgments-rN.json`). Modul ini tidak menilai gambar.
3. `apply`: pilih kandidat terbaik di atas batas skor, simpan ke manifest, tautkan ke shot, dan catat
   keputusan untuk audit (`production-handoffs/footage-audit/`). Shot tanpa kandidat lolos diminta
   ulang dengan kueri lain (maksimal `max_rounds` putaran). Setelah putaran terakhir shot itu diganti
   kartu teks buatan editorial. Paket tidak pernah ditahan untuk manusia karena footage.

Batas skor dan batas deterministik ada di config/visual-planner.json, bagian `judging`. Bukti dan
shot dengan `claim_ref` tidak pernah dari stok (footage_engine.wanted_shots).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

import discover_footage as df
import footage_engine as fe
import footage_providers as fp
import visual_plan as vp

SUFFIXES = {"image/jpeg": ".jpg", "image/png": ".png"}
PREVIEW_POINTS = (0.2, 0.5, 0.8)  # bagian panjang klip tempat bingkai pratinjau diambil


class JudgeError(Exception):
    pass


def settings(cfg: dict) -> dict:
    return cfg["judging"]


def narration_of(document: dict, shot: dict) -> tuple[str, str]:
    """Kata narasi yang dicakup shot, dan seluruh narasi scene-nya."""
    anchor = shot["timing"]["sync"]["anchor"]
    scene = next(s for s in document["scenes"] if s["id"] == anchor["scene"])
    words = scene["narration"].split()
    return " ".join(words[anchor["word_from"]:anchor["word_to"]]), scene["narration"]


def uses_of(plan: dict) -> dict[str, list[int]]:
    """ref -> urutan shot yang memakainya."""
    positions: dict[str, list[int]] = {}
    for index, (_, shot) in enumerate(vp.shots_of(plan)):
        if shot["asset"].get("ref"):
            positions.setdefault(shot["asset"]["ref"], []).append(index)
    return positions


def reusable(ref: str, index: int, positions: dict[str, list[int]], cfg: dict) -> bool:
    used = positions.get(ref, [])
    return len(used) < cfg["max_asset_uses"] and (not used or index - used[-1] >= cfg["min_reuse_gap_shots"])


def deterministic(candidate: dict, plan: dict, cfg: dict) -> list[str]:
    """Masalah yang tidak butuh mata: lisensi dan provenance (verify), resolusi, dan rasio."""
    problems = df.verify(candidate, cfg)
    limits = settings(cfg)
    width, height = candidate.get("width") or 0, candidate.get("height") or 0
    if width < limits["min_width"]:
        problems.append(f"lebar {width} px di bawah batas {limits['min_width']} px")
    if width and height:
        gap = (width / height) / (plan["width"] / plan["height"])
        if not 1 / limits["max_aspect_gap"] <= gap <= limits["max_aspect_gap"]:
            problems.append(f"rasio {width}x{height} terlalu jauh dari {plan['width']}x{plan['height']}")
    return problems


def _extension(candidate: dict) -> str:
    return SUFFIXES.get(candidate.get("mime_type", ""), ".jpg")


def preview_frames(clip: Path, duration: float, run=subprocess.run) -> list[str] | None:
    """Bingkai JPEG dari klip supaya penilai bisa melihatnya. None bila ffmpeg gagal: kandidat ditolak,
    karena klip yang tidak bisa dilihat tidak boleh dipilih."""
    if not isinstance(duration, (int, float)) or isinstance(duration, bool) or not 0 <= duration < 3600:
        return None
    names = []
    for number, point in enumerate(PREVIEW_POINTS, 1):
        target = clip.with_name(f"{clip.stem}-f{number}.jpg")
        try:
            # Klip adalah masukan tak tepercaya: baca hanya sebagai MP4 dari berkas lokal (tanpa playlist
            # atau alamat jaringan), dan hanya aliran video pertama, seperti worker render di engines.
            done = run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist",
                        "mov,mp4", "-f", "mov", "-ss", f"{duration * point:.2f}", "-i", str(clip),
                        "-map", "0:v:0", "-dn", "-sn", "-frames:v", "1", "-vf", "scale=640:-2", "-y", str(target)],
                       capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode != 0 or not target.is_file():
            return None
        names.append(target.name)
    return names


def probe_candidate(path: Path) -> tuple[int, int, float]:
    fmt = {".jpg": "jpeg_pipe", ".png": "png_pipe", ".mp4": "mov"}[path.suffix]
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", fmt,
         "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
         "-of", "json", str(path)], capture_output=True, timeout=15, check=True,
    )
    info = json.loads(result.stdout)
    stream = info["streams"][0]
    return stream["width"], stream["height"], float(info.get("format", {}).get("duration", 0))


def keyless_candidates(providers, entry, media, folder, cfg):
    seen = set()
    for query in entry["queries"] or [entry["purpose"]]:
        for source in providers:
            try:
                results = source.search(query, media)
            except (OSError, ValueError, KeyError) as exc:
                entry["error"] = f"{source.name}: {exc}"
                continue
            for item in results:
                ident = item["id"]
                if ident in seen:
                    continue
                seen.add(ident)
                problems = df.verify(item, cfg)
                if problems:
                    entry["rejected"].append({"id": ident, "problems": problems})
                    continue
                try:
                    limit = cfg["footage"]["max_video_bytes" if media == "video" else "max_photo_bytes"]
                    data, mime = fp.download(item["download_url"], limit)
                    suffix = ({"video/mp4": ".mp4"} if media == "video" else SUFFIXES)[mime]
                    digest = hashlib.sha256(data).hexdigest()
                    path = folder / (digest + suffix)
                    path.write_bytes(data)
                    width, height, duration = probe_candidate(path)
                except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as exc:
                    entry["rejected"].append({"id": ident, "problems": [str(exc)]})
                    continue
                local = dict(item, width=width, height=height, duration_seconds=duration,
                             folder=str(folder), file=path.name, sha256=digest, mime_type=mime)
                del local["download_url"]
                yield local


def gather(document: dict, plan: dict, provider, engine, cfg: dict, work: Path, round_: int,
           frames=preview_frames, clips=False) -> dict:
    """Kandidat yang lolos pemeriksaan deterministik, diunduh ke `work`, dan siap dinilai."""
    folder = work / f"r{round_}"
    folder.mkdir(parents=True, exist_ok=True)
    shots = []
    for shot in fe.wanted_shots(plan):
        focus, whole = narration_of(document, shot)
        entry = {"shot": shot["id"], "purpose": shot["purpose"], "narration": focus, "scene_narration": whole,
                 "queries": (shot["asset"].get("search") or {}).get("queries") or [],
                 "candidates": [], "rejected": [], "error": None}
        if engine is None:
            media = "video" if clips and shot["asset"]["media_type"] == "video" else "photo"
            candidates = keyless_candidates(provider, entry, media, folder, cfg)
        else:
            failure = provider.failures.get(shot["id"])
            if failure:
                entry["error"] = f"{failure['code']}: {failure['message']}"
            candidates = provider.by_shot.get(shot["id"], [])
        for candidate in candidates:
            problems = deterministic(candidate, plan, cfg)
            if problems:
                entry["rejected"].append({"id": candidate["id"], "problems": problems})
                continue
            video = candidate["media_type"] == "video"
            local = candidate
            if engine is not None:
                data, content_type = (engine.fetch(candidate["engine_sha256"], "video") if video
                                      else engine.fetch(candidate["engine_sha256"]))
                suffixes = {"video/mp4": ".mp4"} if video else SUFFIXES
                if hashlib.sha256(data).hexdigest() != candidate["engine_sha256"] or content_type not in suffixes:
                    entry["rejected"].append({"id": candidate["id"], "problems": ["berkas tidak cocok dengan hash atau tipenya"]})
                    continue
                name = f"{candidate['id']}{suffixes[content_type]}"
                (folder / name).write_bytes(data)
                local = {k: v for k, v in candidate.items() if k != "engine_sha256"}
                local.update(folder=str(folder), file=name, sha256=candidate["engine_sha256"], mime_type=content_type)
            if video:
                shown = frames(folder / local["file"], candidate.get("duration_seconds") or 0)
                if not shown:
                    entry["rejected"].append({"id": candidate["id"], "problems": ["pratinjau klip gagal dibuat (ffmpeg)"]})
                    continue
                local["frames"] = shown
            entry["candidates"].append(local)
            if engine is None and len(entry["candidates"]) >= fp.PER_PAGE:
                break
        shots.append(entry)
    return {"round": round_, "threshold": settings(cfg)["score_threshold"], "shots": shots}


def text_card(text: str, width: int, height: int) -> bytes:
    """Kartu teks SVG buatan editorial: dipakai bila tidak ada footage yang lolos penilaian."""
    per_line = max(10, int(width / 40))
    lines, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > per_line:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    lines.append(line)
    size = int(width / 17)
    top = height / 2 - (len(lines) - 1) * size * 0.65
    spans = "".join(f'<tspan x="{width // 2}" dy="{0 if i == 0 else int(size * 1.3)}">{escape(l)}</tspan>'
                    for i, l in enumerate(lines))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
            f'<rect width="100%" height="100%" fill="#111827"/>'
            f'<text x="{width // 2}" y="{top:.0f}" fill="#f9fafb" font-family="sans-serif" font-size="{size}" '
            f'font-weight="600" text-anchor="middle">{spans}</text></svg>\n').encode()


def load_judgments(path: Path) -> tuple[dict, dict[tuple[str, str], dict]]:
    """Penilaian dari penilai: skor 0 sampai 100, fits benar atau salah, dan alasan."""
    document = json.loads(path.read_text(encoding="utf-8"))
    judge = document.get("judge") or {}
    if not judge.get("agent") or not judge.get("context"):
        raise JudgeError("penilaian harus menyebut judge.agent dan judge.context (konteks terpisah)")
    by_key = {}
    for item in document.get("judgments", []):
        score = item.get("score")
        if not isinstance(score, (int, float)) or isinstance(score, bool) or not 0 <= score <= 100:
            raise JudgeError(f"skor {score!r} untuk {item.get('shot')}/{item.get('candidate')} harus 0 sampai 100")
        if not isinstance(item.get("fits"), bool) or not isinstance(item.get("reason"), str) or not item["reason"].strip():
            raise JudgeError(f"{item.get('shot')}/{item.get('candidate')}: fits (boolean) dan reason wajib ada")
        key = (item["shot"], item["candidate"])
        if key in by_key:
            raise JudgeError(f"penilaian duplikat untuk {key[0]}/{key[1]}")
        by_key[key] = item
    return judge, by_key


def decide(brief: dict, plan: dict, judgments: dict, cfg: dict) -> tuple[list[dict], dict]:
    """Per shot: kandidat terpilih (di atas batas skor, lolos pemakaian ulang) atau tidak ada."""
    threshold = brief["threshold"]
    positions = uses_of(plan)
    index_of = {shot["id"]: i for i, (_, shot) in enumerate(vp.shots_of(plan))}
    decisions = []
    for entry in brief["shots"]:
        index = index_of[entry["shot"]]
        scored = []
        for rank, candidate in enumerate(entry["candidates"]):
            judged = judgments.get((entry["shot"], candidate["id"]))
            scored.append({"candidate": candidate, "rank": rank, "score": judged["score"] if judged else 0,
                           "fits": judged["fits"] if judged else False,
                           "reason": judged["reason"] if judged else "tidak dinilai oleh penilai"})
        chosen = None
        for item in sorted(scored, key=lambda s: (-s["score"], s["rank"])):
            ref = "AST-" + item["candidate"]["id"].upper()
            if item["fits"] and item["score"] >= threshold and reusable(ref, index, positions, cfg):
                chosen = item
                positions.setdefault(ref, []).append(index)
                break
        decisions.append({"entry": entry, "scored": scored, "chosen": chosen})
    return decisions, positions


def apply_decisions(document: dict, plan: dict, decisions: list[dict], cfg: dict, manifest: Path, final: bool,
                    write: bool, media_dir: Path | None = None) -> tuple[dict, list[dict]]:
    """Tautkan pilihan ke rencana. Mengembalikan (rencana baru, catatan audit per shot)."""
    plan = json.loads(json.dumps(plan))
    by_id = {shot["id"]: (scene, shot) for scene, shot in vp.shots_of(plan)}
    scene_docs = {s["id"]: s for s in document["scenes"]}
    audit = []
    for decision in decisions:
        entry, chosen = decision["entry"], decision["chosen"]
        scene, shot = by_id[entry["shot"]]
        record = {
            "shot": entry["shot"], "narration": entry["narration"], "error": entry["error"],
            "rejected": entry["rejected"],
            "candidates": [{"id": s["candidate"]["id"], "provider": s["candidate"]["provider"],
                            "sha256": s["candidate"]["sha256"], "author": s["candidate"]["holder"],
                            "source_url": s["candidate"]["source_url"], "score": s["score"], "fits": s["fits"],
                            "reason": s["reason"]} for s in decision["scored"]],
            "outcome": None, "chosen": None,
        }
        audit.append(record)
        if chosen:
            candidate = chosen["candidate"]
            ref = "AST-" + candidate["id"].upper()
            queries = entry["queries"] or []
            source = candidate["provider"] if candidate["provider"] in fp.NAMES else "engine"
            df.resolve(shot["asset"], candidate, ref, queries, [source])
            if write:
                video = candidate["media_type"] == "video"
                if video and media_dir is None:
                    raise JudgeError(f"{entry['shot']} memilih klip: beri --media-dir (MP4 tidak masuk Git)")
                data = (Path(candidate["folder"]) / candidate["file"]).read_bytes()
                if hashlib.sha256(data).hexdigest() != candidate["sha256"]:
                    raise JudgeError("hash media berubah, ulangi penilaian")
                df.store(candidate, manifest, scene["id"], shot["asset"]["factuality_label"], media_dir, cfg=cfg)
                # Klip lewat bundel versi 3 (build_bundle --media-dir), bukan daftar gambar scene.
                if not video and ref not in scene_docs[scene["id"]]["assets"]:
                    scene_docs[scene["id"]]["assets"].append(ref)
            record.update(outcome="chosen", chosen=candidate["id"])
        elif final and (
            shot.get("evidence_required")
            or shot["asset"].get("factuality_label") == "observasi"
            or shot["kind"] in vp.EVIDENCE_KINDS
        ):
            # A failed search is not permission to fabricate evidence. Fail closed.
            shot["asset"].update(status="blocked", ref=None)
            record.update(outcome="blocked", chosen=None)
        elif final:
            ref = f"AST-CARD-{re.sub(r'[^A-Z0-9]+', '-', shot['id'].upper()).strip('-')}"
            text = (shot.get("screen_text") or entry["narration"])
            text = " ".join(text.split()[:14])
            shot["fallback_applied"] = {"from": shot["kind"], "reason": "tidak ada footage yang lolos penilaian"}
            shot["kind"] = "still_image"
            shot["asset"].update(
                status="resolved", ref=ref, media_type="graphic", factuality_label="konseptual",
                provenance={"asset_origin_type": "programmatic",
                            "source_and_provenance": "kartu teks dibuat editorial (scripts/judge_footage.py)",
                            "rights_and_license": "milik proyek, hak dilindungi"})
            if write:
                card = text_card(text, plan["width"], plan["height"])
                name = ref.lower() + ".svg"
                (manifest.parent / name).write_bytes(card)
                row = (f"| {ref} | `{name}` | {len(card)} | `{hashlib.sha256(card).hexdigest()}` | kartu teks "
                       f"| konseptual | {scene['id']} |\n")
                manifest.write_text(manifest.read_text(encoding="utf-8").rstrip("\n") + "\n" + row, encoding="utf-8")
                if ref not in scene_docs[scene["id"]]["assets"]:
                    scene_docs[scene["id"]]["assets"].append(ref)
            record.update(outcome="card", chosen=ref)
        else:
            record["outcome"] = "requery"
    return plan, audit


def write_audit(directory: Path, handoff_id: str, round_: int, judge: dict, threshold: int, audit: list[dict]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{handoff_id}-footage-r{round_}.json"
    path.write_text(json.dumps({
        "handoff_id": handoff_id, "round": round_, "threshold": threshold, "judge": judge,
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "shots": audit,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _engine_client(args) -> "fe.EngineClient":
    if not args.engine_url or not args.token_file:
        raise JudgeError("butuh VE_INTAKE_URL dan VE_TOKEN_FILE (atau --engine-url dan --token-file)")
    context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None
    return fe.EngineClient(args.engine_url, Path(args.token_file).read_text().strip(), context)


def cmd_candidates(args) -> int:
    document = json.loads(args.scenes.read_text(encoding="utf-8"))
    plan = vp.plan_of(document)
    if plan is None:
        raise JudgeError("tidak ada video.visual_plan")
    cfg = vp.load_config()
    if args.round > settings(cfg)["max_rounds"]:
        raise JudgeError(f"putaran {args.round} melebihi batas {settings(cfg)['max_rounds']}")
    request = fe.build_request(plan, document["handoff_id"], args.package_revision or str(document.get("revision") or "1"),
                               args.round, cfg, tuple(args.engine_provider or fe.DEFAULT_PROVIDERS), clips=args.clips)
    if request is None:
        print("tidak ada shot footage stok yang perlu diminta", file=sys.stderr)
        return 0
    if args.provider:
        if (args.work / f"judgments-r{args.round}.json").exists():
            raise JudgeError("Sudah ada penilaian untuk putaran ini. Gunakan folder kerja baru.")
        if args.engine_provider:
            raise JudgeError("Pilih --provider atau --engine-provider untuk satu putaran.")
        provider, _ = fp.providers_from_names(args.provider)
        engine = None
    else:
        engine = _engine_client(args)
        provider = fe.EngineProvider(engine.request(request))
    brief = gather(document, plan, provider, engine, cfg, args.work, args.round, clips=args.clips)
    path = args.work / f"brief-r{args.round}.json"
    path.write_text(json.dumps(brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"brief": str(path), "shots": [
        {"shot": s["shot"], "candidates": len(s["candidates"]), "rejected": len(s["rejected"]), "error": s["error"]}
        for s in brief["shots"]]}, ensure_ascii=False, indent=2))
    return 0


def cmd_apply(args) -> int:
    document = json.loads(args.scenes.read_text(encoding="utf-8"))
    plan = vp.plan_of(document)
    cfg = vp.load_config()
    brief = json.loads((args.work / f"brief-r{args.round}.json").read_text(encoding="utf-8"))
    eligible = {shot["id"]: shot for shot in fe.wanted_shots(plan)}
    for entry in brief["shots"]:
        if any(c["provider"] in fp.NAMES for c in entry["candidates"]):
            shot = eligible.get(entry["shot"])
            if not shot or narration_of(document, shot) != (entry["narration"], entry["scene_narration"]):
                raise JudgeError("Shot atau narasi berubah. Buat kandidat dan penilaian baru.")
    judge, judgments = load_judgments(args.work / f"judgments-r{args.round}.json")
    final = args.round >= settings(cfg)["max_rounds"]
    decisions, _ = decide(brief, plan, judgments, cfg)
    manifest = args.root / document["asset_manifest"]
    updated, audit = apply_decisions(document, plan, decisions, cfg, manifest, final, args.write, args.media_dir)
    summary = {"round": args.round, "final": final, "threshold": brief["threshold"],
               "chosen": [a["shot"] for a in audit if a["outcome"] == "chosen"],
               "requery": [a["shot"] for a in audit if a["outcome"] == "requery"],
               "cards": [a["shot"] for a in audit if a["outcome"] == "card"]}
    if args.write:
        document["video"]["visual_plan"] = updated
        args.scenes.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        summary["audit"] = str(write_audit(args.audit_dir, document["handoff_id"], args.round, judge, brief["threshold"], audit))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("candidates", "apply"):
        p = sub.add_parser(name)
        p.add_argument("scenes", type=Path, help="deliverables/*.scenes.json dengan video.visual_plan")
        p.add_argument("--work", type=Path, required=True, help="folder kerja (di luar Git): kandidat, brief, penilaian")
        p.add_argument("--round", type=int, default=0, choices=(0, 1, 2))
        p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
        if name == "candidates":
            p.add_argument("--provider", action="append", choices=(*fp.NAMES, "all"))
            p.add_argument("--engine-url", default=os.environ.get("VE_INTAKE_URL"))
            p.add_argument("--token-file", type=Path, default=os.environ.get("VE_TOKEN_FILE"))
            p.add_argument("--ca-file", default=os.environ.get("VE_CA_FILE"))
            p.add_argument("--package-revision")
            p.add_argument("--engine-provider", action="append", choices=("pixabay", "pexels"))
            p.add_argument("--clips", action="store_true", help="minta shot video sebagai klip (bundel versi 3)")
        else:
            p.add_argument("--audit-dir", type=Path, default=None, help="bawaan: production-handoffs/footage-audit di --root")
            p.add_argument("--write", action="store_true", help="simpan manifest, rencana, dan catatan audit")
            p.add_argument("--media-dir", type=Path, help="tempat klip terpilih disimpan (di luar Git)")
    args = parser.parse_args(argv)
    if args.command == "apply" and args.audit_dir is None:
        args.audit_dir = args.root / "production-handoffs" / "footage-audit"
    try:
        return {"candidates": cmd_candidates, "apply": cmd_apply}[args.command](args)
    except (JudgeError, fe.EngineError, df.DiscoveryError, OSError, KeyError, ValueError) as exc:
        print(f"gagal: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
