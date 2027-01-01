#!/usr/bin/env python3
"""Operate the Visual Lab, the persistent PREPROD copy of the platform.

    python3 scripts/visual_lab.py guard visual-lab      # refuse to start over the other stack
    python3 scripts/visual_lab.py prepare               # create the bind mount directories
    python3 scripts/visual_lab.py status                # containers and readiness probes
    python3 scripts/visual_lab.py backup                # dump the database and the object store
    python3 scripts/visual_lab.py restore-check DUMP    # restore a dump into a throwaway database

`make visual-lab-*` wraps these (docs/runbooks/visual-lab.md). The script reads the same
`.env.visual-lab` the Makefile passes to Compose, so a deployment directory keeps its own copy.

Only the standard library is used and nothing here needs root except `prepare`, which asks for
it through sudo to give the database and the artifact store their container uids.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Iterable, Mapping
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# The Compose project names; Docker labels every container with them.
PROJECTS = {"preprod": "video-engines-preprod", "visual-lab": "video-engines-visual-lab"}
# The ephemeral PREPROD stack still publishes the PREPROD port set (decision X01). The Visual Lab
# publishes nothing (decision X13): the edge nginx reaches it over the `visual-lab-edge` network.
PREPROD_PORTS = (65432, 65379, 29000, 29100, 29443, 29080)
# The ports `compose.visual-lab-debug.yaml` publishes, all on loopback.
DEBUG_PORTS = (65432, 65379, 29000, 29100, 29080)
POSTGRES_IMAGE = "postgres:19.0-bookworm"
POSTGRES_DB = "video_engines"
POSTGRES_USER = "video_engines"
DEFAULT_DATA_DIR = str(Path.home() / "video-engines-visual-lab" / "data")
DEFAULT_ARTIFACTS_DIR = "/srv/ve-artifacts/visual-lab"
DOCKER = "docker"
SUDO = "sudo"
SERVICE_UID = 10001


def read_env_file(path: Path) -> dict[str, str]:
    """Parse the KEY=VALUE subset Compose accepts; comments and blanks are skipped."""
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = line.strip()
        if not entry or entry.startswith("#") or "=" not in entry:
            continue
        key, _, value = entry.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def load_settings(env_file: Path) -> dict[str, str]:
    settings = read_env_file(env_file) if env_file.is_file() else {}
    for key, value in os.environ.items():
        if key.startswith("VE_"):
            settings[key] = value
    return settings


def docker_lines(*args: str) -> list[str]:
    result = subprocess.run(  # noqa: S603 - fixed argument list, no shell
        [DOCKER, *args], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise SystemExit(f"docker {' '.join(args)} failed: {result.stderr.strip()}")
    return [line for line in result.stdout.splitlines() if line.strip()]


def running_containers(project: str) -> list[str]:
    return docker_lines(
        "ps", "--filter", f"label=com.docker.compose.project={project}", "--format", "{{.Names}}"
    )


def published_ports() -> dict[int, str]:
    """Host port -> container name, from `docker ps` (running containers only)."""
    mapping: dict[int, str] = {}
    for line in docker_lines("ps", "--format", "{{.Names}}\t{{.Ports}}"):
        name, _, ports = line.partition("\t")
        for binding in ports.split(","):
            if "->" not in binding:
                continue
            host_side, _, _ = binding.partition("->")
            port = host_side.rsplit(":", 1)[-1]
            if port.isdigit():
                mapping[int(port)] = name.strip()
    return mapping


def expected_ports(target: str, settings: Mapping[str, str]) -> tuple[int, ...]:
    """The host ports the target stack would publish, which a second stack may not take."""
    if target == "preprod":
        return PREPROD_PORTS
    debug = settings.get("VE_VISUAL_LAB_DEBUG", "0").strip().lower()
    return DEBUG_PORTS if debug in {"1", "true", "yes"} else ()


def guard(
    target: str,
    projects: Mapping[str, Iterable[str]],
    ports: Mapping[int, str],
    expected: Iterable[int] = (),
) -> list[str]:
    """Reasons the target stack must not start. Empty means it may."""
    problems: list[str] = []
    for port in expected:
        owner = ports.get(port)
        # A port the target stack already publishes is not a conflict: that is the stack itself,
        # and `make visual-lab-up` is meant to be idempotent.
        if owner and not owner.startswith(f"{PROJECTS[target]}-"):
            problems.append(f"host port {port} is already published by {owner}")
    return problems


def guard_command(args: argparse.Namespace) -> int:
    target: str = args.task
    settings = load_settings(args.env_file)
    projects = {name: running_containers(project) for name, project in PROJECTS.items()}
    problems = guard(target, projects, published_ports(), expected_ports(target, settings))
    if problems:
        for problem in problems:
            print(f"refusing to start {PROJECTS[target]}: {problem}", file=sys.stderr)
        return 1
    print(f"{PROJECTS[target]} may start: the port set is free")
    return 0


def prepare(settings: Mapping[str, str]) -> int:
    """Create the bind mount directories with the uid their container runs as."""
    data_dir = Path(settings.get("VE_VISUAL_LAB_DATA_DIR", DEFAULT_DATA_DIR))
    artifacts = Path(settings.get("VE_HOST_ARTIFACTS_DIR", DEFAULT_ARTIFACTS_DIR))
    wanted = [
        (data_dir / "postgres", 999, 999),  # the postgres image's own user
        (artifacts / "staging", SERVICE_UID, SERVICE_UID),  # the uid every service runs as
        (artifacts / "objects", SERVICE_UID, SERVICE_UID),
    ]
    for path, uid, gid in wanted:
        if not path.exists():
            print(f"creating {path}")
            created = subprocess.run(  # noqa: S603 - fixed arguments, sudo from PATH
                [SUDO, "install", "-d", "-o", str(uid), "-g", str(gid), "-m", "0750", str(path)],
                check=False,
            )
            if created.returncode != 0:
                return 1
            continue
        if path.stat().st_uid != uid:
            print(f"giving {path} to uid {uid}")
            owned = subprocess.run(  # noqa: S603 - fixed arguments, sudo from PATH
                [SUDO, "chown", "-R", f"{uid}:{gid}", str(path)], check=False
            )
            if owned.returncode != 0:
                return 1
    return 0


def prepare_command(args: argparse.Namespace) -> int:
    return prepare(load_settings(args.env_file))


PROBE = (
    "import sys, urllib.error, urllib.request\n"
    "try:\n"
    "    with urllib.request.urlopen(sys.argv[1], timeout=4) as response:\n"
    "        print(response.status, flush=True)\n"
    "except urllib.error.HTTPError as error:\n"
    "    print(f'HTTP {error.code}', flush=True)\n"
    "except Exception as error:  # noqa: BLE001 - a probe reports anything as a failure\n"
    "    print(f'unreachable ({type(error).__name__})', flush=True)\n"
)


def container_probe(container: str, url: str) -> str:
    """Ask the API container to fetch a URL, since the stack publishes no host port."""
    result = subprocess.run(  # noqa: S603 - fixed argument list, no shell
        [DOCKER, "exec", container, "python", "-c", PROBE, url],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return f"unreachable ({result.stderr.strip().splitlines()[-1:] or 'no output'})"
    return result.stdout.strip()


def status(settings: Mapping[str, str]) -> int:
    # The lab publishes no host port, so probe from inside the stack: the API container shares
    # `control` with the ingress and can reach both by service name.
    names = running_containers(PROJECTS["visual-lab"])
    api_container = next((name for name in names if name.endswith("api-1")), None)
    if api_container is None:
        print("the Visual Lab API container is not running")
        return 1
    published = [
        line
        for line in docker_lines(
            "ps",
            "--filter",
            f"label=com.docker.compose.project={PROJECTS['visual-lab']}",
            "--format",
            "{{.Names}}\t{{.Ports}}",
        )
        if "->" in line
    ]
    print(
        f"api       GET http://api:8000/readyz -> {container_probe(api_container, 'http://127.0.0.1:8000/readyz')}"
    )
    print(
        f"ingress   GET http://ingress:8080/ -> {container_probe(api_container, 'http://ingress:8080/')}"
    )
    if published:
        for line in published:
            print(f"published {line}")
    else:
        print("published none (reachable only through the edge nginx on visual-lab-edge)")
    return 0


def status_command(args: argparse.Namespace) -> int:
    return status(load_settings(args.env_file))


def postgres_container() -> str:
    names = [
        name for name in running_containers(PROJECTS["visual-lab"]) if name.endswith("postgres-1")
    ]
    if not names:
        raise SystemExit("the Visual Lab database is not running")
    return names[0]


def backup(settings: Mapping[str, str], target: Path) -> int:
    target.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    container = postgres_container()
    dump = target / f"{stamp}-database.dump"
    print(f"dumping {POSTGRES_DB} from {container} to {dump}")
    with dump.open("wb") as handle:
        result = subprocess.run(  # noqa: S603 - fixed argument list, no shell
            [
                DOCKER,
                "exec",
                "-e",
                "PGPASSWORD_FILE=/run/secrets/postgres_password",
                container,
                "sh",
                "-c",
                f'PGPASSWORD=$(cat "$PGPASSWORD_FILE") pg_dump -U {POSTGRES_USER} '
                f"-d {POSTGRES_DB} --format=custom --no-owner",
            ],
            stdout=handle,
            stderr=subprocess.PIPE,
            check=False,
        )
    if result.returncode != 0:
        dump.unlink(missing_ok=True)
        print(f"pg_dump failed: {result.stderr.decode(errors='replace').strip()}", file=sys.stderr)
        return 1
    objects = Path(settings.get("VE_HOST_ARTIFACTS_DIR", DEFAULT_ARTIFACTS_DIR)) / "objects"
    archive = target / f"{stamp}-objects.tar.gz"
    print(f"archiving {objects} to {archive}")
    with tarfile.open(archive, "w:gz") as tar:
        if objects.is_dir():
            tar.add(objects, arcname="objects")
    for path in (dump, archive):
        print(f"{path} {path.stat().st_size} bytes")
    return 0


def backup_command(args: argparse.Namespace) -> int:
    return backup(load_settings(args.env_file), args.target)


def restore_check(dump: Path, target: Path) -> int:
    """Restore the dump into a throwaway database and count what came back."""
    if not dump.is_file():
        raise SystemExit(f"no dump at {dump}")
    name = "ve-visual-lab-restore-check"
    subprocess.run(  # noqa: S603 - fixed arguments, docker from PATH
        [DOCKER, "rm", "-f", name], capture_output=True, check=False
    )
    started = subprocess.run(  # noqa: S603 - fixed arguments, docker from PATH
        [
            DOCKER,
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "-e",
            "POSTGRES_PASSWORD=restore-check-only",
            "-p",
            "127.0.0.1:65433:5432",
            POSTGRES_IMAGE,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if started.returncode != 0:
        raise SystemExit(f"could not start the scratch database: {started.stderr.strip()}")
    try:
        for _ in range(30):
            ready = subprocess.run(  # noqa: S603 - fixed arguments, docker from PATH
                [DOCKER, "exec", name, "pg_isready", "-U", "postgres"],
                capture_output=True,
                check=False,
            )
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            raise SystemExit("the scratch database never became ready")
        with dump.open("rb") as handle:
            restore = subprocess.run(  # noqa: S603 - fixed arguments, docker from PATH
                [
                    DOCKER,
                    "exec",
                    "-i",
                    "-e",
                    "PGPASSWORD=restore-check-only",
                    name,
                    "pg_restore",
                    "-U",
                    "postgres",
                    "-d",
                    "postgres",
                    "--no-owner",
                    "--create",
                ],
                stdin=handle,
                capture_output=True,
                text=True,
                check=False,
            )
        if restore.returncode != 0:
            raise SystemExit(f"pg_restore failed: {restore.stderr.strip()}")
        query = subprocess.run(  # noqa: S603 - fixed arguments, docker from PATH
            [
                DOCKER,
                "exec",
                name,
                "psql",
                "-U",
                "postgres",
                "-d",
                POSTGRES_DB,
                "-At",
                "-c",
                "select count(*) from pg_tables where schemaname='public'",
                "-c",
                "select version_num from alembic_version",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if query.returncode != 0:
            raise SystemExit(f"the restored database did not answer: {query.stderr.strip()}")
        tables, revision = query.stdout.split()
        report = {"tables": int(tables), "alembic_version": revision, "dump": str(dump)}
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report))
        return 0
    finally:
        subprocess.run(  # noqa: S603 - fixed arguments, docker from PATH
            [DOCKER, "rm", "-f", name], capture_output=True, check=False
        )


def restore_check_command(args: argparse.Namespace) -> int:
    return restore_check(args.dump, args.report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env-file",
        type=Path,
        default=Path(os.environ.get("VE_VISUAL_LAB_ENV_FILE", ".env.visual-lab")),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    command = sub.add_parser("guard", help="refuse to start a stack over the other one")
    command.add_argument("task", choices=sorted(PROJECTS))
    command.set_defaults(run=guard_command)

    command = sub.add_parser("prepare", help="create the bind mount directories")
    command.set_defaults(run=prepare_command)

    command = sub.add_parser("status", help="report the containers and the readiness endpoint")
    command.set_defaults(run=status_command)

    command = sub.add_parser("backup", help="dump the database and archive the object store")
    command.add_argument(
        "target", type=Path, nargs="?", default=REPO_ROOT / "backups" / "visual-lab"
    )
    command.set_defaults(run=backup_command)

    command = sub.add_parser("restore-check", help="restore a dump into a throwaway database")
    command.add_argument("dump", type=Path)
    command.add_argument(
        "--report",
        type=Path,
        default=REPO_ROOT / "backups" / "visual-lab" / "restore-check.json",
    )
    command.set_defaults(run=restore_check_command)

    args = parser.parse_args(argv)
    if not shutil.which(DOCKER):
        raise SystemExit("docker is not on PATH")
    return int(args.run(args))


if __name__ == "__main__":
    raise SystemExit(main())
