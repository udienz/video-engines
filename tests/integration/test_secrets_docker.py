"""Strict-mode secrets, as containers see them (needs a Docker daemon).

The script runs as root in a container, so it can give each file to the uid that reads it. Other
containers then read the files as different users: the service user can read its secrets, any other
user cannot, and the Redis user reads only the ACL file.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

IMAGE = "python:3.13.18-slim-bookworm"
SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=120)


@pytest.fixture(scope="module")
def secrets_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if shutil.which("docker") is None or docker("info").returncode != 0:
        pytest.skip("no Docker daemon")
    if docker("image", "inspect", IMAGE).returncode != 0 and docker("pull", IMAGE).returncode != 0:
        pytest.skip(f"{IMAGE} is not available")
    out = tmp_path_factory.mktemp("secrets")
    run = docker(
        "run", "--rm", "-v", f"{SCRIPTS}:/scripts:ro", "-v", f"{out}:/out", IMAGE,
        "python", "/scripts/make_secrets.py", "--dir", "/out", "--nodes", "n1",
    )  # fmt: skip
    assert run.returncode == 0, run.stderr
    return out


def read_as(uid: int, directory: Path, name: str) -> subprocess.CompletedProcess[str]:
    return docker(
        "run", "--rm", "--user", str(uid), "-v", f"{directory}:/s:ro", IMAGE, "cat", f"/s/{name}"
    )


def test_the_service_user_reads_its_secrets(secrets_dir: Path) -> None:
    for name in ("ve_database_url", "ve_redis_url_orchestrator", "ve_node_token_n1"):
        result = read_as(10001, secrets_dir, name)
        assert result.returncode == 0 and result.stdout.strip(), name


def test_another_user_cannot_read_them(secrets_dir: Path) -> None:
    for name in ("ve_database_url", "ve_node_token_n1", "redis_admin_password"):
        assert read_as(10002, secrets_dir, name).returncode != 0, name


def test_a_file_owned_by_root_with_mode_600_would_not_be_readable_by_the_service_user(
    secrets_dir: Path,
) -> None:
    # The reason the files are chowned: a root-owned 0600 file, the default of most tools, is not.
    root_file = secrets_dir / "root-owned"
    run = docker(
        "run", "--rm", "-v", f"{secrets_dir}:/s", IMAGE,
        "sh", "-c", "echo x > /s/root-owned && chmod 600 /s/root-owned",
    )  # fmt: skip
    assert run.returncode == 0 and root_file.exists()
    assert read_as(10001, secrets_dir, "root-owned").returncode != 0


def test_the_redis_user_reads_only_the_acl_file(secrets_dir: Path) -> None:
    assert read_as(999, secrets_dir, "redis_acl").returncode == 0
    assert read_as(999, secrets_dir, "ve_database_url").returncode != 0
    assert read_as(10001, secrets_dir, "redis_acl").returncode != 0


def test_every_secret_is_read_only_for_its_owner(secrets_dir: Path) -> None:
    listing = docker(
        "run", "--rm", "-v", f"{secrets_dir}:/s:ro", IMAGE, "sh", "-c", "stat -c '%a %n' /s/*"
    ).stdout
    modes = {
        line.split()[1].split("/")[-1]: line.split()[0]
        for line in listing.splitlines()
        if not line.endswith("root-owned")
    }
    assert modes and set(modes.values()) == {"400"}, modes
