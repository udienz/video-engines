#!/usr/bin/env python3
"""Check a host before `make up` (runbook: docs/runbooks/README.md).

    preflight.py                         development layout (secrets/, .env in the checkout)
    preflight.py --secrets-dir /etc/video-engines/secrets --env-file /etc/video-engines/.env
    preflight.py --render                also check what the render worker needs
    preflight.py --json                  machine-readable result

Read-only: it never starts a container, writes a file, or prints a secret value. Each check is
OK, WARN (works, but see the note), or FAIL (the stack will not come up or will not be safe).
Exit code 1 when any check fails. Standard library only, so it runs before anything is installed.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
INTERNAL_SECRETS = (
    "postgres_password",
    "ve_database_url",
    "ve_credential_key",
    "redis_acl",
    "redis_admin_password",
    "ve_redis_url_orchestrator",
)
NODE_SECRETS = ("ve_redis_url_{node}", "ve_node_token_{node}")
MIN_DOCKER = (24, 0)
MIN_DISK_GIB = 20
# What a machine sold with 8 GB reports. The production containers used about 5 GB when measured.
MIN_MEMORY_MIB = 7400
PLACEHOLDER = "change-me"


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # OK, WARN, FAIL
    detail: str


def ok(name: str, detail: str = "") -> Check:
    return Check(name, "OK", detail)


def warn(name: str, detail: str) -> Check:
    return Check(name, "WARN", detail)


def fail(name: str, detail: str) -> Check:
    return Check(name, "FAIL", detail)


def version_of(text: str) -> tuple[int, ...] | None:
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    return tuple(int(part) for part in match.groups() if part is not None) if match else None


def run(command: list[str]) -> str | None:
    try:
        done = subprocess.run(  # noqa: S603
            command, capture_output=True, text=True, timeout=20, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def check_tool(
    name: str, command: list[str], *, needed: str, minimum: tuple[int, ...] | None = None
) -> Check:
    if shutil.which(command[0]) is None:
        return fail(name, f"not installed ({needed})")
    output = run(command)
    if output is None:
        return fail(name, f"`{' '.join(command)}` failed")
    found = version_of(output)
    if minimum and (found is None or found < minimum):
        wanted = ".".join(map(str, minimum))
        return fail(name, f"version {found} is older than {wanted} ({needed})")
    return ok(name, output.strip().splitlines()[0][:80])


def check_env_file(path: Path, *, production: bool) -> list[Check]:
    if not path.is_file():
        return [
            fail("env file", f"{path} is missing (`make env` creates it from config/.env.example)")
        ]
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip("\"'")
    checks = [ok("env file", str(path))]
    environment = values.get("VE_ENVIRONMENT", "dev")
    if production and environment != "prod":
        checks.append(fail("VE_ENVIRONMENT", f"is {environment!r}; a production host sets prod"))
    elif not production and environment == "prod":
        checks.append(
            warn("VE_ENVIRONMENT", "is prod; the checks assume a production host (--production)")
        )
    leftover = sorted(key for key, value in values.items() if PLACEHOLDER in value)
    if leftover:
        checks.append(fail("placeholders", f"still hold {PLACEHOLDER}: {', '.join(leftover)}"))
    bind = values.get("VE_INGRESS_BIND", "127.0.0.1")
    if bind in {"0.0.0.0", "::"}:  # noqa: S104 - a check for it, not a bind
        checks.append(fail("VE_INGRESS_BIND", "binds every interface; use the LAN address"))
    if not (values.get("VE_NOTIFY_TELEGRAM_CHAT_ID") or values.get("VE_NOTIFY_WEBHOOK_URL")):
        checks.append(
            warn("HOLD notifications", "no channel in the env file (the dashboard can set one)")
        )
    return checks


def check_secrets(directory: Path, node: str, *, production: bool) -> list[Check]:
    if not directory.is_dir():
        return [fail("secrets directory", f"{directory} is missing (`make secrets`)")]
    wanted = list(INTERNAL_SECRETS) + [pattern.format(node=node) for pattern in NODE_SECRETS]
    missing = [name for name in wanted if not (directory / name).is_file()]
    checks = (
        [fail("secret files", f"missing: {', '.join(missing)} (`make secrets`)")]
        if missing
        else [ok("secret files", f"{len(wanted)} present")]
    )
    empty = [
        name
        for name in wanted
        if (directory / name).is_file() and not (directory / name).read_text().strip()
    ]
    if empty:
        checks.append(fail("secret contents", f"empty: {', '.join(empty)}"))
    if production:
        loose = [
            name
            for name in wanted
            if (directory / name).is_file() and (directory / name).stat().st_mode & 0o077
        ]
        if loose:
            checks.append(fail("secret modes", f"readable by group or others: {', '.join(loose)}"))
    return checks


def check_resources(path: Path, memory_mib: int | None, disk_gib: float) -> list[Check]:
    checks = [
        ok("disk", f"{disk_gib:.0f} GiB free at {path}")
        if disk_gib >= MIN_DISK_GIB
        else fail(
            "disk",
            f"{disk_gib:.0f} GiB free at {path}; {MIN_DISK_GIB} needed for images and artifacts",
        )
    ]
    if memory_mib is None:
        checks.append(warn("memory", "neither Docker nor /proc/meminfo says how much there is"))
    elif memory_mib < MIN_MEMORY_MIB:
        checks.append(
            warn(
                "memory",
                f"{memory_mib} MiB; voice and render need 8 GB, 16 GB is comfortable. "
                "On Docker Desktop or WSL2, raise the share it may use",
            )
        )
    else:
        checks.append(ok("memory", f"{memory_mib} MiB total"))
    return checks


def docker_host() -> tuple[int | None, str | None]:
    """Memory in MiB and processor of the machine that runs the containers. On Docker Desktop and
    WSL2 that is a virtual machine with less memory than the computer."""
    memory, _, processor = (
        (run(["docker", "info", "--format", "{{.MemTotal}} {{.Architecture}}"]) or "")
        .strip()
        .partition(" ")
    )
    return (int(memory) // 2**20 if memory.isdigit() else None), processor or None


def check_processor(processor: str) -> Check:
    if processor in ("x86_64", "amd64"):
        return ok("processor", processor)
    return warn(
        "processor",
        f"{processor}; not verified yet. Some 3D engines have no build for it, so their scenes "
        "show a picture (docs/install-windows-mac.md)",
    )


def memory_total_mib() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        return None
    return None


def check_render() -> list[Check]:
    return [
        check_tool(
            "ffmpeg",
            ["ffmpeg", "-version"],
            needed="media worker and QC, version 6 or newer",
            minimum=(6, 0),
        ),
        warn(
            "render image",
            "voice, Piper, Remotion, and Chrome come from the image (`make up-render`, 1.7 GB); "
            "nothing to check on the host",
        ),
    ]


def run_checks(
    *,
    secrets_dir: Path,
    env_file: Path,
    node: str,
    production: bool,
    render: bool,
    tools: Callable[[], list[Check]] | None = None,
    memory_mib: int | None = None,
    disk_gib: float | None = None,
) -> list[Check]:
    checks = (tools or default_tools)()
    checks += check_env_file(env_file, production=production)
    checks += check_secrets(secrets_dir, node, production=production)
    free = disk_gib if disk_gib is not None else shutil.disk_usage(REPOSITORY).free / 2**30
    docker_memory, processor = docker_host()
    checks += check_resources(REPOSITORY, memory_mib or docker_memory or memory_total_mib(), free)
    if processor:
        checks.append(check_processor(processor))
    if render:
        checks += check_render()
    return checks


def default_tools() -> list[Check]:
    checks = [
        check_tool(
            "docker",
            ["docker", "--version"],
            needed="Docker Engine 24 or newer",
            minimum=MIN_DOCKER,
        ),
        check_tool(
            "docker compose", ["docker", "compose", "version"], needed="Compose v2", minimum=(2, 0)
        ),
        check_tool("make", ["make", "--version"], needed="GNU make"),
        check_tool(
            "python3", ["python3", "--version"], needed="Python 3.11 or newer", minimum=(3, 11)
        ),
    ]
    if checks[0].status == "OK" and run(["docker", "info"]) is None:
        checks.append(
            fail(
                "docker daemon",
                "`docker info` failed: the daemon is down or this user cannot reach it",
            )
        )
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--secrets-dir", type=Path, default=REPOSITORY / "secrets")
    parser.add_argument("--env-file", type=Path, default=REPOSITORY / ".env")
    parser.add_argument("--node", default="dev-node", help="node name whose secrets must exist")
    parser.add_argument(
        "--production", action="store_true", help="require prod settings and 0400 secrets"
    )
    parser.add_argument(
        "--render", action="store_true", help="also check the render worker's needs"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    checks = run_checks(
        secrets_dir=args.secrets_dir,
        env_file=args.env_file,
        node=args.node,
        production=args.production,
        render=args.render,
    )
    if args.json:
        print(json.dumps([asdict(check) for check in checks], indent=2))
    else:
        for check in checks:
            print(f"{check.status:<5} {check.name}: {check.detail}".rstrip(": "))
    return 1 if any(check.status == "FAIL" for check in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
