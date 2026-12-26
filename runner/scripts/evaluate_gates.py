#!/usr/bin/env python3
"""Terapkan gerbang ringan (DEC-2026-12-10-002) pada satu handoff. Hasilnya deterministik.

Masukannya hanya berkas di repo: adegan, handoff, brief, manifest aset, storyboard, dan catatan QA.
Registrasi aset terjadi saat pengiriman (scripts/send_handoff.py), jadi tidak dinilai di sini.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

import build_bundle
import visual_plan

POLICY = "light-0.1"
FRONT_FIELDS = ("handoff_id", "deliverable_id", "brand_id", "target_platforms", "revision")


def gate(name: str, result: str, reason: str) -> dict:
    return {"gate": name, "result": result, "reason": reason}


def evaluate(
    root: Path, handoff_id: str, drawings: bool = True, pictures_later: bool = False
) -> dict:
    """{"outcome", "policy_version", "package_revision", "gates"}. Gagal tertutup.

    Studio never shows storyboard drawings (``drawings=False``), and makes the missing pictures when it
    packages (``pictures_later=True``).
    """
    gates: list[dict] = []
    revision = ""
    try:
        handoff_id = build_bundle.layout(root, handoff_id).id  # ID lama dan video_id sama-sama dikenal
        scenes, front = build_bundle.handoff(root, handoff_id)
        revision = front.get("revision", "")
        missing = [f for f in FRONT_FIELDS if not front.get(f)]
        if missing or front.get("handoff_id") != handoff_id:
            gates.append(gate("contract", "REJECT", f"front matter: {', '.join(missing) or 'ID'}"))
        elif not re.fullmatch(r"\d+\.\d+(\.\d+)?", revision):
            gates.append(gate("contract", "REJECT", f"revisi {revision!r} tidak valid"))
        else:
            gates.append(gate("contract", "PASS", "front matter dan berkas adegan lengkap"))
        if front.get("handoff_decision") == "REJECT":
            gates.append(gate("handoff", "REJECT", "handoff diputus REJECT"))
    except (build_bundle.BundleError, OSError, KeyError, IndexError, ValueError) as exc:
        gates.append(gate("contract", "REJECT", str(exc)))
    if all(g["result"] == "PASS" for g in gates):
        try:
            gates.append(gate("qa", "PASS", build_bundle.review(root, handoff_id, revision)["decision_id"]))
        except (build_bundle.BundleError, OSError, KeyError, IndexError, ValueError) as exc:
            gates.append(gate("qa", "HOLD", str(exc)))
        try:
            with tempfile.TemporaryDirectory() as directory:
                build_bundle.build(
                    root, handoff_id, Path(directory) / "bundle.zip",
                    drawings=drawings, pictures_later=pictures_later,
                )
            gates.append(gate("completeness", "PASS", "aset, checksum, dan narasi cocok"))
        except (build_bundle.BundleError, OSError, KeyError, StopIteration, ValueError) as exc:
            gates.append(gate("completeness", "HOLD", str(exc)))
        gates += _visual_plan_gate(scenes)
    results = {g["result"] for g in gates}
    outcome = "REJECT" if "REJECT" in results else "HOLD" if "HOLD" in results else "AUTO_ACCEPT"
    return {
        "handoff_id": handoff_id,
        "package_revision": revision,
        "policy_version": POLICY,
        "outcome": outcome,
        "gates": gates,
    }


def _visual_plan_gate(scenes: dict) -> list[dict]:
    """Rencana visual hanya dinilai bila ada (video.visual_plan); tanpa itu hasil gerbang tidak berubah."""
    if visual_plan.plan_of(scenes) is None:
        return []
    problems = visual_plan.review(scenes)
    if problems:
        return [gate("visual_plan", "HOLD", "; ".join(problems[:3]) + (f" (+{len(problems) - 3})" if len(problems) > 3 else ""))]
    return [gate("visual_plan", "PASS", "rencana visual lolos aturan dan tertaut ke narasi")]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("handoff_id")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    decision = evaluate(args.root, args.handoff_id)
    print(json.dumps(decision, ensure_ascii=False, indent=2))
    return 0 if decision["outcome"] == "AUTO_ACCEPT" else 1


if __name__ == "__main__":
    sys.exit(main())
