"""What a worker learns about its own machine (decision: docs/decisions/mvp-hardware-discovery.md).

Nobody fills in an inventory. At startup and on a schedule the worker measures CPU, memory
(including container limits), and visible devices, and proves acceleration with real work: it
asks ``vainfo`` about the render node, then encodes a generated test pattern with FFmpeg.

Acceleration is a capability of its own. ``ffmpeg.vaapi`` is reported ``validated`` only when the
hardware encode worked, and ``failed`` with a reason code otherwise, so a CPU fallback never
passes as hardware. ``ffmpeg.software`` says that the CPU path works. Seeing ``/dev/dri`` proves
nothing by itself.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ve_artifacts import FilesystemStore, StorageError

CAPABILITY_VAAPI = "ffmpeg.vaapi"
CAPABILITY_SOFTWARE = "ffmpeg.software"

REASON_NO_DEVICE = "probe.no_device"
REASON_TOOL_MISSING = "probe.tool_missing"
REASON_VAINFO_FAILED = "probe.vainfo_failed"
REASON_ENCODE_FAILED = "probe.encode_failed"
REASON_TIMEOUT = "probe.timeout"

PROBE_TIMEOUT_SECONDS = 30
MB = 1024 * 1024

Runner = Callable[[Sequence[str], float], "subprocess.CompletedProcess[str]"]


def run_command(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  fixed argv, no shell, no user input
        list(argv), capture_output=True, text=True, timeout=timeout, check=False
    )


@dataclass(frozen=True)
class Roots:
    """Where to look, so a test can point at a fake machine."""

    proc: Path = Path("/proc")
    cgroup: Path = Path("/sys/fs/cgroup")
    dev_dri: Path = Path("/dev/dri")


# --- CPU, memory, devices ---------------------------------------------------------------------


def cpu_quota(roots: Roots = Roots()) -> float | None:
    """The cgroup CPU limit in cores, or None when there is no limit."""
    try:  # cgroup v2: "max 100000" or "<quota> <period>"
        quota, period = (roots.cgroup / "cpu.max").read_text().split()
        return None if quota == "max" else int(quota) / int(period)
    except (OSError, ValueError):
        return None


def cpu_usage_seconds(roots: Roots = Roots()) -> float | None:
    """CPU time this cgroup has used since it started."""
    try:
        lines = (roots.cgroup / "cpu.stat").read_text().splitlines()
        return next(int(x.split()[1]) / 1e6 for x in lines if x.startswith("usage_usec "))
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def cpu_cores(roots: Roots = Roots()) -> float:
    """CPUs this process may use: the affinity mask, capped by a cgroup quota."""
    try:
        cores = float(len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        cores = float(os.cpu_count() or 1)
    quota = cpu_quota(roots)
    return cores if quota is None else min(cores, quota)


def _read_int(path: Path) -> int | None:
    try:
        text = path.read_text().strip()
    except OSError:
        return None
    return None if text == "max" else int(text) if text.isdigit() else None


def memory_mb(roots: Roots = Roots()) -> tuple[int, int]:
    """(total, available) in MB, with a cgroup limit applied when there is one."""
    total = available = 0
    try:
        for line in (roots.proc / "meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            value = int(rest.split()[0]) // 1024 if rest.split() else 0
            if key == "MemTotal":
                total = value
            elif key == "MemAvailable":
                available = value
    except (OSError, ValueError):
        pass
    limit = _read_int(roots.cgroup / "memory.max")
    if limit is None:
        limit = _read_int(roots.cgroup / "memory" / "memory.limit_in_bytes")
        if limit is not None and limit > 1 << 60:
            limit = None  # cgroup v1 reports a huge number for "no limit"
    if limit is not None and limit // MB < total:
        total = limit // MB
        used = _read_int(roots.cgroup / "memory.current")
        if used is None:
            used = _read_int(roots.cgroup / "memory" / "memory.usage_in_bytes")
        available = max(0, total - (used or 0) // MB)
    return total, min(available, total) if total else available


def render_nodes(roots: Roots = Roots()) -> list[Path]:
    try:
        return sorted(roots.dev_dri.glob("renderD*"))
    except OSError:
        return []


# --- Storage -------------------------------------------------------------------------------------


def storage_status(path: Path) -> dict[str, Any]:
    """Prove a path is writable and report free space. No protocol-specific code: it is a mount."""
    try:
        with tempfile.NamedTemporaryFile(dir=path, prefix=".ve-write-check-") as probe:
            probe.write(b"ok")
            probe.flush()
            os.fsync(probe.fileno())
        stats = os.statvfs(path)
    except OSError as exc:
        return {"ready": False, "reason": type(exc).__name__, "free_mb": 0}
    return {"ready": True, "reason": None, "free_mb": stats.f_bavail * stats.f_frsize // MB}


def store_status(root: Path) -> bool:
    """Whether the artifact store is mounted and this worker can stage outputs in it."""
    try:
        FilesystemStore(root).check(writable=("staging",))
    except StorageError:
        return False
    return True


# --- Acceleration probe --------------------------------------------------------------------------


def _report(
    capability: str, status: str, *, reason: str | None = None, **details: Any
) -> dict[str, Any]:
    report: dict[str, Any] = {"capability": capability, "status": status, "details": details}
    if reason:
        report["reason_code"] = reason
    return report


def _safe_run(
    run: Runner, argv: Sequence[str]
) -> tuple[subprocess.CompletedProcess[str] | None, str | None]:
    try:
        return run(argv, PROBE_TIMEOUT_SECONDS), None
    except FileNotFoundError:
        return None, REASON_TOOL_MISSING
    except subprocess.TimeoutExpired:
        return None, REASON_TIMEOUT


def probe_vaapi(
    roots: Roots = Roots(), run: Runner = run_command, now: Callable[[], float] = time.monotonic
) -> dict[str, Any]:
    """Prove hardware encoding on the first render node, or say exactly why not."""
    nodes = render_nodes(roots)
    if not nodes:
        return _report(CAPABILITY_VAAPI, "failed", reason=REASON_NO_DEVICE, path="cpu")
    device = str(nodes[0])
    vainfo, error = _safe_run(run, ["vainfo", "--display", "drm", "--device", device])
    if vainfo is None:
        return _report(CAPABILITY_VAAPI, "failed", reason=error, device=device, path="cpu")
    if vainfo.returncode != 0:
        return _report(
            CAPABILITY_VAAPI, "failed", reason=REASON_VAINFO_FAILED, device=device, path="cpu"
        )
    driver = re.search(r"Driver version: (.+)", vainfo.stdout + vainfo.stderr)
    started = now()
    encode, error = _safe_run(
        run,
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-init_hw_device", f"vaapi=va:{device}", "-filter_hw_device", "va",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=10",
            "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-f", "null", "-",
        ],
    )  # fmt: skip
    details: dict[str, Any] = {
        "device": device,
        "encoder": "h264_vaapi",
        "driver": driver.group(1).strip() if driver else None,
    }
    if encode is None:
        return _report(CAPABILITY_VAAPI, "failed", reason=error, path="cpu", **details)
    if encode.returncode != 0:
        return _report(
            CAPABILITY_VAAPI, "failed", reason=REASON_ENCODE_FAILED, path="cpu", **details
        )
    return _report(
        CAPABILITY_VAAPI,
        "validated",
        path="vaapi",
        probe_seconds=round(now() - started, 2),
        **details,
    )


def probe_software(run: Runner = run_command) -> dict[str, Any]:
    """Prove the CPU path: a software H.264 encode of a generated test pattern."""
    encode, error = _safe_run(
        run,
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=10",
            "-c:v", "libx264", "-f", "null", "-",
        ],
    )  # fmt: skip
    if encode is None:
        return _report(CAPABILITY_SOFTWARE, "failed", reason=error, path="cpu")
    if encode.returncode != 0:
        return _report(CAPABILITY_SOFTWARE, "failed", reason=REASON_ENCODE_FAILED, path="cpu")
    return _report(CAPABILITY_SOFTWARE, "validated", path="cpu", encoder="libx264")


class Profiler:
    """Measures the machine and re-probes on a schedule (``probe_interval_seconds``)."""

    def __init__(
        self,
        storage_dir: Path | None,
        *,
        scratch_dir: Path | None = None,
        probe_interval_seconds: float = 3600,
        roots: Roots = Roots(),
        run: Runner = run_command,
        clock: Callable[[], float] = time.monotonic,
        media: bool = True,
    ) -> None:
        scratch = scratch_dir or storage_dir
        if scratch is None:
            raise ValueError("a profiler needs a scratch directory when it has no store directory")
        self.storage_dir = storage_dir  # None: no mounted store, the worker uses the Gateway
        self.scratch_dir = scratch
        self.probe_interval_seconds = probe_interval_seconds
        self.roots = roots
        self.run = run
        self.clock = clock
        self.media = media
        self._reports: list[dict[str, Any]] = []
        self._probed_at: float | None = None
        self._cpu_sample = (clock(), cpu_usage_seconds(roots))

    def capabilities(self) -> list[dict[str, Any]]:
        """Probe results, cached until the next scheduled probe. Empty for a non-media worker."""
        if not self.media:
            return []
        due = (
            self._probed_at is None or self.clock() - self._probed_at >= self.probe_interval_seconds
        )
        if due:
            self._reports = [probe_vaapi(self.roots, self.run), probe_software(self.run)]
            self._probed_at = self.clock()
        return [dict(r) for r in self._reports]

    def runtime(self) -> dict[str, Any]:
        total, _ = memory_mb(self.roots)
        return {
            "cpu_cores": cpu_cores(self.roots),
            "memory_mb": total,
            "render_nodes": [str(n) for n in render_nodes(self.roots)],
        }

    def _cpu_busy(self) -> float:
        """Cores in use: the container's own since the last call when it has a CPU limit,
        else the one-minute load of the host it shares."""
        (then, before), now, used = self._cpu_sample, self.clock(), cpu_usage_seconds(self.roots)
        self._cpu_sample = (now, used)
        limited = cpu_quota(self.roots) is not None
        if limited and before is not None and used is not None and now > then:
            return (used - before) / (now - then)
        try:
            return os.getloadavg()[0]
        except OSError:
            return 0.0

    def telemetry(self) -> dict[str, Any]:
        """The keys the scheduler reads (execution/scheduling.py)."""
        total, available = memory_mb(self.roots)
        cores = cpu_cores(self.roots)
        scratch = storage_status(self.scratch_dir)
        return {
            # Admission of tasks with inputs or outputs needs the shared store and local scratch.
            "storage_ready": (self.storage_dir is None or store_status(self.storage_dir))
            and scratch["ready"],
            "scratch_mb_free": scratch["free_mb"],
            "cpu_cores_total": cores,
            "cpu_cores_free": max(0.0, round(cores - self._cpu_busy(), 2)),
            "memory_mb_total": total,
            "memory_mb_free": available,
            "devices_free": [str(n) for n in render_nodes(self.roots)],
        }


def main() -> int:
    """``python -m ve_worker.profile``: print what this machine can prove, as JSON."""
    import json

    storage = Path(os.environ.get("VE_STORAGE_DIR", tempfile.gettempdir()))
    scratch = Path(os.environ.get("VE_SCRATCH_DIR", tempfile.gettempdir()))
    profiler = Profiler(storage, scratch_dir=scratch)
    print(
        json.dumps(
            {
                "runtime": profiler.runtime(),
                "telemetry": profiler.telemetry(),
                "capabilities": profiler.capabilities(),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
