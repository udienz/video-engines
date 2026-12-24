"""Re-check existing handoff packages in a Video workspace with the /video skill's rules.

Usage: audit_handoff.py --workspace DIR [PH-ID ...] [--json FILE]

Works without any MP4. For each handoff it runs the editorial gates, builds the
intake bundle in a temp folder (review note, narration quotes, asset
checksums), estimates the narration length from the word count, and looks for
overlap with the other handoffs. It never speaks the narration: production audio
is made once, by the Video Engines TTS task (F5), and an audit must not make a
second voice. Read-only for the workspace.
Exit code: 0 no FAIL, 1 any FAIL, 2 bad input. Limits are our own defaults.
"""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
SLOP_CHECK_ENV = "VE_SLOP_CHECK"  # path of check_slop.py, when the style check is wanted

POLICY_FPS = 30        # new videos; older files keep their own fps
MAX_SCENES = 40        # production-render limit in Video Engines
DURATION_DRIFT = 0.15  # WARN beyond this share away from the target
# F5 speaks about 3 words per second (DEC-2026-12-05-002, from a two-sentence sample, so rough).
F5_WORDS_PER_SECOND = 3.0


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def row(check: str, status: str, detail: str) -> dict:
    return {"check": check, "status": status, "detail": detail}


def gates(root: Path, handoff_id: str) -> list[dict]:
    done = subprocess.run([sys.executable, str(root / "scripts/evaluate_gates.py"), handoff_id, "--root", str(root)],
                          capture_output=True, text=True)
    try:
        report = json.loads(done.stdout)
    except ValueError:
        return [row("editorial-gates", "FAIL", (done.stderr or done.stdout).strip()[-200:] or "no output")]
    bad = [f"{g['gate']}: {g['reason']}" for g in report["gates"] if g["result"] != "PASS"]
    ok = report["outcome"] == "AUTO_ACCEPT"
    return [row("editorial-gates", "PASS" if ok else "FAIL",
                f"{report['outcome']} under {report['policy_version']}" + (f"; {'; '.join(bad)}" if bad else ""))]


def bundle(bb, root: Path, handoff_id: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        try:
            bb.build(root, handoff_id, Path(tmp) / "bundle.zip")
        except (bb.BundleError, OSError, KeyError, StopIteration, ValueError) as error:
            return row("bundle", "FAIL", str(error))
    return row("bundle", "PASS", "review PASS, narration equals the brief, assets match their checksums")


def spec(scenes: dict, front: dict) -> list[dict]:
    out = []
    size = f"{scenes['width']}x{scenes['height']}"
    out.append(row("size", "PASS" if front.get("resolution") == size else "FAIL",
                   f"scenes file {size}, handoff {front.get('resolution')}"))
    fps = float(scenes["fps"])
    if front.get("frame_rate") and abs(float(front["frame_rate"]) - fps) > 0.01:
        out.append(row("frame-rate", "FAIL", f"scenes file {fps:g} fps, handoff {front['frame_rate']}"))
    elif fps != POLICY_FPS:
        out.append(row("frame-rate", "INFO", f"{fps:g} fps; new videos use {POLICY_FPS}. Old files are not changed."))
    else:
        out.append(row("frame-rate", "PASS", f"{fps:g} fps"))
    count = len(scenes["scenes"])
    out.append(row("scene-count", "PASS" if count <= MAX_SCENES else "WARN", f"{count} scenes (render limit {MAX_SCENES})"))
    return out


def timing(scenes: dict, front: dict) -> dict:
    """Narration length from the word count at the F5 rate. An estimate: nothing is synthesized.

    The real length is known only after the TTS task has spoken the narration once; that audio is
    the canonical one. An estimate outside the range is a WARN, never a FAIL.
    """
    words = sum(len(s["narration"].split()) for s in scenes["scenes"])
    seconds = words / F5_WORDS_PER_SECOND
    low, _, high = front.get("duration_range_seconds", "").partition("-")
    note = f"about {seconds:.0f} s of speech for {words} words (estimate at {F5_WORDS_PER_SECOND:g} words per second, nothing spoken)"
    if low and high and not float(low) <= seconds <= float(high):
        return row("narration-length", "WARN", f"{note}, outside the range {low}-{high} s")
    target = float(front["duration_target_seconds"]) if front.get("duration_target_seconds") else None
    if target and abs(seconds - target) / target > DURATION_DRIFT:
        return row("narration-length", "WARN", f"{note}, more than 15% from the {target:g} s target")
    return row("narration-length", "PASS", f"{note}, inside {low}-{high} s" if low and high else note)


def style(scenes: dict) -> dict:
    given = os.environ.get(SLOP_CHECK_ENV)
    slop = Path(given) if given else None
    if not slop or not slop.is_file():
        return row("narration-style", "NOT_CHECKED", f"set {SLOP_CHECK_ENV} to the path of check_slop.py")
    with tempfile.TemporaryDirectory() as tmp:
        text = Path(tmp) / "narration.md"
        text.write_text("\n\n".join(s["narration"] for s in scenes["scenes"]), encoding="utf-8")
        done = subprocess.run([sys.executable, str(slop), str(text)], capture_output=True, text=True)
    hits = re.search(r"(\d+) potential issue", done.stdout)
    return row("narration-style", "WARN" if hits else "PASS",
               f"check_slop.py: {hits[1]} potential issue(s)" if hits else "check_slop.py found no AI tells")


def overlaps(scenes_by_id: dict, similar) -> dict:
    found: dict[str, list[str]] = {i: [] for i in scenes_by_id}
    for a in scenes_by_id:
        for b in scenes_by_id:
            if a >= b:
                continue
            wa, wb = similar.words(scenes_by_id[a]["title"]), similar.words(scenes_by_id[b]["title"])
            shared = wa & wb
            if len(shared) >= 2 and len(shared) / min(len(wa), len(wb)) >= similar.OVERLAP:
                found[a].append(b)
                found[b].append(a)
    return {i: row("overlap", "WARN", "title overlaps " + ", ".join(sorted(o))) if o
            else row("overlap", "PASS", "no title overlap with the other handoffs") for i, o in found.items()}


NOT_CHECKED = [
    ("claims-vs-sources", "needs the factcheck stage, which is not built"),
    ("silent-test", "needs a fresh agent reading each shot without the narration"),
    ("voice-quality", "nobody has listened to the generated voice"),
    ("assets-look-right", "image content and licence are not judged here"),
]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("handoffs", nargs="*")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--json", type=Path, dest="json_out")
    args = parser.parse_args(argv)
    root = args.workspace.resolve()
    if not (root / "scripts/build_bundle.py").is_file():
        print(f"error: {root} is not a Video workspace (no scripts/build_bundle.py)", file=sys.stderr)
        return 2
    bb = load("build_bundle", root / "scripts/build_bundle.py")
    similar = load("similar_topics", SKILLS / "video-brief/scripts/similar_topics.py")
    ids = args.handoffs or load("video_manifest", root / "scripts/video_manifest.py").handoff_ids(root)
    loaded = {}
    try:
        for hid in ids:
            loaded[hid] = bb.handoff(root, hid)
    except (bb.BundleError, OSError, KeyError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    near = overlaps({h: s for h, (s, _) in loaded.items()}, similar)
    report, failed = [], False
    for hid, (scenes, front) in loaded.items():
        checks = (gates(root, hid) + [bundle(bb, root, hid)] + spec(scenes, front)
                  + [timing(scenes, front), style(scenes), near[hid]]
                  + [row(name, "NOT_CHECKED", why) for name, why in NOT_CHECKED])
        verdict = "FAIL" if any(c["status"] == "FAIL" for c in checks) else \
                  "WARN" if any(c["status"] == "WARN" for c in checks) else "PASS"
        failed |= verdict == "FAIL"
        report.append({"handoff": hid, "title": scenes["title"], "status": front.get("status"), "verdict": verdict,
                       "checks": checks})
        print(f"{verdict:4}  {hid}  {scenes['title']}")
        for c in checks:
            if c["status"] in ("FAIL", "WARN", "INFO"):
                print(f"      {c['status']:5} {c['check']}: {c['detail']}")
    print("\nnot checked for any handoff: " + "; ".join(f"{n} ({w})" for n, w in NOT_CHECKED))
    if args.json_out:
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
