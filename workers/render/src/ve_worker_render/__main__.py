from __future__ import annotations

import logging
import os
import signal
import sys
import threading

from ve_worker import Worker, WorkerSettings
from ve_worker_render.adapter import RenderAdapter
from ve_worker_render.narration import TtsAdapter
from ve_worker_render.universal import UniversalAdapter

# One image, two workers: the render worker draws pictures, the TTS worker speaks the narration.
# Speech and pictures never share a task (docs/architecture/narration-lifecycle.md).
TASKS = {"render": RenderAdapter, "tts": TtsAdapter}
# Environments whose worker is not somebody's laptop: production itself, and the isolated
# acceptance copy that runs the same heavy modes before a release is promoted.
ISOLATED = {"production", "preprod"}


def main() -> int:
    task = os.environ.get("VE_RENDER_TASK", "render")
    if task not in TASKS:
        print(f"VE_RENDER_TASK must be one of {sorted(TASKS)}, not {task!r}", file=sys.stderr)
        return 2
    settings = WorkerSettings()
    logging.basicConfig(
        level=settings.log_level,
        format=(
            '{"ts":"%(asctime)s","level":"%(levelname)s",'
            f'"service":"worker-{task}","msg":"%(message)s"}}'
        ),
    )
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    render_modes = (
        os.environ.get("VE_CHASE_PREVIEW") == "1",
        os.environ.get("VE_RENDER_3D_ONLY") == "1",
        os.environ.get("VE_RENDER_ANIMATION_ONLY") == "1",
        os.environ.get("VE_RENDER_UNIVERSAL") == "1",
    )
    if task != "render" and os.environ.get("VE_RENDER_ANIMATION_ONLY") == "1":
        raise SystemExit("VE_RENDER_ANIMATION_ONLY requires VE_RENDER_TASK=render")
    if task == "render" and sum(render_modes) > 1:
        raise SystemExit("render worker modes are mutually exclusive")
    if task == "render" and os.environ.get("VE_RENDER_UNIVERSAL") == "1":
        if os.environ.get("VE_ENVIRONMENT") not in ISOLATED:
            raise SystemExit("a universal worker requires an isolated production worker")
        Worker(settings, UniversalAdapter(settings)).run_forever(stop)
        return 0
    if task == "render" and os.environ.get("VE_RENDER_ANIMATION_ONLY") == "1":
        if os.environ.get("VE_ENVIRONMENT") not in ISOLATED:
            raise SystemExit("animation rendering requires an isolated production worker")
        adapter = RenderAdapter(settings, animation_worker=True)
        Worker(settings, adapter).run_forever(stop)
    elif task == "render" and os.environ.get("VE_CHASE_PREVIEW") == "1":
        if os.environ.get("VE_ENVIRONMENT") != "dev":
            raise SystemExit("Chase previews require an isolated dev worker")
        adapter = RenderAdapter(settings, allow_chase_preview=True)
        Worker(settings, adapter).run_forever(stop)
    elif task == "render" and os.environ.get("VE_RENDER_3D_ONLY") == "1":
        if os.environ.get("VE_ENVIRONMENT") not in ISOLATED:
            raise SystemExit("3D rendering requires an isolated production worker")
        adapter = RenderAdapter(settings, three_d_only=True)
        Worker(settings, adapter).run_forever(stop)
    else:
        Worker(settings, TASKS[task](settings)).run_forever(stop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
