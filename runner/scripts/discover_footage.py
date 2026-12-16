#!/usr/bin/env python3
"""Cari footage (video dan foto) untuk shot Visual Plan, verifikasi lisensi, dan tautkan ke shot.

Folder lokal memakai --provider-dir. Untuk provider daring, gunakan judge_footage.py
candidates lalu apply setelah penilaian visual.

Kandidat: id, media_type (video atau photo), file, source_url, holder, license, commercial_use,
access_date, tags, dan opsional attribution. Kandidat hanya dipakai bila lisensinya ada di
config/visual-planner.json, penggunaan komersial diizinkan, dan semua field provenance terisi.

Bila tidak ada kandidat yang sah: coba query dan provider lain, lalu bentuk media lain (video dan
foto saling menggantikan, label tetap). Shot ilustratif memakai fallback-nya (mis. animasi).
Shot bukti tidak pernah diganti visual ilustratif: statusnya `blocked` atau `needs_review`.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import os
import shutil
import ssl
import sys
from pathlib import Path

import footage_engine
import footage_providers
import plan_visuals
import visual_plan as vp


class DiscoveryError(Exception):
    pass


class CandidateUnavailable(DiscoveryError):
    """Satu kandidat tidak bisa diambil (unduhan gagal, terlalu besar, tipe tidak didukung). Kandidat
    berikutnya dicoba; run tidak berhenti."""


class LocalFolderProvider:
    """Folder berisi index.json (daftar kandidat) dan berkas medianya."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.name = f"folder:{self.folder.name}"
        data = json.loads((self.folder / "index.json").read_text(encoding="utf-8"))
        self.items = data["items"] if isinstance(data, dict) else data

    def search(self, query: str, media_type: str | None = None) -> list[dict]:
        tokens = {t for t in re.findall(r"\w+", query.lower()) if len(t) >= 3}
        found = []
        for item in self.items:
            if media_type and item.get("media_type") != media_type:
                continue
            score = len(tokens & {t.lower() for t in item.get("tags", [])})
            if score:
                found.append({**item, "score": score, "provider": self.name, "folder": str(self.folder)})
        return sorted(found, key=lambda c: (-c["score"], c["id"]))


def verify(candidate: dict, cfg: dict) -> list[str]:
    """Masalah lisensi dan provenance kandidat. Daftar kosong berarti boleh dipakai."""
    problems = []
    footage = cfg["footage"]
    for key in footage["required_fields"]:
        if not candidate.get(key):
            problems.append(f"field {key} kosong")
    license_ = (candidate.get("license") or "").upper()
    if license_ and license_ not in {x.upper() for x in footage["allowed_licenses"]} and not any(
        re.fullmatch(p, license_) for p in footage.get("allowed_license_patterns", [])
    ):
        problems.append(f"lisensi {candidate['license']!r} tidak ada di daftar izin")
    if any(license_.startswith(p) for p in footage.get("attribution_required_prefixes", [])) and not candidate.get("attribution"):
        problems.append("lisensi mewajibkan atribusi, tetapi atribusi kosong")
    problems += [f"ditandai: {flag}" for flag in candidate.get("flags") or []]
    if "download_url" in candidate and not footage_providers.safe_url(str(candidate["download_url"])):
        problems.append("alamat unduhan tidak aman")
    if candidate.get("commercial_use") is not True:
        problems.append("penggunaan komersial tidak dipastikan")
    if candidate.get("media_type") not in ("video", "photo"):
        problems.append("media_type bukan video atau photo")
    folder = candidate.get("folder")
    if folder and not (Path(folder) / candidate.get("file", "")).is_file():
        problems.append("berkas media tidak ada")
    return problems


def resolve(asset: dict, best: dict, ref: str, queries: list[str], providers: list[str]) -> None:
    """Tautkan shot ke kandidat terpilih: status resolved, ref, dan provenance dari kandidatnya."""
    asset.update(
        status="resolved", ref=ref, media_type=best["media_type"],
        provenance={
            "asset_origin_type": "licensed_source",
            "source_and_provenance": f"{best['source_url']}; {best['holder']}; diakses {best['access_date']}"
                                     + (f"; {best['attribution']}" if best.get("attribution") else ""),
            "rights_and_license": f"{best['license']}; penggunaan komersial diizinkan",
        },
    )
    asset["search"] = {"queries": queries, "providers": providers}


def _other(media: str) -> str:
    return "photo" if media == "video" else "video"


def discover(plan: dict, providers: list, cfg: dict | None = None, acquire=None) -> tuple[dict, list[dict]]:
    """Isi asset shot footage yang masih `planned`. Mengembalikan (rencana baru, laporan per shot).

    `acquire(candidate, scene, shot)` (opsional) menyimpan berkas kandidat. Bila melempar CandidateUnavailable,
    kandidat dicatat di `unavailable` pada laporan shot dan kandidat terbaik berikutnya dicoba."""
    if any(isinstance(provider, footage_engine.EngineProvider) for provider in providers):
        raise DiscoveryError(
            "Kandidat Video Engines wajib melewati penilaian visual: gunakan "
            "judge_footage.py candidates/apply, bukan discover_footage.py."
        )
    if any(isinstance(p, (footage_providers.Nasa, footage_providers.Openverse,
                          footage_providers.WikimediaCommons)) for p in providers):
        raise DiscoveryError("Gunakan judge_footage.py candidates --provider <nama>, lalu apply setelah dinilai.")
    cfg = cfg or vp.load_config()
    plan = copy.deepcopy(plan)
    ratio = vp.aspect(plan["width"], plan["height"])
    positions: dict[str, list[int]] = {}  # ref -> urutan shot yang memakainya
    for index, (_, shot) in enumerate(vp.shots_of(plan)):
        if shot["asset"].get("ref"):
            positions.setdefault(shot["asset"]["ref"], []).append(index)
    report = []
    unavailable: dict[str, str] = {}  # id kandidat yang gagal diambil di run ini: tidak dicoba lagi di shot lain
    for index, (scene, shot) in enumerate(vp.shots_of(plan)):
        asset = shot["asset"]
        if shot["kind"] not in vp.FOOTAGE_KINDS or asset["status"] != "planned":
            continue
        original = asset["media_type"]
        entry = {"shot": shot["id"], "rejected": [], "result": None}
        report.append(entry)
        queries = (asset.get("search") or {}).get("queries") or [" ".join(plan_visuals.keywords(shot["purpose"])[:5])]
        for media in (original, _other(original)):
            valid = []
            for query in queries:
                for provider in providers:
                    try:
                        if hasattr(provider, "search_shot"):
                            found = provider.search_shot(shot, query, media)
                        else:
                            found = provider.search(query, media)
                    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                        entry.setdefault("errors", []).append(f"{provider.name}: {type(exc).__name__}: {exc}")
                        continue
                    for candidate in found:
                        problems = verify(candidate, cfg)
                        if problems:
                            entry["rejected"].append({"id": candidate["id"], "problems": problems})
                        elif all(candidate["id"] != v["id"] for v in valid):
                            valid.append(candidate)
            def uses(c):
                return positions.get("AST-" + c["id"].upper(), [])

            ready = [c for c in valid if c["id"] not in unavailable and len(uses(c)) < cfg["max_asset_uses"]
                     and (not uses(c) or index - uses(c)[-1] >= cfg["min_reuse_gap_shots"])]
            for best in sorted(ready, key=lambda c: (len(uses(c)), -c["score"], c["id"])):
                if acquire:
                    try:
                        acquire(best, scene, shot)
                    except CandidateUnavailable as exc:
                        unavailable[best["id"]] = str(exc)
                        entry.setdefault("unavailable", []).append({"id": best["id"], "reason": str(exc)})
                        continue
                ref = "AST-" + best["id"].upper()
                positions.setdefault(ref, []).append(index)
                resolve(asset, best, ref, queries, sorted({p.name for p in providers}))
                entry["result"] = {"resolved": ref, "media_type": best["media_type"], "provider": best["provider"],
                                   "swapped_media": best["media_type"] != original}
                entry["candidate"] = best
                break
            if entry["result"]:
                break
        if entry["result"]:
            continue
        fallback = shot.get("fallback") or {}
        kind = fallback.get("kind")
        if kind == "blocked":
            asset["status"] = "blocked"
        elif kind in vp.ANIMATION_KINDS and not shot["evidence_required"]:
            anchor = shot["timing"]["sync"]["anchor"]
            shot["fallback_applied"] = {"from": shot["kind"], "reason": fallback.get("reason", "")}
            shot["kind"], shot["fallback"], shot["motion"] = kind, None, "none"
            shot["asset"] = {"status": "planned", "ref": None, "media_type": "graphic", "factuality_label": "konseptual"}
            shot["animation_brief"] = plan_visuals.animation_brief(
                scene["id"], anchor["word_from"], anchor["word_to"], shot["purpose"], kind, ratio
            )
        else:
            asset["status"] = "needs_review"
        entry["result"] = {"fallback": kind, "status": shot["asset"]["status"], "kind": shot["kind"]}
    return plan, report


def store(candidate: dict, manifest: Path, scene_id: str, factuality: str, media_dir: Path | None = None,
          cfg: dict | None = None, download=footage_providers.download, engine=None) -> str:
    """Simpan berkas kandidat dan kembalikan ID asset.

    Foto masuk ke folder manifest dan mendapat satu baris manifest (jadi ikut Git dan bisa masuk bundel).
    Video (MP4 tidak masuk Git) hanya ditulis ke `media_dir` tanpa baris manifest.
    Kandidat engines (`engine_sha256`) diambil dari engines dan dicocokkan dengan hash-nya.
    """
    cfg = cfg or vp.load_config()
    ref = "AST-" + candidate["id"].upper()
    if "engine_sha256" in candidate:
        if engine is None:
            raise DiscoveryError(f"{ref} berasal dari engines: beri klien engines")
        try:
            data, content_type = engine.fetch(candidate["engine_sha256"], candidate["media_type"])
        except footage_engine.EngineError as exc:
            raise CandidateUnavailable(f"{ref}: unduhan dari engines gagal: {exc}") from None
        if hashlib.sha256(data).hexdigest() != candidate["engine_sha256"]:
            raise DiscoveryError(f"{ref}: isi yang diterima bukan kandidat yang diminta (hash berbeda)")
        video = candidate["media_type"] == "video"
        if video and media_dir is None:
            raise DiscoveryError(f"{ref} adalah video: beri --media-dir (MP4 tidak masuk Git)")
        if len(data) > (cfg or vp.load_config())["footage"]["max_video_bytes" if video else "max_photo_bytes"]:
            raise CandidateUnavailable(f"{ref}: berkas lebih besar dari batas {'video' if video else 'foto'}")
        suffixes = {"video/mp4": ".mp4"} if video else {"image/jpeg": ".jpg", "image/png": ".png"}
        if content_type not in suffixes:
            raise CandidateUnavailable(f"{ref}: tipe {content_type!r} tidak didukung")
        name = candidate["id"] + suffixes[content_type]
    elif "download_url" not in candidate:
        source = Path(candidate["folder"]) / candidate["file"]
        data, name = source.read_bytes(), source.name
    else:
        video = candidate["media_type"] == "video"
        if video and media_dir is None:
            raise DiscoveryError(f"{ref} adalah video: beri --media-dir (MP4 tidak masuk Git)")
        limit = cfg["footage"]["max_video_bytes" if video else "max_photo_bytes"]
        try:
            data, content_type = download(candidate["download_url"], limit)
        except OSError as exc:
            raise CandidateUnavailable(f"{ref}: unduhan gagal: {exc}") from None
        suffixes = {"video/mp4": ".mp4", "video/webm": ".webm"} if video else {"image/jpeg": ".jpg", "image/png": ".png"}
        if content_type not in suffixes:
            raise CandidateUnavailable(f"{ref}: tipe {content_type!r} tidak didukung")
        name = candidate["id"] + suffixes[content_type]
    sha = hashlib.sha256(data).hexdigest()
    if candidate["media_type"] == "video":
        media_dir.mkdir(parents=True, exist_ok=True)
        (media_dir / name).write_bytes(data)
        return ref
    text = manifest.read_text(encoding="utf-8")
    existing = re.search(r"^\| " + re.escape(ref) + r" \| `[^`]+` \| \d+ \| `([0-9a-f]{64})` \|", text, re.M)
    if existing:
        if existing[1] != sha:
            raise DiscoveryError(f"{ref} sudah ada di manifest dengan isi berbeda")
        return ref
    (manifest.parent / name).write_bytes(data)
    row = f"| {ref} | `{name}` | {len(data)} | `{sha}` | footage {candidate['media_type']} | {factuality} | {scene_id} |\n"
    manifest.write_text(text.rstrip("\n") + "\n" + row, encoding="utf-8")
    return ref


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("scenes", type=Path, help="deliverables/*.scenes.json dengan video.visual_plan")
    parser.add_argument("--provider", action="append", default=[], help="gunakan judge_footage.py candidates --provider untuk sumber daring")
    parser.add_argument("--provider-dir", type=Path, action="append", default=[], help="folder lokal dengan index.json")
    parser.add_argument("--media-dir", type=Path, help="tempat video diunduh (di luar Git)")
    parser.add_argument("--engine", action="store_true", help="deprecated: gunakan scripts/judge_footage.py candidates agar kandidat dinilai sebelum dipilih")
    parser.add_argument("--engine-url", default=os.environ.get("VE_INTAKE_URL"), help="alamat API engines (VE_INTAKE_URL)")
    parser.add_argument("--token-file", type=Path, default=os.environ.get("VE_TOKEN_FILE"), help="berkas token pengirim (VE_TOKEN_FILE)")
    parser.add_argument("--ca-file", default=os.environ.get("VE_CA_FILE"), help="sertifikat root ingress (VE_CA_FILE)")
    parser.add_argument("--package-revision", help="revisi paket untuk permintaan engines (bawaan: revision di berkas adegan, lalu 1)")
    parser.add_argument("--round", type=int, default=0, choices=(0, 1, 2), help="0 permintaan pertama; 1 dan 2 setelah footage tidak cocok")
    parser.add_argument("--engine-clips", action="store_true", help="minta shot video sebagai klip (bundel versi 3; butuh --media-dir)")
    parser.add_argument("--all-providers", action="store_true", help="deprecated: jalankan provider keyless terpisah; kandidat engine wajib melalui judge_footage.py")
    parser.add_argument("--engine-provider", action="append", choices=("pixabay", "pexels"), help="urutan provider di engines (bawaan: pixabay, pexels)")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--write", action="store_true", help="simpan asset, manifest, dan rencana")
    args = parser.parse_args(argv)
    if args.all_providers:
        args.provider.append("all")
        args.engine = True
    if args.engine:
        print(
            "gagal: akuisisi Video Engines harus melalui scripts/judge_footage.py candidates "
            "agar kandidat dinilai sebelum dipilih",
            file=sys.stderr,
        )
        return 1
    try:
        document = json.loads(args.scenes.read_text(encoding="utf-8"))
        plan = vp.plan_of(document)
        if plan is None:
            raise DiscoveryError("tidak ada video.visual_plan; jalankan plan_visuals.py --write dulu")
        online, notes = footage_providers.providers_from_names(args.provider)
        for note in notes:
            print(note, file=sys.stderr)
        providers = [*online, *[LocalFolderProvider(d) for d in args.provider_dir]]
        engine = None
        if args.engine:
            if not args.engine_url or not args.token_file:
                raise DiscoveryError("--engine butuh VE_INTAKE_URL dan VE_TOKEN_FILE (atau --engine-url dan --token-file)")
            context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None
            engine = footage_engine.EngineClient(args.engine_url, Path(args.token_file).read_text().strip(), context)
            request = footage_engine.build_request(
                plan, document["handoff_id"], args.package_revision or str(document.get("revision") or "1"),
                args.round, vp.load_config(), tuple(args.engine_provider or footage_engine.DEFAULT_PROVIDERS), clips=args.engine_clips)
            if request is None:
                print("engines: tidak ada shot footage stok yang perlu diminta", file=sys.stderr)
            else:
                providers.append(footage_engine.EngineProvider(engine.request(request)))
        if not providers:
            raise DiscoveryError("tidak ada provider: beri --provider, --provider-dir, atau --engine")
        acquire = None
        if args.write:
            manifest = args.root / document["asset_manifest"]
            by_scene = {s["id"]: s for s in document["scenes"]}

            def acquire(candidate, scene, shot):
                ref = store(candidate, manifest, scene["id"], shot["asset"]["factuality_label"], args.media_dir, engine=engine)
                if candidate["media_type"] == "photo" and ref not in by_scene[scene["id"]]["assets"]:
                    by_scene[scene["id"]]["assets"].append(ref)  # foto lewat bundel v1; video lewat master MP4

        updated, report = discover(plan, providers, acquire=acquire)
        if args.write:
            document["video"]["visual_plan"] = updated
            args.scenes.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for entry in report:
            entry.pop("candidate", None)
    except (DiscoveryError, footage_engine.EngineError, OSError, KeyError, ValueError) as exc:
        print(f"gagal: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
