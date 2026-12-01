"""The media worker's adapter: transcoding and quality control behind one worker."""

from __future__ import annotations

from typing import Any

from ve_worker import OutputObject, TaskContext, WorkerSettings
from ve_worker.profile import Profiler
from ve_worker_media import qc
from ve_worker_media.transcode import TranscodeAdapter


class MediaAdapter(TranscodeAdapter):
    """Runs ``media.qc`` tasks with the checker and everything else as a transcode."""

    def __init__(self, settings: WorkerSettings, profiler: Profiler | None = None) -> None:
        super().__init__(settings, profiler)
        self._qc = qc.QcAdapter()

    def capabilities(self) -> list[dict[str, Any]]:
        transcode, *probed = super().capabilities()
        # The checker decodes with the same FFmpeg, so it is usable exactly when encoding is.
        checker = {**transcode, "capability": qc.CAPABILITY, "version": qc.CHECKER_VERSION}
        return [transcode, checker, *probed]

    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        if ctx.spec.get("task_type") == "media.qc":
            return self._qc.execute(ctx)
        return super().execute(ctx)
