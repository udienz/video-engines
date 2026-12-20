#!/usr/bin/env python3
"""Susun Visual Plan (visual-plan.v1) dari berkas adegan: jumlah shot, jenis visual, durasi, transisi.

Dua mode waktu. Tanpa --voice-dir, durasi diperkirakan dari jumlah kata (timing_basis
"estimate"). Dengan --voice-dir (keluaran video-audio: voice.json dan words.json), batas shot
dikunci ke penanda kata suara (timing_basis "voice"). Hasilnya deterministik: masukan sama,
rencana sama. Rancangan: docs/architecture/visual-density-rhythm-planner.md.

Hasilnya draf. Planner tidak tahu ID klaim, jadi visual data dan bukti diberi claim_ref
"UNASSIGNED" yang menahan gerbang sampai penulis menautkannya ke claim ledger.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

import template_catalog
import visual_plan as vp

SENTENCE_END = re.compile(r"[.!?…][\"”')]*$")
CLAUSE_END = re.compile(r"[,;:–—][\"”')]*$")
YEAR = re.compile(r"\b(1\d{3}|20\d{2})\b")
STOPWORDS = {
    "yang", "dengan", "untuk", "pada", "dari", "dalam", "adalah", "karena", "ini", "itu", "akan",
    "juga", "sebagai", "oleh", "atau", "dan", "bisa", "saat", "para", "lebih",
}


class PlanError(Exception):
    pass


def features(text: str, cfg: dict) -> dict:
    low = text.lower()
    has = lambda key: any(re.search(r"\b" + re.escape(cue), low) for cue in cfg["cues"][key])  # noqa: E731
    years = [int(y) for y in YEAR.findall(low)]
    words = len(text.split())
    f = {
        "evidence": has("evidence") or bool(years),
        "data": bool(re.search(r"\d", YEAR.sub("", low))) or has("data"),
        "compare": has("compare"),
        "process": has("process"),
        "analogy": has("analogy"),
        "motion": has("motion"),
        "historic": any(y < 1990 for y in years),
        "words": words,
    }
    f["complexity"] = min(1.0, 0.2 + 0.4 * f["process"] + 0.2 * f["data"] + 0.2 * min(1.0, words / 20))
    return f


def choose(f: dict, profile: str, cfg: dict) -> tuple[str, str, str, bool, bool]:
    """(kind, media_type, factuality_label, evidence_required, needs_claim)."""
    illustrative = cfg["profiles"][profile]["illustrative_media"]
    if f["evidence"] and f["data"]:
        return "motion_graphic", "graphic", "data-derived", True, True
    if f["evidence"]:
        if f["historic"]:
            return "archival_image", "photo", "observasi", True, False
        media = "video" if f["motion"] or profile != "documentary" else "photo"
        return "footage_evidence", media, "observasi", True, False
    if f["process"]:
        kind = "animation_scientific" if profile == "science" and not f["analogy"] else "animation_explanatory"
        return kind, "graphic", "konseptual", False, False
    if f["data"]:
        return ("data_viz" if f["compare"] else "motion_graphic"), "graphic", "data-derived", True, True
    if f["words"] < 6:
        return "still_image", "graphic", "ilustratif", False, False
    return "footage_illustrative", illustrative, "ilustratif", False, False


# ------------------------------------------------------------ segmentasi

def sentences(words: list[str]) -> list[tuple[int, int]]:
    out, start = [], 0
    for i, word in enumerate(words):
        if SENTENCE_END.search(word):
            out.append((start, i + 1))
            start = i + 1
    if start < len(words):
        out.append((start, len(words)))
    return out


def split_range(words: list[str], a: int, b: int, k: int) -> list[tuple[int, int]]:
    """Bagi [a, b) menjadi k bagian, lebih suka batas klausa yang dekat dengan titik ideal."""
    clause = [i for i in range(a + 1, b) if CLAUSE_END.search(words[i - 1])]
    cuts = set()
    for j in range(1, k):
        ideal = a + (b - a) * j / k
        near = min(clause, key=lambda c: abs(c - ideal), default=None)
        cut = near if near is not None and abs(near - ideal) <= (b - a) / (2 * k) else round(ideal)
        if a < cut < b:
            cuts.add(cut)
    points = [a, *sorted(cuts), b]
    return list(zip(points, points[1:]))


def scene_ranges(words, span, profile, cfg) -> list[tuple[int, int]]:
    target = lambda a, b: cfg["profiles"][profile]["target_ms"] * (  # noqa: E731
        0.8 + 0.4 * features(" ".join(words[a:b]), cfg)["complexity"]
    )
    ranges: list[tuple[int, int]] = []
    for a, b in sentences(words):
        d, t = span(a, b), target(a, b)
        if (d > 1.5 * t or d > cfg["max_shot_ms"]) and b - a > 1:
            ranges += split_range(words, a, b, max(2, math.ceil(d / t)))
        else:
            ranges.append((a, b))
    merged = True
    while merged and len(ranges) > 1:
        merged = False
        for i, (a, b) in enumerate(ranges):
            if span(a, b) >= max(cfg["min_shot_ms"], 0.5 * target(a, b)):
                continue
            options = []
            if i + 1 < len(ranges) and span(a, ranges[i + 1][1]) <= cfg["max_shot_ms"]:
                options.append((span(a, ranges[i + 1][1]), i))
            if i > 0 and span(ranges[i - 1][0], b) <= cfg["max_shot_ms"]:
                options.append((span(ranges[i - 1][0], b), i - 1))
            if options:
                j = min(options)[1]
                ranges[j:j + 2] = [(ranges[j][0], ranges[j + 1][1])]
                merged = True
                break
    guard = True
    while guard:
        guard = False
        for i, (a, b) in enumerate(ranges):
            if span(a, b) > cfg["max_shot_ms"] and b - a > 1:
                ranges[i:i + 1] = split_range(words, a, b, 2)
                guard = True
                break
    return ranges


def fix_fast_runs(per_scene: list[list[tuple[int, int]]], spans: list, cfg: dict) -> None:
    """Gabungkan potongan cepat berturut-turut (di dalam scene yang sama) bila batas durasi mengizinkan."""
    for _ in range(100):
        flat = [(s, i) for s, ranges in enumerate(per_scene) for i in range(len(ranges))]
        run, target = 0, None
        for s, i in flat:
            a, b = per_scene[s][i]
            run = run + 1 if spans[s](a, b) < cfg["fast_cut_ms"] else 0
            if run > cfg["max_fast_run"]:
                target = (s, i)
                break
        if target is None:
            return
        s, i = target
        ranges, span = per_scene[s], spans[s]
        options = []
        if i > 0 and span(ranges[i - 1][0], ranges[i][1]) <= cfg["max_shot_ms"]:
            options.append((span(ranges[i - 1][0], ranges[i][1]), i - 1))
        if i + 1 < len(ranges) and span(ranges[i][0], ranges[i + 1][1]) <= cfg["max_shot_ms"]:
            options.append((span(ranges[i][0], ranges[i + 1][1]), i))
        if not options:
            return
        j = min(options)[1]
        ranges[j:j + 2] = [(ranges[j][0], ranges[j + 1][1])]


# ---------------------------------------------------------------- rencana

def keywords(text: str) -> list[str]:
    out = []
    for word in text.split():
        clean = word.strip(".,;:!?\"'”“()…").lower()
        if len(clean) >= 4 and clean not in STOPWORDS and clean not in out:
            out.append(clean)
    return out


def search_terms(source: dict) -> list[str]:
    """`search_terms` pada scene: frasa pendek yang menggambarkan apa yang terlihat (mis. "ocean tides"),
    paling banyak 5 dan 80 karakter. Potongan kata dari narasi ("tidak menjamin bumi") bukan subjek visual
    dan di provider berbahasa Inggris menghasilkan gambar yang tidak berhubungan."""
    terms = source.get("search_terms") or []
    if not isinstance(terms, list) or not all(isinstance(t, str) for t in terms):
        raise PlanError(f"scene {source.get('id')}: search_terms harus daftar string")
    clean = list(dict.fromkeys(" ".join(t.split()) for t in terms if t.strip()))
    if any(len(t) > 80 for t in clean) or len(clean) > 5:
        raise PlanError(f"scene {source.get('id')}: search_terms paling banyak 5 frasa, tiap frasa 80 karakter")
    return clean


def snippet(text: str, limit: int) -> str:
    words = text.split()
    return " ".join(words[:limit]) + (" …" if len(words) > limit else "")


# kinds that only illustrate (no evidence, no data): `prefer` may draw them as 3D instead
PROMOTABLE = {"footage_illustrative", "still_image"}
THREE_D_MODES = ("off", "match", "prefer")


def make_shot(shot_id, scene_id, a, b, text, f, choice, ratio, timing, terms=None, catalog=None,
              three_d="match", promote_to=None, scene_text="") -> dict:
    kind, media, factuality, evidence, needs_claim = choice
    if three_d == "prefer" and catalog and promote_to and kind in PROMOTABLE:
        brief = animation_brief(scene_id, a, b, text, promote_to, ratio)
        if template_catalog.pick(text, brief["emphasis"], promote_to, timing["duration_ms"], shot_id, catalog, True,
                                 scene_text):
            kind, media, factuality, evidence, needs_claim = promote_to, "graphic", "konseptual", False, False
    asset = {"status": "planned", "ref": None, "media_type": media, "factuality_label": factuality}
    if needs_claim:
        asset["claim_ref"] = vp.UNASSIGNED
    fallback = None
    if kind in vp.FOOTAGE_KINDS:
        if terms:
            # istilah visual dari scene (bahasa Inggris, ditulis penulis scene) menggantikan potongan narasi
            queries = list(terms)
        else:
            words = keywords(text)
            # dari panjang ke pendek: mesin pencari yang mewajibkan semua kata sering kosong untuk kueri panjang
            queries = [" ".join(words[:n]) for n in (5, 3, 2)]
        asset["search"] = {"queries": list(dict.fromkeys(q for q in queries if q)), "providers": []}
        if kind == "footage_illustrative":
            fallback = {"kind": "animation_explanatory", "reason": "footage ilustratif tidak ditemukan"}
        elif media == "video":
            fallback = {"kind": kind, "media_type": "photo", "reason": "foto berlabel jika klip berlisensi tidak ada"}
        else:
            fallback = {"kind": "blocked", "reason": "bukti tidak boleh diganti ilustrasi tanpa label"}
    shot = {
        "id": shot_id,
        "kind": kind,
        "purpose": snippet(text, 12),
        "timing": {**timing, "sync": {"anchor": {"scene": scene_id, "word_from": a, "word_to": b}}},
        "asset": asset,
        "transition_in": {"type": "cut", "duration_ms": 0},
        "motion": "slow_push" if media == "photo" or kind == "still_image" else "none",
        "screen_text": None,
        "evidence_required": evidence,
        "fallback": fallback,
    }
    if kind in vp.DATA_KINDS:
        shot["motion"] = "counter_up" if re.search(r"\d", text) else "text_reveal"
    if kind in vp.ANIMATION_KINDS:
        shot["animation_brief"] = animation_brief(scene_id, a, b, text, kind, ratio)
        if three_d != "off":
            pick_3d(shot, text, catalog, prefer=three_d == "prefer", scene_text=scene_text)
    return shot


def pick_3d(shot: dict, text: str, catalog: dict | None, prefer: bool = False, scene_text: str = "") -> None:
    """Draw an animation shot as 3D when exactly one template fits its narration and its duration.

    No match, a tie, or a duration outside the template's limits leaves the shot as it was (2D). A 3D shot is
    resolved at once: the template is its asset, so it does not take one of the scene's images.
    """
    brief = shot["animation_brief"]
    manifest = template_catalog.pick(text, brief["emphasis"], shot["kind"], shot["timing"]["duration_ms"],
                                     shot["id"], catalog, prefer, scene_text) if catalog else None
    if manifest is None:
        return
    brief["render"] = template_catalog.default_render(manifest, shot["id"], text)
    shot["asset"].update(status="resolved", ref="3d:" + brief["render"]["template"])


def animation_brief(scene_id, a, b, text, kind, ratio) -> dict:
    emphasis = sorted(keywords(text), key=len, reverse=True)[:2]
    return {
        "concept": snippet(text, 14),
        "emphasis": emphasis,
        "motion": "slow_drift" if kind == "animation_scientific" else "build",
        "aspect": ratio,
        "narration_link": f"{scene_id} kata {a + 1}-{b}",
    }


def load_voice(directory: Path) -> dict:
    voice = json.loads((directory / "voice.json").read_text(encoding="utf-8"))
    words = {r["id"]: r["words"] for r in json.loads((directory / "words.json").read_text(encoding="utf-8"))}
    return {"fps": int(voice["fps"]), "scenes": {r["id"]: r for r in voice["scenes"]}, "words": words}


def build_plan(document: dict, profile: str, voice: dict | None = None, cfg: dict | None = None,
               target_ms: int | None = None, three_d: str = "match") -> dict:
    """`three_d`: off (no 3D), match (3D only when keywords fit), prefer (3D wherever a template fits the duration)."""
    if three_d not in THREE_D_MODES:
        raise PlanError(f"three_d {three_d!r} tidak dikenal; pilih {list(THREE_D_MODES)}")
    cfg = cfg or vp.load_config()
    if profile not in cfg["profiles"]:
        raise PlanError(f"profil {profile!r} tidak dikenal; pilih {sorted(cfg['profiles'])}")
    if voice and voice["fps"] != document["fps"]:
        raise PlanError(f"suara dibuat pada {voice['fps']} fps, berkas adegan {document['fps']}; ulangi suara")
    ratio = vp.aspect(document["width"], document["height"])
    catalog = template_catalog.catalog()
    wps = cfg["words_per_second"]
    scenes, cursor, used_assets = [], 0, set()
    for _index, source in enumerate(document["scenes"]):
        words = source["narration"].split()
        if not words:
            raise PlanError(f"{source['id']}: narasi kosong")
        n_words = len(words)
        if voice:
            row = voice["scenes"].get(source["id"])
            cues = voice["words"].get(source["id"])
            if row is None or not cues or len(cues) != len(words):
                raise PlanError(f"{source['id']}: suara dan narasi tidak sama jumlah katanya; ulangi suara")
            starts = [round(w["start"] * 1000) for w in cues]
            scene_start = round(row["start_frame"] * 1000 / document["fps"])
            # akhir dibulatkan dari frame absolut, supaya scene bersambung tanpa selisih 1 ms
            scene_len = round((row["start_frame"] + row["frames"]) * 1000 / document["fps"]) - scene_start
            start_of = lambda i, s=starts, n=n_words, L=scene_len: 0 if i <= 0 else (L if i >= n else s[i])  # noqa: E731
        else:
            scene_start = cursor
            scene_len = round(len(words) / wps * 1000)
            start_of = lambda i: round(i / wps * 1000)  # noqa: E731
        scenes.append({"source": source, "words": words, "span": lambda a, b, f=start_of: f(b) - f(a),
                       "start": scene_start, "len": scene_len, "start_of": start_of})
        cursor = scene_start + scene_len
    per_scene = [scene_ranges(s["words"], s["span"], profile, cfg) for s in scenes]
    fix_fast_runs(per_scene, [s["span"] for s in scenes], cfg)

    plan_scenes = []
    for index, (s, ranges) in enumerate(zip(scenes, per_scene)):
        source, words = s["source"], s["words"]
        pending = list(source.get("assets", []))
        shots = []
        for n, (a, b) in enumerate(ranges, 1):
            text = " ".join(words[a:b])
            f = features(text, cfg)
            start = s["start"] if a == 0 else s["start"] + s["start_of"](a)
            end = s["start"] + s["len"] if b == len(words) else s["start"] + s["start_of"](b)
            timing = {"start_ms": start, "end_ms": end, "duration_ms": end - start}
            promote = "animation_scientific" if profile == "science" and not f["analogy"] else "animation_explanatory"
            shot = make_shot(f"{source['id']}-{n}", source["id"], a, b, text, f, choose(f, profile, cfg), ratio, timing,
                             search_terms(source), catalog, three_d, promote, source["narration"])
            if shot["kind"] not in vp.FOOTAGE_KINDS and pending and not shot["asset"].get("ref"):
                shot["asset"].update(status="resolved", ref=pending.pop(0))
            render = (shot.get("animation_brief") or {}).get("render") or {}
            if n == 1 and index > 0 and render.get("mode") != "3d":
                shot["transition_in"] = {"type": "crossfade", "duration_ms": 300}
            shots.append(shot)
        place_screen_text(source.get("screen_text"), shots, cfg, source["narration"])
        role = "hook" if index == 0 else "penutup" if index == len(scenes) - 1 else "isi"
        plan_scenes.append({"id": source["id"], "role": role, "start_ms": s["start"],
                            "end_ms": s["start"] + s["len"], "shots": shots})
    plan = {
        "schema_version": 1,
        "plan_id": "VP-" + document["handoff_id"].removeprefix("PH-"),
        "deliverable_id": document["deliverable_id"],
        "handoff_id": document["handoff_id"],
        "profile": profile,
        "language": document["language"],
        "fps": document["fps"],
        "width": document["width"],
        "height": document["height"],
        "target_duration_ms": target_ms or plan_scenes[-1]["end_ms"],
        "timing_basis": "voice" if voice else "estimate",
        "scenes": plan_scenes,
    }
    plan["density"] = vp.metrics(plan)
    return plan


def place_screen_text(text, shots, cfg, narration="") -> None:
    """Teks layar ke shot terpanjang yang cukup lama untuk dibaca; visual data dan grafis didahulukan."""
    if not text:
        return
    needed = cfg["reading"]["base_ms"] + cfg["reading"]["per_word_ms"] * len(text.split())
    fits = [s for s in shots if s["timing"]["duration_ms"] >= needed]
    if not fits:
        return
    at = vp.spoken_at(text, narration)
    if at is not None:  # jangan selesai sebelum kalimatnya diucapkan
        fits = [s for s in fits if s["timing"]["sync"]["anchor"]["word_to"] > at][:1] or fits[-1:]
    preferred = [s for s in fits if s["kind"] in vp.DATA_KINDS + ("still_image",)] or fits
    max(preferred, key=lambda s: s["timing"]["duration_ms"])["screen_text"] = text


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("scenes", type=Path, help="deliverables/*.scenes.json")
    parser.add_argument("--profile", required=True, choices=sorted(vp.load_config()["profiles"]))
    parser.add_argument("--voice-dir", type=Path, help="keluaran video-audio (voice.json, words.json)")
    parser.add_argument("--target-seconds", type=int)
    parser.add_argument("--three-d", choices=THREE_D_MODES, default="prefer",
                        help="off: tanpa 3D; match: 3D bila kata kunci cocok; prefer (bawaan): 3D di mana pun template muat")
    parser.add_argument("--write", action="store_true", help="tulis ke video.visual_plan pada berkas adegan")
    args = parser.parse_args(argv)
    try:
        document = json.loads(args.scenes.read_text(encoding="utf-8"))
        voice = load_voice(args.voice_dir) if args.voice_dir else None
        plan = build_plan(document, args.profile, voice, target_ms=args.target_seconds and args.target_seconds * 1000,
                          three_d=args.three_d)
    except (PlanError, OSError, KeyError, ValueError) as exc:
        print(f"gagal: {exc}", file=sys.stderr)
        return 1
    if args.write:
        document.setdefault("video", {})["visual_plan"] = plan
        args.scenes.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(args.scenes)
    else:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
