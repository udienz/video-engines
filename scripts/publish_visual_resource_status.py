#!/usr/bin/env python3
"""Publish the host's own resource status for the Visual Lab's production-first gate.

The lab's visual asset coordinator refuses to start work it cannot measure: it reads
``visual-resource/status.json`` (``VE_VISUAL_RESOURCE_STATUS_FILE``) and delays every job when the
file is missing, unreadable, stale, or says production is busy. Nothing in the repository used to
write that file, so the protection was either absent or always blocking (review finding M2). This
script is the writer.

It only reads. Production activity comes from the CPU accounting of the production containers
themselves (``video-engines-prod-*``), sampled through their cgroup ``cpu.stat``; memory, disk and
pressure come from ``/proc/meminfo``, ``statvfs`` and ``/proc/pressure``. Nothing is written to
production, no credential is used, and no database is touched.

If any measurement fails, the published status says production is busy. A lab that cannot tell
whether production is working must keep out of the way.

Run it from a timer (see ``examples/deployments/owner-homelab/systemd/``) with ``--once``, or with
``--interval`` for a
foreground loop. The write is atomic, so a reader never sees a partial document.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_STATUS_FILE = Path("/var/lib/video-engines/visual-resource/status.json")
DEFAULT_PREFIX = "video-engines-prod-"
# cgroup v2 with the systemd driver keeps a container in a scope; v1 and the cgroupfs driver use
# a directory named after the id. Both are tried, so the host's driver does not have to be known.
CGROUP_V2 = Path("/sys/fs/cgroup/system.slice")
CGROUP_V1 = Path("/sys/fs/cgroup/systemd/docker")
SCHEMA_VERSION = 1


@dataclass
class Usage:
    """One sample of the production containers' CPU accounting, in microseconds."""

    total_usec: int = 0
    containers: dict[str, int] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)


def _names(prefix: str) -> dict[str, str]:
    """Container id to name, for the production stack only. Empty when docker cannot answer."""
    docker = shutil.which("docker")
    if docker is None:  # no docker CLI: nothing can be measured, and busy is the safe answer
        return {}
    try:
        finished = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [
                docker,
                "ps",
                "--no-trunc",
                "--filter",
                f"name={prefix}",
                "--format",
                "{{.ID}} {{.Names}}",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    found: dict[str, str] = {}
    for line in finished.stdout.splitlines():
        identifier, _, name = line.strip().partition(" ")
        if identifier and name.startswith(prefix):
            found[identifier] = name
    return found


def _cpu_stat(identifier: str) -> Path | None:
    """The CPU accounting file of one container, whichever cgroup layout the host uses."""
    for candidate in (
        CGROUP_V2 / f"docker-{identifier}.scope" / "cpu.stat",
        CGROUP_V1 / identifier / "cpu.stat",
    ):
        if candidate.is_file():
            return candidate
    return None


def _usage(prefix: str) -> Usage:
    plus = Usage()
    for identifier, name in _names(prefix).items():
        path = _cpu_stat(identifier)
        if path is None:
            plus.unreadable.append(name)
            continue
        try:
            text = path.read_text()
        except OSError:
            plus.unreadable.append(name)
            continue
        for line in text.splitlines():
            if line.startswith("usage_usec "):
                value = int(line.split()[1])
                plus.total_usec += value
                plus.containers[name] = value
    return plus


def _mem_available() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _pressure(resource: str) -> dict[str, float]:
    try:
        for line in Path(f"/proc/pressure/{resource}").read_text().splitlines():
            if line.startswith("some "):
                return {
                    key.split("=")[0]: float(key.split("=")[1])
                    for key in line.split()[1:]
                    if "=" in key
                }
    except (OSError, ValueError, IndexError):
        return {}
    return {}


def _disk_free(path: Path) -> int | None:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def sample(
    status_file: Path,
    prefix: str,
    seconds: float,
    busy_cpu_percent: float,
    busy_pressure_percent: float = 50.0,
) -> dict[str, Any]:
    """One published document: the production CPU share over ``seconds`` and the host's numbers."""
    before = _usage(prefix)
    started = time.monotonic()
    time.sleep(seconds)
    elapsed = max(time.monotonic() - started, 1e-6)
    after = _usage(prefix)
    measured = bool(after.containers) and not after.unreadable
    delta = after.total_usec - before.total_usec
    # usage_usec per second, as a share of one core: 1_000_000 usec/s is one full core. Idle
    # production on this host sits between five and thirty percent of a core, and a render takes
    # whole cores, so the default threshold is well clear of the idle band.
    cpu_percent = round(delta / elapsed / 10_000, 2) if measured else None
    cpu_pressure = _pressure("cpu").get("avg60")
    if not measured:
        busy = True
    else:
        over_cpu = cpu_percent is not None and cpu_percent >= busy_cpu_percent
        over_pressure = cpu_pressure is not None and cpu_pressure >= busy_pressure_percent
        busy = bool(over_cpu or over_pressure)
    return {
        "schema_version": SCHEMA_VERSION,
        "published_at": datetime.now(UTC).isoformat(timespec="seconds"),
        # The gate reads this key first; the block below is the evidence behind it.
        "production_busy": busy,
        "production": {
            "busy": busy,
            "cpu_percent": cpu_percent,
            "cpu_threshold_percent": busy_cpu_percent,
            "cpu_pressure_avg60": cpu_pressure,
            "pressure_threshold_percent": busy_pressure_percent,
            "sample_seconds": round(elapsed, 3),
            "containers": sorted(after.containers),
            "unreadable": after.unreadable,
            "measured": measured,
        },
        "host": {
            "mem_available_bytes": _mem_available(),
            "disk_free_bytes": _disk_free(status_file.parent),
            "pressure_cpu": _pressure("cpu"),
            "pressure_memory": _pressure("memory"),
            "pressure_io": _pressure("io"),
        },
        "producer": {"script": "scripts/publish_visual_resource_status.py", "prefix": prefix},
    }


def publish(status_file: Path, document: dict[str, Any]) -> None:
    """Write the document beside its target and rename it, so a reader never sees half a file."""
    status_file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", dir=status_file.parent, prefix=".status-", suffix=".json", delete=False
    ) as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
        handle.write("\n")
        temporary = Path(handle.name)
    temporary.chmod(0o644)
    os.replace(temporary, status_file)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status-file", type=Path, default=DEFAULT_STATUS_FILE)
    parser.add_argument("--prefix", default=DEFAULT_PREFIX, help="production container name prefix")
    parser.add_argument("--sample-seconds", type=float, default=2.0)
    parser.add_argument("--interval", type=float, default=0.0, help="0 publishes once and exits")
    parser.add_argument("--busy-cpu-percent", type=float, default=75.0)
    parser.add_argument("--busy-pressure-percent", type=float, default=50.0)
    parser.add_argument("--quiet", action="store_true")
    options = parser.parse_args(argv)
    if options.sample_seconds <= 0:
        parser.error("--sample-seconds must be positive")
    while True:
        document = sample(
            options.status_file,
            options.prefix,
            options.sample_seconds,
            options.busy_cpu_percent,
            options.busy_pressure_percent,
        )
        publish(options.status_file, document)
        if not options.quiet:
            production = document["production"]
            state = "busy" if production["busy"] else "free"
            print(
                f"{document['published_at']} {state} "
                f"cpu={production['cpu_percent']}% "
                f"mem={document['host']['mem_available_bytes']} "
                f"-> {options.status_file}",
                flush=True,
            )
        if options.interval <= 0:
            return 0
        time.sleep(options.interval)


if __name__ == "__main__":
    sys.exit(main())
