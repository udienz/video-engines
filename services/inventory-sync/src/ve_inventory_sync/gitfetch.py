"""A shallow clone with the credential of one source, and nothing of it left behind.

The token is never in the URL, a command line, or the log: HTTPS goes through a GIT_ASKPASS
script that reads it from the environment of the git process, and an SSH key is a 0600 file that
exists only while the clone runs.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

# Tests widen this to reach a local repository; the service never does.
ALLOWED_PROTOCOLS = "https:ssh"


class FetchError(Exception):
    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class Credential:
    kind: str  # https_token | ssh_key
    value: str


@dataclass(frozen=True)
class Checkout:
    root: Path
    commit: str


_ASKPASS = (
    "#!/bin/sh\n"
    'case "$1" in\n'
    '  Username*) echo "x-access-token" ;;\n'
    '  *) echo "$VE_GIT_TOKEN" ;;\n'
    "esac\n"
)


def _git_env(home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
    }


def _run(args: list[str], env: dict[str, str], timeout: int, cwd: Path | None = None) -> str:
    try:
        done = subprocess.run(  # noqa: S603
            args, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise FetchError("source.git_timeout") from exc
    if done.returncode != 0:
        raise FetchError(_reason(done.stderr))
    return done.stdout.strip()


def _reason(stderr: str) -> str:
    # The text of git's error is not stored: it can name the URL or the account.
    lowered = stderr.lower()
    if "authentication failed" in lowered or "permission denied" in lowered:
        return "source.auth_failed"
    if "error: 403" in lowered or "access to repository not granted" in lowered:
        # A valid credential that may not read this repository (for a GitHub fine-grained token:
        # no "Contents: Read-only" on it).
        return "source.access_denied"
    if "not found" in lowered or "could not read from remote" in lowered:
        return "source.not_found"
    if "host key verification failed" in lowered:
        return "source.host_key_rejected"
    return "source.git_failed"


@contextmanager
def checkout(
    url: str,
    branch: str,
    credential: Credential | None,
    host_keys: str | None,
    *,
    timeout: int,
) -> Iterator[Checkout]:
    with tempfile.TemporaryDirectory(prefix="ve-inventory-") as tmp:
        base = Path(tmp)
        home = base / "home"
        home.mkdir(mode=0o700)
        env = _git_env(home)
        env["GIT_ALLOW_PROTOCOL"] = ALLOWED_PROTOCOLS
        if credential and credential.kind == "https_token":
            askpass = base / "askpass.sh"
            askpass.write_text(_ASKPASS)
            askpass.chmod(0o700)
            env["GIT_ASKPASS"] = str(askpass)
            env["VE_GIT_TOKEN"] = credential.value
        elif url.startswith(("ssh://", "git@")):
            if not host_keys:
                raise FetchError("source.host_keys_missing")
            known = base / "known_hosts"
            known.write_text(host_keys.rstrip("\n") + "\n")
            key_path = base / "id_key"
            if credential:
                fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as handle:
                    handle.write(credential.value.rstrip("\n") + "\n")
            identity = f"-i {key_path} -o IdentitiesOnly=yes " if credential else ""
            env["GIT_SSH_COMMAND"] = (
                f"ssh {identity}-o UserKnownHostsFile={known} "
                "-o StrictHostKeyChecking=yes -o BatchMode=yes"
            )
        repo = base / "repo"
        _run(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.symlinks=false",
                "clone",
                "--depth",
                "1",
                "--single-branch",
                "--branch",
                branch,
                "--no-tags",
                "--no-recurse-submodules",
                "--",
                url,
                str(repo),
            ],
            env,
            timeout,
        )
        commit = _run(["git", "rev-parse", "HEAD"], env, timeout, cwd=repo)
        yield Checkout(root=repo, commit=commit)
