#!/usr/bin/env python3
"""Measure one render on this machine and write a report.

Runbook: docs/runbooks/remote-render-worker.md.

    benchmark_render.py --host-class dedicated-worker --bundle bundle.zip --narration narration.zip
    benchmark_render.py --host-class local-dev --stub-renderer --bundle bundle.zip

The report says which kind of host it ran on. A number from `local-dev` or `temporary-vps` is
never a number for the target worker, and a run with `--stub-renderer` measures this script, not
a render: its report says so. What it records: phase durations (the phases the render adapter
reports), peak resident memory and peak process count of the whole process tree, CPU seconds of
the children, peak scratch use, wall time, output size, and the ffprobe verdict on the output.
Upload duration is not measured here: the Gateway records it (`ve_artifact_transfer_seconds`)
and the worker logs it, so a real run reads it there. Recovery after a killed worker is timed by
`tests/integration/conformance/test_remote_worker.py`.

Linux only (it reads /proc). Needs the workspace installed for `ve_worker_render`.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HOST_CLASSES = ("local-dev", "temporary-vps", "dedicated-worker")
SAMPLE_SECONDS = 0.25
STUB_WARNING = "stub renderer and silent narration: this measures the harness, not a render"


def _children_of(parent: int) -> list[int]:
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            # The command name may hold spaces and parentheses: the fields start after the last ")".
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        if ppid == parent:
            found.append(int(entry.name))
    return found


def process_tree(root: int) -> list[int]:
    tree, queue = [], [root]
    while queue:
        pid = queue.pop()
        tree.append(pid)
        queue.extend(_children_of(pid))
    return tree


def rss_mb(pid: int) -> float:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    except (OSError, ValueError):
        pass
    return 0.0


def directory_mb(path: Path) -> float:
    total = 0
    for base, _, names in os.walk(path):
        for name in names:
            try:
                total += (Path(base) / name).lstat().st_size
            except OSError:
                continue
    return total / (1024 * 1024)


class Sampler(threading.Thread):
    """Sample the memory of this process and everything below it, and the size of scratch."""

    def __init__(self, scratch: Path, interval: float = SAMPLE_SECONDS) -> None:
        super().__init__(daemon=True)
        self.scratch = scratch
        self.interval = interval
        self.peak_rss_mb = 0.0
        self.peak_processes = 0
        self.peak_scratch_mb = 0.0
        self.stopping = threading.Event()

    def run(self) -> None:
        while not self.stopping.is_set():
            self.sample()
            self.stopping.wait(self.interval)
        self.sample()

    def sample(self) -> None:
        tree = process_tree(os.getpid())
        self.peak_rss_mb = max(self.peak_rss_mb, sum(rss_mb(pid) for pid in tree))
        self.peak_processes = max(self.peak_processes, len(tree))
        self.peak_scratch_mb = max(self.peak_scratch_mb, directory_mb(self.scratch))

    def finish(self) -> None:
        self.stopping.set()
        self.join(5)


def host_facts() -> dict[str, Any]:
    memory = 0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                memory = int(line.split()[1]) // 1024
    except OSError:
        pass
    return {
        "cpus": os.cpu_count(),
        "memory_mb": memory,
        "kernel": platform.release(),
        "python": platform.python_version(),
        "disk_free_gb": round(shutil.disk_usage(tempfile.gettempdir()).free / 1024**3, 1),
    }


def cpu_seconds() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def measure(run: Callable[[Callable[[str], None]], Path], scratch: Path) -> dict[str, Any]:
    """Run ``run(on_phase)`` and return what it cost. ``on_phase`` marks the start of a phase."""
    phases: list[tuple[str, float]] = []
    started = time.monotonic()

    def on_phase(name: str) -> None:
        phases.append((name, time.monotonic()))

    sampler = Sampler(scratch)
    sampler.start()
    cpu_before = cpu_seconds()
    try:
        output = run(on_phase)
    finally:
        sampler.finish()
    ended = time.monotonic()
    marks = [*phases, ("end", ended)]
    durations = {name: round(marks[i + 1][1] - at, 3) for i, (name, at) in enumerate(marks[:-1])}
    return {
        "wall_seconds": round(ended - started, 3),
        "phase_seconds": durations,
        "peak_rss_mb": round(sampler.peak_rss_mb, 1),
        "peak_processes": sampler.peak_processes,
        "peak_scratch_mb": round(sampler.peak_scratch_mb, 1),
        "child_cpu_seconds": round(cpu_seconds() - cpu_before, 2),
        "output_bytes": output.stat().st_size,
        "_output": str(output),
    }


def run_adapter(args: argparse.Namespace, scratch: Path) -> Callable[..., Path]:
    """The real render adapter, or with ``--stub-renderer`` a shell script that writes a video."""
    import json
    import wave
    import zipfile

    from ve_artifacts import Measured
    from ve_contracts.narration import text_sha256
    from ve_worker import TaskContext, WorkerSettings
    from ve_worker_render import audio_archive, output
    from ve_worker_render.adapter import RenderAdapter, RenderSettings

    base: dict[str, Any] = {
        "gateway_url": "http://unused",
        "worker_token": "unused",
        "transport": "gateway",
        "scratch_dir": scratch,
    }
    settings = WorkerSettings(**base)
    inspector = output.inspect
    narration = args.narration
    if args.stub_renderer:
        program = scratch / "stub" / "node_modules" / ".bin" / "remotion"
        program.parent.mkdir(parents=True)
        program.write_text(
            "#!/bin/sh\nffmpeg -nostdin -v error -f lavfi -i testsrc2=size=1080x1920:rate=25:"
            'duration=2 -c:v libx264 -pix_fmt yuv420p -y "$4"\n'
        )
        program.chmod(0o755)

        # The voice is not part of a render: write a silent narration of the bundle's own text.
        with zipfile.ZipFile(args.bundle) as archive:
            texts = [x["narration"] for x in json.loads(archive.read("bundle.json"))["scenes"]]
        narration = scratch / "narration.zip"
        clips = []
        for index, text in enumerate(texts):
            wav = scratch / f"silent{index}.wav"
            with wave.open(str(wav), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(8000)
                out.writeframes(b"\0\0" * 8000)
            clips.append({"id": f"S{index}", "wav": wav, "text_sha256": text_sha256(text)})
        audio_archive.write_archive(narration, {"engine": "stub", "model": "stub", "nfe": 8}, clips)
        render = RenderSettings(node_modules=program.parents[1])
    else:
        render = RenderSettings()
    adapter = RenderAdapter(settings, render, inspector=inspector)

    class Store:
        def fetch(self, key: str, destination: Path, __: Measured) -> None:
            shutil.copy(narration if key == "narration" else args.bundle, destination)

    def run(on_phase: Callable[[str], None]) -> Path:
        attempt = scratch / "attempt"
        attempt.mkdir()
        ctx = TaskContext(
            task_id="benchmark",
            attempt_id="benchmark",
            generation=1,
            spec={
                "parameters": {"scale": args.scale},
                "outputs": [{"name": "video", "artifact_type": "media.video"}],
            },
            inputs=[
                {
                    "name": "bundle",
                    "artifact_id": "x",
                    "object_key": "bundle",
                    "size_bytes": 1,
                    "sha256": "0",
                },
                {
                    "name": "narration",
                    "artifact_id": "y",
                    "object_key": "narration",
                    "size_bytes": 1,
                    "sha256": "0",
                },
            ],
            scratch=attempt,
            _store=Store(),  # type: ignore[arg-type]
            _progress=lambda phase, _p: on_phase(phase),
            _cancel=threading.Event(),
            _fenced=threading.Event(),
        )
        on_phase("start")
        return adapter.execute(ctx)["video"].path

    return run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--host-class", required=True, choices=HOST_CLASSES)
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument(
        "--narration",
        type=Path,
        help="audio.narration zip spoken for this bundle (not with --stub-renderer)",
    )
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--label", default="", help="free text, for example the host's name")
    parser.add_argument("--stub-renderer", action="store_true", help="test the harness only")
    parser.add_argument("--out", type=Path, help="write the JSON report here (default: stdout)")
    args = parser.parse_args(argv)
    if not args.bundle.is_file():
        print(f"no such bundle: {args.bundle}", file=sys.stderr)
        return 2
    if not args.stub_renderer and not (args.narration and args.narration.is_file()):
        print("--narration needs the audio.narration zip of this bundle", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="ve-benchmark-") as directory:
        scratch = Path(directory)
        result = measure(run_adapter(args, scratch), scratch)
    result.pop("_output")
    report = {
        "schema": "video-engines.render-benchmark/1",
        "host_class": args.host_class,
        "label": args.label,
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "host": host_facts(),
        "renderer": "stub" if args.stub_renderer else "real",
        "scale": args.scale,
        "bundle_bytes": args.bundle.stat().st_size,
        "result": result,
        "warnings": [STUB_WARNING] if args.stub_renderer else [],
        "note": (
            "Upload duration comes from ve_artifact_transfer_seconds and the worker log. "
            "This report is for the host class named above and for no other."
        ),
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.out:
        args.out.write_text(text)
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
