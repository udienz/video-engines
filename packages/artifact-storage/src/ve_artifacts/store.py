"""The storage interface, its errors, and the keys artifacts are stored under.

A store has two areas. **Staging** holds the outputs of one attempt until the control plane
promotes them; workers write there. **Objects** holds promoted artifacts; only the control
plane writes there. Keys are relative to the store, never host paths.

Workers with the store mounted use ``stage``, ``fetch``, and ``check``. The control plane uses the
rest, including ``stage_upload``, which receives the same staged output from a remote worker.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

DEFAULT_PROVIDER = "primary"  # the logical name of the store, not of a product or protocol


class StorageError(Exception):
    """A storage operation failed. ``code`` is stable; the message never holds a host path."""

    code = "storage.error"

    def __init__(self, message: str = "") -> None:
        super().__init__(message or self.code)
        self.message = message or self.code


class StorageUnavailableError(StorageError):
    """The store cannot be reached or is not the store (for example, the mount is missing)."""

    code = "storage.unavailable"


class StagedMissingError(StorageError):
    """Nothing was staged under that attempt and slot, or the object is gone."""

    code = "artifact.staged_missing"


class IntegrityError(StorageError):
    """The bytes do not match the declared size and SHA-256."""

    code = "artifact.integrity_mismatch"


class TooLargeError(StorageError):
    code = "artifact.too_large"


class UnsafeObjectError(StorageError):
    """A key or a staged entry that the store refuses to follow (link, device, bad name)."""

    code = "artifact.unsafe_object"


@dataclass(frozen=True)
class Measured:
    size_bytes: int
    sha256: str


def object_key(artifact_id: object) -> str:
    return f"objects/{artifact_id}"


class Upload(Protocol):
    """One object being received. Call ``seal`` then ``commit``, or ``abort``."""

    def write(self, chunk: bytes) -> None: ...

    def seal(self) -> Measured:
        """Make the received bytes durable and say what they are."""

    def commit(self, key: str) -> None:
        """Publish the sealed bytes under ``key`` in one atomic step."""

    def abort(self) -> None: ...


class StagedUpload(Protocol):
    """One staged output being received for an attempt and slot (remote workers).

    ``write`` raises ``TooLargeError`` past the limit and discards what it had. ``commit``
    makes the slot visible in one atomic step; until then nothing is staged under that name.
    """

    def write(self, chunk: bytes) -> None: ...

    def seal(self) -> Measured:
        """Make the received bytes durable and say what they are."""

    def commit(self) -> None: ...

    def abort(self) -> None: ...


class ArtifactStore(Protocol):
    def check(self, *, writable: Sequence[str]) -> None:
        """Raise ``StorageUnavailableError`` unless both areas are the real store."""

    # --- workers -----------------------------------------------------------------

    def stage(self, attempt_id: str, slot: str, source: Path) -> Measured:
        """Copy a local file into the attempt's staging area."""

    def fetch(self, key: str, destination: Path, expected: Measured) -> None:
        """Copy a promoted object to local scratch and verify it."""

    # --- control plane -----------------------------------------------------------

    def promote(self, attempt_id: str, slot: str, key: str, expected: Measured) -> None:
        """Publish a staged output under ``key`` after verifying it. Safe to repeat."""

    def stage_upload(self, attempt_id: str, slot: str, max_bytes: int) -> StagedUpload:
        """Receive an output from a worker that has no access to the store's disk."""

    def upload(self, max_bytes: int) -> Upload: ...

    def verify(self, key: str, expected: Measured) -> None: ...

    def readable_path(self, key: str) -> Path:
        """A promoted object as a local file, for the control plane to serve to the owner."""

    def delete(self, key: str) -> None: ...

    def discard_staging(self, attempt_id: str) -> None: ...

    def staged_attempts(self) -> list[str]: ...

    def remove_stale_temporaries(self, older_than_seconds: float) -> int: ...
