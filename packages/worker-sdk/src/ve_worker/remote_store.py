"""Artifact storage through the Worker Gateway, for a worker that cannot reach the store's disk.

Inputs are downloaded and outputs uploaded over HTTPS, each bound to the attempt and generation
the worker holds. The bytes are verified on arrival; an interrupted or corrupt transfer is
retried from the start, a bounded number of times. The Gateway promotes what was staged, as it
does for a worker with the store mounted: this class never decides what becomes durable.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import httpx

from ve_artifacts import IntegrityError, Measured, StagedMissingError, StorageUnavailableError
from ve_worker.client import TRANSFER_CHUNK, Gateway, GatewayError

log = logging.getLogger("ve_worker")
T = TypeVar("T")


@dataclass(frozen=True)
class _Binding:
    attempt_id: str
    generation: int
    name: str


def measure(path: Path) -> Measured:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as reading:
        while chunk := reading.read(TRANSFER_CHUNK):
            size += len(chunk)
            digest.update(chunk)
    return Measured(size, digest.hexdigest())


def _retryable(exc: Exception) -> bool:
    if isinstance(exc, GatewayError):
        return exc.status >= 500 or exc.code == "storage.unavailable"
    return isinstance(exc, httpx.HTTPError | IntegrityError | OSError)


class RemoteArtifactStore:
    """Implements ``stage`` and ``fetch`` of a worker's store over the Gateway."""

    def __init__(
        self,
        gateway: Gateway,
        *,
        retries: int = 3,
        backoff_seconds: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._gateway = gateway
        self._attempts = retries + 1
        self._backoff = backoff_seconds
        self._sleep = sleep
        self._inputs: dict[str, _Binding] = {}  # object key -> where to download it
        self._generations: dict[str, int] = {}

    def bind(self, attempt_id: str, generation: int, inputs: Sequence[Mapping[str, Any]]) -> None:
        """Tell the store which attempt, generation, and inputs a claim gave this worker."""
        self._generations[attempt_id] = generation
        for item in inputs:
            self._inputs[item["object_key"]] = _Binding(attempt_id, generation, item["name"])

    def unbind(self, attempt_id: str) -> None:
        self._generations.pop(attempt_id, None)
        for key in [k for k, b in self._inputs.items() if b.attempt_id == attempt_id]:
            del self._inputs[key]

    def check(self, *, writable: Sequence[str] = ()) -> None:
        """Nothing local to check: the Gateway reports its own storage readiness."""

    def stage(self, attempt_id: str, slot: str, source: Path) -> Measured:
        generation = self._generations.get(attempt_id)
        if generation is None:
            raise StagedMissingError("this attempt is not bound to the store")
        measured = measure(source)

        def send() -> Measured:
            sent = self._gateway.upload_staged(
                attempt_id, generation, slot, source, measured.size_bytes, measured.sha256
            )
            if (sent["size_bytes"], sent["sha256"]) != (measured.size_bytes, measured.sha256):
                raise IntegrityError("the Gateway received other bytes than were sent")
            return measured

        return self._retrying("upload", send)

    def fetch(self, key: str, destination: Path, expected: Measured) -> None:
        binding = self._inputs.get(key)
        if binding is None:
            raise StagedMissingError("that object is not an input of the bound attempt")

        def receive() -> None:
            self._gateway.download_input(
                binding.attempt_id, binding.generation, binding.name, destination
            )
            if measure(destination) != expected:
                destination.unlink(missing_ok=True)
                raise IntegrityError("the downloaded input does not match its record")

        self._retrying("download", receive)

    def _retrying(self, what: str, action: Callable[[], T]) -> T:
        """Run a whole-file transfer, retrying a transient failure from the start."""
        for attempt in range(1, self._attempts + 1):
            try:
                return action()
            except (GatewayError, httpx.HTTPError, IntegrityError, OSError) as exc:
                if isinstance(exc, GatewayError) and exc.is_stale:
                    raise
                if not _retryable(exc):
                    raise
                if attempt == self._attempts:
                    if isinstance(exc, IntegrityError):
                        raise
                    code = exc.code if isinstance(exc, GatewayError) else type(exc).__name__
                    raise StorageUnavailableError(f"{what} failed after retries: {code}") from None
                log.warning(
                    "transfer retry",
                    extra={
                        "fields": {"what": what, "attempt": attempt, "error": type(exc).__name__}
                    },
                )
                self._sleep(self._backoff * attempt)
        raise AssertionError("unreachable")  # pragma: no cover
