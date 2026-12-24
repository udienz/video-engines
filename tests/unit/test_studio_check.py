"""The example in templates/studio-files.md is what sessions copy, so it must pass the real checks."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ve_contracts.visual_requirements import VisualRequirementsV1

pytest.importorskip("yaml")

RUNNER = Path(__file__).resolve().parents[2] / "runner"
VIDEO = "balon-udara-panas_id_short_std"


def run(root: Path, script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(root / "scripts" / script), *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_documented_example_passes_and_every_problem_is_listed(tmp_path: Path) -> None:
    for tree in ("scripts", "schemas", "config", "templates"):
        shutil.copytree(RUNNER / tree, tmp_path / tree)
    (tmp_path / ".studio").mkdir()
    plan = {"width": 1080, "height": 1920, "fps": 30, "style": "auto"}
    (tmp_path / ".studio/task.json").write_text(json.dumps({"input": {"visual_plan": plan}}))
    guide = (RUNNER / "templates/studio-files.md").read_text()
    files = dict(re.findall(r"^### (\S+)\n.*?^```\w+\n(.*?)^```$", guide, re.M | re.S))
    topic = next(name for name in files if name.startswith("topics/"))
    (tmp_path / "topics").mkdir()
    (tmp_path / topic).write_text(files.pop(topic))
    made = run(
        tmp_path, "video_manifest.py", "new-family", "--title", "Balon udara panas",
        "--topic", "TOP-SCI-BUOYANCY-001", "--slug", "balon-udara-panas",
    )  # fmt: skip
    assert made.returncode == 0, made.stderr
    made = run(
        tmp_path, "video_manifest.py", "new-video", "--family", "balon-udara-panas",
        "--language", "id-ID", "--format", "short",
    )  # fmt: skip
    assert made.stdout.strip() == f"videos/{VIDEO}/VIDEO.md", made.stderr
    folder = tmp_path / "videos" / VIDEO
    for name, body in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(body)
    VisualRequirementsV1.model_validate_json(files["visual-requirements.json"])

    good = run(tmp_path, "studio_check.py", VIDEO)
    assert (good.stdout.strip(), good.returncode) == ("OK", 0), good.stdout + good.stderr

    # A perspective camera is never checked. Counted as a mistake, that advice kept a session going
    # for 9 million tokens, and it hid the gates.
    story = json.loads(files["storyboard.json"])
    story[0]["compose"] |= {
        "projection": "perspective",
        "objects": [
            {
                "id": "balon",
                "kind": "sphere",
                "position": [0, 1, 0],
                "radius": 1,
                "color": "#cc3344",
            }
        ],
        "motions": [],
        "camera": {
            "move": "static",
            "from": {"pos": [0, 1, 10], "target": [0, 1, 0], "fov": 40},
            "to": {"pos": [0, 1, 10], "target": [0, 1, 0], "fov": 40},
        },
    }
    (folder / "storyboard.json").write_text(json.dumps(story))
    advised = run(tmp_path, "studio_check.py", VIDEO)
    assert "look: S1: kamera tidak diperiksa" in advised.stdout, advised.stdout
    assert (advised.stdout.splitlines()[-1], advised.returncode) == ("OK", 0)
    (folder / "handoff.md").rename(tmp_path / "handoff.md")
    gated = run(tmp_path, "studio_check.py", VIDEO)
    assert gated.returncode == 1 and "look: S1" in gated.stdout, gated.stdout + gated.stderr
    (tmp_path / "handoff.md").rename(folder / "handoff.md")

    # Two independent mistakes are both named in one run, so a session does not fix them one by one.
    story = json.loads(files["storyboard.json"])
    story[0]["compose"]["objects"][0]["radius"] = 0
    (folder / "storyboard.json").write_text(json.dumps(story))
    (folder / "deliverable.md").write_text(files["deliverable.md"].replace("pun naik", "naik"))
    bad = run(tmp_path, "studio_check.py", VIDEO)
    assert bad.returncode == 1
    assert "objects[0].radius" in bad.stdout and "deliverable.md" in bad.stdout
