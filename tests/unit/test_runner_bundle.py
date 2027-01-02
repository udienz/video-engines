"""The runner release bundle builds, matches its provenance, and builds reproducibly."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "build_runner_bundle.py"
BUNDLE = ROOT / "runner"


def build(out: Path, version: str = "test") -> Path:
    result = subprocess.run(
        ["python3", str(SCRIPT), "--out", str(out), "--version", version],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    archive = out / f"runner-bundle-{version}.tar.gz"
    assert archive.is_file()
    return archive


def test_bundle_matches_provenance_and_is_reproducible(tmp_path: Path) -> None:
    first = build(tmp_path / "one")
    second = build(tmp_path / "two")
    digest = hashlib.sha256(first.read_bytes()).hexdigest()
    assert digest == hashlib.sha256(second.read_bytes()).hexdigest()

    with tarfile.open(fileobj=io.BytesIO(first.read_bytes())) as tar:
        names = set(tar.getnames())
        assert {"manifest.json", "scripts/studio_client.py", "run-runner.sh"} <= names
        # The session workspace is built from the bundle: every tree it copies has to be there,
        # or a host would need another repository checked out for a task to run.
        assert {
            "content/.claude/skills/video/SKILL.md",
            "content/.claude/skills/ve-explainer/SKILL.md",
            "content/.claude/skills/ve-explainer/references/2d.md",
            "content/.claude/skills/ve-explainer/references/3d.md",
            "content/.claude/skills/ve-explainer/references/lighting-3d-optics.md",
            "content/.claude/skills/ve-explainer/scripts/plan_validator.py",
            "content/.claude/skills/ve-explainer/scripts/motion_math.py",
            "content/.claude/skills/ve-explainer/tests/plan_checks.py",
            "content/.claude/skills/video-package/SKILL.md",
            "content/.claude/agents/video-footage-judge.md",
            "templates/compose/README.md",
            "prompts/studio-develop.md",
            "prompts/studio-scene_visual.md",
            "scripts/send_handoff.py",
            "schemas/scenes.v1.schema.json",
        } <= names
        payload = tar.extractfile("manifest.json")
        assert payload is not None
        manifest = json.loads(payload.read())

    provenance = json.loads((BUNDLE / "provenance.json").read_text(encoding="utf-8"))
    assert "python-deps.py" in manifest["files"]
    assert set(manifest["needs"]["packages"]) == {"jsonschema", "PyYAML"}
    # Every vendored file in the archive is the one the provenance recorded.
    for name, expected in provenance["files"].items():
        assert manifest["files"][name] == expected, name
    for name, expected in manifest["files"].items():
        assert hashlib.sha256((BUNDLE / name).read_bytes()).hexdigest() == expected, name
    # The medium-neutral picture rule travels with the bundled skills and the develop prompt.
    skill = (BUNDLE / "content/.claude/skills/ve-explainer/SKILL.md").read_text(encoding="utf-8")
    studio_skill = (BUNDLE / "content/.claude/skills/ve-explainer-studio/SKILL.md").read_text(
        encoding="utf-8"
    )
    prompt = (BUNDLE / "prompts" / "studio-develop.md").read_text(encoding="utf-8")
    skill_rule = (
        "Show the claim with the best visual: pick per scene by fidelity, clarity, attention, "
        "style and motion; no priority. Premium AI may be first when best within budget/capability"
    )
    prompt_rule = "SHOW THE CLAIM WITH THE BEST VISUAL. Choose the visual medium per scene by factual fidelity,"
    prompt_rule_ai = "Premium AI generation is allowed as a first choice when it offers the best suitable result within"
    assert skill_rule in skill
    assert len(skill.encode()) < 16_000
    assert "no medium comes first" in studio_skill
    assert prompt_rule in prompt
    assert prompt_rule_ai in prompt
    assert "Prefer `vector` for abstract relations" not in skill
    assert "Not the default: first ask whether `model`, `render` or `vector`" not in prompt
    assert "use the photo or the AI picture" not in studio_skill


def test_a_changed_vendored_file_fails_the_build(tmp_path: Path) -> None:
    # The build refuses a bundle that drifted from provenance instead of shipping it silently. It
    # runs on a copy of the tree: the real one is shared with the test above, which renders it while
    # another worker is running, so editing it in place made that test flaky.
    copy = tmp_path / "engine"
    (copy / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, copy / "scripts" / SCRIPT.name)
    shutil.copytree(BUNDLE, copy / "runner")
    target = copy / "runner" / "config" / "studio-only.json"
    target.write_bytes(target.read_bytes() + b"\n")
    result = subprocess.run(
        ["python3", str(copy / "scripts" / SCRIPT.name), "--out", str(tmp_path / "out")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "provenance" in (result.stdout + result.stderr)
