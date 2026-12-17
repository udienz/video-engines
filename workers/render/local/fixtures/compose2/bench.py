"""Render the compose@2 fixtures with the real local renderer and record the evidence.

    uv run python bench.py --out /tmp/d02 [--chrome PATH] [--only ID,...]

For each plan scene it renders with ``workers/render/local/remotion/render.mjs`` (Remotion, headless
Chrome, software WebGL for 3D), measures wall time, child CPU time and peak RSS, probes the MP4 with
ffprobe, and writes a contact sheet of the first, middle and last frame next to it. The result is
``<out>/evidence.json`` plus ``<out>/shots/<scene>-<hash>.mp4`` and ``<out>/sheets/<scene>.png``.

No screenshots and no mocks: every number here comes from a rendered file on disk.
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import subprocess
import time
from pathlib import Path
from typing import Any

import make_plan
from PIL import Image, ImageChops

HERE = Path(__file__).resolve().parent
REMOTION = HERE.parents[1] / "remotion"


def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, check=False, **kwargs)


def _tree_rss_kb(root: int) -> int:
    """The resident size of one process and its descendants, in KiB, from /proc."""
    total = 0
    pending = [root]
    seen: set[int] = set()
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        try:
            with open(f"/proc/{pid}/statm", "r", encoding="ascii") as handle:
                resident = int(handle.read().split()[1])
            with open(f"/proc/{pid}/task/{pid}/children", "r", encoding="ascii") as handle:
                pending.extend(int(child) for child in handle.read().split())
        except (OSError, ValueError, IndexError):
            continue
        total += resident * (os.sysconf("SC_PAGE_SIZE") // 1024)
    return total


def measure(command: list[str], sample_seconds: float = 0.2) -> dict[str, Any]:
    """Run one command and report the wall time, the child CPU time and the peak resident size.

    ``RUSAGE_CHILDREN`` keeps the largest value any earlier child reached, so a benchmark that
    reuses it would report the same peak for every scene. The tree is sampled from ``/proc``
    instead: the renderer spawns a browser and several helpers, and the number that matters is
    what all of them held at once.
    """
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started = time.monotonic()
    process = subprocess.Popen(
        command,
        cwd=REMOTION,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    peak_kb = 0
    while process.poll() is None:
        peak_kb = max(peak_kb, _tree_rss_kb(process.pid))
        time.sleep(sample_seconds)
    stdout, stderr = process.communicate()
    wall = time.monotonic() - started
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
    return {
        "exit": process.returncode,
        "wall_s": round(wall, 2),
        "cpu_s": round(cpu, 2),
        "cpu_percent_of_one_core": round(cpu / max(wall, 1e-6) * 100, 1),
        "peak_rss_mb": round(peak_kb / 1024, 1),
        "stdout": stdout.strip().splitlines()[-3:],
        "stderr": stderr.strip().splitlines()[-3:],
    }


def probe(video: Path) -> dict[str, Any]:
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,pix_fmt,width,height,r_frame_rate,nb_frames:format=duration,size",
            "-of",
            "json",
            str(video),
        ]
    )
    data = json.loads(result.stdout or "{}")
    stream = (data.get("streams") or [{}])[0]
    fmt = data.get("format") or {}
    return {
        "codec": stream.get("codec_name"),
        "pix_fmt": stream.get("pix_fmt"),
        "width": stream.get("width"),
        "height": stream.get("height"),
        "fps": stream.get("r_frame_rate"),
        "frames": stream.get("nb_frames"),
        "duration_s": round(float(fmt.get("duration") or 0), 2),
        "bytes": int(fmt.get("size") or 0),
    }


def contact_sheet(video: Path, target: Path) -> dict[str, Any]:
    """First, middle and last frame side by side, each labelled by its timestamp."""
    frames = int(probe(video).get("frames") or 0) or 1
    picks = [0, (frames - 1) // 2, frames - 1]
    folder = target.with_suffix("")
    folder.mkdir(parents=True, exist_ok=True)
    tiles = []
    durations = []
    for index, frame in enumerate(picks):
        still = folder / f"frame-{index}.png"
        result = run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(video),
                "-vf",
                f"select=eq(n\\,{frame})",
                "-frames:v",
                "1",
                str(still),
            ]
        )
        if result.returncode != 0 or not still.is_file():
            raise SystemExit(f"ffmpeg could not read frame {frame} of {video}: {result.stderr}")
        tiles.append(Image.open(still))
        durations.append(frame)
    width, height = tiles[0].size
    sheet = Image.new("RGB", (width * len(tiles), height), (255, 255, 255))
    for index, tile in enumerate(tiles):
        sheet.paste(tile, (index * width, 0))
    sheet.save(target, optimize=True)
    for still in folder.glob("*.png"):
        still.unlink()
    folder.rmdir()
    return {
        "sheet": target.name,
        "frames": durations,
        "size": [sheet.width, sheet.height],
        "note": "left is frame 0, middle the middle frame, right the last frame",
    }


def image_stats(video: Path, background: str) -> dict[str, Any]:
    """How much of the frame is drawn, and how much moves: numbers a blank render cannot fake."""
    frames = int(probe(video).get("frames") or 0) or 1
    picks = [0, (frames - 1) // 2, frames - 1]
    folder = video.with_suffix(".frames")
    folder.mkdir(exist_ok=True)
    stills = []
    for index, frame in enumerate(picks):
        still = folder / f"{index}.png"
        result = run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(video),
                "-vf",
                f"select=eq(n\\,{frame})",
                "-frames:v",
                "1",
                str(still),
            ]
        )
        if result.returncode != 0 or not still.is_file():
            raise SystemExit(f"ffmpeg could not read frame {frame} of {video}: {result.stderr}")
        stills.append(Image.open(still).convert("RGB"))
    base = Image.new("RGB", stills[0].size, background)
    coverage = []
    for still in stills:
        difference = ImageChops.difference(still, base).convert("L")
        drawn = sum(difference.histogram()[24:])
        coverage.append(round(drawn / (still.width * still.height), 4))
    moved = ImageChops.difference(stills[0], stills[-1]).convert("L")
    changed = round(sum(moved.histogram()[8:]) / (stills[0].width * stills[0].height), 4)
    colours = len(set(stills[0].getdata()))
    for still in folder.glob("*.png"):
        still.unlink()
    folder.rmdir()
    return {
        "background": background,
        "coverage": coverage,
        "changed_between_first_and_last": changed,
        "colours_first_frame": colours,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--chrome",
        default=str(
            Path.home() / ".cache/ms-playwright/"
            "chromium_headless_shell-1259/"
            "chrome-headless-shell-linux64/chrome-headless-shell"
        ),
    )
    parser.add_argument("--only", default="")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--orientation", choices=sorted(make_plan.ORIENTATIONS), default="portrait")
    options = parser.parse_args()

    out = Path(options.out).resolve()
    shots = out / "shots"
    sheets = out / "sheets"
    shots.mkdir(parents=True, exist_ok=True)
    sheets.mkdir(parents=True, exist_ok=True)

    plan = make_plan.main_with(["--out", str(out), "--orientation", options.orientation])
    evidence: dict[str, Any] = {
        "renderer": "workers/render/local/remotion/render.mjs",
        "chrome": options.chrome,
        "plan": plan,
        "scenes": {},
    }
    only = {part for part in options.only.split(",") if part}
    for scene in plan["scenes"]:
        if only and scene["id"] not in only:
            continue
        command = [
            "node",
            str(REMOTION / "render.mjs"),
            str(out / "plan.json"),
            str(shots),
            "--browser",
            options.chrome,
            "--concurrency",
            str(options.concurrency),
            "--only",
            scene["id"],
        ]
        measured = measure(command)
        if measured["exit"] != 0:
            raise SystemExit(f"render failed for {scene['id']}: {measured['stderr']}")
        video = shots / f"{scene['id']}-{scene['hash']}.mp4"
        if not video.is_file():
            raise SystemExit(f"{scene['id']}: the renderer wrote no {video.name}")
        shot = scene["shots"][0]
        probed = probe(video)
        measured.update(
            scene=scene["id"],
            template=shot["template"],
            plan_frames=scene["frames"],
            video_frames=probed.pop("frames"),
            params=shot["params"],
            assets=shot["assets"],
            video=str(video.relative_to(out)),
            video_sha256=__import__("hashlib").sha256(video.read_bytes()).hexdigest(),
            **probed,
        )
        measured["contact_sheet"] = contact_sheet(video, sheets / f"{scene['id']}.png")
        measured["pixels"] = image_stats(video, shot["params"]["background"])
        measured["seconds_per_frame"] = round(measured["wall_s"] / max(1, scene["frames"]), 3)
        measured["render_fps"] = round(scene["frames"] / max(measured["wall_s"], 1e-6), 2)
        measured["orientation"] = options.orientation
        evidence["scenes"][scene["id"]] = measured
        print(
            f"{scene['id']:28s} {measured['template']:10s} wall {measured['wall_s']:6.1f}s "
            f"cpu {measured['cpu_s']:6.1f}s rss {measured['peak_rss_mb']:7.1f}MB "
            f"sha256 {measured['video_sha256'][:12]}"
        )

    (out / "evidence.json").write_text(json.dumps(evidence, indent=1, sort_keys=True))
    print(f"evidence: {out / 'evidence.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
