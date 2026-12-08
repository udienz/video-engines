"""Render each scene of plan.json with HyperFrames to its own video-only MP4.

Usage: render_shots.py PLAN.json SHOTS_DIR [--workers N] [--only S1,S2]
Builds a HyperFrames project next to the plan (hf-project/), then renders one
scene at a time with --start and --end. A scene whose shot (named by the scene
hash) already exists is skipped. Needs Node and network access for npx on first use.
"""

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = "0.10.11"


def project(plan_path: Path, plan: dict) -> Path:
    out = plan_path.parent / "hf-project"
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(plan_path.parent / "assets", out / "assets")
    shutil.copy(HERE.parent / "shared" / "frame-state.js", out / "frame-state.js")
    html = (HERE / "template.html").read_text(encoding="utf-8")
    for key, value in {
        "__W__": plan["width"],
        "__H__": plan["height"],
        "__FPS__": plan["fps"],
        "__DURATION__": plan["total_frames"] / plan["fps"],
        "__PLAN__": json.dumps(plan, ensure_ascii=False).replace("</", "<\\/"),
    }.items():
        html = html.replace(key, str(value))
    (out / "index.html").write_text(html, encoding="utf-8")
    return out


def frames_in(path: Path) -> int:
    done = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_read_frames",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    return int(done.stdout.strip().rstrip(","))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("plan", type=Path)
    parser.add_argument("shots", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--only", default="")
    args = parser.parse_args(argv)
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    three = [x["id"] for x in plan["scenes"] if x.get("shots")]
    if three:  # 3D shots are drawn by the Remotion adapter only
        print(
            f"renderer_unsupported: HyperFrames cannot draw the 3D shots in scene(s) {', '.join(three)}; use --engine remotion",
            file=sys.stderr,
        )
        return 2
    only = args.only.split(",") if args.only else None
    args.shots.mkdir(parents=True, exist_ok=True)
    todo = [
        s
        for s in plan["scenes"]
        if (not only or s["id"] in only)
        and not (args.shots / f"{s['id']}-{s['hash']}.mp4").exists()
    ]
    print(f"hyperframes: {len(todo)} scene(s) to render, the rest are cached")
    if not todo:
        return 0
    proj, fps = project(args.plan.resolve(), plan), plan["fps"]
    for s in todo:
        target = args.shots / f"{s['id']}-{s['hash']}.mp4"
        began = time.time()
        done = subprocess.run(
            [
                "npx",
                "--yes",
                f"hyperframes@{VERSION}",
                "render",
                str(proj),
                "--start",
                str(s["start_frame"] / fps),
                "--end",
                str((s["start_frame"] + s["frames"]) / fps),
                "--fps",
                str(fps),
                "--workers",
                str(args.workers),
                "--format",
                "mp4",
                "-o",
                str(target.resolve()),
                "--quiet",
            ],
            capture_output=True,
            text=True,
        )
        if done.returncode or not target.exists():
            print(
                f"hyperframes: {s['id']} failed\n{(done.stdout + done.stderr)[-600:]}",
                file=sys.stderr,
            )
            return 1
        got = frames_in(target)
        if got != s["frames"]:
            target.unlink()
            print(
                f"hyperframes: {s['id']} produced {got} frames, expected {s['frames']}",
                file=sys.stderr,
            )
            return 1
        print(f"hyperframes: {s['id']} {s['frames']} frames in {time.time() - began:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
