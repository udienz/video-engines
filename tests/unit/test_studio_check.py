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
    assert good.returncode == 0, good.stdout + good.stderr
    assert good.stdout.splitlines()[-1] == "OK" and "look: S1: no picture yet" in good.stdout

    # A drawing left in the storyboard is not shown, so whatever is wrong with it holds nothing.
    # A choreography is accepted, and what the package step prints about it stays out of the JSON.
    said = json.loads(files["scenes.json"])
    said["scenes"][0]["visual"] = {
        "type": "vector", "reason": "Drawn.", "picture": "A balloon, cut open.",
        "choreography": [
            {"moves": "balloon", "action": "rises", "from": "low", "to": "high",
             "purpose": "Warm air lifts it.", "cue": said["scenes"][0]["narration"].split()[0]}
        ],
    }  # fmt: skip
    (folder / "scenes.json").write_text(json.dumps(said))
    moving = run(tmp_path, "studio_check.py", folder.name, "--json")
    assert json.loads(moving.stdout)["problems"] == [], moving.stdout
    assert "choreography" in moving.stderr
    (folder / "scenes.json").write_text(files["scenes.json"])
    story = json.loads(files["storyboard.json"])
    story[0]["compose"] = {"projection": "none", "objects": []}
    (folder / "storyboard.json").write_text(json.dumps(story))
    advised = run(tmp_path, "studio_check.py", VIDEO)
    assert "look: S1: the drawing is not shown" in advised.stdout, advised.stdout
    assert (advised.stdout.splitlines()[-1], advised.returncode) == ("OK", 0)
    (folder / "handoff.md").rename(tmp_path / "handoff.md")
    gated = run(tmp_path, "studio_check.py", VIDEO)
    assert gated.returncode == 1 and "look: S1" in gated.stdout, gated.stdout + gated.stderr
    (tmp_path / "handoff.md").rename(folder / "handoff.md")

    # Two independent mistakes are both named in one run, so a session does not fix them one by one.
    story = json.loads(files["storyboard.json"])
    story[0]["narration"] = "Lain."
    (folder / "storyboard.json").write_text(json.dumps(story))
    (folder / "deliverable.md").write_text(files["deliverable.md"].replace("pun naik", "naik"))
    bad = run(tmp_path, "studio_check.py", VIDEO)
    assert bad.returncode == 1
    assert "storyboard.json narration" in bad.stdout and "deliverable.md" in bad.stdout


def test_a_narration_past_the_asked_length_is_advice_and_past_the_limit_a_problem(
    tmp_path: Path,
) -> None:
    sys.path.insert(0, str(RUNNER / "scripts"))
    import studio_check

    (tmp_path / ".studio").mkdir()
    task = {"input": {"visual_plan": {"seconds": 55}}, "limit_seconds": 100}
    (tmp_path / ".studio/task.json").write_text(json.dumps(task))

    def length(words: int) -> tuple[list[str], list[str]]:
        scenes = [{"id": "S1", "narration": "kata " * words}]
        return studio_check.length(tmp_path, {"language": "id-ID", "scenes": scenes})

    def advice(words: int) -> list[str]:
        problems, lines = length(words)
        assert problems == []
        return lines

    assert advice(99) == []
    (line,) = advice(135)  # 75 seconds, as in the evaluation
    assert line.startswith("look:") and "75 s" in line and "99 words" in line
    assert advice(190)  # 106 seconds: inside the tolerance of the estimate, so not refused
    # The render refuses this one after the voice was paid for, so the session must shorten it.
    (problem,), lines = length(270)
    assert lines == [] and "150 s" in problem and "100 s" in problem and "180 words" in problem
    assert studio_check.diagnostic(problem, tmp_path, VIDEO)["code"] == "check.scenes"
