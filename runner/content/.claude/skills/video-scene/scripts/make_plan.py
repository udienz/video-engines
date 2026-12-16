"""Build the render plan for a video from a scenes file and its voice.

Usage: make_plan.py SCENES.json --voice-dir DIR --editorial-root DIR --out DIR

Reads the output of `video-audio` (voice.json, words.json, one wav per scene),
resolves each scene's assets through the asset manifest named in the scenes
file (checking size and sha256), and writes to --out:
  plan.json      scenes with start frame, frame count, images, screen text,
                 caption words in frames, layout, and a hash per scene; a scene
                 with 3D shots (video.visual_plan, render.mode "3d") also has `shots`
  voice-all.wav  the scene voices joined, each padded to exactly its frame count
  assets/        the image files the plan uses
Both renderers (Remotion, HyperFrames) read only plan.json, so they cannot
disagree about timing. Standard library only.
"""
import argparse
import hashlib
import json
import re
import sys
import wave
from pathlib import Path

CHUNK_WORDS = 6
TEMPLATE = "scene-2d-1"  # bump when the look of a scene changes, so cached shots are redone
TEMPLATE_3D = "scene-3d-1"  # mixed into the hash of scenes that hold 3D shots only, so other scenes keep their cache
TEMPLATE_ID = re.compile(r"^[a-z][a-z0-9_]*@[0-9]+$")
ROW = re.compile(r"^\| (AST-\S+) \| `([^`]+)` \| (\d+) \| `([0-9a-f]{64})` \|", re.M)


class PlanError(Exception):
    pass


def resolve_assets(root: Path, scenes: dict, out: Path) -> dict[str, str]:
    manifest = root / scenes["asset_manifest"]
    rows = {r[0]: r[1:] for r in ROW.findall(manifest.read_text(encoding="utf-8"))}
    (out / "assets").mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}
    for scene in scenes["scenes"]:
        for asset_id in scene["assets"]:
            if asset_id in files:
                continue
            if asset_id not in rows:
                raise PlanError(f"{asset_id} is not in {manifest.name}")
            name, size, sha = rows[asset_id]
            data = (manifest.parent / name).read_bytes()
            if len(data) != int(size) or hashlib.sha256(data).hexdigest() != sha:
                raise PlanError(f"{asset_id}: file does not match the manifest checksum")
            (out / "assets" / Path(name).name).write_bytes(data)
            files[asset_id] = Path(name).name
    return files


def layout(width: int, height: int) -> dict:
    image_h = round(height * (0.615 if height > width else 0.72))
    return {"image": {"x": 0, "y": 0, "w": width, "h": image_h},
            "text": {"x": 0, "y": image_h, "w": width, "h": height - image_h}}


def three_shots(scenes: dict, scene_id: str, frames: int, fps: int) -> list[dict]:
    """The 3D shots of one scene from video.visual_plan, as frames counted from the scene start.

    A shot counts as 3D when its animation_brief.render.mode is "3d". Everything else in the visual plan is
    ignored here, so a scenes file without 3D shots gives the same plan as before.
    """
    plan = (scenes.get("video") or {}).get("visual_plan") or {}
    found = next((s for s in plan.get("scenes", []) if s.get("id") == scene_id), None)
    out = []
    for shot in (found or {}).get("shots", []):
        render = (shot.get("animation_brief") or {}).get("render") or {}
        if render.get("mode") != "3d":
            continue
        template = render.get("template", "")
        if not TEMPLATE_ID.match(template):
            raise PlanError(f"{shot['id']}: render.template must look like name@1, got {template!r}")
        start = round((shot["timing"]["start_ms"] - found["start_ms"]) * fps / 1000)
        length = round(shot["timing"]["duration_ms"] * fps / 1000)
        if start < 0 or length < 1 or start + length > frames:
            raise PlanError(f"{shot['id']}: frames {start} to {start + length} fall outside scene {scene_id} ({frames} frames)")
        out.append({"id": shot["id"], "from": start, "frames": length, "mode": "3d", "template": template,
                    "params": render.get("params", {}), "camera": render.get("camera", {"move": "static"}),
                    "seed": render.get("seed", 0), "area": render.get("area", "full"),
                    "emphasis_at": render.get("emphasis_at", [])})
    out.sort(key=lambda x: x["from"])
    return out


def join_voice(voice_dir: Path, rows: list[dict], fps: int, target: Path) -> None:
    params, parts = None, []
    for row in rows:
        with wave.open(str(voice_dir / row["file"]), "rb") as w:
            if params is None:
                params = w.getparams()
            elif (w.getframerate(), w.getsampwidth(), w.getnchannels()) != (params.framerate, params.sampwidth, params.nchannels):
                raise PlanError(f"{row['file']}: audio format differs from the first scene")
            pcm = w.readframes(w.getnframes())
        want = round(row["frames"] / fps * params.framerate) * params.sampwidth * params.nchannels
        if len(pcm) > want:
            raise PlanError(f"{row['id']}: voice is longer than its {row['frames']} frames")
        parts.append(pcm + b"\0" * (want - len(pcm)))
    with wave.open(str(target), "wb") as w:
        w.setparams(params)
        w.writeframes(b"".join(parts))


def build(scenes_path: Path, voice_dir: Path, root: Path, out: Path) -> dict:
    scenes = json.loads(scenes_path.read_text(encoding="utf-8"))
    voice = json.loads((voice_dir / "voice.json").read_text(encoding="utf-8"))
    words = {r["id"]: r["words"] for r in json.loads((voice_dir / "words.json").read_text(encoding="utf-8"))}
    fps = int(voice["fps"])
    if fps != int(scenes["fps"]):
        raise PlanError(f"voice was made at {fps} fps but the scenes file says {scenes['fps']}; redo `voice`")
    if [r["id"] for r in voice["scenes"]] != [s["id"] for s in scenes["scenes"]]:
        raise PlanError("voice.json and the scenes file list different scenes; redo `voice`")
    out.mkdir(parents=True, exist_ok=True)
    files = resolve_assets(root, scenes, out)
    plan_scenes = []
    for scene, row in zip(scenes["scenes"], voice["scenes"]):
        cues, chunk, size = [], 0, 0
        for w in words[scene["id"]]:
            cues.append({"word": w["word"], "start": round(w["start"] * fps),
                         "end": max(round(w["end"] * fps), round(w["start"] * fps) + 1), "chunk": chunk})
            size += 1
            if size >= CHUNK_WORDS or re.search(r"[.!?]$", w["word"]):  # same rule as the SRT cues
                chunk, size = chunk + 1, 0
        item = {"id": scene["id"], "start_frame": row["start_frame"], "frames": row["frames"],
                "screen_text": scene["screen_text"], "images": [files[a] for a in scene["assets"]], "words": cues}
        shots = three_shots(scenes, scene["id"], row["frames"], fps)
        if shots:
            item["shots"] = shots
        checksums = [hashlib.sha256((out / "assets" / name).read_bytes()).hexdigest() for name in item["images"]]
        # start_frame is left out: a shot looks the same wherever it sits in the video, so a change
        # in an earlier scene must not make this one render again
        local = {k: v for k, v in item.items() if k != "start_frame"}
        key = [local, checksums, TEMPLATE, scenes["width"], scenes["height"], fps]
        if shots:
            key.append(TEMPLATE_3D)
        digest = hashlib.sha256(json.dumps(key, sort_keys=True).encode())
        plan_scenes.append({**item, "hash": digest.hexdigest()[:12]})
    join_voice(voice_dir, voice["scenes"], fps, out / "voice-all.wav")
    plan = {"template": TEMPLATE, "deliverable_id": scenes["deliverable_id"], "title": scenes["title"],
            "width": int(scenes["width"]), "height": int(scenes["height"]), "fps": fps,
            "total_frames": voice["total_frames"], "audio": "voice-all.wav",
            "layout": layout(int(scenes["width"]), int(scenes["height"])), "scenes": plan_scenes}
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    return plan


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("scenes", type=Path)
    parser.add_argument("--voice-dir", type=Path, required=True)
    parser.add_argument("--editorial-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        plan = build(args.scenes, args.voice_dir, args.editorial_root, args.out)
    except (PlanError, OSError, KeyError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"{len(plan['scenes'])} scenes, {plan['total_frames']} frames at {plan['fps']} fps -> {args.out / 'plan.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
