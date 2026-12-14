"""Package a local development story and its matching Libra script. No intake or rendering."""

import argparse
import json
import tempfile
import zipfile
from pathlib import Path

from ve_worker_render import bundle


def build(plan: Path, directory: Path, score: Path) -> None:
    scenes = []
    narration = []
    for index, scene in enumerate(json.loads(plan.read_text()), 1):
        if set(scene) != {"narration", "environment", "actors"}:
            raise ValueError(f"unexpected scene fields at scene {index}")
        line = {"id": f"S{index}", "narration": scene["narration"]}
        narration.append(line)
        shot = {
            "id": f"S{index}-A",
            "template": bundle.STORY_TEMPLATE,
            "words": [0, len(scene["narration"].split())],
            "transition_in": {"type": "cut", "duration_ms": 0},
            "environment": scene["environment"],
            "actors": scene["actors"],
        }
        scenes.append({**line, "shots": [shot]})
    document = {
        "schema_version": 5,
        "renderer": "remotion",
        "title": "Legenda Danau Toba"
        if scenes[0]["shots"][0]["environment"] in bundle.TOBA_ENVIRONMENTS
        else "Timun Mas dan Buto Ijo",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "scenes": scenes,
        "music": {
            "file": "score.wav",
            "license": {"id": "original-development-score"},
            "gain_db": -13,
            "duck": True,
        },
    }
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / "chase.zip"
        with zipfile.ZipFile(source, "x", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("bundle.json", json.dumps(document))
            archive.write(score, "score.wav")
        bundle.unpack(source, Path(scratch), chase_preview=True)
        directory.mkdir(parents=True, exist_ok=False)
        (directory / "chase.zip").write_bytes(source.read_bytes())
        (directory / "narration.json").write_text(
            json.dumps({"schema_version": 1, "language": "id-ID", "scenes": narration})
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--score", required=True, type=Path)
    args = parser.parse_args()
    build(args.plan, args.directory, args.score)
