"""The HyperFrames path of ``media.render`` with a real FFmpeg and a stand-in for the browser.

The stand-in writes a real silent picture where HyperFrames would; the narration join and the mux
are the worker's own code and the real FFmpeg. A real browser run is a manual measurement
(workers/render/README.md), not part of the tests."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "unit"))
from test_render_adapter import BASE, context, speak
from test_render_bundle import bundle

from ve_worker import WorkerSettings
from ve_worker_render.adapter import RenderAdapter, RenderSettings

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]

# $@ ends with "-o <picture>"; draw one second of picture per 25 frames asked for.
FAKE_HYPERFRAMES = """#!/bin/sh
for last; do :; done
ffmpeg -nostdin -v error -f lavfi -i "color=c=red:s=1080x1920:r=25:d=1.6" -c:v libx264 -pix_fmt yuv420p -y "$last"
"""


def test_a_hyperframes_bundle_becomes_h264_with_aac_narration(tmp_path: Path) -> None:
    program = tmp_path / "hf" / ".bin" / "hyperframes"
    program.parent.mkdir(parents=True)
    program.write_text(FAKE_HYPERFRAMES)
    program.chmod(0o755)
    settings = WorkerSettings(storage_dir=tmp_path, scratch_dir=tmp_path, **BASE)
    render = RenderAdapter(
        settings,
        RenderSettings(
            node_modules=tmp_path / "none",
            hyperframes_node_modules=tmp_path / "hf",
            renderers="hyperframes",
        ),
        speaker=speak,
    )
    ctx = context(tmp_path, bundle(tmp_path, renderer="hyperframes"), {})
    output = render.execute(ctx)["video"]
    assert output.provenance["renderer"] == "hyperframes"
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height", "-of", "csv=p=0",
         str(output.path)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert probe.stdout.split() == ["h264,1080,1920", "aac"]
    assert (ctx.scratch / "hf-project" / "index.html").is_file()
