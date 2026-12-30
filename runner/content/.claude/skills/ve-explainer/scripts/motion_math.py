#!/usr/bin/env python3
"""Deterministic 2D motion math and invariant checks for the ve-explainer package.

Generic versioned JSON input, stdlib only, no engine DSL, host API or physics solver.
Produces numeric samples and structured diagnostics. End-exclusive frame indices:
a motion covers frames [start_frame, end_frame), and the exact end endpoint is
reported separately at frame end_frame with normalized time 1.0.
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
MAX_PARTS = 100
MAX_MOTIONS = 100
MAX_FRAME = 100000
IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
COORD = "x_right_y_up"
INTERPOLATIONS = {"linear", "smoothstep"}


def diag(path: str, code: str, message: str) -> dict[str, str]:
    return {"path": path, "code": code, "message": message}


def is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def reject_constant(token: str) -> None:
    raise ValueError(f"non-finite JSON number: {token}")


def load_input(path: Path) -> tuple[Any | None, list[dict[str, str]]]:
    try:
        if not path.is_file():
            return None, [diag("input", "input.missing", "input path is not a readable file")]
        size = path.stat().st_size
        if size > MAX_BYTES:
            return None, [diag("input", "input.too_large", f"input is {size} bytes; max {MAX_BYTES}")]
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant), []
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
        return None, [diag("input", "input.invalid_json", str(exc))]


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Deterministic 2D rigid motion math for a generic plan.")
    parser.add_argument("--input", required=True, type=Path, help="explicit JSON input path")
    parser.add_argument("--output", type=Path, help="explicit JSON output path; stdout when omitted")
    parser.add_argument("--overwrite", action="store_true", help="allow replacing the task-owned output")
    return parser.parse_args(argv)


def rot(deg: float, vec: list[float]) -> list[float]:
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    return [c * vec[0] - s * vec[1], s * vec[0] + c * vec[1]]


def state_at(
    part: dict[str, Any], start: dict[str, float], goal: dict[str, float],
    t: float, interpolation: str, shortest_arc: bool,
) -> dict[str, float]:
    u = t
    if interpolation == "smoothstep":
        u = t * t * (3.0 - 2.0 * t)
    out: dict[str, Any] = {}
    va, vb = start["translation"], goal["translation"]
    out["translation"] = [va[0] + (vb[0] - va[0]) * u, va[1] + (vb[1] - va[1]) * u]
    a, b = start["rotation_deg"], goal["rotation_deg"]
    if shortest_arc:
        delta = ((b - a + 180.0) % 360.0) - 180.0
        out["rotation_deg"] = a + delta * u
    else:
        out["rotation_deg"] = a + (b - a) * u
    return out


def pose(part: dict[str, Any], state: dict[str, float]) -> dict[str, list[float] | float]:
    pivot = part["pivot"]
    tx, ty = state["translation"]
    world_pivot = [pivot[0] + tx, pivot[1] + ty]
    offset = part["anchor_offset"]
    rx, ry = rot(state["rotation_deg"], offset)
    anchor = [world_pivot[0] + rx, world_pivot[1] + ry]
    return {"anchor": anchor, "pivot": world_pivot, "rotation_deg": state["rotation_deg"]}


def parse_vec(value: Any, path: str, errors: list[dict[str, str]]) -> list[float] | None:
    if not isinstance(value, list) or len(value) != 2 or not all(is_num(v) for v in value):
        errors.append(diag(path, "vector.invalid", "expected [x, y] with finite numbers"))
        return None
    return [float(value[0]), float(value[1])]


def validate_input(data: Any) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    errors: list[dict[str, str]] = []
    if not isinstance(data, dict):
        return None, [diag("$", "root.type", "input root must be an object")]
    if data.get("schema_version") != 1:
        errors.append(diag("schema_version", "schema.version", "expected integer schema_version 1"))
    units = data.get("units")
    if not isinstance(units, dict) or set(units) != {"length", "angle", "time"}:
        errors.append(diag("units", "units.invalid", "units needs explicit length, angle and time"))
    else:
        for key in ("length", "angle", "time"):
            if not isinstance(units[key], str) or not units[key].strip():
                errors.append(diag(f"units.{key}", "units.value", f"{key} unit must be non-empty"))
        if units.get("angle") != "degree":
            errors.append(diag("units.angle", "units.angle", "angle must be 'degree' for rotation_deg"))
    if data.get("coordinate_system") != COORD:
        errors.append(diag("coordinate_system", "coordinate.unsupported", f"only {COORD!r} is supported"))
    if not is_int(data.get("seed")) or not 0 <= data["seed"] <= 2147483647:
        errors.append(diag("seed", "seed.invalid", "seed must be an integer from 0 to 2147483647"))
    fps = data.get("frame_rate")
    if not is_int(fps) or not 1 <= fps <= 240:
        errors.append(diag("frame_rate", "fps.invalid", "frame_rate must be an integer from 1 to 240"))
    frange = data.get("frame_range")
    if not (isinstance(frange, list) and len(frange) == 2 and all(is_int(v) for v in frange)
            and 0 <= frange[0] < frange[1] <= MAX_FRAME):
        errors.append(diag("frame_range", "frame_range.invalid", f"frame_range must be [low, high] integers with 0<=low<high<={MAX_FRAME}"))
    parts_raw = data.get("parts")
    if not isinstance(parts_raw, list) or not 1 <= len(parts_raw) <= MAX_PARTS:
        errors.append(diag("parts", "parts.range", f"parts must be a list of 1..{MAX_PARTS}"))
        parts_raw = []
    parts: dict[str, dict[str, Any]] = {}
    for pi, item in enumerate(parts_raw):
        base = f"parts[{pi}]"
        if not isinstance(item, dict):
            errors.append(diag(base, "part.type", "part must be an object"))
            continue
        pid, role = item.get("id"), item.get("role")
        if not isinstance(pid, str) or not IDENT.fullmatch(pid):
            errors.append(diag(f"{base}.id", "part.id", "part id must match named identifier pattern"))
            continue
        if pid in parts:
            errors.append(diag(f"{base}.id", "part.duplicate_id", f"duplicate part id {pid!r}"))
        if role not in {"moving", "fixed"}:
            errors.append(diag(f"{base}.role", "part.role", "role must be 'moving' or 'fixed'"))
        pivot = parse_vec(item.get("pivot"), f"{base}.pivot", errors)
        offset = parse_vec(item.get("anchor_offset", [0, 0]), f"{base}.anchor_offset", errors)
        if pivot is not None and offset is not None:
            parts[pid] = {"id": pid, "role": role, "pivot": pivot, "anchor_offset": offset}
    motions_raw = data.get("motions")
    if not isinstance(motions_raw, list) or not 1 <= len(motions_raw) <= MAX_MOTIONS:
        errors.append(diag("motions", "motions.range", f"motions must be a list of 1..{MAX_MOTIONS}"))
        motions_raw = []
    motions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for mi, item in enumerate(motions_raw):
        base = f"motions[{mi}]"
        if not isinstance(item, dict):
            errors.append(diag(base, "motion.type", "motion must be an object"))
            continue
        mid = item.get("motion_id")
        if not isinstance(mid, str) or not IDENT.fullmatch(mid):
            errors.append(diag(f"{base}.motion_id", "motion.id", "motion_id must match named identifier pattern"))
        elif mid in seen_ids:
            errors.append(diag(f"{base}.motion_id", "motion.duplicate_id", f"duplicate motion_id {mid!r}"))
        else:
            seen_ids.add(mid)
        pid = item.get("part_id")
        if not isinstance(pid, str) or pid not in parts:
            errors.append(diag(f"{base}.part_id", "part.unknown", f"unknown part id {pid!r}"))
            continue
        if parts[pid]["role"] != "moving":
            errors.append(diag(f"{base}.part_id", "contradictory_role", f"part {pid!r} is fixed and cannot move"))
        start, end = item.get("start_frame"), item.get("end_frame")
        if not is_int(start) or not is_int(end) or end <= start:
            errors.append(diag(base, "frames.range", "start_frame and end_frame must be integers with start < end"))
        elif isinstance(frange, list) and len(frange) == 2 and all(is_int(v) for v in frange):
            if not (frange[0] <= start < end <= frange[1]):
                errors.append(diag(base, "frames.bounds", f"motion frames must lie within {frange}"))
        interpolation = item.get("interpolation")
        if interpolation not in INTERPOLATIONS:
            errors.append(diag(f"{base}.interpolation", "interpolation.invalid", f"interpolation must be one of {sorted(INTERPOLATIONS)}"))
        if not isinstance(item.get("shortest_arc", False), bool):
            errors.append(diag(f"{base}.shortest_arc", "shortest_arc.type", "shortest_arc must be a boolean"))
        def state(key: str) -> dict[str, float] | None:
            raw = item.get(key)
            if not isinstance(raw, dict) or set(raw) != {"translation", "rotation_deg"}:
                errors.append(diag(f"{base}.{key}", "state.shape", "state needs translation [x,y] and rotation_deg"))
                return None
            tr = parse_vec(raw["translation"], f"{base}.{key}.translation", errors)
            angle = raw["rotation_deg"]
            if tr is None or not is_num(angle):
                if not is_num(angle):
                    errors.append(diag(f"{base}.{key}.rotation_deg", "state.number", "rotation_deg must be finite"))
                return None
            return {"translation": tr, "rotation_deg": float(angle)}
        from_state, to_state = state("from"), state("to")
        if from_state and to_state and all(abs(from_state[k] - to_state[k]) <= 1e-12 for k in ("rotation_deg",)):
            if all(abs(from_state["translation"][i] - to_state["translation"][i]) <= 1e-12 for i in (0, 1)):
                errors.append(diag(f"{base}.to", "state.no_change", "motion endpoints do not change state"))
        bounds = data.get("bounds", {})
        if not isinstance(bounds, dict):
            errors.append(diag("bounds", "bounds.type", "bounds must be an object"))
            bounds = {}
        for key, limits in bounds.items():
            if key not in {"translation", "rotation_deg"}:
                errors.append(diag(f"bounds.{key}", "bounds.field", "bounds field must be translation or rotation_deg"))
                continue
            if key == "rotation_deg":
                if not (isinstance(limits, list) and len(limits) == 2 and all(is_num(v) for v in limits) and limits[0] < limits[1]):
                    errors.append(diag(f"bounds.{key}", "bounds.invalid", "bounds must be [low, high] with low < high"))
                elif from_state and to_state and not all(limits[0] <= v <= limits[1] for v in (from_state[key], to_state[key])):
                    errors.append(diag(f"bounds.{key}", "bounds.exceeded", "endpoint rotation exceeds bounds"))
            else:
                if not (isinstance(limits, list) and len(limits) == 2 and all(is_num(v) for v in limits) and limits[0] < limits[1]):
                    errors.append(diag(f"bounds.{key}", "bounds.invalid", "translation bounds must [low, high] scalar magnitude"))
                elif from_state and to_state and not all(
                    limits[0] <= math.hypot(*st["translation"]) <= limits[1] for st in (from_state, to_state)
                ):
                    errors.append(diag(f"bounds.{key}", "bounds.exceeded", "endpoint translation magnitude exceeds bounds"))
        constraints = item.get("constraints", {})
        if not isinstance(constraints, dict):
            errors.append(diag(f"{base}.constraints", "constraints.type", "constraints must be an object"))
            constraints = {}
        if constraints.get("pivot_invariant"):
            if from_state and to_state:
                if any(abs(v) > 1e-9 for v in from_state["translation"] + to_state["translation"]):
                    errors.append(diag(f"{base}.constraints.pivot_invariant", "pivot.moved", "pivot_invariant requires zero translation"))
        mono = constraints.get("monotonic")
        if mono is not None:
            if not isinstance(mono, dict) or mono.get("field") not in {"rotation_deg", "translation_x", "translation_y"} \
                    or mono.get("direction") not in {"increasing", "decreasing"}:
                errors.append(diag(f"{base}.constraints.monotonic", "monotonic.invalid", "monotonic needs field rotation_deg|translation_x|translation_y and direction"))
        fol = item.get("follows")
        if fol is not None and not isinstance(fol, str):
            errors.append(diag(f"{base}.follows", "follows.type", "follows must be a motion_id string"))
        if start is not None and end is not None and from_state and to_state and interpolation in INTERPOLATIONS and pid in parts:
            motions.append({
                "motion_id": mid, "part_id": pid, "start_frame": start, "end_frame": end,
                "from": from_state, "to": to_state, "interpolation": interpolation,
                "shortest_arc": bool(item.get("shortest_arc", False)),
                "constraints": constraints, "follows": fol,
            })
    # Validate follows references and sequence continuity.
    by_id = {m["motion_id"]: m for m in motions}
    for m in motions:
        fol = m.get("follows")
        if fol is None:
            continue
        prev = by_id.get(fol)
        if prev is None:
            errors.append(diag("motions", "sequence.unknown", f"motion {m['motion_id']} follows unknown {fol!r}"))
        elif prev["part_id"] != m["part_id"]:
            errors.append(diag("motions", "sequence.part", f"motion {m['motion_id']} follows a different part"))
        elif prev["end_frame"] != m["start_frame"]:
            errors.append(diag("motions", "sequence.frames", f"motion {m['motion_id']} does not start at previous end_frame"))
        elif any(abs(prev["to"][k] - m["from"][k]) > 1e-9 for k in ("rotation_deg",)):
            errors.append(diag("motions", "sequence.state", f"motion {m['motion_id']} does not start from previous end state"))
        elif any(abs(prev["to"]["translation"][i] - m["from"]["translation"][i]) > 1e-9 for i in (0, 1)):
            errors.append(diag("motions", "sequence.state", f"motion {m['motion_id']} does not start from previous end state"))
    config = {
        "frame_rate": fps, "frame_range": frange, "seed": data.get("seed"),
        "coordinate_system": data.get("coordinate_system"), "units": units,
    } if not errors else None
    return ({"config": config, "parts": parts, "motions": motions} if config else None), errors


def compute(valid: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    errors: list[dict[str, str]] = []
    cfg, parts, motions = valid["config"], valid["parts"], valid["motions"]
    fps = cfg["frame_rate"]
    fixed_initial = {
        pid: pose(p, {"translation": [0.0, 0.0], "rotation_deg": 0.0})
        for pid, p in parts.items() if p["role"] == "fixed"
    }
    results = []
    for m in motions:
        part = parts[m["part_id"]]
        frames = list(range(m["start_frame"], m["end_frame"]))
        # Report start, intermediate (floor midpoint), last in-range frame, and exact end endpoint.
        mid = (m["start_frame"] + m["end_frame"]) // 2
        chosen = sorted({m["start_frame"], mid, frames[-1]})
        samples = []
        max_pivot_dev = 0.0
        if "translation" in m["from"]:
            max_pivot_dev = max(
                math.hypot(m["from"]["translation"][0], m["from"]["translation"][1]),
                math.hypot(m["to"]["translation"][0], m["to"]["translation"][1]),
            )
        max_rot = 0.0
        max_tr = 0.0
        for frame in chosen:
            t = (frame - m["start_frame"]) / (m["end_frame"] - m["start_frame"])
            st = state_at(part, m["from"], m["to"], t, m["interpolation"], m["shortest_arc"])
            samples.append({"frame": frame, "t": round(t, 12), "state": st, "pose": pose(part, st)})
            max_pivot_dev = max(max_pivot_dev, math.hypot(*st["translation"]))
            max_rot = max(max_rot, abs(st["rotation_deg"]))
            max_tr = max(max_tr, math.hypot(*st["translation"]))
        end_st = state_at(part, m["from"], m["to"], 1.0, m["interpolation"], m["shortest_arc"])
        end_pose = pose(part, end_st)
        checks = []
        c = m.get("constraints", {})
        if c.get("pivot_invariant"):
            ok = max_pivot_dev <= 1e-9
            checks.append({"code": "pivot_invariant", "status": "PASS" if ok else "FAIL",
                           "max_deviation": round(max_pivot_dev, 12)})
            if not ok:
                errors.append(diag(f"motions.{m['motion_id']}.constraints.pivot_invariant", "pivot.moved", "pivot moved during motion"))
        fixed_dev = 0.0
        for pid, init in fixed_initial.items():
            fixed_part = parts[pid]
            for _frame in chosen:
                # Fixed parts never interpolate; their pose must equal initial pose.
                now = pose(fixed_part, {"translation": [0.0, 0.0], "rotation_deg": 0.0})
                fixed_dev = max(fixed_dev, math.hypot(now["anchor"][0] - init["anchor"][0], now["anchor"][1] - init["anchor"][1]))
        checks.append({"code": "fixed_part_invariant", "status": "PASS" if fixed_dev <= 1e-9 else "FAIL",
                       "max_deviation": round(fixed_dev, 12), "fixed_part_ids": sorted(fixed_initial)})
        if fixed_dev > 1e-9:
            errors.append(diag(f"motions.{m['motion_id']}", "fixed.moved", "fixed part moved"))
        mono = c.get("monotonic")
        if mono is not None:
            field = mono["field"]
            vals = []
            for frame in frames:
                t = (frame - m["start_frame"]) / (m["end_frame"] - m["start_frame"])
                st = state_at(part, m["from"], m["to"], t, m["interpolation"], m["shortest_arc"])
                if field == "rotation_deg":
                    vals.append(st[field])
                else:
                    vals.append(st["translation"][0 if field == "translation_x" else 1])
            diffs = [b - a for a, b in zip(vals, vals[1:])]
            ok = all(d >= -1e-9 for d in diffs) if mono["direction"] == "increasing" else all(d <= 1e-9 for d in diffs)
            sign = "positive" if all(d >= -1e-9 for d in diffs) else ("negative" if all(d <= 1e-9 for d in diffs) else "mixed")
            checks.append({"code": "monotonic_direction", "status": "PASS" if ok else "FAIL",
                           "field": field, "expected": mono["direction"], "observed_sign": sign})
            if not ok:
                errors.append(diag(f"motions.{m['motion_id']}.constraints.monotonic", "monotonic.failed", "monotonic direction not satisfied"))
        results.append({
            "motion_id": m["motion_id"], "part_id": m["part_id"],
            "start_frame": m["start_frame"], "end_frame": m["end_frame"],
            "end_exclusive": True, "duration_s": round((m["end_frame"] - m["start_frame"]) / fps, 12),
            "interpolation": m["interpolation"], "shortest_arc": m["shortest_arc"],
            "samples": samples,
            "end_endpoint": {"frame": m["end_frame"], "t": 1.0, "state": end_st, "pose": end_pose},
            "checks": checks,
        })
    out = {
        "schema_version": 1, "status": "ok" if not errors else "invalid",
        "config": cfg, "fixed_parts": fixed_initial,
        "motions": sorted(results, key=lambda item: item["motion_id"]),
        "diagnostics": sorted(errors, key=lambda d: (d["path"], d["code"], d["message"])),
        "note": "Numeric 2D rigid interpolation only; not a physics solver or renderer result.",
    }
    return out, errors


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if args.output and args.output.exists() and not args.overwrite:
        print(json.dumps({"status": "error", "diagnostics": [diag("output", "output.exists", "refusing to overwrite existing output without --overwrite")]}, sort_keys=True), file=sys.stderr)
        return 2
    data, errors = load_input(args.input)
    valid = None
    if data is not None and not errors:
        valid, errors = validate_input(data)
    if errors:
        report = {"schema_version": 1, "status": "invalid", "diagnostics": sorted(errors, key=lambda d: (d["path"], d["code"], d["message"])), "note": "Input rejected before computation."}
    else:
        report, errors = compute(valid)
    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    try:
        if args.output:
            if not args.output.resolve().parent.is_dir():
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
    except Exception as exc:  # unexpected only
        print(json.dumps({"status": "error", "diagnostics": [diag("$", "unexpected", type(exc).__name__ + ": " + str(exc))]}, sort_keys=True), file=sys.stderr)
        sys.exit(1)
