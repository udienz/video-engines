"""Hardware discovery against fake machines: a fake device, failing probes, and container limits."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from ve_artifacts import FilesystemStore
from ve_worker import profile
from ve_worker.profile import Profiler, Roots

VAINFO_OK = "vainfo: Driver version: Intel iHD driver for Intel(R) Gen Graphics - 24.1.0\n"


def machine(
    tmp_path: Path, *, device: bool = False, cpu_max: str | None = None, mem_max: str | None = None
) -> Roots:
    proc, cgroup, dri = tmp_path / "proc", tmp_path / "cgroup", tmp_path / "dri"
    for d in (proc, cgroup, dri):
        d.mkdir(parents=True)
    (proc / "meminfo").write_text("MemTotal: 8388608 kB\nMemAvailable: 4194304 kB\n")
    if cpu_max:
        (cgroup / "cpu.max").write_text(cpu_max)
    if mem_max:
        (cgroup / "memory.max").write_text(mem_max)
        (cgroup / "memory.current").write_text(str(512 * 1024 * 1024))
    if device:
        (dri / "renderD128").write_text("")
    return Roots(proc=proc, cgroup=cgroup, dev_dri=dri)


class Script:
    """A scripted command runner: returns (returncode, stdout) per program, or raises."""

    def __init__(self, **results: Any) -> None:
        self.results = results
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        outcome = self.results.get(argv[0], (0, ""))
        if isinstance(outcome, BaseException):
            raise outcome
        code, out = outcome
        return subprocess.CompletedProcess(list(argv), code, stdout=out, stderr="")


# --- CPU, memory, devices ----------------------------------------------------------------------


def test_a_cgroup_cpu_quota_caps_the_cores(tmp_path: Path) -> None:
    assert profile.cpu_cores(machine(tmp_path, cpu_max="50000 100000")) == 0.5
    assert profile.cpu_cores(machine(tmp_path / "u", cpu_max="max 100000")) >= 1


def test_a_cgroup_memory_limit_replaces_the_host_total(tmp_path: Path) -> None:
    total, available = profile.memory_mb(machine(tmp_path, mem_max=str(2048 * 1024 * 1024)))
    assert (total, available) == (2048, 2048 - 512)


def test_no_limit_means_the_host_memory(tmp_path: Path) -> None:
    assert profile.memory_mb(machine(tmp_path)) == (8192, 4096)
    assert profile.memory_mb(machine(tmp_path / "m", mem_max="max")) == (8192, 4096)


def test_a_missing_proc_does_not_crash(tmp_path: Path) -> None:
    assert profile.memory_mb(Roots(proc=tmp_path / "none", cgroup=tmp_path / "none")) == (0, 0)


def test_render_nodes_are_listed(tmp_path: Path) -> None:
    assert profile.render_nodes(machine(tmp_path)) == []
    nodes = profile.render_nodes(machine(tmp_path / "d", device=True))
    assert [n.name for n in nodes] == ["renderD128"]


# --- storage -----------------------------------------------------------------------------------


def test_a_writable_mount_is_ready_and_reports_free_space(tmp_path: Path) -> None:
    status = profile.storage_status(tmp_path)
    assert status["ready"] is True and status["free_mb"] > 0 and status["reason"] is None
    assert list(tmp_path.iterdir()) == []  # the check leaves nothing behind


def test_a_missing_mount_is_not_ready(tmp_path: Path) -> None:
    status = profile.storage_status(tmp_path / "not-mounted")
    assert status["ready"] is False and status["free_mb"] == 0 and status["reason"]


# --- the acceleration probe -------------------------------------------------------------------


def test_no_render_node_is_a_failed_probe_with_a_reason(tmp_path: Path) -> None:
    run = Script()
    report = profile.probe_vaapi(machine(tmp_path), run)
    assert report["status"] == "failed" and report["reason_code"] == "probe.no_device"
    assert report["details"]["path"] == "cpu"
    assert run.calls == []  # nothing to try, so nothing is run


def test_a_working_device_is_validated_with_the_path_actually_used(tmp_path: Path) -> None:
    run = Script(vainfo=(0, VAINFO_OK), ffmpeg=(0, ""))
    report = profile.probe_vaapi(machine(tmp_path, device=True), run)
    assert report["status"] == "validated" and "reason_code" not in report
    assert report["details"]["path"] == "vaapi" and report["details"]["encoder"] == "h264_vaapi"
    assert "Intel iHD" in report["details"]["driver"]
    assert [c[0] for c in run.calls] == ["vainfo", "ffmpeg"]
    assert "h264_vaapi" in run.calls[1] and "format=nv12,hwupload" in run.calls[1]


def test_a_device_that_fails_vainfo_is_never_encoded_with(tmp_path: Path) -> None:
    run = Script(vainfo=(1, ""))
    report = profile.probe_vaapi(machine(tmp_path, device=True), run)
    assert (report["status"], report["reason_code"]) == ("failed", "probe.vainfo_failed")
    assert [c[0] for c in run.calls] == ["vainfo"]


def test_a_failing_hardware_encode_is_a_failed_probe_not_a_silent_cpu_fallback(
    tmp_path: Path,
) -> None:
    run = Script(vainfo=(0, VAINFO_OK), ffmpeg=(1, ""))
    report = profile.probe_vaapi(machine(tmp_path, device=True), run)
    assert (report["status"], report["reason_code"]) == ("failed", "probe.encode_failed")
    assert report["details"]["path"] == "cpu"


def test_a_missing_tool_and_a_hung_tool_are_reported_by_reason(tmp_path: Path) -> None:
    roots = machine(tmp_path, device=True)
    missing = profile.probe_vaapi(roots, Script(vainfo=FileNotFoundError()))
    assert missing["reason_code"] == "probe.tool_missing"
    hung = profile.probe_vaapi(roots, Script(vainfo=subprocess.TimeoutExpired("vainfo", 30)))
    assert hung["reason_code"] == "probe.timeout"


def test_the_cpu_path_is_proven_separately(tmp_path: Path) -> None:
    ok = profile.probe_software(Script(ffmpeg=(0, "")))
    assert (ok["capability"], ok["status"], ok["details"]["path"]) == (
        "ffmpeg.software",
        "validated",
        "cpu",
    )
    assert profile.probe_software(Script(ffmpeg=(1, "")))["reason_code"] == "probe.encode_failed"
    assert (
        profile.probe_software(Script(ffmpeg=FileNotFoundError()))["reason_code"]
        == "probe.tool_missing"
    )


# --- the profiler and its schedule ---------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_probes_are_cached_until_the_next_scheduled_probe(tmp_path: Path) -> None:
    run, clock = Script(vainfo=(0, VAINFO_OK), ffmpeg=(0, "")), Clock()
    p = Profiler(
        tmp_path,
        probe_interval_seconds=100,
        roots=machine(tmp_path / "m", device=True),
        run=run,
        clock=clock,
    )
    first = p.capabilities()
    calls = len(run.calls)
    clock.now = 99
    assert p.capabilities() == first and len(run.calls) == calls  # still cached
    clock.now = 100
    p.capabilities()
    assert len(run.calls) == calls * 2  # probed again on schedule


def test_a_probe_that_starts_failing_withdraws_the_capability(tmp_path: Path) -> None:
    run, clock = Script(vainfo=(0, VAINFO_OK), ffmpeg=(0, "")), Clock()
    p = Profiler(
        tmp_path,
        probe_interval_seconds=10,
        roots=machine(tmp_path / "m", device=True),
        run=run,
        clock=clock,
    )
    before = {r["capability"]: r["status"] for r in p.capabilities()}
    assert before["ffmpeg.vaapi"] == "validated"
    run.results["ffmpeg"] = (1, "")  # the driver broke after a host update
    clock.now = 10
    after = {r["capability"]: r for r in p.capabilities()}
    assert after["ffmpeg.vaapi"]["status"] == "failed"
    assert after["ffmpeg.vaapi"]["reason_code"] == "probe.encode_failed"


def test_a_worker_that_is_not_a_media_worker_probes_nothing(tmp_path: Path) -> None:
    run = Script()
    assert Profiler(tmp_path, run=run, media=False).capabilities() == []
    assert run.calls == []


def test_telemetry_has_the_keys_the_scheduler_reads(tmp_path: Path) -> None:
    FilesystemStore(tmp_path).initialize()
    telemetry = Profiler(
        tmp_path, roots=machine(tmp_path / "m", device=True), media=False
    ).telemetry()
    assert telemetry["storage_ready"] is True
    for key in ("cpu_cores_free", "memory_mb_free", "scratch_mb_free", "devices_free"):
        assert key in telemetry
    assert telemetry["devices_free"] == [str(tmp_path / "m" / "dri" / "renderD128")]


def test_a_cpu_limited_worker_counts_its_own_use_not_the_host_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(profile.os, "getloadavg", lambda: (64.0, 64.0, 64.0))
    roots = machine(tmp_path / "m", cpu_max="100000 100000")
    stat = roots.cgroup / "cpu.stat"
    stat.write_text("usage_usec 5000000\n")
    now = [100.0]
    profiler = Profiler(tmp_path, roots=roots, clock=lambda: now[0], media=False)
    now[0], _ = 110.0, stat.write_text("usage_usec 7500000\n")  # 2.5 s of CPU in 10 s
    assert profiler.telemetry()["cpu_cores_free"] == 0.75
    now[0] = 120.0  # idle since the last heartbeat
    assert profiler.telemetry()["cpu_cores_free"] == 1.0


def test_a_missing_store_marker_makes_storage_not_ready(tmp_path: Path) -> None:
    """A share that is not mounted leaves a writable directory without the markers."""
    (tmp_path / "staging").mkdir()
    (tmp_path / "objects").mkdir()
    profiler = Profiler(tmp_path, roots=machine(tmp_path / "m", device=False), media=False)
    assert profiler.telemetry()["storage_ready"] is False


# --- reporting through the run loop ---------------------------------------------------------------


class RecordingGateway:
    def __init__(self) -> None:
        self.heartbeats: list[list[dict[str, Any]] | None] = []

    def register(self, *_: Any) -> dict[str, Any]:
        return {"worker_id": "w", "heartbeat_interval_seconds": 0.01}

    def worker_heartbeat(
        self, telemetry: dict[str, Any], capabilities: list[dict[str, Any]] | None = None
    ) -> None:
        self.heartbeats.append(capabilities)


def test_every_worker_heartbeat_carries_the_current_capability_report(tmp_path: Path) -> None:
    import threading

    from ve_worker import Worker, WorkerSettings
    from ve_worker_dev.echo import EchoAdapter

    run, clock = Script(vainfo=(0, VAINFO_OK), ffmpeg=(0, "")), Clock()
    settings = WorkerSettings(
        gateway_url="http://g", agent_url="http://a", worker_token="t", node_token="n",  # type: ignore[arg-type]
        storage_dir=tmp_path,
    )  # fmt: skip
    profiler = Profiler(
        tmp_path,
        probe_interval_seconds=10,
        roots=machine(tmp_path / "m", device=True),
        run=run,
        clock=clock,
    )
    gateway = RecordingGateway()
    worker = Worker(settings, EchoAdapter(settings, profiler), gateway=gateway, agent=object())  # type: ignore[arg-type]
    worker.heartbeat_interval = 0.01
    stop = threading.Event()
    thread = threading.Thread(target=worker._keep_alive, args=(stop,))
    thread.start()
    while len(gateway.heartbeats) < 2:
        stop.wait(0.01)
    run.results["ffmpeg"] = (1, "")
    clock.now = 10
    count = len(gateway.heartbeats)
    while len(gateway.heartbeats) < count + 3:
        stop.wait(0.01)
    stop.set()
    thread.join(2)
    names = lambda caps: {c["capability"]: c["status"] for c in caps}  # noqa: E731
    assert names(gateway.heartbeats[0])["ffmpeg.vaapi"] == "validated"
    assert names(gateway.heartbeats[-1])["ffmpeg.vaapi"] == "failed"
    assert names(gateway.heartbeats[-1])["test.echo"] == "validated"


@pytest.mark.parametrize(("status", "raised"), [(503, False), (422, True)])
def test_only_a_refused_progress_report_stops_the_task(
    tmp_path: Path, status: int, raised: bool
) -> None:
    from ve_worker import OutputObject, TaskContext, Worker, WorkerSettings
    from ve_worker.client import GatewayError

    failures: list[str] = []

    class Gateway:
        def claim(self, _: str) -> dict[str, Any]:
            return {"generation": 1, "task_id": "t", "spec": {}, "inputs": [],
                    "timeout_seconds": 3600, "heartbeat_interval_seconds": 60}  # fmt: skip

        def start(self, *_: Any) -> None: ...

        def progress(self, *_: Any) -> None:
            raise GatewayError(status, "x.refused", "no")

        def complete(self, *_: Any) -> str:
            return "SUCCEEDED"

        def fail(self, _a: str, _g: int, failure_class: str, reason: str, detail: Any) -> str:
            failures.append(reason)
            return "HOLD"

    class Adapter:
        def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
            ctx.progress("work")
            return {}

    settings = WorkerSettings(
        gateway_url="http://g", agent_url="http://a", worker_token="t", node_token="n",  # type: ignore[arg-type]
        scratch_dir=tmp_path,
    )  # fmt: skip
    worker = Worker(settings, Adapter(), gateway=Gateway(), agent=object())  # type: ignore[arg-type]
    outcome = worker.handle({"attempt_id": "a"})
    assert outcome == ("failed" if raised else "completed")
    assert failures == (["x.refused"] if raised else [])


def test_a_worker_without_a_mounted_store_is_ready_when_its_scratch_is(tmp_path: Path) -> None:
    """A remote worker has no store directory: its storage is exercised by each transfer."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    remote = Profiler(None, scratch_dir=scratch, media=False)
    assert remote.telemetry()["storage_ready"] is True
    mounted = Profiler(tmp_path / "no-such-store", scratch_dir=scratch, media=False)
    assert mounted.telemetry()["storage_ready"] is False  # unchanged for a worker with a mount
    with pytest.raises(ValueError, match="scratch"):
        Profiler(None)
