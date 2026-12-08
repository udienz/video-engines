"""The footage worker: claim a searched request, download its files, send them, close it.

Design: docs/decisions/mvp-footage-worker-on-dell.md. The worker talks only to the Worker Gateway
with its bearer token. It reads no database, holds no provider key, and writes no store.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import httpx

from ve_worker import Gateway, GatewayError, WorkerSettings
from ve_worker.profile import Profiler
from ve_worker_footage.download import DownloadError, fetch

log = logging.getLogger("ve_worker_footage")

CAPABILITY = "media.footage"
VERSION = "1"
CANDIDATES_PER_ITEM = 3  # the control plane enforces it; the worker stops asking at the same point
PROBE_URLS = ("https://images.pexels.com/", "https://cdn.pixabay.com/")
NO_RESULT = "footage.no_result"
# What the control plane says about a file it will not keep: try the next hit.
REFUSED = frozenset({"footage.file_refused", "footage.file_too_large"})
FULL = frozenset({"footage.item_full", "footage.request_too_large"})
MAX_HEARTBEAT_SECONDS = 60.0  # far below the lease


class FootageWorker:
    def __init__(
        self,
        settings: WorkerSettings,
        *,
        gateway: Gateway | None = None,
        http: httpx.Client | None = None,
    ) -> None:
        self.settings = settings
        self.gateway = gateway or Gateway(
            settings.gateway_url,
            settings.worker_token.get_secret_value(),
            settings.request_timeout_seconds,
            settings.handoff_timeout_seconds,
        )
        self.http = http or httpx.Client()
        self.profiler = Profiler(
            None,
            scratch_dir=settings.scratch_dir,
            probe_interval_seconds=settings.probe_interval_seconds,
            media=False,
        )
        self.heartbeat_interval = 15.0

    # --- registration and liveness ---------------------------------------------------

    def capabilities(self) -> list[dict[str, Any]]:
        """Validated when this host can reach a provider's CDN; failed otherwise."""
        for url in PROBE_URLS:
            try:
                self.http.head(url, timeout=10.0, follow_redirects=False)
            except httpx.HTTPError:
                continue
            return [{"capability": CAPABILITY, "version": VERSION, "status": "validated"}]
        return [
            {
                "capability": CAPABILITY,
                "version": VERSION,
                "status": "failed",
                "reason_code": "footage.egress_blocked",
            }
        ]

    def register(self) -> None:
        reply = self.gateway.register(
            self.settings.max_concurrency, self.capabilities(), {"adapter": "footage"}
        )
        self.heartbeat_interval = float(reply["heartbeat_interval_seconds"])
        log.info("registered", extra={"fields": {"worker_id": str(reply["worker_id"])}})

    def _touch_health_file(self) -> None:
        if self.settings.health_file is not None:
            self.settings.health_file.touch()

    def _keep_alive(self, stop: threading.Event) -> None:
        self._touch_health_file()
        while not stop.wait(self.heartbeat_interval):
            self._touch_health_file()
            try:
                self.gateway.worker_heartbeat(self.profiler.telemetry(), self.capabilities())
            except (GatewayError, httpx.HTTPError) as exc:
                log.warning("worker heartbeat failed", extra={"fields": {"error": str(exc)[:120]}})

    def run_forever(self, stop: threading.Event) -> None:
        self.settings.scratch_dir.mkdir(parents=True, exist_ok=True)
        self.register()
        beat = threading.Thread(target=self._keep_alive, args=(stop,), daemon=True)
        beat.start()
        while not stop.is_set():
            try:
                claim = self.gateway.next_footage(self.settings.wake_wait_seconds)
            except (GatewayError, httpx.HTTPError) as exc:
                log.warning("claim failed", extra={"fields": {"error": type(exc).__name__}})
                stop.wait(2)
                continue
            if claim is not None:
                self.handle(claim)
        beat.join(timeout=2)

    # --- one request -----------------------------------------------------------------

    def handle(self, claim: dict[str, Any]) -> str:
        """Work through one claimed request. Returns the Gateway's state, or why it stopped."""
        request_id, generation = str(claim["request_id"]), int(claim["generation"])
        done = threading.Event()
        lease = threading.Thread(
            target=self._renew, args=(request_id, generation, done), daemon=True
        )
        lease.start()
        try:
            for item in claim["items"]:
                self._item(request_id, generation, item, claim["download_hosts"])
            state = self.gateway.complete_footage(request_id, generation)
        except GatewayError as exc:
            # A replaced claim is not ours to report on. Anything else lets the lease run out,
            # and the same hits are offered again.
            log.info("request abandoned", extra={"fields": {"code": exc.code}})
            return "stale" if exc.is_stale else "abandoned"
        except httpx.HTTPError as exc:
            log.warning("request abandoned", extra={"fields": {"error": type(exc).__name__}})
            return "abandoned"
        finally:
            done.set()
            lease.join(timeout=2)
        log.info("request closed", extra={"fields": {"state": state}})
        return state

    def _renew(self, request_id: str, generation: int, done: threading.Event) -> None:
        interval = min(self.heartbeat_interval, MAX_HEARTBEAT_SECONDS)
        while not done.wait(interval):
            try:
                self.gateway.footage_heartbeat(request_id, generation)
            except GatewayError as exc:
                if exc.is_stale:
                    return
                log.warning("lease not renewed", extra={"fields": {"code": exc.code}})
            except httpx.HTTPError as exc:
                log.warning("lease not renewed", extra={"fields": {"error": type(exc).__name__}})

    def _item(
        self,
        request_id: str,
        generation: int,
        item: dict[str, Any],
        hosts_by_provider: dict[str, list[str]],
    ) -> None:
        sent = 0
        code: str | None = None
        message: str | None = None
        for index, hit in enumerate(item["hits"]):
            if sent >= CANDIDATES_PER_ITEM:
                break
            try:
                data = fetch(
                    self.http,
                    hit["download_urls"],
                    hosts_by_provider.get(hit["provider"], ()),
                    int(item["max_bytes"]),
                )
            except DownloadError as exc:
                code, message = exc.code, str(exc)
                continue
            if data is None:
                continue
            try:
                result = self.gateway.upload_footage_file(
                    request_id, generation, item["id"], index, data
                )
            except GatewayError as exc:
                if exc.code in FULL:
                    break
                if exc.code in REFUSED:
                    continue
                raise
            if not result["duplicate"]:
                sent += 1
        self.gateway.report_footage_item(
            request_id, generation, item["id"], None if sent else code or NO_RESULT, message
        )
