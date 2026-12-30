#!/usr/bin/env python3
"""Offline, stdlib-only plan and package checks for the ve-explainer candidate.

This file is evaluation support inside the portable package. It does not call
engines, networks, shell commands, credentials or production code. Passing
fixtures proves regression-check behavior on replayed text plans, not new
author performance or rendered-video quality.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

FIELDS = [
    "Scene identifier",
    "Narration",
    "Learning objective",
    "Visual subject",
    "Representation",
    "Environment",
    "Asset description",
    "Viewpoint",
    "Initial state",
    "Motion beats",
    "Final state",
    "Capability requirements",
    "Engine recommendation",
    "Factuality",
    "Limitation",
]

MODULES = [
    "references/2d.md",
    "references/2.5d.md",
    "references/3d.md",
    "references/materials-and-textures.md",
    "references/lighting-and-rendering.md",
    "references/motion-and-animation.md",
    "references/adaptive-hybrid.md",
    "references/motion-3d.md",
    "references/materials-3d-optics.md",
    "references/lighting-3d-optics.md",
]

EXCLUDED_PARTS = {"__pycache__", ".pytest_cache"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo"}


class ManifestError(ValueError):
    """Package integrity or manifest failure."""


class RoutingError(ValueError):
    """Missing or invalid routed module."""


def clean_quotes(text: str) -> str:
    return text.replace('`"', '"').replace('"`', '"')


def parse_scenes(text: str) -> list[dict]:
    lines = text.splitlines()
    scenes: list[dict] = []
    current: dict | None = None
    field_re = re.compile(r"^- \*\*([^*]+)\*\*\s*:?\s*(.*)$")

    def flush() -> None:
        nonlocal current
        if current is not None:
            scenes.append(current)
            current = None

    for line in lines:
        if line.startswith("## "):
            flush()
            continue
        match = field_re.match(line)
        if match and match.group(1).strip().rstrip(":").strip() in FIELDS:
            name = match.group(1).strip().rstrip(":").strip()
            value = match.group(2).strip()
            if name == "Scene identifier":
                flush()
                current = {"fields": [], "values": {}, "motion_lines": []}
            if current is not None:
                current["fields"].append(name)
                current["values"][name] = value
                current["_collect_motion"] = name == "Motion beats"
            continue
        if current is not None and current.get("_collect_motion"):
            current["motion_lines"].append(line)
    flush()
    return scenes


def check_scene_fields(scene: dict, label: str = "scene") -> list[str]:
    problems: list[str] = []
    if scene.get("fields") != FIELDS:
        problems.append(f"{label}: fields mismatch: {scene.get('fields')}")
    return problems


def check_cues(scene: dict, label: str = "scene") -> list[str]:
    problems: list[str] = []
    narration = scene["values"].get("Narration", "")
    motion = clean_quotes("\n".join(scene["motion_lines"]))
    cues = re.findall(r"""(?:Cue|cue)\s*[:=]?\s*["'`]([^"'`]+)["'`]""", motion)
    ends = re.findall(r"""(?:End|end)\s*[:=]?\s*["'`]([^"'`]+)["'`]""", motion)
    if not cues or len(cues) != len(ends):
        problems.append(f"{label}: cue/end count mismatch (cues={len(cues)}, ends={len(ends)})")
    for beat, (cue, end) in enumerate(zip(cues, ends), start=1):
        cue_at = narration.lower().find(cue.lower())
        if cue_at < 0:
            problems.append(f"{label} beat {beat}: cue not in narration: {cue!r}")
            continue
        end_at = narration.lower().find(end.lower(), cue_at + len(cue))
        if end_at < 0:
            where = narration.lower().find(end.lower())
            detail = "end before or at cue" if where >= 0 else "end not in narration"
            problems.append(f"{label} beat {beat}: {detail}: {end!r}")
    if cues and not (2 <= len(cues) <= 4):
        problems.append(f"{label}: {len(cues)} beats (expected 2-4)")
    return problems


def check_known_fact_rules(narration: str, motion_text: str) -> list[str]:
    """Deterministic negative guards derived from the evaluation regressions."""
    problems: list[str] = []
    low = " ".join(narration.lower().split())
    unsafe = re.search(
        r"(?:wait(?:ing)? for (?:an? )?official|tunggu(?:kan)? (?:peringatan|arahan) resmi|menunggu peringatan resmi)",
        low,
    )
    if unsafe:
        prefix = low[max(0, unsafe.start() - 16):unsafe.start()]
        if not re.search(r"(?:without|tanpa|not |never |jangan )\s*$", prefix):
            problems.append("known safety rule: narration implies waiting for official warning")
    if not re.search(r"(?:immediate|segera|tanpa menunggu|do not wait)", low) and re.search(
        r"(?:official (?:warning|alert|instruction)|peringatan resmi)", low
    ):
        if re.search(r"(?:tsunami|evacuat|evakuasi|gempa|shake|shaking)", low):
            problems.append("known safety rule: official warning lacks immediate protective action")
    if re.search(r"(?:miring|tilted).{0,40}(?:terhadap bidang orbit|relative to (?:the )?orbital plane)", low):
        if not re.search(r"(?:normal|perpendicular|tegak lurus)", low):
            problems.append("known angle rule: tilt quoted against plane without normal reference line")
    motion_low = " ".join(motion_text.lower().split())
    if re.search(r"(?:whole[- ](?:model|object|globe)|seluruh (?:model|objek|globe)).{0,25}(?:rotat|berputar|spin)", motion_low):
        problems.append("known mechanism rule: whole-object rotation used as mechanism animation")
    return problems


def check_fixture(path: Path) -> list[str]:
    problems: list[str] = []
    text = path.read_text(encoding="utf-8")
    scenes = parse_scenes(text)
    if not scenes:
        return [f"{path.name}: no scene fields found"]
    expected_duration_max = 18 if len(scenes) > 1 else 15
    total_words = 0
    all_narration: list[str] = []
    all_motion: list[str] = []
    for index, scene in enumerate(scenes, start=1):
        label = f"{path.name} scene {index}"
        problems.extend(check_scene_fields(scene, label))
        problems.extend(check_cues(scene, label))
        narration = scene["values"].get("Narration", "")
        all_narration.append(narration)
        all_motion.append("\n".join(scene["motion_lines"]))
        words = len(re.findall(r"[A-Za-zÀ-ÿ0-9]+(?:[-’'][A-Za-zÀ-ÿ0-9]+)*", narration))
        total_words += words
    problems.extend(check_known_fact_rules(" ".join(all_narration), " ".join(all_motion)))
    estimated = total_words / 1.8
    if estimated > expected_duration_max + 0.05:
        problems.append(
            f"{path.name}: estimated duration {estimated:.1f}s exceeds "
            f"{expected_duration_max}s for {len(scenes)} scene(s) ({total_words} words)"
        )
    if len(scenes) == 1 and estimated < 8.0:
        problems.append(f"{path.name}: estimated duration {estimated:.1f}s below 8s")
    return problems


def route_selection(profile: dict, package_root: Path) -> list[str]:
    """Resolve the conditional routing contract for one offline plan profile."""
    selected = ["SKILL.md"]
    reps = set(profile.get("representations", []))
    rep_map = {"2D": "references/2d.md", "2.5D": "references/2.5d.md", "3D": "references/3d.md"}
    for rep in sorted(reps):
        if rep in rep_map:
            selected.append(rep_map[rep])
            if rep == "2.5D":
                selected.append("references/2d.md")
    hybrid = bool(profile.get("hybrid") or len(reps) > 1 or profile.get("mixed_engines"))
    if hybrid:
        selected.append("references/adaptive-hybrid.md")
    detail_3d = hybrid or bool(reps & {"3D", "2.5D"})
    if profile.get("motion"):
        selected.append("references/motion-and-animation.md")
        if detail_3d:
            selected.append("references/motion-3d.md")
    if profile.get("materials"):
        selected.append("references/materials-and-textures.md")
        if detail_3d:
            selected.append("references/materials-3d-optics.md")
    if profile.get("lighting"):
        selected.append("references/lighting-and-rendering.md")
        if detail_3d:
            selected.append("references/lighting-3d-optics.md")
    ordered: list[str] = []
    for item in selected:
        if item not in ordered:
            ordered.append(item)
    root = package_root.resolve()
    for item in ordered:
        candidate = (root / item).resolve()
        if root not in candidate.parents:
            raise RoutingError(f"path escapes package: {item}")
        if not candidate.is_file():
            raise RoutingError(f"missing required module: {item}")
    return ordered


def _excluded(rel: Path) -> bool:
    if rel.as_posix() == "manifest.json":
        return True
    if any(part in EXCLUDED_PARTS for part in rel.parts):
        return True
    return rel.suffix in EXCLUDED_SUFFIXES


def package_files(package_root: Path) -> list[str]:
    root = package_root.resolve()
    files: list[str] = []
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ManifestError(f"symlink rejected: {path.relative_to(root)}")
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if _excluded(rel):
            continue
        posix = rel.as_posix()
        if posix.startswith("/") or ".." in rel.parts:
            raise ManifestError(f"unsafe path: {posix}")
        files.append(posix)
    files.sort()
    if len(files) != len(set(files)):
        raise ManifestError("duplicate package path")
    return files


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical_digest(entries: list[list[str]]) -> str:
    payload = json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def build_manifest(package_root: Path, schema_version: str = "1.0", skill_version: str = "2.1.5-compact") -> dict:
    root = package_root.resolve()
    files = package_files(root)
    entries = [[rel, sha256_file(root / rel)] for rel in files]
    return {
        "schema_version": schema_version,
        "skill_version": skill_version,
        "files": [{"path": rel, "sha256": digest} for rel, digest in entries],
        "package_digest": canonical_digest(entries),
    }


def verify_manifest(package_root: Path) -> dict:
    root = package_root.resolve()
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise ManifestError("manifest.json missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "1.0" or not manifest.get("skill_version"):
        raise ManifestError("manifest metadata invalid")
    entries: list[list[str]] = []
    seen: set[str] = set()
    for item in manifest.get("files", []):
        if not isinstance(item, dict) or set(item) != {"path", "sha256"}:
            raise ManifestError("manifest entry shape invalid")
        rel = item["path"]
        pure = Path(rel)
        if pure.is_absolute() or ".." in pure.parts or rel != pure.as_posix() or rel in seen:
            raise ManifestError(f"unsafe or duplicate manifest path: {rel}")
        seen.add(rel)
        entries.append([rel, item["sha256"]])
    if entries != sorted(entries, key=lambda entry: entry[0]):
        raise ManifestError("manifest entries not sorted")
    actual_files = package_files(root)
    actual_set = set(actual_files)
    manifest_set = {entry[0] for entry in entries}
    if actual_set != manifest_set:
        missing = sorted(manifest_set - actual_set)
        extra = sorted(actual_set - manifest_set)
        raise ManifestError(f"file set mismatch: missing={missing} extra={extra}")
    for rel, digest in entries:
        actual = sha256_file(root / rel)
        if actual != digest:
            raise ManifestError(f"sha256 mismatch: {rel}")
    digest = canonical_digest(entries)
    if digest != manifest.get("package_digest"):
        raise ManifestError("package_digest mismatch")
    return manifest
