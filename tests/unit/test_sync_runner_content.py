"""The vendoring sync refreshes editorial files and leaves the engine-owned ones alone."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "sync_runner_content.py"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def git(repo: Path, *arguments: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *arguments],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **(env or {})},
    )
    return result.stdout


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_sync_keeps_engine_owned_files_and_refreshes_digests(tmp_path: Path) -> None:
    editorial = tmp_path / "editorial"
    (editorial / "scripts").mkdir(parents=True)
    (editorial / "scripts" / "build_bundle.py").write_text("editorial = 2\n")
    (editorial / "scripts" / "studio_client.py").write_text("an editorial client\n")
    skill = editorial / ".claude" / "skills" / "video" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# skill\n")
    git(editorial, "init", "-q")
    git(editorial, "add", ".")
    git(editorial, "commit", "-q", "-m", "editorial", env=GIT_ENV)
    commit = git(editorial, "rev-parse", "HEAD").strip()

    engine = tmp_path / "engine"
    (engine / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, engine / "scripts" / SCRIPT.name)
    bundle = engine / "runner"
    (bundle / "scripts").mkdir(parents=True)
    (bundle / "scripts" / "studio_client.py").write_text("the engine client\n")
    (bundle / "scripts" / "build_bundle.py").write_text("editorial = 1\n")
    provenance = {
        "source_repository": "udienz/video-editorial",
        "source_commit": "0" * 40,
        "engine_owned_paths": ["scripts/studio_client.py"],
        "files": {
            "scripts/build_bundle.py": digest(bundle / "scripts" / "build_bundle.py"),
            "scripts/studio_client.py": digest(bundle / "scripts" / "studio_client.py"),
        },
    }
    (bundle / "provenance.json").write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")

    result = subprocess.run(
        [
            "python3",
            str(engine / "scripts" / SCRIPT.name),
            "--editorial",
            str(editorial),
            "--commit",
            commit,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    # A vendored file follows the editorial commit; an engine-owned one keeps this repository's copy.
    assert (bundle / "scripts" / "build_bundle.py").read_text() == "editorial = 2\n"
    assert (bundle / "scripts" / "studio_client.py").read_text() == "the engine client\n"
    assert (bundle / "content" / ".claude" / "skills" / "video" / "SKILL.md").is_file()

    recorded = json.loads((bundle / "provenance.json").read_text())
    assert recorded["source_commit"] == commit
    assert recorded["files"]["scripts/build_bundle.py"] == digest(
        bundle / "scripts" / "build_bundle.py"
    )
    assert (
        recorded["files"]["scripts/studio_client.py"]
        == provenance["files"]["scripts/studio_client.py"]
    )
    assert "content/.claude/skills/video/SKILL.md" in recorded["files"]
