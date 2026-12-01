"""The echo adapter: the smallest worker that exercises the whole protocol.

Task parameters steer it, so one adapter can act out every case the conformance suite
needs: ``sleep`` (seconds of simulated work in half-second steps), ``fail`` (a failure
class), and ``crash``. Each declared output is a small file under the storage directory.
"""

from __future__ import annotations

import hashlib
import os
from typing import Any

from ve_worker import OutputObject, TaskContext, TaskFailureError, WorkerSettings
from ve_worker.profile import Profiler

CAPABILITY = "test.echo"
STEP_SECONDS = 0.5


class EchoAdapter:
    def __init__(self, settings: WorkerSettings, profiler: Profiler | None = None) -> None:
        self._settings = settings
        # An echo worker proves no media capability; it still reports real CPU, memory, and storage.
        self._profiler = profiler or Profiler(
            settings.storage_dir,
            probe_interval_seconds=settings.probe_interval_seconds,
            media=False,
        )

    def runtime(self) -> dict[str, Any]:
        return {
            "adapter": "echo",
            "adapter_version": "1",
            "pid": os.getpid(),
            **self._profiler.runtime(),
        }

    def capabilities(self) -> list[dict[str, Any]]:
        echo = {"capability": CAPABILITY, "version": "1", "status": "validated"}
        return [echo, *self._profiler.capabilities()]

    def telemetry(self) -> dict[str, Any]:
        return self._profiler.telemetry()

    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        params = ctx.parameters
        ctx.progress("echo")
        remaining = float(params.get("sleep", 0))
        while remaining > 0:
            step = min(STEP_SECONDS, remaining)
            ctx.sleep(step)
            remaining -= step
        if params.get("crash"):
            raise RuntimeError("deliberate crash")
        if failure := params.get("fail"):
            raise TaskFailureError(
                "echo.requested_failure", failure_class=str(failure), detail={"asked": True}
            )
        outputs: dict[str, OutputObject] = {}
        for slot in ctx.spec.get("outputs", []):
            outputs[slot["name"]] = self._write(ctx, slot)
        return outputs

    def _write(self, ctx: TaskContext, slot: dict[str, Any]) -> OutputObject:
        data = f"echo:{ctx.task_id}:{slot['name']}\n".encode()
        key = f"echo/{ctx.attempt_id}/{slot['name']}"
        target = self._settings.storage_dir / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return OutputObject(
            artifact_type=slot["artifact_type"],
            object_key=key,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            media_type="text/plain",
            durable=True,
        )
