"""One worker for every style, and for media.

The node runs two roles: this one draws pictures, transcodes and checks them, and the TTS worker
speaks the narration. A universal render worker advertises every render style it can draw (see
:class:`~ve_worker_render.adapter.RenderAdapter`) plus the media capabilities the FFmpeg checker
and encoder report, and dispatches each task by its type: ``media.qc`` and ``media.transcode`` go
to the media adapter, everything else is a render.

Consolidating the roles is safe because the node runs one attempt at a time
(``VE_RENDER_CONCURRENCY`` and ``max_concurrency`` are both 1): a QC job delays a render, it never
runs beside it. A style this container cannot draw refuses its own tasks and nothing else.
"""

from __future__ import annotations

from typing import Any

from ve_worker import OutputObject, TaskContext, WorkerSettings
from ve_worker_media.adapter import MediaAdapter
from ve_worker_render.adapter import RenderAdapter, RenderSettings

MEDIA_TASKS = frozenset({"media.qc", "media.transcode", "media.protect"})


class UniversalAdapter:
    """A render worker that also answers ``media.*`` tasks."""

    def __init__(self, settings: WorkerSettings, render: RenderSettings | None = None) -> None:
        self._render = RenderAdapter(settings, render, universal=True)
        self._media = MediaAdapter(settings)

    def runtime(self) -> dict[str, Any]:
        media = self._media.runtime()
        return {
            **self._render.runtime(),
            "media_adapter": media["adapter"],
            "media_adapter_version": media["adapter_version"],
            "ffmpeg_version": media.get("ffmpeg_version"),
        }

    def capabilities(self) -> list[dict[str, Any]]:
        reports = self._render.capabilities()
        named = {report["capability"] for report in reports}
        return [*reports, *(c for c in self._media.capabilities() if c["capability"] not in named)]

    def telemetry(self) -> dict[str, Any]:
        return self._render.telemetry()

    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        if str(ctx.spec.get("task_type")) in MEDIA_TASKS:
            return self._media.execute(ctx)
        return self._render.execute(ctx)
