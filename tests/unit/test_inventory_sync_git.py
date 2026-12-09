"""The clone of one source: from a local repository, and the refusals that need no network."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ve_inventory_sync import gitfetch
from ve_inventory_sync.gitfetch import Credential, FetchError, checkout


def make_repo(path: Path) -> str:
    path.mkdir()
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "PATH": "/usr/bin:/bin",
    }
    (path / "topics").mkdir()
    (path / "topics" / "TOP-A-001.md").write_text("---\ntopic_id: TOP-A-001\n---\n")
    for args in (["init", "-b", "main"], ["add", "."], ["commit", "-m", "x"]):
        subprocess.run(["git", *args], cwd=path, env=env, check=True, capture_output=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=path, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def local_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gitfetch, "ALLOWED_PROTOCOLS", "file")


def test_a_clone_gives_the_files_and_the_commit(tmp_path: Path) -> None:
    commit = make_repo(tmp_path / "origin")
    with checkout(f"file://{tmp_path / 'origin'}", "main", None, None, timeout=30) as repo:
        assert repo.commit == commit
        assert (repo.root / "topics" / "TOP-A-001.md").is_file()
        kept = repo.root
    assert not kept.exists()  # nothing of the clone is left behind


def test_an_unknown_branch_or_repository_is_a_reason_not_a_trace(tmp_path: Path) -> None:
    make_repo(tmp_path / "origin")
    with (
        pytest.raises(FetchError) as branch,
        checkout(f"file://{tmp_path / 'origin'}", "nope", None, None, timeout=30),
    ):
        pass
    assert branch.value.reason_code == "source.not_found"
    with (
        pytest.raises(FetchError) as missing,
        checkout(f"file://{tmp_path / 'absent'}", "main", None, None, timeout=30),
    ):
        pass
    assert missing.value.reason_code in ("source.not_found", "source.git_failed")


def test_an_ssh_source_without_host_keys_is_refused_before_any_connection() -> None:
    with (
        pytest.raises(FetchError) as refused,
        checkout(
            "git@github.com:udienz/x.git", "main", Credential("ssh_key", "KEY"), None, timeout=30
        ),
    ):
        pass
    assert refused.value.reason_code == "source.host_keys_missing"


def test_a_refused_read_is_told_apart_from_a_failed_login() -> None:
    denied = "remote: Write access to repository not granted.\nfatal: ... returned error: 403"
    assert gitfetch._reason(denied) == "source.access_denied"
    assert gitfetch._reason("fatal: Authentication failed for 'x'") == "source.auth_failed"
