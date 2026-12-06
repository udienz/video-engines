"""scripts/benchmark_render.py: what it measures, and that it says what kind of host it ran on."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from types import ModuleType

import pytest


def load() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_render.py"
    spec = importlib.util.spec_from_file_location("benchmark_render", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["benchmark_render"] = module
    spec.loader.exec_module(module)
    return module


BENCH = load()


def test_the_sampler_sees_a_child_process_and_the_scratch_directory(tmp_path: Path) -> None:
    child = subprocess.Popen(
        [sys.executable, "-c", "x = bytearray(60 * 1024 * 1024); import time; time.sleep(2)"]
    )
    try:
        sampler = BENCH.Sampler(tmp_path, interval=0.05)
        sampler.start()
        (tmp_path / "big").write_bytes(b"x" * 3 * 1024 * 1024)
        time.sleep(0.8)
        sampler.finish()
    finally:
        child.kill()
        child.wait()
    assert sampler.peak_processes >= 2
    assert sampler.peak_rss_mb > 55  # the parent alone is far smaller than that plus the child
    assert sampler.peak_scratch_mb >= 3


def test_phases_are_timed_from_the_marks_and_the_output_is_sized(tmp_path: Path) -> None:
    out = tmp_path / "out.mp4"

    def run(on_phase) -> Path:  # type: ignore[no-untyped-def]
        on_phase("stage")
        time.sleep(0.1)
        on_phase("render")
        time.sleep(0.2)
        out.write_bytes(b"12345")
        return out

    result = BENCH.measure(run, tmp_path)
    assert list(result["phase_seconds"]) == ["stage", "render"]
    assert 0.08 < result["phase_seconds"]["stage"] < 0.5
    assert result["phase_seconds"]["render"] >= 0.19
    assert result["output_bytes"] == 5 and result["wall_seconds"] >= 0.29


def test_a_report_must_say_which_kind_of_host_it_ran_on(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        BENCH.main(["--bundle", str(tmp_path / "b.zip")])
    with pytest.raises(SystemExit):
        BENCH.main(["--host-class", "my-laptop", "--bundle", str(tmp_path / "b.zip")])
    assert BENCH.main(["--host-class", "local-dev", "--bundle", str(tmp_path / "none.zip")]) == 2


@pytest.mark.integration
@pytest.mark.ffmpeg
def test_a_stub_run_writes_a_report_that_says_it_measured_the_harness(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle.zip"
    document = {
        "schema_version": 1, "title": "Demo", "fps": 25, "width": 1080, "height": 1920,
        "scenes": [{"narration": "Halo.", "screen_text": "Halo", "images": ["a.svg"]}],
    }  # fmt: skip
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
        archive.writestr("a.svg", "<svg/>")
    report_path = tmp_path / "report.json"
    code = BENCH.main(
        ["--host-class", "local-dev", "--stub-renderer", "--bundle", str(bundle),
         "--out", str(report_path)]
    )  # fmt: skip
    assert code == 0
    report = json.loads(report_path.read_text())
    assert report["host_class"] == "local-dev" and report["renderer"] == "stub"
    assert report["warnings"] and "harness" in report["warnings"][0]
    result = report["result"]
    assert result["output_bytes"] > 0 and result["wall_seconds"] > 0
    assert {"render", "verify"} <= set(result["phase_seconds"])
    assert report["host"]["cpus"] and "_output" not in result
