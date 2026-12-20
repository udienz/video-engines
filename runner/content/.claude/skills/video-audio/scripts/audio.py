"""Narration audio and word timing for /video: `import-narration`, `align`, and `voice` (drafts only).

Production audio is made once, by the Video Engines TTS task (F5), and arrives here as the
`audio.narration` artifact. This script does not make production audio.

import-narration: unpack that artifact into a folder the later steps read (voice.json, one wav
       per scene padded with lead-in and tail, canonical files kept as they came).
align: faster-whisper word times, matched back to the script spelling, written
       to words.json and captions.srt, on the same wav.
voice: a local DRAFT voice, only with --local-draft: F5 (the default) or, when named, Piper.
       voice.json says origin "local-draft"; send_handoff.py refuses a master made from it.

Run with a Python that has the packages of requirements.txt (see setup.sh).
"""
import argparse
import difflib
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import wave
import zipfile
from pathlib import Path

VOICE = "id_ID-news_tts-medium"  # the Piper voice, the fallback engine
F5_VOICE = "F5-TTS-INDO-FINETUNE-V2"
DEFAULT_ENGINE = "f5"
# Folder of the Hugging Face download (f5_tts_indo_v2.pt, vocab.txt, ref_reporter.mp3). Override with TTS_INDO_V2_DIR.
F5_REF_AUDIO = "ref_reporter.mp3"  # clean female reference from the model card
F5_REF_TEXT = "dikatakan ternyata cek 3 miliar yang diberikan untuk mahar pernikahan ini adalah palsu."
LEAD, TAIL = 0.3, 0.35  # seconds of silence before and after each line of a draft voice
ENGINES_LEAD, ENGINES_TAIL = 0.25, 0.35  # the same padding Video Engines puts around a scene
NARRATION_MANIFEST = "narration.json"
MIN_CUE = 0.3           # shortest caption cue, seconds
CUE_WORDS = 6
MIN_MATCH = 0.8         # below this share of matched words, the timing is not trusted


def work_dir() -> Path:
    """Models and the F5 virtualenv. VE_EDITORIAL_WORK, else ./work of this repository (gitignored)."""
    return Path(os.environ.get("VE_EDITORIAL_WORK") or Path(__file__).resolve().parents[4] / "work")


def models_dir() -> Path:
    return work_dir() / "models"


def tts_dir() -> Path:
    return Path(os.environ.get("TTS_INDO_V2_DIR") or Path.home() / "git/TTS-INDO-V2")


def vocoder_dir() -> Path:
    return models_dir() / "vocos-mel-24khz"


def f5_python() -> Path:
    return work_dir() / "f5-venv/bin/python"


def f5_missing() -> str | None:
    """Why F5 cannot run, or None. Nothing falls back to Piper silently: the voice and the license differ."""
    folder = tts_dir()
    for name in ("f5_tts_indo_v2.pt", "vocab.txt", F5_REF_AUDIO):
        if not (folder / name).is_file():
            return f"{folder / name} is missing; set TTS_INDO_V2_DIR to the model folder (or use --engine piper)"
    for name in ("config.yaml", "pytorch_model.bin"):
        if not (vocoder_dir() / name).is_file():
            return f"{vocoder_dir() / name} is missing; run bash .claude/skills/video-audio/setup.sh (or use --engine piper)"
    if not f5_python().exists():
        return f"{f5_python()} is missing; run bash .claude/skills/video-audio/setup.sh (or use --engine piper)"
    return None


def synthesize_f5(scenes: list[dict], table: dict, out: Path, nfe: int) -> None:
    """Write out/<id>.wav for every scene with F5-TTS in the F5 virtualenv; the model loads once."""
    problem = f5_missing()
    if problem:
        raise SystemExit(f"F5-TTS is not ready: {problem}")
    with tempfile.TemporaryDirectory() as scratch:
        jobs = Path(scratch) / "jobs.json"
        jobs.write_text(json.dumps({"scenes": [{"id": s["id"], "text": pronounce(s["narration"], table)}
                                               for s in scenes]}, ensure_ascii=False), encoding="utf-8")
        done = subprocess.run([str(f5_python()), "-W", "ignore", str(Path(__file__).with_name("f5_synth.py")),
                               str(jobs), "--out", str(out), "--tts-dir", str(tts_dir()), "--vocoder-dir", str(vocoder_dir()),
                               "--ref-audio", F5_REF_AUDIO, "--ref-text", F5_REF_TEXT, "--nfe", str(nfe)])
    if done.returncode:
        raise SystemExit(f"F5-TTS failed with exit code {done.returncode}")


def synthesize_piper(scenes: list[dict], table: dict, out: Path, models: Path) -> None:
    from piper import PiperVoice
    model = PiperVoice.load(str(models / "piper" / f"{VOICE}.onnx"))
    for scene in scenes:
        with wave.open(str(out / f"{scene['id']}.wav"), "wb") as raw:
            model.synthesize_wav(pronounce(scene["narration"], table), raw)


def key(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


def pronounce(text: str, table: dict) -> str:
    for word, spoken in table.items():
        text = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", spoken, text)
    return text


def load_scenes(path: Path) -> tuple[list[dict], int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["scenes"], int(data.get("fps", 30))


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def voice(args) -> int:
    if not args.local_draft:
        print("not speaking: production audio is made once by Video Engines (media.tts, F5). Import it with "
              "`import-narration <narration.zip>`, or pass --local-draft for a draft that cannot be sent as a master.",
              file=sys.stderr)
        return 2
    scenes, file_fps = load_scenes(args.scenes)
    fps = args.fps or file_fps
    table = json.loads(args.pronunciation.read_text(encoding="utf-8")) if args.pronunciation else {}
    args.out.mkdir(parents=True, exist_ok=True)
    if args.engine == "f5":
        synthesize_f5(scenes, table, args.out, args.nfe)
    else:
        synthesize_piper(scenes, table, args.out, args.models)
    rows, start = [], 0
    for scene in scenes:
        path = args.out / f"{scene['id']}.wav"
        with wave.open(str(path), "rb") as raw:
            params, pcm = raw.getparams(), raw.readframes(raw.getnframes())
        rate, pad = params.framerate, params.sampwidth * params.nchannels
        silence = lambda seconds, rate=rate, pad=pad: b"\0" * (round(seconds * rate) * pad)
        with wave.open(str(path), "wb") as out:
            out.setparams(params)
            out.writeframes(silence(LEAD) + pcm + silence(TAIL))
        seconds = len(pcm) / pad / rate + LEAD + TAIL
        frames = math.ceil(seconds * fps)
        rows.append({"id": scene["id"], "file": path.name, "seconds": round(seconds, 3), "frames": frames,
                     "start_frame": start, "words": len(scene["narration"].split()),
                     "text_sha256": text_sha256(scene["narration"])})
        start += frames
    manifest = {"voice": F5_VOICE if args.engine == "f5" else VOICE, "engine": args.engine, "origin": "local-draft", "fps": fps, "lead": LEAD, "tail": TAIL, "scenes": rows,
                "total_frames": start, "total_seconds": round(start / fps, 3)}
    (args.out / "voice.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    for row in rows:
        print(f"{row['id']:>4}  {row['seconds']:6.2f} s  {row['frames']:4d} frames  {row['words']:3d} words")
    print(f"total {manifest['total_seconds']:.1f} s, {start} frames at {fps} fps")
    if args.max_seconds and manifest["total_seconds"] > args.max_seconds:
        print(f"FAIL: {manifest['total_seconds']:.1f} s is over the limit of {args.max_seconds:g} s", file=sys.stderr)
        return 1
    return 0


def pad(pcm: bytes, params, lead: float, tail: float) -> bytes:
    pad_bytes = params.sampwidth * params.nchannels
    silence = lambda seconds: b"\0" * (round(seconds * params.framerate) * pad_bytes)
    return silence(lead) + pcm + silence(tail)


def import_narration(args) -> int:
    """Unpack the audio.narration artifact of Video Engines; the speech is not made again.

    The wav files of the artifact are kept untouched in <out>/canonical/. The wav files the later
    steps read are the same samples with the lead-in and tail silence Video Engines uses, so the
    timing here matches the render. Refuses audio spoken from other text than the scenes file.
    """
    scenes, file_fps = load_scenes(args.scenes)
    fps = args.fps or file_fps
    with zipfile.ZipFile(args.narration) as archive:
        manifest = json.loads(archive.read(NARRATION_MANIFEST))
        spoken = manifest["scenes"]
        if len(spoken) != len(scenes):
            print(f"FAIL: the narration has {len(spoken)} scenes, the scenes file {len(scenes)}", file=sys.stderr)
            return 1
        canonical = args.out / "canonical"
        canonical.mkdir(parents=True, exist_ok=True)
        rows, start = [], 0
        for scene, item in zip(scenes, spoken):
            if item["text_sha256"] != text_sha256(scene["narration"]):
                print(f"FAIL {scene['id']}: the audio was spoken from other text; speak the current script again",
                      file=sys.stderr)
                return 1
            name = Path(item["file"]).name
            (canonical / name).write_bytes(archive.read(item["file"]))
            with wave.open(str(canonical / name), "rb") as raw:
                params, pcm = raw.getparams(), raw.readframes(raw.getnframes())
            path = args.out / f"{scene['id']}.wav"
            with wave.open(str(path), "wb") as out:
                out.setparams(params)
                out.writeframes(pad(pcm, params, ENGINES_LEAD, ENGINES_TAIL))
            seconds = len(pcm) / (params.sampwidth * params.nchannels) / params.framerate + ENGINES_LEAD + ENGINES_TAIL
            frames = math.ceil(seconds * fps)
            rows.append({"id": scene["id"], "file": path.name, "seconds": round(seconds, 3), "frames": frames,
                         "start_frame": start, "words": len(scene["narration"].split()),
                         "text_sha256": item["text_sha256"], "canonical": f"canonical/{name}",
                         "canonical_sha256": hashlib.sha256((canonical / name).read_bytes()).hexdigest()})
            start += frames
    result = {"voice": manifest["model"], "engine": manifest["engine"], "origin": "engines", "fps": fps,
              "lead": ENGINES_LEAD, "tail": ENGINES_TAIL, "reuse_key": manifest.get("reuse_key"),
              "narration_sha256": hashlib.sha256(args.narration.read_bytes()).hexdigest(), "scenes": rows,
              "total_frames": start, "total_seconds": round(start / fps, 3)}
    (args.out / "voice.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(f"imported {len(rows)} scenes, {result['total_seconds']:.1f} s at {fps} fps, engine {manifest['engine']}, "
          f"model {manifest['model']} -> {args.out}")
    return 0


ONES = ["nol", "satu", "dua", "tiga", "empat", "lima", "enam", "tujuh", "delapan", "sembilan", "sepuluh",
        "sebelas"]


def spell(n: int) -> list[str]:
    """Indonesian words for 0 to 999, so a digit heard by whisper can match a number written in words."""
    if n < 12:
        return [ONES[n]]
    if n < 20:
        return [ONES[n - 10], "belas"]
    if n < 100:
        return [ONES[n // 10], "puluh"] + (spell(n % 10) if n % 10 else [])
    if n < 200:
        return ["seratus"] + (spell(n % 100) if n % 100 else [])
    return [ONES[n // 100], "ratus"] + (spell(n % 100) if n % 100 else [])


def pieces(word: str) -> list[str]:
    """Comparable parts of one word: split at hyphens, digits spelled out ("rata-rata" is two, "19" is two)."""
    out: list[str] = []
    for part in word.split("-"):
        k = key(part)
        if k.isdigit() and int(k) < 1000:
            out += spell(int(k))
        elif k:
            out.append(k)
    return out


def match_words(script: list[str], heard: list[dict], length: float) -> list[dict]:
    """Give every script word a time: whisper's where the words agree, interpolated elsewhere.

    Both sides are compared as pieces (see `pieces`), because whisper writes "8" for "delapan" and splits
    "rata-rata" at the hyphen, while the script keeps its own spelling.
    """
    flat_script = [(i, p) for i, w in enumerate(script) for p in pieces(w)]
    flat_heard = []  # (heard index, piece, start, end); a spelled-out digit shares its word's time evenly
    for j, h in enumerate(heard):
        parts = [p for part in h["word"].split("-") for p in pieces(part)]
        for n, p in enumerate(parts):
            step = (h["end"] - h["start"]) / len(parts)
            flat_heard.append((j, p, h["start"] + step * n, h["start"] + step * (n + 1)))
    found = difflib.SequenceMatcher(None, [p for _, p in flat_script], [h[1] for h in flat_heard], autojunk=False)
    spans: dict[int, list[tuple[float, float]]] = {}
    for block in found.get_matching_blocks():
        for offset in range(block.size):
            word_index = flat_script[block.a + offset][0]
            _, _, start, end = flat_heard[block.b + offset]
            spans.setdefault(word_index, []).append((start, end))
    times = {i: (min(a for a, _ in sp), max(b for _, b in sp))
             for i, sp in spans.items() if len(sp) == len(pieces(script[i]))}
    out = []
    for index, word in enumerate(script):
        if index in times:
            out.append({"word": word, "start": times[index][0], "end": times[index][1], "matched": True})
            continue
        before = max((i for i in times if i < index), default=None)
        after = min((i for i in times if i > index), default=None)
        left = times[before][1] if before is not None else 0.0
        right = times[after][0] if after is not None else length
        gap = (after if after is not None else len(script)) - (before + 1 if before is not None else 0)
        slot = (right - left) / max(gap, 1)
        place = index - (before + 1 if before is not None else 0)
        out.append({"word": word, "start": left + slot * place, "end": left + slot * (place + 1), "matched": False})
    return out


def srt_time(seconds: float) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def cues(words: list[dict]) -> list[tuple[float, float, str]]:
    result, group = [], []
    for item in words:
        group.append(item)
        if len(group) >= CUE_WORDS or re.search(r"[.!?]$", item["word"]):
            result.append(group)
            group = []
    if group:
        result.append(group)
    return [(g[0]["start"], max(g[-1]["end"], g[0]["start"] + MIN_CUE), " ".join(w["word"] for w in g)) for g in result]


def align(args) -> int:
    from faster_whisper import WhisperModel
    scenes, _ = load_scenes(args.scenes)
    manifest = json.loads((args.voice_dir / "voice.json").read_text(encoding="utf-8"))
    model = WhisperModel("small", device="cpu", compute_type="int8", download_root=str(args.models / "whisper"))
    rows, global_words, status = [], [], 0
    for scene, row in zip(scenes, manifest["scenes"]):
        segments, _ = model.transcribe(str(args.voice_dir / row["file"]), language="id", word_timestamps=True)
        heard = [{"word": w.word, "start": float(w.start), "end": float(w.end)} for s in segments for w in s.words]
        words = match_words(scene["narration"].split(), heard, row["seconds"])
        share = sum(w["matched"] for w in words) / max(len(words), 1)
        if share < MIN_MATCH:
            print(f"WARN {row['id']}: only {share:.0%} of words matched what whisper heard; check the timing",
                  file=sys.stderr)
            status = 1
        offset = row["start_frame"] / manifest["fps"]
        rows.append({"id": row["id"], "matched_share": round(share, 2), "words": [
            {**w, "start": round(w["start"], 3), "end": round(w["end"], 3)} for w in words]})
        global_words += [{**w, "start": w["start"] + offset, "end": w["end"] + offset} for w in words]
    (args.voice_dir / "words.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"{n}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n" for n, (a, b, text) in enumerate(cues(global_words), 1)]
    (args.voice_dir / "captions.srt").write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(global_words)} words, {len(lines)} caption cues -> {args.voice_dir}")
    return status


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--models", type=Path, default=None, help="default: $VE_EDITORIAL_WORK/models (else <repository>/work/models)")
    sub = parser.add_subparsers(dest="command", required=True)
    n = sub.add_parser("import-narration", help="unpack the audio.narration artifact of Video Engines")
    n.add_argument("narration", type=Path, help="the audio.narration zip")
    n.add_argument("scenes", type=Path, help="deliverables/<ID>.scenes.json")
    n.add_argument("--out", type=Path, required=True)
    n.add_argument("--fps", type=int)
    v = sub.add_parser("voice", help="a local DRAFT voice (needs --local-draft); production audio comes from Video Engines")
    v.add_argument("--local-draft", action="store_true", help="make a draft voice here; it cannot be sent as a master")
    v.add_argument("scenes", type=Path, help="deliverables/<ID>.scenes.json")
    v.add_argument("--out", type=Path, required=True)
    v.add_argument("--fps", type=int)
    v.add_argument("--pronunciation", type=Path, help='JSON like {"REM": "rem"}')
    v.add_argument("--max-seconds", type=float)
    v.add_argument("--engine", choices=("f5", "piper"), default=DEFAULT_ENGINE,
                   help="f5 = F5-TTS Indonesia v2 (default, slow on CPU); piper = last-resort fallback, only when named")
    v.add_argument("--nfe", type=int, default=32, help="F5 diffusion steps; fewer is faster and rougher")
    a = sub.add_parser("align")
    a.add_argument("scenes", type=Path)
    a.add_argument("--voice-dir", type=Path, required=True, help="the --out folder of `voice`")
    args = parser.parse_args(argv)
    args.models = args.models or models_dir()
    if args.command == "import-narration":
        args.out.mkdir(parents=True, exist_ok=True)
        return import_narration(args)
    return voice(args) if args.command == "voice" else align(args)


if __name__ == "__main__":
    sys.exit(main())
