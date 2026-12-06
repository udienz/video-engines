"""The interface between the run loop and the code that does the work."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from ve_artifacts import Measured


class WorkerStore(Protocol):
    """What a worker needs from artifact storage: read its inputs, stage its outputs.

    ``FilesystemStore`` does it on a mounted directory; ``RemoteArtifactStore`` does it through
    the Worker Gateway, for a worker that has no access to the store's disk.
    """

    def stage(self, attempt_id: str, slot: str, source: Path) -> Measured: ...

    def fetch(self, key: str, destination: Path, expected: Measured) -> None: ...


class TaskCancelledError(Exception):
    """Raised at a safe point when the Orchestrator asked the task to stop."""


class FencedError(Exception):
    """Raised at a safe point when this execution was replaced. Stop and report nothing."""


class TaskFailureError(Exception):
    """The adapter failed on purpose. ``failure_class`` is transient, fatal, or unknown."""

    def __init__(
        self,
        reason_code: str,
        message: str = "",
        *,
        failure_class: str = "unknown",
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message or reason_code)
        self.reason_code = reason_code
        self.failure_class = failure_class
        self.detail = detail


@dataclass(frozen=True)
class OutputObject:
    """An output the adapter wrote to local scratch. The run loop stages and hands it off."""

    artifact_type: str
    path: Path
    media_type: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)


@dataclass
class TaskContext:
    """What an adapter gets for one claimed attempt."""

    task_id: str
    attempt_id: str
    generation: int
    spec: dict[str, Any]
    inputs: list[dict[str, Any]]
    scratch: Path  # local directory of this attempt, removed when the attempt ends
    _store: WorkerStore
    _progress: Callable[[str, float | None], None]
    _cancel: threading.Event
    _fenced: threading.Event

    @property
    def parameters(self) -> dict[str, Any]:
        params: dict[str, Any] = self.spec.get("parameters") or {}
        return params

    def stage_input(self, name: str) -> Path:
        """Copy a declared input from the store into scratch and verify it."""
        for item in self.inputs:
            if item["name"] == name:
                destination = self.scratch / f"input-{name}"
                expected = Measured(item["size_bytes"], item["sha256"])
                self._store.fetch(item["object_key"], destination, expected)
                return destination
        raise TaskFailureError("task.input_missing", failure_class="fatal", detail={"slot": name})

    def progress(self, phase: str, percent: float | None = None) -> None:
        """Report a phase, and a percentage only when it is trustworthy."""
        self.check()
        self._progress(phase, percent)

    def check(self) -> None:
        """Call at safe points: raises when the task was cancelled or this execution was fenced."""
        if self._fenced.is_set():
            raise FencedError
        if self._cancel.is_set():
            raise TaskCancelledError

    def check_fenced(self) -> None:
        """Raises only when fenced: a result that is ready may still be reported after a cancel."""
        if self._fenced.is_set():
            raise FencedError

    def sleep(self, seconds: float) -> None:
        """Sleep, waking early when the task is cancelled or fenced."""
        if not self._fenced.is_set():
            self._cancel.wait(seconds)
        self.check()


class Adapter(Protocol):
    def runtime(self) -> dict[str, Any]:
        """Versions and attributes reported at registration."""

    def capabilities(self) -> list[dict[str, Any]]:
        """Capability reports: ``capability``, ``status``, optional ``version`` and ``details``."""

    def telemetry(self) -> dict[str, Any]:
        """Resource telemetry sent with every worker heartbeat."""

    def execute(self, ctx: TaskContext) -> dict[str, OutputObject]:
        """Do the work. Returns one output per declared output slot."""
