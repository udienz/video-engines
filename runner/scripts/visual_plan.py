#!/usr/bin/env python3
"""Validasi, aturan, dan metrik Visual Plan (visual-plan.v1).

Rencana disimpan di `video.visual_plan` pada deliverables/*.scenes.json. Skemanya di
schemas/visual-plan.v1.schema.json; modul ini memeriksa struktur tanpa pustaka luar dan
menerapkan aturan yang tidak bisa dinyatakan skema. Rancangan:
docs/architecture/visual-density-rhythm-planner.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from math import gcd
from pathlib import Path
from typing import Any

import template_catalog
from video_manifest import VIDEO_ID

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "visual-planner.json"

KINDS = (
    "footage_evidence", "footage_illustrative", "archival_image", "animation_scientific",
    "animation_explanatory", "data_viz", "motion_graphic", "still_image",
)
FOOTAGE_KINDS = ("footage_evidence", "footage_illustrative", "archival_image")
EVIDENCE_KINDS = ("footage_evidence", "archival_image")
ANIMATION_KINDS = ("animation_scientific", "animation_explanatory")
DATA_KINDS = ("data_viz", "motion_graphic")
ILLUSTRATIVE_KINDS = ("footage_illustrative", "still_image")
MEDIA_TYPES = ("video", "photo", "graphic")
STATUSES = ("planned", "resolved", "blocked", "needs_review")
FACTUALITY = ("konseptual", "ilustratif", "rekonstruksi", "data-derived", "observasi")
TRANSITIONS = ("cut", "crossfade", "dip")
UNASSIGNED = "UNASSIGNED"  # claim_ref yang belum ditautkan ke claim ledger


def load_config(path: Path = CONFIG_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def plan_of(document: dict) -> dict | None:
    """Rencana dari berkas adegan (video.visual_plan) atau dokumen rencana itu sendiri."""
    if "scenes" in document and "schema_version" in document and "plan_id" in document:
        return document
    video = document.get("video")
    return video.get("visual_plan") if isinstance(video, dict) else None


def aspect(width: int, height: int) -> str:
    divisor = gcd(width, height)
    return f"{width // divisor}:{height // divisor}"


def shots_of(plan: dict) -> list[tuple[dict, dict]]:
    return [(scene, shot) for scene in plan["scenes"] for shot in scene["shots"]]


def spoken_at(text: str, narration: str) -> int | None:
    """Indeks kata narasi tempat teks layar diucapkan: median kemunculan pertama kata (5 huruf ke
    atas) yang sama. None bila kurang dari dua kata sama, karena itu terlalu lemah untuk dinilai."""
    words = [w.strip(".,:;!?\"'()“”‘’").lower() for w in narration.split()]
    wanted = {w.lower() for w in re.findall(r"\w{5,}", text)}
    found = sorted(words.index(w) for w in wanted if w in words)
    return found[len(found) // 2] if len(found) > 1 else None


def validate(plan) -> list[str]:
    """Galat struktur, dengan jalur kolom. Daftar kosong berarti struktur sah."""
    errors: list[str] = []
    cfg = load_config()

    def need(obj, key, kinds, where):
        if not isinstance(obj, dict) or key not in obj:
            errors.append(f"{where}.{key}: wajib ada")
            return None
        value = obj[key]
        if isinstance(value, bool) and bool not in kinds:
            errors.append(f"{where}.{key}: tipe salah")
            return None
        if not isinstance(value, kinds):
            errors.append(f"{where}.{key}: tipe salah")
            return None
        return value

    def one_of(value, options, where):
        if value is not None and value not in options:
            errors.append(f"{where}: {value!r} bukan salah satu dari {list(options)}")

    if not isinstance(plan, dict):
        return ["rencana harus berupa objek"]
    if plan.get("schema_version") != 1:
        errors.append("schema_version: harus 1")
    for key in ("plan_id", "language"):
        need(plan, key, (str,), "plan")
    one_of(need(plan, "profile", (str,), "plan"), cfg["profiles"], "plan.profile")
    one_of(need(plan, "timing_basis", (str,), "plan"), ("estimate", "voice"), "plan.timing_basis")
    one_of(need(plan, "fps", (int,), "plan"), (24, 25, 30), "plan.fps")
    for key in ("width", "height"):
        need(plan, key, (int,), "plan")
    value = need(plan, "deliverable_id", (str,), "plan")
    if value is not None and not value.startswith("DEL-"):
        errors.append("plan.deliverable_id: harus diawali DEL-")
    value = need(plan, "handoff_id", (str,), "plan")
    if value is not None and not (value.startswith("PH-") or VIDEO_ID.match(value)):
        errors.append("plan.handoff_id: harus diawali PH- atau berupa video_id")
    scenes = need(plan, "scenes", (list,), "plan")
    if not scenes:
        errors.append("plan.scenes: butuh minimal satu scene")
        return errors
    for scene in scenes:
        where = f"scene {scene.get('id')!r}" if isinstance(scene, dict) else "scene"
        need(scene, "id", (str,), where)
        need(scene, "role", (str,), where)
        for key in ("start_ms", "end_ms"):
            need(scene, key, (int,), where)
        shots = need(scene, "shots", (list,), where)
        if not shots:
            errors.append(f"{where}.shots: butuh minimal satu shot")
            continue
        for shot in shots:
            errors += _validate_shot(shot)
    return errors


def _validate_shot(shot) -> list[str]:
    errors: list[str] = []
    where = f"shot {shot.get('id')!r}" if isinstance(shot, dict) else "shot"

    def bad(message):
        errors.append(f"{where}: {message}")

    if not isinstance(shot, dict):
        return ["shot harus berupa objek"]
    for key in ("id", "purpose"):
        if not isinstance(shot.get(key), str):
            bad(f"{key} wajib berupa teks")
    kind = shot.get("kind")
    if kind not in KINDS:
        bad(f"kind {kind!r} tidak dikenal")
    if not isinstance(shot.get("evidence_required"), bool):
        bad("evidence_required wajib berupa boolean")
    timing = shot.get("timing")
    if not isinstance(timing, dict):
        bad("timing wajib ada")
    else:
        for key in ("start_ms", "end_ms", "duration_ms"):
            if not isinstance(timing.get(key), int) or isinstance(timing.get(key), bool):
                bad(f"timing.{key} wajib berupa bilangan bulat")
        anchor = (timing.get("sync") or {}).get("anchor") if isinstance(timing.get("sync"), dict) else None
        if not isinstance(anchor, dict) or not isinstance(anchor.get("scene"), str) or not all(
            isinstance(anchor.get(k), int) for k in ("word_from", "word_to")
        ):
            bad("timing.sync.anchor butuh scene, word_from, word_to")
    asset = shot.get("asset")
    if not isinstance(asset, dict):
        bad("asset wajib ada")
    else:
        if asset.get("status") not in STATUSES:
            bad(f"asset.status {asset.get('status')!r} tidak dikenal")
        if asset.get("factuality_label") not in FACTUALITY:
            bad(f"asset.factuality_label {asset.get('factuality_label')!r} tidak dikenal")
        if asset.get("media_type") is not None and asset["media_type"] not in MEDIA_TYPES:
            bad(f"asset.media_type {asset['media_type']!r} tidak dikenal")
        if kind in FOOTAGE_KINDS and asset.get("media_type") not in ("video", "photo"):
            bad("footage dan arsip wajib punya asset.media_type video atau photo")
    transition = shot.get("transition_in")
    if not isinstance(transition, dict) or transition.get("type") not in TRANSITIONS or not isinstance(
        transition.get("duration_ms"), int
    ):
        bad("transition_in butuh type (cut, crossfade, dip) dan duration_ms")
    if kind in ANIMATION_KINDS:
        brief = shot.get("animation_brief")
        needed = ("concept", "emphasis", "motion", "aspect", "narration_link")
        if not isinstance(brief, dict) or any(k not in brief for k in needed):
            bad(f"animasi butuh animation_brief dengan {', '.join(needed)}")
        elif "render" in brief:
            render = brief["render"]
            if not isinstance(render, dict) or render.get("mode") not in ("3d", "2d"):
                bad("animation_brief.render.mode harus 3d atau 2d")
            elif render["mode"] == "3d" and not (isinstance(render.get("template"), str) and render["template"]):
                bad("animation_brief.render.template wajib untuk mode 3d")
    fallback = shot.get("fallback")
    if fallback is not None:
        if not isinstance(fallback, dict) or fallback.get("kind") not in KINDS + ("blocked",):
            bad("fallback.kind tidak dikenal")
    return errors


# ------------------------------------------------------------------ aturan

def rules(plan: dict, cfg: dict | None = None) -> list[dict]:
    """Pelanggaran aturan rancangan. Plan harus lolos validate() lebih dulu."""
    cfg = cfg or load_config()
    out: list[dict] = []

    def hit(code, shot, message):
        out.append({"rule": code, "shot": shot["id"] if shot else None, "message": message})

    previous_end = 0
    for scene in plan["scenes"]:
        shots = scene["shots"]
        if scene["start_ms"] != previous_end:
            hit("timing", None, f"{scene['id']}: mulai {scene['start_ms']} ms, seharusnya {previous_end} ms")
        previous_end = scene["end_ms"]
        if shots[0]["timing"]["start_ms"] != scene["start_ms"] or shots[-1]["timing"]["end_ms"] != scene["end_ms"]:
            hit("timing", None, f"{scene['id']}: shot tidak menutupi seluruh scene")
        cursor, word = scene["start_ms"], 0
        for shot in shots:
            t = shot["timing"]
            anchor = t["sync"]["anchor"]
            if t["start_ms"] != cursor:
                hit("timing", shot, f"mulai {t['start_ms']} ms, seharusnya {cursor} ms")
            if t["duration_ms"] != t["end_ms"] - t["start_ms"] or t["duration_ms"] <= 0:
                hit("timing", shot, "duration_ms tidak sama dengan end_ms - start_ms")
            if anchor["scene"] != scene["id"] or anchor["word_from"] != word or anchor["word_to"] <= anchor["word_from"]:
                hit("sync", shot, f"anchor kata tidak menyambung (harus mulai di kata {word})")
            cursor, word = t["end_ms"], anchor["word_to"]
            duration = t["duration_ms"]
            if duration > cfg["max_shot_ms"]:
                hit("duration", shot, f"{duration} ms melebihi batas {cfg['max_shot_ms']} ms")
            if duration < cfg["min_shot_ms"] and len(shots) > 1:
                hit("duration", shot, f"{duration} ms di bawah batas {cfg['min_shot_ms']} ms")
            text = shot.get("screen_text")
            if text:
                needed = cfg["reading"]["base_ms"] + cfg["reading"]["per_word_ms"] * len(text.split())
                if duration < needed:
                    hit("reading", shot, f"teks layar butuh {needed} ms, shot hanya {duration} ms")

    ordered = [shot for _, shot in shots_of(plan)]
    for shot in ordered:
        if str(shot["asset"].get("ref")).startswith("AST-AI-") and (
            shot["kind"] in EVIDENCE_KINDS or shot.get("evidence_required")
        ):
            hit("evidence", shot, "gambar buatan AI tidak boleh menjadi bukti")
    run = 0
    for shot in ordered:
        run = run + 1 if shot["timing"]["duration_ms"] < cfg["fast_cut_ms"] else 0
        if run > cfg["max_fast_run"]:
            hit("pacing", shot, f"lebih dari {cfg['max_fast_run']} potongan cepat berturut-turut")

    positions: dict[str, list[int]] = defaultdict(list)
    for index, shot in enumerate(ordered):
        ref = shot["asset"].get("ref")
        if ref and not ref.startswith("3d:"):  # a 3D shot is drawn from a template; params and camera make each one different
            positions[ref].append(index)
    by_index = dict(enumerate(ordered))
    for ref, places in positions.items():
        if len(places) > cfg["max_asset_uses"]:
            hit("repetition", by_index[places[-1]], f"{ref} dipakai {len(places)} kali (batas {cfg['max_asset_uses']})")
        for a, b in zip(places, places[1:]):
            if b - a < cfg["min_reuse_gap_shots"] and not by_index[b].get("callback"):
                hit("repetition", by_index[b], f"{ref} dipakai ulang setelah {b - a} shot (minimal {cfg['min_reuse_gap_shots']})")

    ratio = aspect(plan["width"], plan["height"])
    for shot in ordered:
        kind, asset = shot["kind"], shot["asset"]
        if kind == "footage_illustrative" and asset["factuality_label"] != "ilustratif":
            hit("evidence", shot, "footage ilustratif harus berlabel ilustratif")
        if kind in EVIDENCE_KINDS and asset["factuality_label"] != "observasi":
            hit("evidence", shot, "footage bukti dan arsip harus berlabel observasi")
        if shot["evidence_required"] and kind in ILLUSTRATIVE_KINDS:
            hit("evidence", shot, "klaim bukti tidak boleh memakai visual ilustratif")
        fallback = shot.get("fallback")
        if shot["evidence_required"] and fallback and fallback["kind"] in ILLUSTRATIVE_KINDS:
            hit("evidence", shot, "fallback shot bukti tidak boleh visual ilustratif")
        if kind in DATA_KINDS and asset["factuality_label"] == "data-derived" and not asset.get("claim_ref"):
            hit("evidence", shot, "visual data wajib punya claim_ref")
        if asset["status"] == "resolved":
            if not asset.get("ref"):
                hit("asset", shot, "asset berstatus resolved tanpa ref")
            if kind in FOOTAGE_KINDS:
                provenance = asset.get("provenance") or {}
                if not provenance.get("source_and_provenance") or not provenance.get("rights_and_license"):
                    hit("asset", shot, "footage resolved butuh provenance dan hak")
        brief = shot.get("animation_brief")
        if brief and brief["aspect"] != ratio:
            hit("animation", shot, f"aspek animasi {brief['aspect']} berbeda dari video {ratio}")
        if brief and (brief.get("render") or {}).get("mode") == "3d":
            three_d_rules(shot, brief["render"], hit)
    return out


THREE_D_EVIDENCE_LABELS = ("konseptual", "rekonstruksi", "data-derived")  # a drawing is not an observation


def three_d_rules(shot: dict, render: dict, hit) -> None:
    """Rules for one shot drawn as 3D: the template exists, its parameters and duration fit, and a drawing is not
    offered as evidence. Messages are in English because the catalogue is shared with video-engines."""
    manifest = template_catalog.catalog().get(render["template"])
    if manifest is None:
        known = ", ".join(sorted(template_catalog.catalog()))
        hit("3d_unknown_template", shot, f"template {render['template']!r} is not in the catalogue ({known})")
        return
    for problem in template_catalog.check_params(manifest, render.get("params")):
        hit("3d_params", shot, problem)
    if shot["kind"] not in manifest["kinds"]:
        hit("3d_kind", shot, f"{render['template']} is for {', '.join(manifest['kinds'])}, not {shot['kind']}")
    duration = shot["timing"]["duration_ms"]
    # a short shot is no reason to give up 3D: min_ms is advice about readability, only max_ms is a limit
    if duration > manifest["max_ms"]:
        hit("3d_duration", shot, f"{duration} ms is longer than the {manifest['max_ms']} ms {render['template']} can fill")
    if shot["transition_in"] != {"type": "cut", "duration_ms": 0}:
        hit("3d_transition", shot, "a production 3D shot requires a zero-duration cut")
    if shot["evidence_required"] and shot["asset"]["factuality_label"] not in THREE_D_EVIDENCE_LABELS:
        hit("3d_evidence", shot, "a 3D drawing cannot carry a shot that needs evidence (label observasi or ilustratif)")


def holds(plan: dict) -> list[str]:
    """Alasan rencana belum bisa lolos otomatis: asset belum beres (belum dicari, diblokir, atau
    perlu review) atau klaim belum tertaut."""
    reasons = []
    for _scene, shot in shots_of(plan):
        asset = shot["asset"]
        if asset["status"] != "resolved":
            reasons.append(f"{shot['id']}: asset {asset['status']}")
        if asset.get("claim_ref") == UNASSIGNED:
            reasons.append(f"{shot['id']}: claim_ref belum ditautkan ke claim ledger")
    return reasons


def review(document: dict, cfg: dict | None = None) -> list[str]:
    """Pemeriksaan penuh sebuah berkas adegan. Daftar kosong berarti lolos."""
    plan = plan_of(document)
    if plan is None:
        return []
    errors = validate(plan)
    if errors:
        return [f"struktur: {e}" for e in errors[:5]]
    problems = [f"{p['rule']}: {p['shot'] or 'plan'} {p['message']}" for p in rules(plan, cfg)]
    scenes = document.get("scenes", [])
    if [s["id"] for s in scenes] != [s["id"] for s in plan["scenes"]]:
        problems.append("scene rencana tidak sama dengan scene berkas adegan")
    else:
        for source, planned in zip(scenes, plan["scenes"]):
            words = len(source["narration"].split())
            if planned["shots"][-1]["timing"]["sync"]["anchor"]["word_to"] != words:
                problems.append(f"coverage: {source['id']} tidak menutupi {words} kata narasi")
    for key in ("handoff_id", "deliverable_id", "fps", "width", "height"):
        if key in document and document[key] != plan[key]:
            problems.append(f"identitas: {key} berbeda dari berkas adegan")
    return problems + holds(plan)


# ------------------------------------------------------------------ metrik

def metrics(plan: dict) -> dict:
    pairs = shots_of(plan)
    shots = [shot for _, shot in pairs]
    durations = [s["timing"]["duration_ms"] for s in shots]
    total_ms = plan["scenes"][-1]["end_ms"]
    minutes = total_ms / 60000
    mix: Counter[str] = Counter()
    for shot in shots:
        kind, media = shot["kind"], shot["asset"].get("media_type")
        if kind in FOOTAGE_KINDS:
            mix["footage_photo" if media == "photo" else "footage_video"] += 1
        elif kind in ANIMATION_KINDS:
            mix["animation"] += 1
        elif kind in DATA_KINDS:
            mix["motion_graphic"] += 1
        else:
            mix["graphic_still"] += 1
    refs = Counter(s["asset"]["ref"] for s in shots if s["asset"].get("ref"))
    three_d = [s for s in shots if ((s.get("animation_brief") or {}).get("render") or {}).get("mode") == "3d"]
    result = {
        "scene_count": len(plan["scenes"]),
        "shot_count": len(shots),
        "avg_shot_ms": round(sum(durations) / len(durations)),
        "min_shot_ms": min(durations),
        "max_shot_ms": max(durations),
        "shots_per_minute": round(len(shots) / minutes, 1),
        "visual_change_rate": round((len(shots) - 1) / minutes, 1),
        "mix": dict(mix),
        "diversity": round(len({s["kind"] for s in shots}) / len(KINDS), 2),
        "asset_reuses": sum(c - 1 for c in refs.values()),
        "unresolved": sum(1 for s in shots if s["asset"]["status"] in ("blocked", "needs_review")),
    }
    if three_d:  # reported, not capped; render cost per template is measured later
        ms = sum(s["timing"]["duration_ms"] for s in three_d)
        result.update(three_d_shots=len(three_d), three_d_ms=ms, three_d_share=round(ms / total_ms, 3))
    return result


def animation_requests(plan: dict) -> list[dict]:
    """Permintaan untuk Animation Planner: satu per shot animasi, dengan durasi dan hubungan narasi."""
    out = []
    for scene, shot in shots_of(plan):
        if shot["kind"] in ANIMATION_KINDS:
            out.append({
                "shot_id": shot["id"], "scene": scene["id"], "kind": shot["kind"],
                "duration_ms": shot["timing"]["duration_ms"], "anchor": shot["timing"]["sync"]["anchor"],
                **shot["animation_brief"],
            })
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("file", type=Path, help="berkas adegan atau berkas rencana")
    args = parser.parse_args(argv)
    document = json.loads(args.file.read_text(encoding="utf-8"))
    plan = plan_of(document)
    if plan is None:
        print("tidak ada video.visual_plan", file=sys.stderr)
        return 1
    is_plan = "plan_id" in document and "schema_version" in document
    if is_plan:
        problems = [f"struktur: {e}" for e in validate(plan)]
        if not problems:
            problems = [f"{p['rule']}: {p['shot']} {p['message']}" for p in rules(plan)] + holds(plan)
    else:
        problems = review(document)
    result: dict[str, Any] = {"problems": problems}
    if not validate(plan):
        result["metrics"] = metrics(plan)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
