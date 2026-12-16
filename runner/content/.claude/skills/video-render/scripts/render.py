"""Final render of one handoff to MP4: gates, voice, plan, per-scene shots, join, QA.

Usage: render.py SCENES.json --handoff PH-ID --editorial-root DIR [--engine hyperframes|remotion]
                 [--work DIR] [--only S1,S2] (--narration NARRATION.zip | --local-draft [--redo-voice])

The voice is not made here. Production audio is made once by Video Engines (media.tts, F5); pass its
audio.narration artifact with --narration and it is unpacked, not spoken again. --local-draft speaks a
draft voice on this machine instead; the master of a draft cannot be sent (send_handoff.py refuses it).
A saved voice whose text hashes still match the scenes file is reused, so a visual change never speaks again.
Output goes to <work>/<engine>/master.mp4 where <work> defaults to
$VE_EDITORIAL_WORK (else <repository>/work)/<DELIVERABLE-ID>/r<revision>/.
Needs the render scripts of Video Engines: set VE_ENGINES_DIR to a checkout of video-engines.
The render refuses to start unless evaluate_gates.py says AUTO_ACCEPT. One scene
renders at a time; a scene whose cached shot (named by its hash) exists is skipped,
so a changed scene is the only one rendered again.
Exit code: 0 done and QA has no FAIL, 1 a step failed or QA has a FAIL, 3 a gate is not green.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
WORK = Path(os.environ.get("VE_EDITORIAL_WORK") or SKILLS.parents[1] / "work")  # gitignored
# The plan.json renderers live in the video-engines repository; VE_ENGINES_DIR points at a checkout of it.
LOCAL_RENDER = Path(os.environ.get("VE_ENGINES_DIR", "/nonexistent")) / "workers/render/local"


def run(cmd: list, label: str) -> None:
    print(f"== {label}", flush=True)
    done = subprocess.run([str(c) for c in cmd])
    if done.returncode:
        raise SystemExit(f"step failed ({label}), exit code {done.returncode}")


def gate(root: Path, handoff_id: str) -> str | None:
    done = subprocess.run([sys.executable, str(root / "scripts/evaluate_gates.py"), handoff_id, "--root", str(root)],
                          capture_output=True, text=True)
    try:
        report = json.loads(done.stdout)
    except ValueError:
        return f"evaluate_gates.py gave no report: {(done.stderr or done.stdout).strip()[-200:]}"
    if report["outcome"] == "AUTO_ACCEPT":
        return None
    bad = "; ".join(f"{g['gate']}: {g['reason']}" for g in report["gates"] if g["result"] != "PASS")
    return f"{report['outcome']} ({bad})"


def chrome() -> str | None:
    found = sorted(Path("/opt/pw-browsers").glob("chromium-*/chrome-linux64/chrome"))
    return str(found[-1]) if found else None


def voice_is_current(audio: Path, scenes: dict, origin: str) -> bool:
    """True when the saved voice and its word times were made from exactly the narration of `scenes`, by `origin` (engines or local-draft)."""
    try:
        saved = json.loads((audio / "voice.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    wanted = [hashlib.sha256(s["narration"].encode("utf-8")).hexdigest() for s in scenes["scenes"]]
    return saved.get("origin") == origin and (audio / "words.json").exists() and [s.get("text_sha256") for s in saved.get("scenes", [])] == wanted


def shots(engine: str, plan: Path, out: Path, only: str) -> None:
    extra = ["--only", only] if only else []
    if not LOCAL_RENDER.is_dir():
        sys.exit(f"{LOCAL_RENDER} is missing: set VE_ENGINES_DIR to a checkout of video-engines "
                 "that has workers/render/local")
    if os.environ.get("VE_RENDER_DOCKER") == "1":
        # Chromium, HyperFrames and Remotion live in the render image; the host needs only Docker.
        run(["bash", LOCAL_RENDER / "docker/run.sh", engine, plan, out, *extra], f"{engine} shots (docker)")
        return
    if engine == "hyperframes":
        run([sys.executable, LOCAL_RENDER / "hyperframes/render_shots.py", plan, out, *extra], "hyperframes shots")
        return
    remotion = LOCAL_RENDER / "remotion"
    if not (remotion / "node_modules").is_dir():
        run(["npm", "ci", "--no-audit", "--no-fund", "--prefix", remotion], "npm ci (remotion)")
    browser = ["--browser", chrome()] if chrome() else []
    run(["node", remotion / "render.mjs", plan, out, *browser, *extra], "remotion shots")


def join(plan: dict, plan_dir: Path, shots_dir: Path, target: Path) -> None:
    parts = [shots_dir / f"{s['id']}-{s['hash']}.mp4" for s in plan["scenes"]]
    missing = [p.name for p in parts if not p.exists()]
    if missing:
        raise SystemExit(f"missing shots: {', '.join(missing)}")
    listing = target.parent / "shots.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts), encoding="utf-8")
    run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing,
         "-i", plan_dir / plan["audio"], "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
         "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000", "-b:a", "192k", "-movflags", "+faststart", target],
        "join shots and voice (loudness -14 LUFS, peak -1.5 dBTP)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("scenes", type=Path)
    parser.add_argument("--handoff", required=True)
    parser.add_argument("--editorial-root", type=Path, required=True)
    parser.add_argument("--engine", choices=("hyperframes", "remotion"), default="hyperframes")
    parser.add_argument("--work", type=Path)
    parser.add_argument("--only", default="", help="render only these scene ids (shots of others stay as they are)")
    parser.add_argument("--narration", type=Path, help="the audio.narration artifact made by Video Engines")
    parser.add_argument("--local-draft", action="store_true", help="speak a draft voice here (cannot be sent as a master)")
    parser.add_argument("--redo-voice", action="store_true", help="with --local-draft: speak again")
    parser.add_argument("--voice-engine", choices=("f5", "piper"), default="f5",
                        help="draft voice: f5 (default) or piper (last-resort fallback, only when named)")
    args = parser.parse_args(argv)
    if bool(args.narration) == args.local_draft:
        parser.error("give exactly one of --narration NARRATION.zip or --local-draft")
    root = args.editorial_root.resolve()

    problem = gate(root, args.handoff)
    if problem:
        print(f"not rendering: gate is not green: {problem}", file=sys.stderr)
        return 3
    spec = importlib.util.spec_from_file_location("build_bundle", root / "scripts/build_bundle.py")
    bb = importlib.util.module_from_spec(spec)
    sys.modules["build_bundle"] = bb
    spec.loader.exec_module(bb)
    scenes, front = bb.handoff(root, args.handoff)
    work = (args.work or WORK / scenes["deliverable_id"] / f"r{front['revision']}").resolve()
    audio, plan_dir, out = work / "audio", work / "plan", work / args.engine
    try:
        if args.redo_voice or not voice_is_current(audio, scenes, "engines" if args.narration else "local-draft"):
            if args.narration:
                run([sys.executable, SKILLS / "video-audio/scripts/audio.py", "import-narration", args.narration,
                     args.scenes, "--out", audio], "import narration (made by Video Engines)")
            else:
                run([sys.executable, "-W", "ignore", SKILLS / "video-audio/scripts/audio.py", "voice", args.scenes,
                     "--out", audio, "--engine", args.voice_engine, "--local-draft"], "voice (local draft)")
            run([sys.executable, "-W", "ignore", SKILLS / "video-audio/scripts/audio.py", "align", args.scenes, "--voice-dir", audio], "align")
        run([sys.executable, SKILLS / "video-scene/scripts/make_plan.py", args.scenes, "--voice-dir", audio,
             "--editorial-root", root, "--out", plan_dir], "plan")
        plan = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
        shots(args.engine, plan_dir / "plan.json", out / "shots", args.only)
        if args.only:
            print("partial render (--only): not joining")
            return 0
        join(plan, plan_dir, out / "shots", out / "master.mp4")
        (out / "qa").mkdir(exist_ok=True)
        done = subprocess.run([sys.executable, SKILLS / "video-qa/scripts/qa.py", out / "master.mp4", "--handoff", args.handoff,
                               "--editorial-root", root, "--contact-sheet", out / "qa/contact-sheet.png",
                               "--json", out / "qa/report.json"])
    except SystemExit as stop:
        print(f"render stopped: {stop}", file=sys.stderr)
        return 1
    print(f"master: {out / 'master.mp4'}\nqa report: {out / 'qa/report.json'}")
    return 1 if done.returncode else 0


if __name__ == "__main__":
    sys.exit(main())
