"""The worker run loop: wake, claim, run, report.

A wake-up from the agent, or an assignment pulled from the Gateway, grants nothing. The worker
claims the attempt at the Gateway, runs the adapter while a thread renews the lease, and reports
the outcome with the generation it was given. When the Gateway says the execution was replaced,
the worker stops reporting and does nothing else.
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from importlib.metadata import PackageNotFoundError, version
from typing import Any

import httpx

from ve_artifacts import FilesystemStore, StorageError
from ve_worker.adapter import (
    Adapter,
    FencedError,
    OutputObject,
    TaskCancelledError,
    TaskContext,
    TaskFailureError,
    WorkerStore,
)
from ve_worker.client import Agent, Gateway, GatewayError
from ve_worker.config import WorkerSettings
from ve_worker.remote_store import RemoteArtifactStore

log = logging.getLogger("ve_worker")

MIB = 1024 * 1024


def _sdk_version() -> str:
    try:
        return version("ve-worker-sdk")
    except PackageNotFoundError:  # run from a source tree that was never installed
        return "unknown"


NOT_CLAIMED_PAUSE_SECONDS = 2.0  # a pulled assignment that cannot be claimed is offered again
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
        store: WorkerStore | None = None,
    ) -> None:
        self.settings = settings
        self.adapter = adapter
        self.gateway = gateway or Gateway(
            settings.gateway_url,
            settings.worker_token.get_secret_value(),
            settings.request_timeout_seconds,
            settings.handoff_timeout_seconds,
        )
        self.agent: Agent | None = None
        self.store: WorkerStore
        if settings.transport == "gateway":
            self.store = store or RemoteArtifactStore(
                self.gateway,
                retries=settings.transfer_retries,
                backoff_seconds=settings.transfer_backoff_seconds,
            )
        else:
            self.store = store or FilesystemStore(settings.storage_dir)
            if agent is None:
                if settings.agent_url is None or settings.node_token is None:
                    raise ValueError("transport 'agent' needs an agent URL and a node token")
                agent = Agent(
                    settings.agent_url,
                    settings.node_token.get_secret_value(),
                    settings.request_timeout_seconds,
                )
            self.agent = agent
        self.worker_id = ""
        self.heartbeat_interval = 15.0
        self._stop = threading.Event()
        self._abort: str | None = None  # why this worker, not the Gateway, stopped the attempt

    # --- registration and liveness -------------------------------------------------

    def runtime(self) -> dict[str, Any]:
        """What the adapter reports, plus the SDK version and how this worker connects."""
        return {
            **self.adapter.runtime(),
            "sdk_version": _sdk_version(),
            "transport": self.settings.transport,
        }

    def register(self) -> None:
        reply = self.gateway.register(
            self.settings.max_concurrency, self.adapter.capabilities(), self.runtime()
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

    def _next_message(self) -> dict[str, Any] | None:
        """The next assignment: from the node agent, or pulled from the Gateway."""
        if self.agent is not None:
            return self.agent.wake(self.worker_id, self.settings.wake_wait_seconds)
        return self.gateway.next_assignment(self.settings.wake_wait_seconds)

    def run_forever(self, stop: threading.Event) -> None:
        self._stop = stop
        self.settings.scratch_dir.mkdir(parents=True, exist_ok=True)
        self.register()
        beat = threading.Thread(target=self._keep_alive, args=(stop,), daemon=True)
        beat.start()
        while not stop.is_set():
            try:
                message = self._next_message()
            except (GatewayError, httpx.HTTPError) as exc:
                log.warning("wake failed", extra={"fields": {"error": type(exc).__name__}})
                stop.wait(2)
                continue
            if message is not None and self.handle(message) == NOT_CLAIMED and self.agent is None:
                stop.wait(NOT_CLAIMED_PAUSE_SECONDS)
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
        self._abort = None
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
        if isinstance(self.store, RemoteArtifactStore):
            self.store.bind(attempt_id, generation, claim["inputs"])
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
        # The Gateway cancels at the task deadline; this is the stop for a worker it cannot reach.
        limit = float(claim["timeout_seconds"]) + 2 * float(claim["heartbeat_interval_seconds"])
        watch = threading.Thread(target=self._watch, args=(done, cancel, limit), daemon=True)
        watch.start()
        try:
            return self._run(ctx)
        finally:
            done.set()
            beat.join(timeout=5)
            watch.join(timeout=5)
            if isinstance(self.store, RemoteArtifactStore):
                self.store.unbind(attempt_id)
            shutil.rmtree(scratch, ignore_errors=True)

    def _watch(self, done: threading.Event, cancel: threading.Event, limit: float) -> None:
        """Stop the attempt on this worker's own authority: shutdown grace or deadline."""
        started = time.monotonic()
        while not done.wait(0.5):
            if self._stop.is_set():
                if not done.wait(self.settings.shutdown_grace_seconds):
                    self._abort = "worker.shutdown"
                    cancel.set()
                return
            if time.monotonic() - started > limit:
                self._abort = "task.timeout"
                cancel.set()
                return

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
            self._check_scratch(ctx)
            outputs = self.adapter.execute(ctx)
            ctx.check_fenced()
            ids = {slot: self._hand_off(ctx, slot, obj) for slot, obj in outputs.items()}
            state = self.gateway.complete(ctx.attempt_id, ctx.generation, ids)
            log.info("completed", extra={"fields": {"attempt_id": ctx.attempt_id, "task": state}})
            return COMPLETED
        except FencedError:
            return FENCED
        except TaskCancelledError:
            if self._abort is not None:  # stopped here, not by the Orchestrator: retry elsewhere
                return self._send(ctx, FAILED, ("transient", self._abort, None))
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

    def _check_scratch(self, ctx: TaskContext) -> None:
        """Fail before downloading anything that cannot fit: a full disk is a transient failure."""
        needed = sum(int(i.get("size_bytes") or 0) for i in ctx.inputs)
        needed += self.settings.scratch_headroom_mb * MIB
        free = shutil.disk_usage(ctx.scratch).free
        if free < needed:
            raise TaskFailureError(
                "storage.scratch_full",
                failure_class="transient",
                detail={"free_mb": free // MIB, "needed_mb": needed // MIB},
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
