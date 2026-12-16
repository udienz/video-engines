#!/usr/bin/env python3
"""Media QA for a rendered video: specs, loudness, silence, black, white and frozen spans.

Python standard library plus ffmpeg and ffprobe only. Every check ends as PASS,
WARN, FAIL, INFO (value reported, nothing to compare against) or NOT_CHECKED.
Exit code: 0 when nothing FAILs, 1 when something FAILs, 2 when the video or
the handoff cannot be read.

Thresholds marked "default" are our choices, not measured standards; override
them on the command line. Black, white and frozen detection samples the video
at 10 fps and low resolution, so a flash shorter than 0.1 s can be missed.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SAMPLE_FPS = 10
BLACK_YAVG = 20       # default: limited-range black is 16
WHITE_YAVG = 230      # default: limited-range white is 235
MIN_SPAN_SECONDS = 1.0  # black or white must last this long to fail
EDGE_SECONDS = 0.5    # fades at the very start and end are normal

NOT_CHECKED = (
    "visual pops or jumps at transitions",
    "frame cropping at cuts and screen edges",
    "effect A/B pixel proof",
    "audio clicks",
)


def run(*cmd: str) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def result(check: str, status: str, detail: str, **data) -> dict:
    return {"check": check, "status": status, "detail": detail, **({"data": data} if data else {})}


def rate(text: str | None) -> float:
    if not text or text == "0/0":
        return 0.0
    num, _, den = text.partition("/")
    return float(num) / float(den or 1)


def probe(path: Path) -> dict:
    out = run("ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path))
    if out.returncode:
        raise RuntimeError(f"ffprobe failed: {out.stderr.strip()[:300]}")
    return json.loads(out.stdout)


def check_specs(info: dict, expect: dict, want_audio: bool) -> tuple[list[dict], dict]:
    results: list[dict] = []
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    audio = [s for s in info["streams"] if s["codec_type"] == "audio"]
    if video is None:
        return [result("video-stream", "FAIL", "no video stream")], {}
    duration = float(info["format"].get("duration") or video.get("duration") or 0)
    facts = {"width": video["width"], "height": video["height"], "duration": duration}

    codec_ok = video["codec_name"] == "h264"
    results.append(result("video-codec", "PASS" if codec_ok else "FAIL",
                          f"{video['codec_name']} (expected h264)"))
    pix = video.get("pix_fmt", "?")
    results.append(result("pixel-format", "PASS" if pix == "yuv420p" else "WARN",
                          f"{pix} (yuv420p plays everywhere)"))

    got = (video["width"], video["height"])
    if expect.get("size"):
        ok = got == expect["size"]
        results.append(result("size", "PASS" if ok else "FAIL",
                              f"{got[0]}x{got[1]}, expected {expect['size'][0]}x{expect['size'][1]}"))
    else:
        results.append(result("size", "INFO", f"{got[0]}x{got[1]} (no expectation given)"))

    avg, real = rate(video.get("avg_frame_rate")), rate(video.get("r_frame_rate"))
    facts["fps"] = avg
    if expect.get("fps"):
        ok = abs(avg - expect["fps"]) < 0.01
        results.append(result("frame-rate", "PASS" if ok else "FAIL",
                              f"{avg:.3f} fps, expected {expect['fps']:g}"))
    else:
        results.append(result("frame-rate", "INFO", f"{avg:.3f} fps (no expectation given)"))
    if real and abs(avg - real) > 0.01:
        results.append(result("constant-frame-rate", "WARN",
                              f"average {avg:.3f} fps differs from nominal {real:.3f} fps (variable rate)"))

    frames = video.get("nb_frames")
    if frames and frames.isdigit() and avg:
        drift = abs(int(frames) - duration * avg)
        results.append(result("frame-count", "PASS" if drift <= 2 else "WARN",
                              f"{frames} frames for {duration:.2f} s at {avg:.3f} fps"))

    low, high = expect.get("duration_range", (None, None))
    target = expect.get("duration_target")
    if low is not None:
        ok = low <= duration <= high
        results.append(result("duration", "PASS" if ok else "FAIL",
                              f"{duration:.2f} s, accepted range {low:g}-{high:g} s"))
    elif target:
        off = abs(duration - target) / target
        results.append(result("duration", "PASS" if off <= 0.15 else "WARN",
                              f"{duration:.2f} s, target {target:g} s (default tolerance 15%)"))
    else:
        results.append(result("duration", "INFO", f"{duration:.2f} s (no expectation given)"))

    if not audio:
        results.append(result("audio-stream", "FAIL" if want_audio else "INFO",
                              "no audio stream" + ("" if want_audio else " (not expected)")))
    else:
        a = audio[0]
        results.append(result("audio-codec", "PASS" if a["codec_name"] == "aac" else "WARN",
                              f"{a['codec_name']} {a.get('sample_rate', '?')} Hz {a.get('channels', '?')} ch"))
        a_len = float(a.get("duration") or duration)
        gap = abs(a_len - duration)
        results.append(result("audio-video-length", "PASS" if gap <= 0.5 else "WARN",
                              f"audio {a_len:.2f} s, video {duration:.2f} s"))
    facts["has_audio"] = bool(audio)
    return results, facts


def number(text: str) -> float:
    return float("-inf") if "inf" in text else float(text)


def check_audio(path: Path, duration: float, lufs_target: float, lufs_tolerance: float,
                max_silence: float) -> list[dict]:
    out = run("ffmpeg", "-nostdin", "-i", str(path), "-map", "0:a:0", "-af",
              "ebur128=peak=true:framelog=quiet,silencedetect=n=-45dB:d=0.3", "-f", "null", "-")
    err = out.stderr
    results: list[dict] = []
    summary = err[err.rfind("Summary:"):] if "Summary:" in err else ""
    loud = re.search(r"\bI:\s+(-?[\d.]+|-inf)\s+LUFS", summary)
    peak = re.search(r"\bPeak:\s+(-?[\d.]+|-inf)\s+dBFS", summary)
    lra = re.search(r"\bLRA:\s+([\d.]+)\s+LU", summary)
    if not loud:
        return [result("loudness", "FAIL", "could not measure loudness")]
    integrated = number(loud[1])
    detail = f"integrated {integrated:g} LUFS"
    if lra:
        detail += f", range {lra[1]} LU"
    if peak:
        detail += f", true peak {peak[1]} dBTP"
    if integrated < -50:
        status, detail = "FAIL", detail + " (effectively silent)"
    elif abs(integrated - lufs_target) > lufs_tolerance:
        status, detail = "WARN", detail + f" (default target {lufs_target:g} +/- {lufs_tolerance:g})"
    else:
        status = "PASS"
    results.append(result("loudness", status, detail, integrated=integrated))
    if peak and number(peak[1]) > -1.0:
        results.append(result("true-peak", "WARN", f"{peak[1]} dBTP is above -1.0 (default ceiling)"))

    spans: list[tuple[float, float]] = []
    start = None
    for line in err.splitlines():
        if "silence_start:" in line:
            start = float(line.split("silence_start:")[1].split()[0])
        elif "silence_end:" in line and start is not None:
            spans.append((start, float(line.split("silence_end:")[1].split()[0])))
            start = None
    if start is not None:
        spans.append((start, duration))
    long_spans = [(a, b) for a, b in spans if b - a >= max_silence]
    if long_spans:
        text = "; ".join(f"{a:.1f}-{b:.1f} s" for a, b in long_spans[:8])
        results.append(result("silence", "WARN", f"{len(long_spans)} silence(s) of {max_silence:g} s or more: {text}",
                              spans=long_spans))
    else:
        results.append(result("silence", "PASS", f"{len(spans)} pause(s) over 0.3 s, none of {max_silence:g} s or more"))
    return results


def runs(times: list[float], flags: list[bool]) -> list[tuple[float, float]]:
    """Spans (start, end) where consecutive samples are flagged."""
    spans, start = [], None
    for index, flag in enumerate(flags):
        if flag and start is None:
            start = times[index]
        if not flag and start is not None:
            spans.append((start, times[index]))
            start = None
    if start is not None:
        spans.append((start, times[-1] + 1 / SAMPLE_FPS))
    return spans


def check_video(path: Path, duration: float, max_freeze: float) -> list[dict]:
    chain = (f"fps={SAMPLE_FPS},scale=160:-2,freezedetect=n=-60dB:d=0.4,"
             "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-")
    out = run("ffmpeg", "-nostdin", "-i", str(path), "-an", "-vf", chain, "-f", "null", "-")
    times: list[float] = []
    yavg: list[float] = []
    for line in out.stdout.splitlines():
        if "pts_time:" in line:
            times.append(float(line.split("pts_time:")[1].split()[0]))
        elif "signalstats.YAVG=" in line:
            yavg.append(float(line.split("=")[1]))
    count = min(len(times), len(yavg))
    if not count:
        return [result("visual-sampling", "FAIL", "no frames could be sampled")]
    times, yavg = times[:count], yavg[:count]
    results: list[dict] = []
    for name, flags in (("black", [v < BLACK_YAVG for v in yavg]), ("white", [v > WHITE_YAVG for v in yavg])):
        spans = [(a, b) for a, b in runs(times, flags)
                 if b - a >= MIN_SPAN_SECONDS and b > EDGE_SECONDS and a < duration - EDGE_SECONDS]
        if spans:
            text = "; ".join(f"{a:.1f}-{b:.1f} s" for a, b in spans[:8])
            results.append(result(f"{name}-frames", "FAIL", f"{name} for {MIN_SPAN_SECONDS:g} s or more: {text}",
                                  spans=spans))
        else:
            results.append(result(f"{name}-frames", "PASS", f"no {name} span of {MIN_SPAN_SECONDS:g} s or more"))
    starts = [float(m) for m in re.findall(r"freeze_start: ([\d.]+)", out.stderr)]
    lengths = [float(m) for m in re.findall(r"freeze_duration: ([\d.]+)", out.stderr)]
    if len(starts) > len(lengths):  # ffmpeg reports no length for a freeze that lasts to the end of the file
        lengths.append(times[-1] + 1 / SAMPLE_FPS - starts[len(lengths)])
    frozen = list(zip(starts, lengths))
    long_frozen = [(a, d) for a, d in frozen if d >= max_freeze]
    if long_frozen:
        text = "; ".join(f"{a:.1f} s for {d:.1f} s" for a, d in long_frozen[:8])
        results.append(result("frozen-frames", "WARN",
                              f"still image held {max_freeze:g} s or more (static slides can be intended): {text}",
                              spans=long_frozen))
    else:
        longest = max((d for _, d in frozen), default=0.0)
        results.append(result("frozen-frames", "PASS",
                              f"{len(frozen)} still span(s) over 0.4 s, longest {longest:.1f} s"))
    return results


def contact_sheet(path: Path, duration: float, target: Path) -> dict:
    cells = 12
    out = run("ffmpeg", "-nostdin", "-y", "-i", str(path), "-an", "-vf",
              f"fps={cells}/{max(duration, 0.1):.3f},scale=240:-2,tile=4x3", "-frames:v", "1", str(target))
    ok = out.returncode == 0 and target.exists()
    return result("contact-sheet", "INFO" if ok else "WARN", str(target) if ok else out.stderr.strip()[-200:])


def handoff_expectations(root: Path, handoff_id: str) -> tuple[dict, list[str]]:
    """Read size, fps and duration targets for a handoff with video-editorial's own loader."""
    sys.path.insert(0, str(root / "scripts"))
    import build_bundle  # type: ignore  # lives in the editorial repo, used in place

    scenes, front = build_bundle.handoff(root, handoff_id)
    expect: dict = {"size": (int(scenes["width"]), int(scenes["height"])), "fps": float(scenes["fps"])}
    notes: list[str] = []
    if front.get("duration_range_seconds"):
        low, _, high = front["duration_range_seconds"].partition("-")
        expect["duration_range"] = (float(low), float(high))
    if front.get("duration_target_seconds"):
        expect["duration_target"] = float(front["duration_target_seconds"])
    if front.get("frame_rate") and abs(float(front["frame_rate"]) - expect["fps"]) > 0.01:
        notes.append(f"handoff front matter says {front['frame_rate']} fps but the scenes file says {scenes['fps']:g}")
    return expect, notes


def parse_range(text: str) -> tuple[float, float]:
    low, _, high = text.partition("-")
    return float(low), float(high)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("video", type=Path)
    parser.add_argument("--handoff", help="handoff id, e.g. PH-FRACTAL-004-001; reads expectations from the editorial repo")
    parser.add_argument("--editorial-root", type=Path, help="path to the video-editorial checkout (with --handoff)")
    parser.add_argument("--size", help="expected WIDTHxHEIGHT")
    parser.add_argument("--fps", type=float)
    parser.add_argument("--duration-range", help="accepted duration, e.g. 90-120")
    parser.add_argument("--duration-target", type=float)
    parser.add_argument("--no-audio-expected", action="store_true")
    parser.add_argument("--lufs-target", type=float, default=-14.0)
    parser.add_argument("--lufs-tolerance", type=float, default=2.0)
    parser.add_argument("--max-silence", type=float, default=1.5)
    parser.add_argument("--max-freeze", type=float, default=8.0)
    parser.add_argument("--contact-sheet", type=Path)
    parser.add_argument("--json", type=Path, dest="json_out")
    args = parser.parse_args(argv)

    if not args.video.is_file():
        print(f"error: {args.video} is not a file", file=sys.stderr)
        return 2
    expect: dict = {}
    notes: list[str] = []
    try:
        if args.handoff:
            if not args.editorial_root:
                parser.error("--handoff needs --editorial-root")
            expect, notes = handoff_expectations(args.editorial_root, args.handoff)
        if args.size:
            width, _, height = args.size.lower().partition("x")
            expect["size"] = (int(width), int(height))
        if args.fps:
            expect["fps"] = args.fps
        if args.duration_range:
            expect["duration_range"] = parse_range(args.duration_range)
        if args.duration_target:
            expect["duration_target"] = args.duration_target
        info = probe(args.video)
    except Exception as error:  # unreadable video or handoff
        print(f"error: {error}", file=sys.stderr)
        return 2

    results, facts = check_specs(info, expect, want_audio=not args.no_audio_expected)
    if facts:
        if facts["has_audio"]:
            results += check_audio(args.video, facts["duration"], args.lufs_target,
                                   args.lufs_tolerance, args.max_silence)
        else:
            results.append(result("loudness", "NOT_CHECKED", "no audio stream"))
        results += check_video(args.video, facts["duration"], args.max_freeze)
        if args.contact_sheet:
            results.append(contact_sheet(args.video, facts["duration"], args.contact_sheet))
    for item in NOT_CHECKED:
        results.append(result(item, "NOT_CHECKED", "not implemented in this version"))
    for note in notes:
        results.append(result("handoff-metadata", "WARN", note))

    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("PASS", "WARN", "FAIL", "INFO", "NOT_CHECKED")}
    verdict = "FAIL" if counts["FAIL"] else "WARN" if counts["WARN"] else "PASS"
    report = {"video": str(args.video), "verdict": verdict, "counts": counts, "checks": results}
    for item in results:
        print(f"{item['status']:<11} {item['check']}: {item['detail']}")
    print(f"\nverdict {verdict}  " + "  ".join(f"{k} {v}" for k, v in counts.items()))
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=list))
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
