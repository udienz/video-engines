"""The filesystem adapter: a directory with ``staging/`` and ``objects/``.

The directory may be a local volume or a mounted network share; nothing here depends on
which. Each area holds a marker file written by ``python -m ve_artifacts init``. A missing
marker means the mount is absent, and the store reports itself unavailable instead of
writing to whatever local directory is left behind.

Staging is writable by workers, so the control plane treats it as untrusted: it never
follows a link there, reads only regular files, and copies the bytes into ``objects/``
while hashing them. What is verified is what gets published, and a worker keeps no handle
on the published file.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import re
import shutil
import stat
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from ve_artifacts.store import (
    IntegrityError,
    Measured,
    StagedMissingError,
    StorageUnavailableError,
    TooLargeError,
    UnsafeObjectError,
)

STAGING = "staging"
OBJECTS = "objects"
AREAS = (STAGING, OBJECTS)
MARKER = ".ve-store"
TEMPORARY_PREFIX = ".tmp-"
CHUNK = 1024 * 1024

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SLOT = re.compile(r"[a-z][a-z0-9_-]{0,62}")


@contextmanager
def _reachable() -> Iterator[None]:
    """Turn an operating system failure into ``storage.unavailable`` without its path."""
    try:
        yield
    except OSError as exc:
        raise StorageUnavailableError(f"storage I/O failed: {type(exc).__name__}") from None


def _fsync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _copy(source: BinaryIO, sink: BinaryIO | None, limit: int | None = None) -> Measured:
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(CHUNK):
        size += len(chunk)
        if limit is not None and size > limit:
            raise IntegrityError("the object is larger than declared")
        digest.update(chunk)
        if sink is not None:
            sink.write(chunk)
    return Measured(size, digest.hexdigest())


class FilesystemUpload:
    def __init__(self, store: FilesystemStore, max_bytes: int) -> None:
        self._store = store
        self._max_bytes = max_bytes
        self._digest = hashlib.sha256()
        self._size = 0
        with _reachable():
            fd, name = tempfile.mkstemp(dir=store.root / OBJECTS, prefix=TEMPORARY_PREFIX)
        self._path = Path(name)
        self._file = os.fdopen(fd, "wb")

    def write(self, chunk: bytes) -> None:
        self._size += len(chunk)
        if self._size > self._max_bytes:
            self.abort()
            raise TooLargeError(f"the object is larger than {self._max_bytes} bytes")
        self._digest.update(chunk)
        with _reachable():
            self._file.write(chunk)

    def seal(self) -> Measured:
        with _reachable():
            self._file.flush()
            os.fsync(self._file.fileno())
            self._file.close()
        return Measured(self._size, self._digest.hexdigest())

    def commit(self, key: str) -> None:
        target = self._store.object_path(key)
        with _reachable():
            os.chmod(self._path, 0o444)
            os.replace(self._path, target)
            _fsync_directory(target.parent)

    def abort(self) -> None:
        self._file.close()
        self._path.unlink(missing_ok=True)


class FilesystemStagedUpload:
    """A staged output received over the network: temporary name first, then one rename.

    Staging is writable by workers that mount the store, so nothing here follows a link: the
    attempt directory is opened by descriptor with ``O_NOFOLLOW`` and every name below it is
    created, renamed, and removed relative to that descriptor.
    """

    def __init__(self, staging: Path, attempt_id: str, name: str, max_bytes: int) -> None:
        self._name = name
        self._max_bytes = max_bytes
        self._digest = hashlib.sha256()
        self._size = 0
        self._partial = f".{name}.{os.urandom(8).hex()}.part"
        self._dir_fd = self._open_attempt_directory(staging, attempt_id)
        try:
            with _reachable():
                fd = os.open(
                    self._partial,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=self._dir_fd,
                )
        except BaseException:
            os.close(self._dir_fd)
            raise
        self._file = os.fdopen(fd, "wb")
        self._closed = False

    @staticmethod
    def _open_attempt_directory(staging: Path, attempt_id: str) -> int:
        with _reachable():
            root = os.open(staging, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with contextlib.suppress(FileExistsError):
                os.mkdir(attempt_id, 0o755, dir_fd=root)
            try:
                return os.open(
                    attempt_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root
                )
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise UnsafeObjectError("the attempt directory is not a directory") from None
                raise StorageUnavailableError(f"storage I/O failed: {type(exc).__name__}") from None
        except OSError as exc:
            raise StorageUnavailableError(f"storage I/O failed: {type(exc).__name__}") from None
        finally:
            os.close(root)

    def write(self, chunk: bytes) -> None:
        self._size += len(chunk)
        if self._size > self._max_bytes:
            self.abort()
            raise TooLargeError(f"the object is larger than {self._max_bytes} bytes")
        self._digest.update(chunk)
        with _reachable():
            self._file.write(chunk)

    def seal(self) -> Measured:
        with _reachable():
            self._file.flush()
            os.fsync(self._file.fileno())
            self._file.close()
        return Measured(self._size, self._digest.hexdigest())

    def commit(self) -> None:
        try:
            with _reachable():
                # A rename replaces a link at the destination instead of following it.
                os.replace(
                    self._partial, self._name, src_dir_fd=self._dir_fd, dst_dir_fd=self._dir_fd
                )
                os.fsync(self._dir_fd)
        finally:
            self._release()

    def abort(self) -> None:
        if self._closed:
            return
        self._file.close()
        with contextlib.suppress(OSError):
            os.unlink(self._partial, dir_fd=self._dir_fd)
        self._release()

    def _release(self) -> None:
        if not self._closed:
            self._closed = True
            os.close(self._dir_fd)


class FilesystemStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    # --- layout ------------------------------------------------------------------

    def initialize(self) -> None:
        """Create the two areas and their markers. Run once on the real store."""
        with _reachable():
            for area in AREAS:
                (self.root / area).mkdir(parents=True, exist_ok=True)
                (self.root / area / MARKER).touch(exist_ok=True)

    def object_path(self, key: str) -> Path:
        area, _, name = key.partition("/")
        if area != OBJECTS or not _UUID.fullmatch(name):
            raise UnsafeObjectError("not an object key of this store")
        return self.root / OBJECTS / name

    def _attempt_dir(self, attempt_id: str) -> Path:
        if not _UUID.fullmatch(attempt_id):
            raise UnsafeObjectError("not an attempt ID")
        return self.root / STAGING / attempt_id

    @staticmethod
    def _slot_name(slot: str) -> str:
        if not _SLOT.fullmatch(slot):
            raise UnsafeObjectError("not a slot name")
        return slot

    def check(self, *, writable: Sequence[str] = ()) -> None:
        with _reachable():
            for area in AREAS:
                if not (self.root / area / MARKER).is_file():
                    raise StorageUnavailableError(f"the {area} area has no store marker")
            for area in writable:
                with tempfile.NamedTemporaryFile(
                    dir=self.root / area, prefix=".ve-write-check-"
                ) as probe:
                    probe.write(b"ok")
                    probe.flush()
                    os.fsync(probe.fileno())

    # --- workers -----------------------------------------------------------------

    def stage(self, attempt_id: str, slot: str, source: Path) -> Measured:
        directory = self._attempt_dir(attempt_id)
        name = self._slot_name(slot)
        self.check()
        with source.open("rb") as reading, _reachable():
            directory.mkdir(exist_ok=True)
            partial = directory / f".{name}.part"
            with partial.open("wb") as writing:
                measured = _copy(reading, writing)
                writing.flush()
                os.fsync(writing.fileno())
            os.replace(partial, directory / name)
            _fsync_directory(directory)
        return measured

    def fetch(self, key: str, destination: Path, expected: Measured) -> None:
        path = self.object_path(key)
        self.check()
        try:
            reading = path.open("rb")
        except FileNotFoundError:
            raise StagedMissingError("the object is not in the store") from None
        except OSError as exc:
            raise StorageUnavailableError(f"storage I/O failed: {type(exc).__name__}") from None
        with reading, destination.open("wb") as writing, _reachable():
            measured = _copy(reading, writing, expected.size_bytes)
        if measured != expected:
            destination.unlink(missing_ok=True)
            raise IntegrityError("the staged input does not match its record")

    # --- control plane -----------------------------------------------------------

    def _open_staged(self, attempt_id: str, slot: str) -> BinaryIO:
        """Open a staged file without following any link below the staging area."""
        self._attempt_dir(attempt_id)
        name = self._slot_name(slot)
        directories: list[int] = []
        try:
            directories.append(os.open(self.root / STAGING, os.O_RDONLY | os.O_DIRECTORY))
            directories.append(
                os.open(
                    attempt_id,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=directories[0],
                )
            )
            # O_NONBLOCK: opening a pipe someone planted here must not hang the caller.
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directories[1])
        except FileNotFoundError:
            raise StagedMissingError("nothing is staged for that slot") from None
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENXIO):
                raise UnsafeObjectError("the staged entry is not a regular file") from None
            raise StorageUnavailableError(f"storage I/O failed: {type(exc).__name__}") from None
        finally:
            for directory in directories:
                os.close(directory)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise UnsafeObjectError("the staged entry is not a regular file")
        return os.fdopen(fd, "rb")

    def promote(self, attempt_id: str, slot: str, key: str, expected: Measured) -> None:
        self.check()
        if self._already_published(key, expected):
            return
        try:
            reading = self._open_staged(attempt_id, slot)
        except StagedMissingError:
            # A concurrent call may have published it and cleared staging in between.
            if self._already_published(key, expected):
                return
            raise
        upload = FilesystemUpload(self, expected.size_bytes)
        try:
            with reading, _reachable():
                while chunk := reading.read(CHUNK):
                    upload.write(chunk)
            if upload.seal() != expected:
                raise IntegrityError("the staged output does not match the declared size and hash")
            upload.commit(key)
        except TooLargeError:
            raise IntegrityError("the staged output is larger than declared") from None
        finally:
            upload.abort()  # a no-op after commit: the temporary name is gone

    def stage_upload(self, attempt_id: str, slot: str, max_bytes: int) -> FilesystemStagedUpload:
        self._attempt_dir(attempt_id)  # validates the ID
        name = self._slot_name(slot)
        self.check(writable=(STAGING,))
        return FilesystemStagedUpload(self.root / STAGING, attempt_id, name, max_bytes)

    def _already_published(self, key: str, expected: Measured) -> bool:
        try:
            self.verify(key, expected)
        except (StagedMissingError, IntegrityError):
            return False
        return True

    def upload(self, max_bytes: int) -> FilesystemUpload:
        self.check()
        return FilesystemUpload(self, max_bytes)

    def verify(self, key: str, expected: Measured) -> None:
        path = self.object_path(key)
        self.check()
        try:
            with path.open("rb") as reading:
                if os.fstat(reading.fileno()).st_size != expected.size_bytes:
                    raise IntegrityError("the object has another size than its record")
                measured = _copy(reading, None, expected.size_bytes)
        except FileNotFoundError:
            raise StagedMissingError("the object is not in the store") from None
        except OSError as exc:
            raise StorageUnavailableError(f"storage I/O failed: {type(exc).__name__}") from None
        if measured != expected:
            raise IntegrityError("the object does not match its record")

    def readable_path(self, key: str) -> Path:
        path = self.object_path(key)
        self.check()
        with _reachable():
            try:
                mode = path.lstat().st_mode
            except FileNotFoundError:
                raise StagedMissingError("the object is not in the store") from None
        if not stat.S_ISREG(mode):
            raise UnsafeObjectError("the object is not a regular file")
        return path

    def delete(self, key: str) -> None:
        path = self.object_path(key)
        self.check()
        with _reachable():
            path.unlink(missing_ok=True)

    def discard_staging(self, attempt_id: str) -> None:
        directory = self._attempt_dir(attempt_id)
        with _reachable():
            if directory.is_symlink():
                directory.unlink(missing_ok=True)
            elif directory.is_dir():
                shutil.rmtree(directory)  # does not follow links inside the tree

    def staged_attempts(self) -> list[str]:
        self.check()
        with _reachable(), os.scandir(self.root / STAGING) as entries:
            return sorted(e.name for e in entries if _UUID.fullmatch(e.name))

    def remove_stale_temporaries(self, older_than_seconds: float) -> int:
        self.check()
        oldest = time.time() - older_than_seconds
        removed = 0
        with _reachable():
            for path in (self.root / OBJECTS).glob(f"{TEMPORARY_PREFIX}*"):
                try:
                    if path.stat().st_mtime < oldest:
                        path.unlink()
                        removed += 1
                except FileNotFoundError:
                    continue  # its writer just committed or aborted it
        return removed
