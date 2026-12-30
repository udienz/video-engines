#!/usr/bin/env python3
"""Structured, stdlib-only scene-plan validator for the portable ve-explainer package.

Input is generic versioned JSON (not a Studio or engine schema). It checks structure,
the 15 fields, ordered cues/ends, moving/fixed references, checkpoints and numeric bounds.
It never decides scientific truth or replaces human/model fact and visual review.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

MAX_BYTES = 1024 * 1024
MAX_SCENES = 100
MAX_PARTS = 100
MAX_BEATS = 100
SCENE_TYPES = {
    "mechanism", "process", "transformation", "comparison", "spatial",
    "documentary", "establishing", "conclusion",
}
MOTION_TYPES = {"mechanism", "process", "transformation"}
IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
PACKAGE_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = PACKAGE_ROOT / "tests"
sys.path.insert(0, str(TESTS_DIR))
try:
    import plan_checks as pc  # own pure package module
except Exception:  # pragma: no cover - corrupt package path
    pc = None


def diag(path: str, code: str, message: str) -> dict[str, str]:
    return {"path": path, "code": code, "message": message}


def is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def reject_constant(token: str) -> None:
    raise ValueError(f"non-finite JSON number: {token}")


def load_input(path: Path) -> tuple[Any | None, list[dict[str, str]]]:
    try:
        if not path.is_file():
            return None, [diag("input", "input.missing", "input path is not a readable file")]
        size = path.stat().st_size
        if size > MAX_BYTES:
            return None, [diag("input", "input.too_large", f"input is {size} bytes; max {MAX_BYTES}")]
        raw = path.read_text(encoding="utf-8")
        return json.loads(raw, parse_constant=reject_constant), []
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
        return None, [diag("input", "input.invalid_json", str(exc))]


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate a generic structured ve-explainer scene plan.")
    parser.add_argument("--input", required=True, type=Path, help="explicit JSON input path")
    parser.add_argument("--output", type=Path, help="explicit JSON output path; stdout when omitted")
    parser.add_argument("--overwrite", action="store_true", help="allow replacing the task-owned output")
    return parser.parse_args(argv)


def count_occ(text: str, phrase: str) -> list[int]:
    hay, needle = text.casefold(), phrase.casefold()
    found: list[int] = []
    start = 0
    while needle:
        at = hay.find(needle, start)
        if at < 0:
            break
        found.append(at)
        start = at + max(1, len(needle))
    return found


def validate_state(obj: Any, path: str, errors: list[dict[str, str]]) -> dict[str, float] | None:
    if not isinstance(obj, dict) or not obj:
        errors.append(diag(path, "state.invalid", "state must be a non-empty object of numeric values"))
        return None
    out: dict[str, float] = {}
    for key, value in obj.items():
        if not isinstance(key, str) or not key or not is_num(value):
            errors.append(diag(f"{path}.{key}", "state.value", "state value must be a finite number"))
            continue
        out[key] = float(value)
    return out if len(out) == len(obj) else None


def validate_plan(data: Any) -> tuple[dict[str, str], list[dict[str, str]], dict[str, int]]:
    errors: list[dict[str, str]] = []
    if pc is None:
        return {}, [diag("helper", "helper.missing_plan_checks", "tests/plan_checks.py is missing or unreadable")], {}
    if not isinstance(data, dict):
        return {}, [diag("$", "root.type", "input root must be an object")], {}
    if data.get("schema_version") != 1:
        errors.append(diag("schema_version", "schema.version", "expected integer schema_version 1"))
    units = data.get("units")
    if not isinstance(units, dict) or not units or any(not isinstance(v, str) or not v.strip() for v in units.values()):
        errors.append(diag("units", "units.invalid", "units must be a non-empty object of explicit unit strings"))
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
        errors.append(diag("scenes", "scenes.range", f"scenes must be a list of 1..{MAX_SCENES} scenes"))
        scenes = []
    counts = {"scenes": len(scenes), "parts": 0, "beats": 0}
    codes: set[str] = set()
    for si, scene in enumerate(scenes):
        base = f"scenes[{si}]"
        if not isinstance(scene, dict):
            errors.append(diag(base, "scene.type", "scene must be an object"))
            continue
        sid = scene.get("scene_id")
        if not isinstance(sid, str) or not IDENT.fullmatch(sid):
            errors.append(diag(f"{base}.scene_id", "scene.id", "scene_id must match named identifier pattern"))
        stype = scene.get("scene_type")
        if stype not in SCENE_TYPES:
            errors.append(diag(f"{base}.scene_type", "scene.type", f"scene_type must be one of {sorted(SCENE_TYPES)}"))
        narration = scene.get("narration")
        if not isinstance(narration, str) or not narration.strip():
            errors.append(diag(f"{base}.narration", "narration.missing", "narration must be non-empty text"))
            narration = ""
        fields = scene.get("fields")
        if not isinstance(fields, dict):
            errors.append(diag(f"{base}.fields", "fields.type", "fields must be an object preserving 15 names"))
        else:
            names = list(fields.keys())
            pseudo = {"fields": names}
            errors.extend(diag(f"{base}.fields", "fields.order_or_missing", p)
                          for p in pc.check_scene_fields(pseudo, sid if isinstance(sid, str) else base))
            for name in pc.FIELDS:
                if name not in fields:
                    continue
                value = fields[name]
                if not isinstance(value, str) or not value.strip():
                    errors.append(diag(f"{base}.fields.{name}", "fields.empty", "field value must be non-empty text"))
        parts = scene.get("parts")
        roles: dict[str, str] = {}
        if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_PARTS:
            errors.append(diag(f"{base}.parts", "parts.range", f"parts must be a list of 1..{MAX_PARTS} named parts"))
            parts = []
        counts["parts"] += len(parts)
        for pi, part in enumerate(parts):
            pbase = f"{base}.parts[{pi}]"
            if not isinstance(part, dict):
                errors.append(diag(pbase, "part.type", "part must be an object"))
                continue
            pid, role = part.get("id"), part.get("role")
            if not isinstance(pid, str) or not IDENT.fullmatch(pid):
                errors.append(diag(f"{pbase}.id", "part.id", "part id must match named identifier pattern"))
                continue
            if pid in roles:
                errors.append(diag(f"{pbase}.id", "part.duplicate_id", f"duplicate part id {pid!r}"))
            if role not in {"moving", "fixed"}:
                errors.append(diag(f"{pbase}.role", "part.role", "role must be 'moving' or 'fixed'"))
            roles[pid] = str(role)
        beats = scene.get("beats")
        if not isinstance(beats, list) or len(beats) > MAX_BEATS:
            errors.append(diag(f"{base}.beats", "beats.range", f"beats must be a list of at most {MAX_BEATS}"))
            beats = []
        counts["beats"] += len(beats)
        if stype in MOTION_TYPES and not beats:
            errors.append(diag(f"{base}.beats", "mechanism.no_motion", "mechanism/process/transformation needs explanatory motion"))
        if any(role == "moving" for role in roles.values()) is False and stype in MOTION_TYPES:
            errors.append(diag(f"{base}.parts", "mechanism.no_moving_part", "motion scene needs at least one moving part"))
        seen_beats: set[str] = set()
        for bi, beat in enumerate(beats):
            bbase = f"{base}.beats[{bi}]"
            if not isinstance(beat, dict):
                errors.append(diag(bbase, "beat.type", "beat must be an object"))
                continue
            bid = beat.get("beat_id")
            if not isinstance(bid, str) or not IDENT.fullmatch(bid):
                errors.append(diag(f"{bbase}.beat_id", "beat.id", "beat_id must match named identifier pattern"))
            elif bid in seen_beats:
                errors.append(diag(f"{bbase}.beat_id", "beat.duplicate_id", f"duplicate beat_id {bid!r}"))
            else:
                seen_beats.add(bid)
            pid = beat.get("part_id")
            if not isinstance(pid, str) or pid not in roles:
                errors.append(diag(f"{bbase}.part_id", "part.unknown", f"unknown moving part id {pid!r}"))
            elif roles[pid] != "moving":
                errors.append(diag(f"{bbase}.part_id", "contradictory_role", f"part {pid!r} is fixed, not moving"))
            ref = beat.get("reference_part_id")
            if ref != "world":
                if not isinstance(ref, str) or ref not in roles:
                    errors.append(diag(f"{bbase}.reference_part_id", "reference.unknown", f"unknown reference part id {ref!r}"))
                elif roles[ref] != "fixed":
                    errors.append(diag(f"{bbase}.reference_part_id", "reference.not_fixed", f"reference {ref!r} must be fixed"))
            action = beat.get("action")
            if not isinstance(action, str) or not action.strip():
                errors.append(diag(f"{bbase}.action", "beat.action", "action must be non-empty text"))
            cue, end = beat.get("cue"), beat.get("end")
            if not isinstance(cue, str) or not cue.strip():
                errors.append(diag(f"{bbase}.cue", "cue.missing", "cue must be non-empty text"))
            if not isinstance(end, str) or not end.strip():
                errors.append(diag(f"{bbase}.end", "end.missing", "end must be non-empty text"))
            if narration and isinstance(cue, str) and cue.strip() and isinstance(end, str) and end.strip():
                c_positions, e_positions = count_occ(narration, cue.strip()), count_occ(narration, end.strip())
                if not c_positions:
                    errors.append(diag(f"{bbase}.cue", "cue.not_found", "cue does not occur in narration"))
                elif len(c_positions) > 1:
                    errors.append(diag(f"{bbase}.cue", "cue.ambiguous", "cue occurs more than once in narration"))
                if not e_positions:
                    errors.append(diag(f"{bbase}.end", "end.not_found", "end does not occur in narration"))
                elif len(e_positions) > 1:
                    errors.append(diag(f"{bbase}.end", "end.ambiguous", "end occurs more than once in narration"))
                if c_positions and e_positions:
                    c_at, e_at = c_positions[0], e_positions[0]
                    if e_at < c_at:
                        errors.append(diag(f"{bbase}.end", "end.before_cue", "end occurs before cue"))
                    elif e_at < c_at + len(cue.strip()):
                        errors.append(diag(f"{bbase}.end", "end.overlaps_cue", "end overlaps cue"))
            duration = beat.get("duration_s")
            if not is_num(duration) or duration <= 0 or duration > 3600:
                errors.append(diag(f"{bbase}.duration_s", "duration.range", "duration_s must be >0 and <=3600"))
            start = validate_state(beat.get("from_state"), f"{bbase}.from_state", errors)
            goal = validate_state(beat.get("to_state"), f"{bbase}.to_state", errors)
            if start is not None and goal is not None:
                if set(start) != set(goal):
                    errors.append(diag(f"{bbase}.to_state", "state.keys", "from_state and to_state keys must match"))
                elif all(abs(start[k] - goal[k]) <= 1e-12 for k in start):
                    errors.append(diag(f"{bbase}.to_state", "state.no_change", "from_state equals to_state"))
                bounds = beat.get("bounds", {})
                if not isinstance(bounds, dict):
                    errors.append(diag(f"{bbase}.bounds", "bounds.type", "bounds must be an object"))
                    bounds = {}
                for key, limits in bounds.items():
                    if not (isinstance(limits, list) and len(limits) == 2 and all(is_num(v) for v in limits) and limits[0] < limits[1]):
                        errors.append(diag(f"{bbase}.bounds.{key}", "bounds.invalid", "bounds must be [low, high] finite numbers with low < high"))
                        continue
                    if key in start and not all(limits[0] <= v <= limits[1] for v in (start[key], goal[key])):
                        errors.append(diag(f"{bbase}.bounds.{key}", "bounds.exceeded", "from_state/to_state exceed bounds"))
                checkpoint = beat.get("checkpoint")
                if not isinstance(checkpoint, dict):
                    errors.append(diag(f"{bbase}.checkpoint", "checkpoint.missing", "checkpoint object is required"))
                else:
                    label = checkpoint.get("label")
                    frac = checkpoint.get("at_fraction")
                    if not isinstance(label, str) or not label.strip():
                        errors.append(diag(f"{bbase}.checkpoint.label", "checkpoint.label", "checkpoint label must be non-empty"))
                    if not is_num(frac) or not 0 < frac < 1:
                        errors.append(diag(f"{bbase}.checkpoint.at_fraction", "checkpoint.fraction", "at_fraction must be between 0 and 1"))
                    state = validate_state(checkpoint.get("state"), f"{bbase}.checkpoint.state", errors)
                    if state is not None and set(state) != set(start):
                        errors.append(diag(f"{bbase}.checkpoint.state", "checkpoint.keys", "checkpoint state keys must match beat states"))
        # Reuse independent known-pattern guards as advisory warnings only.
        motion_text = " ".join(
            f"{b.get('cue','')} {b.get('end','')} {b.get('action','')}" for b in beats if isinstance(b, dict)
        )
        advisories = pc.check_known_fact_rules(narration, motion_text) if narration else []
        codes.update(d["code"] for d in errors)
        for message in advisories:
            codes.add("known_pattern.advisory")
    return {}, errors, counts


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if args.output and args.output.exists() and not args.overwrite:
        print(json.dumps({"status": "error", "diagnostics": [diag("output", "output.exists", "refusing to overwrite existing output without --overwrite")]}, sort_keys=True), file=sys.stderr)
        return 2
    data, errors = load_input(args.input)
    counts: dict[str, int] = {}
    if data is not None and not errors:
        _, more, counts = validate_plan(data)
        errors.extend(more)
    report = {
        "schema_version": 1,
        "status": "ok" if not errors else "invalid",
        "diagnostics": sorted(errors, key=lambda d: (d["path"], d["code"], d["message"])),
        "summary": counts,
        "note": "Structural/semantic checks only; scientific truth and visual judgment require review.",
    }
    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    try:
        if args.output:
            arg_parent = args.output.resolve().parent
            if not arg_parent.is_dir():
                raise OSError("output parent directory does not exist")
            args.output.write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
    except OSError as exc:
        print(json.dumps({"status": "error", "diagnostics": [diag("output", "output.write", str(exc))]}, sort_keys=True), file=sys.stderr)
        return 1
    return 0 if not errors else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # unexpected only; normal validation is structured
        print(json.dumps({"status": "error", "diagnostics": [diag("$", "unexpected", type(exc).__name__ + ": " + str(exc))]}, sort_keys=True), file=sys.stderr)
        sys.exit(1)
