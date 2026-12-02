"""A real transcode through the live cluster: two workers, one artifact handed between them.

The first worker produces the source clip with FFmpeg's test sources; the media worker, with
its own scratch directory, reads it from the store, transcodes it, and promotes the result.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from harness import Cluster, RunningWorker
from pydantic import SecretStr
from test_media_transcode import make_clip, video_stream

from ve_worker import OutputObject, TaskContext, Worker
from ve_worker_gateway import enroll
from ve_worker_media.transcode import TranscodeAdapter

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]

SLOT = {"artifact_type": "media.video", "contract_version": 1}


class SourceAdapter(TranscodeAdapter):
    """The media adapter plus a test source, so one chain needs no uploaded fixture."""

    def capabilities(self) -> list[dict[str, Any]]:
        source = {"capability": "test.source", "status": "validated"}
        return [source, *super().capabilities()]

    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        if "test.source" not in ctx.spec["requires"]["capabilities"]:
            return super().execute(ctx)
        clip = make_clip(ctx.scratch / "source.mp4")
        return {"source": OutputObject("media.video", clip, "video/mp4")}


def test_a_transcode_reads_its_source_from_the_store_and_promotes_the_result(
    cluster: Cluster, tmp_path: Path
) -> None:
    with cluster.engine.begin() as conn:
        _, token = enroll.enroll_worker(conn, cluster.node, "media")
    settings = cluster.settings.model_copy(
        update={"worker_token": SecretStr(token), "scratch_dir": tmp_path / "media-scratch"}
    )  # fmt: skip
    media = RunningWorker(Worker(settings, SourceAdapter(settings)))
    media.start()
    try:
        cluster.define(
            "transcode",
            [
                {
                    "id": "source",
                    "task_type": "test.echo",
                    "task_class": "echo",
                    "requires": {"capabilities": ["test.source"]},
                    "outputs": [dict(SLOT, name="source")],
                },
                {
                    "id": "transcode",
                    "task_type": "media.transcode",
                    "task_class": "ffmpeg",
                    "requires": {"capabilities": ["media.transcode"]},
                    "parameters": {"width": 160, "height": 90, "preset": "ultrafast"},
                    "inputs": [dict(SLOT, name="source")],
                    "outputs": [dict(SLOT, name="video")],
                },
            ],
            [{"id": "e", "from": "source", "to": "transcode",
              "artifacts": [dict(SLOT, name="source")]}],
        )  # fmt: skip
        instance = cluster.start("transcode")
        cluster.wait("success", lambda: cluster.instance_state(instance) == "SUCCEEDED", 60)
    finally:
        media.stop()
    source, video = cluster.query("SELECT * FROM artifact ORDER BY created_at")
    assert video.state == "PROMOTED" and video.provenance["inputs"] == [str(source.id)]
    path = cluster.storage_dir / video.object_key
    assert hashlib.sha256(path.read_bytes()).hexdigest() == video.sha256
    assert video_stream(path) == "h264,160,90,10/1"
    assert list((tmp_path / "media-scratch").iterdir()) == []  # scratch is disposable
