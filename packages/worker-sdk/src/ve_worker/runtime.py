"""The worker run loop: wake, claim, run, report.

A wake-up from the agent grants nothing. The worker claims the attempt at the Gateway,
runs the adapter while a thread renews the lease, and reports the outcome with the
generation it was given. When the Gateway says the execution was replaced, the worker
stops reporting and does nothing else.
"""

from __future__ import annotations

import logging
import shutil
import threading
from typing import Any

import httpx

from ve_artifacts import ArtifactStore, FilesystemStore, StorageError
from ve_worker.adapter import (
    Adapter,
    FencedError,
    OutputObject,
    TaskCancelledError,
    TaskContext,
    TaskFailureError,
)
from ve_worker.client import Agent, Gateway, GatewayError
from ve_worker.config import WorkerSettings

log = logging.getLogger("ve_worker")

NOT_CLAIMED = "not_claimed"
COMPLETED = "completed"
CANCELLED = "cancelled"
FENCED = "fenced"
FAILED = "failed"
LOST = "lost"
# Refusals of a handoff that another attempt may not meet again.
TRANSIENT_CODES = frozenset(
    {"storage.unavailable", "artifact.integrity_mismatch", "artifact.staged_missing"}
)


class Worker:
    def __init__(
        self,
        settings: WorkerSettings,
        adapter: Adapter,
        *,
        gateway: Gateway | None = None,
        agent: Agent | None = None,
        store: ArtifactStore | None = None,
    ) -> None:
        self.settings = settings
        self.adapter = adapter
        self.store = store or FilesystemStore(settings.storage_dir)
        self.gateway = gateway or Gateway(
            settings.gateway_url,
            settings.worker_token.get_secret_value(),
            settings.request_timeout_seconds,
            settings.handoff_timeout_seconds,
        )
        self.agent = agent or Agent(
            settings.agent_url,
            settings.node_token.get_secret_value(),
            settings.request_timeout_seconds,
        )
        self.worker_id = ""
        self.heartbeat_interval = 15.0

    # --- registration and liveness -------------------------------------------------

    def register(self) -> None:
        reply = self.gateway.register(
            self.settings.max_concurrency, self.adapter.capabilities(), self.adapter.runtime()
        )
        self.worker_id = str(reply["worker_id"])
        self.heartbeat_interval = float(reply["heartbeat_interval_seconds"])
        log.info("registered", extra={"fields": {"worker_id": self.worker_id}})

    def _touch_health_file(self) -> None:
        if self.settings.health_file is not None:
            self.settings.health_file.touch()

    def _keep_alive(self, stop: threading.Event) -> None:
        self._touch_health_file()
        while not stop.wait(self.heartbeat_interval):
            self._touch_health_file()
            try:
                self.gateway.worker_heartbeat(self.adapter.telemetry(), self.adapter.capabilities())
            except (GatewayError, httpx.HTTPError) as exc:
                log.warning("worker heartbeat failed", extra={"fields": {"error": str(exc)[:120]}})

    def run_forever(self, stop: threading.Event) -> None:
        self.settings.scratch_dir.mkdir(parents=True, exist_ok=True)
        self.register()
        beat = threading.Thread(target=self._keep_alive, args=(stop,), daemon=True)
        beat.start()
        while not stop.is_set():
            try:
                message = self.agent.wake(self.worker_id, self.settings.wake_wait_seconds)
            except (GatewayError, httpx.HTTPError) as exc:
                log.warning("wake failed", extra={"fields": {"error": type(exc).__name__}})
                stop.wait(2)
                continue
            if message is not None:
                self.handle(message)
        beat.join(timeout=2)

    # --- one attempt -----------------------------------------------------------------

    def handle(self, message: dict[str, Any]) -> str:
        attempt_id = str(message["attempt_id"])
        try:
            claim = self.gateway.claim(attempt_id)
        except GatewayError as exc:
            log.info("not claimed", extra={"fields": {"attempt_id": attempt_id, "code": exc.code}})
            return NOT_CLAIMED
        generation = int(claim["generation"])
        cancel, fenced, done = threading.Event(), threading.Event(), threading.Event()
        try:
            self.gateway.start(attempt_id, generation)
        except GatewayError as exc:
            return FENCED if exc.is_stale else NOT_CLAIMED
        except httpx.HTTPError:
            return LOST

        def progress(phase: str, percent: float | None) -> None:
            try:
                self.gateway.progress(attempt_id, generation, phase, percent)
            except GatewayError as exc:
                if exc.is_stale:
                    fenced.set()
                    raise FencedError from None
                if exc.status < 500:
                    raise
                log.warning("progress not sent", extra={"fields": {"error": exc.code}})
            except httpx.HTTPError as exc:  # progress is informational; the lease decides
                log.warning("progress not sent", extra={"fields": {"error": type(exc).__name__}})

        scratch = self.settings.scratch_dir / attempt_id
        ctx = TaskContext(
            task_id=str(claim["task_id"]),
            attempt_id=attempt_id,
            generation=generation,
            spec=claim["spec"],
            inputs=claim["inputs"],
            scratch=scratch,
            _store=self.store,
            _progress=progress,
            _cancel=cancel,
            _fenced=fenced,
        )
        beat = threading.Thread(
            target=self._renew_lease,
            args=(
                attempt_id,
                generation,
                float(claim["heartbeat_interval_seconds"]),
                cancel,
                fenced,
                done,
            ),
            daemon=True,
        )
        beat.start()
        try:
            return self._run(ctx)
        finally:
            done.set()
            beat.join(timeout=5)
            shutil.rmtree(scratch, ignore_errors=True)

    def _renew_lease(
        self,
        attempt_id: str,
        generation: int,
        interval: float,
        cancel: threading.Event,
        fenced: threading.Event,
        done: threading.Event,
    ) -> None:
        while not done.wait(interval):
            try:
                reply = self.gateway.heartbeat(attempt_id, generation)
            except GatewayError as exc:
                if exc.is_stale:
                    fenced.set()
                    return
            except httpx.HTTPError:
                continue  # a network blip; the lease has margin and the next beat retries
            else:
                if reply["cancel_requested"]:
                    cancel.set()

    def _run(self, ctx: TaskContext) -> str:
        try:
            ctx.scratch.mkdir(parents=True, exist_ok=True)
            outputs = self.adapter.execute(ctx)
            ctx.check_fenced()
            ids = {slot: self._hand_off(ctx, slot, obj) for slot, obj in outputs.items()}
            state = self.gateway.complete(ctx.attempt_id, ctx.generation, ids)
            log.info("completed", extra={"fields": {"attempt_id": ctx.attempt_id, "task": state}})
            return COMPLETED
        except FencedError:
            return FENCED
        except TaskCancelledError:
            return self._send(ctx, CANCELLED, None)
        except TaskFailureError as failure:
            return self._send(
                ctx, FAILED, (failure.failure_class, failure.reason_code, failure.detail)
            )
        except GatewayError as exc:
            if exc.is_stale:
                return FENCED
            failure_class = "transient" if exc.code in TRANSIENT_CODES else "unknown"
            return self._send(ctx, FAILED, (failure_class, exc.code, None))
        except StorageError as exc:
            return self._send(ctx, FAILED, ("transient", exc.code, None))
        except httpx.HTTPError:
            return LOST  # cannot report; the lease runs out and reconciliation recovers
        except Exception as exc:  # an adapter bug is reported by class name, never by message
            log.exception("adapter crashed", extra={"fields": {"attempt_id": ctx.attempt_id}})
            return self._send(
                ctx, FAILED, ("unknown", "adapter.crashed", {"error": type(exc).__name__})
            )

    def _hand_off(self, ctx: TaskContext, slot: str, obj: OutputObject) -> str:
        staged = self.store.stage(ctx.attempt_id, slot, obj.path)
        return self.gateway.hand_off(
            ctx.attempt_id,
            ctx.generation,
            {
                "name": slot,
                "artifact_type": obj.artifact_type,
                "media_type": obj.media_type,
                "size_bytes": staged.size_bytes,
                "sha256": staged.sha256,
                "provenance": obj.provenance,
            },
        )

    def _send(
        self,
        ctx: TaskContext,
        outcome: str,
        failure: tuple[str, str, dict[str, Any] | None] | None,
    ) -> str:
        """Report a stop (``failure`` is None) or a failure; a fenced worker reports nothing."""
        try:
            if failure is None:
                self.gateway.cancelled(ctx.attempt_id, ctx.generation)
            else:
                self.gateway.fail(ctx.attempt_id, ctx.generation, *failure)
        except GatewayError as exc:
            return FENCED if exc.is_stale else LOST
        except httpx.HTTPError:
            return LOST
        return outcome
