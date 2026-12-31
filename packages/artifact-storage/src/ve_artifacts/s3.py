"""The S3 adapter: one bucket with a ``staging/`` and an ``objects/`` prefix.

It speaks the S3 API (path-style addressing, Signature Version 4) to any compatible server, for
example RustFS (decision: docs/decisions/mvp-storage-evolution-and-retention.md). Standard
library only, like the rest of this package, so a worker can use it.

The rules of the filesystem adapter hold here too:

- Each prefix holds a marker object written by ``python -m ve_artifacts init``. A missing marker
  (wrong bucket, wrong server, bucket recreated empty) makes the store report itself unavailable.
- Staging is written by workers, so the control plane never trusts it. ``promote`` reads the staged
  bytes into a local spool file while hashing them, compares with the declared size and SHA-256,
  and publishes the spooled bytes. What is verified is what gets published.
- Uploads are received into a local spool file first, hashed on the way in, and sent with one PUT
  on commit. A single PUT is limited to 5 GiB by the S3 API, so a larger object is refused with
  ``artifact.too_large`` until multipart upload is added.
- ``readable_path`` downloads a promoted object into a cache directory and returns that file.
  Objects never change after promotion, so a cached file of the right size is reused.

Errors map to the stable codes of the store interface: a refused or unreachable server is
``storage.unavailable``; a missing key is ``artifact.staged_missing``. No message holds an endpoint,
a key, or a credential.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import http.client
import os
import re
import tempfile
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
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
WRITE_CHECK = ".ve-write-check"
CHUNK = 1024 * 1024
MAX_SINGLE_PUT = 5 * 1024**3
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SLOT = re.compile(r"[a-z][a-z0-9_-]{0,62}")


@dataclass(frozen=True)
class S3Config:
    endpoint: str  # for example http://store.internal:9000
    bucket: str
    access_key: str
    secret_key: str
    region: str = "us-east-1"
    timeout_seconds: float = 30.0
    spool_dir: Path | None = (
        None  # local scratch for uploads; the system temporary directory if unset
    )
    cache_dir: Path | None = None  # for ``readable_path``; ``<spool>/ve-s3-cache`` if unset


def _sign(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


def _quote(value: str) -> str:
    return urllib.parse.quote(value, safe="/-_.~")


class _Response:
    """One HTTP response; the connection is closed with it."""

    def __init__(self, connection: http.client.HTTPConnection, response: http.client.HTTPResponse):
        self._connection = connection
        self._response = response
        self.status = response.status
        self.headers = response.headers

    def read(self, size: int = -1) -> bytes:
        try:
            return self._response.read(size)
        except (OSError, http.client.HTTPException):
            raise StorageUnavailableError("the object store dropped the connection") from None

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class _Client:
    """Signed requests against one endpoint and bucket."""

    def __init__(self, config: S3Config) -> None:
        parsed = urllib.parse.urlsplit(config.endpoint)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("the S3 endpoint must be an http or https URL")
        self._config = config
        self._https = parsed.scheme == "https"
        self._host = parsed.hostname
        self._port = parsed.port or (443 if self._https else 80)
        self._host_header = parsed.netloc

    def request(
        self,
        method: str,
        key: str = "",
        *,
        query: dict[str, str] | None = None,
        body: BinaryIO | bytes | None = None,
        length: int = 0,
        payload_sha256: str = EMPTY_SHA256,
    ) -> _Response:
        cfg = self._config
        path = f"/{cfg.bucket}" + (f"/{_quote(key)}" if key else "")
        canonical_query = "&".join(
            f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(v, safe='-_.~')}"
            for k, v in sorted((query or {}).items())
        )
        now = datetime.now(UTC)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        day = amz_date[:8]
        headers = {
            "host": self._host_header,
            "x-amz-content-sha256": payload_sha256,
            "x-amz-date": amz_date,
        }
        signed = ";".join(sorted(headers))
        canonical = "\n".join(
            [
                method,
                path,
                canonical_query,
                "".join(f"{name}:{headers[name]}\n" for name in sorted(headers)),
                signed,
                payload_sha256,
            ]
        )
        scope = f"{day}/{cfg.region}/s3/aws4_request"
        to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()]
        )
        signing_key = _sign(
            _sign(_sign(_sign(("AWS4" + cfg.secret_key).encode(), day), cfg.region), "s3"),
            "aws4_request",
        )
        signature = hmac.new(signing_key, to_sign.encode(), hashlib.sha256).hexdigest()
        headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={cfg.access_key}/{scope}, "
            f"SignedHeaders={signed}, Signature={signature}"
        )
        if method in ("PUT", "POST"):
            headers["content-length"] = str(length)
        target = path + (f"?{canonical_query}" if canonical_query else "")
        factory = http.client.HTTPSConnection if self._https else http.client.HTTPConnection
        connection = factory(self._host, self._port, timeout=cfg.timeout_seconds)
        try:
            connection.request(method, target, body=body, headers=headers)
            return _Response(connection, connection.getresponse())
        except (OSError, http.client.HTTPException):
            connection.close()
            raise StorageUnavailableError("the object store is not reachable") from None

    def expect(self, response: _Response, *, missing_ok: bool = False) -> _Response:
        """Return ``response`` if it succeeded; map the others to the store's errors."""
        if response.status < 300:
            return response
        response.read()
        response.close()
        if response.status == 404 and missing_ok:
            return response
        if response.status in (404,):
            raise StagedMissingError("the object is not in the store")
        raise StorageUnavailableError(f"the object store refused the request ({response.status})")


def _digest_copy(
    source: _Response | BinaryIO, sink: BinaryIO | None, limit: int | None = None
) -> Measured:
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


class _Spool:
    """A local file that receives an upload, hashing and bounding it on the way in."""

    def __init__(self, directory: Path, max_bytes: int) -> None:
        self._max_bytes = max_bytes
        self._digest = hashlib.sha256()
        self.size = 0
        try:
            fd, name = tempfile.mkstemp(dir=directory, prefix=".spool-")
        except OSError as exc:
            raise StorageUnavailableError(f"spool I/O failed: {type(exc).__name__}") from None
        self.path = Path(name)
        self._file: BinaryIO | None = os.fdopen(fd, "wb")

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > min(self._max_bytes, MAX_SINGLE_PUT):
            self.abort()
            raise TooLargeError(f"the object is larger than {self._max_bytes} bytes")
        self._digest.update(chunk)
        assert self._file is not None  # noqa: S101
        try:
            self._file.write(chunk)
        except OSError as exc:
            self.abort()
            raise StorageUnavailableError(f"spool I/O failed: {type(exc).__name__}") from None

    def seal(self) -> Measured:
        if self._file is not None:
            try:
                self._file.flush()
                os.fsync(self._file.fileno())
            except OSError as exc:
                self.abort()
                raise StorageUnavailableError(f"spool I/O failed: {type(exc).__name__}") from None
            self._file.close()
            self._file = None
        return Measured(self.size, self._digest.hexdigest())

    def abort(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
        self.path.unlink(missing_ok=True)


class S3Upload:
    """An object received for the control plane; published under its key on commit."""

    def __init__(self, store: S3Store, max_bytes: int) -> None:
        self._store = store
        self._spool = _Spool(store.spool_dir, max_bytes)
        self._measured: Measured | None = None

    def write(self, chunk: bytes) -> None:
        self._spool.write(chunk)

    def seal(self) -> Measured:
        self._measured = self._spool.seal()
        return self._measured

    def commit(self, key: str) -> None:
        if self._measured is None:
            raise StorageUnavailableError("commit before seal")
        self._store.object_path(key)  # validates the key
        try:
            self._store.put_file(key, self._spool.path, self._measured)
        finally:
            self._spool.abort()

    def abort(self) -> None:
        self._spool.abort()


class S3StagedUpload:
    """A staged output received from a remote worker; visible only after commit."""

    def __init__(self, store: S3Store, key: str, max_bytes: int) -> None:
        self._store = store
        self._key = key
        self._spool = _Spool(store.spool_dir, max_bytes)
        self._measured: Measured | None = None

    def write(self, chunk: bytes) -> None:
        self._spool.write(chunk)

    def seal(self) -> Measured:
        self._measured = self._spool.seal()
        return self._measured

    def commit(self) -> None:
        if self._measured is None:
            raise StorageUnavailableError("commit before seal")
        try:
            self._store.put_file(self._key, self._spool.path, self._measured)
        finally:
            self._spool.abort()

    def abort(self) -> None:
        self._spool.abort()


class S3Store:
    def __init__(self, config: S3Config) -> None:
        self.config = config
        self._client = _Client(config)
        self.spool_dir = config.spool_dir or Path(tempfile.gettempdir())
        self.cache_dir = config.cache_dir or self.spool_dir / "ve-s3-cache"

    # --- layout ------------------------------------------------------------------

    def initialize(self) -> None:
        """Create the bucket if it is missing and write the two markers. Run once."""
        with self._client.expect(self._client.request("HEAD"), missing_ok=True) as head:
            exists = head.status < 300
        if not exists:
            self._client.expect(self._client.request("PUT", length=0)).close()
        for area in AREAS:
            self._put_bytes(f"{area}/{MARKER}", b"")

    def object_path(self, key: str) -> str:
        """The key of a promoted object, after checking that it is one."""
        area, _, name = key.partition("/")
        if area != OBJECTS or not _UUID.fullmatch(name):
            raise UnsafeObjectError("not an object key of this store")
        return key

    def _staged_key(self, attempt_id: str, slot: str) -> str:
        if not _UUID.fullmatch(attempt_id):
            raise UnsafeObjectError("not an attempt ID")
        if not _SLOT.fullmatch(slot):
            raise UnsafeObjectError("not a slot name")
        return f"{STAGING}/{attempt_id}/{slot}"

    def check(self, *, writable: Sequence[str] = ()) -> None:
        for area in AREAS:
            with self._client.expect(
                self._client.request("HEAD", f"{area}/{MARKER}"), missing_ok=True
            ) as head:
                if head.status == 404:
                    raise StorageUnavailableError(f"the {area} area has no store marker")
        for area in writable:
            # One fixed key per area, overwritten each time. A delete is the slow call on some
            # servers (about 1 s on RustFS), and readiness runs on every probe.
            self._put_bytes(f"{area}/{WRITE_CHECK}", b"ok")

    # --- primitives --------------------------------------------------------------

    def _put_bytes(self, key: str, data: bytes) -> None:
        response = self._client.request(
            "PUT", key, body=data, length=len(data), payload_sha256=hashlib.sha256(data).hexdigest()
        )
        self._client.expect(response).close()

    def put_file(self, key: str, path: Path, measured: Measured) -> None:
        """One PUT of a local file whose size and SHA-256 are known."""
        if measured.size_bytes > MAX_SINGLE_PUT:
            raise TooLargeError("the object is larger than one S3 PUT allows")
        try:
            with path.open("rb") as reading:
                response = self._client.request(
                    "PUT",
                    key,
                    body=reading,
                    length=measured.size_bytes,
                    payload_sha256=measured.sha256,
                )
                self._client.expect(response).close()
        except OSError as exc:
            raise StorageUnavailableError(f"spool I/O failed: {type(exc).__name__}") from None

    def _get(self, key: str) -> _Response:
        return self._client.expect(self._client.request("GET", key))

    def _list(self, prefix: str, *, delimiter: str | None = None) -> Iterator[tuple[str, bool]]:
        """Keys (False) and common prefixes (True) under ``prefix``, following continuation."""
        token: str | None = None
        while True:
            query = {"list-type": "2", "prefix": prefix}
            if delimiter:
                query["delimiter"] = delimiter
            if token:
                query["continuation-token"] = token
            with self._client.expect(self._client.request("GET", query=query)) as response:
                body = response.read()
            try:
                root = ET.fromstring(body)  # noqa: S314 - our own server
            except ET.ParseError:
                raise StorageUnavailableError(
                    "the object store sent an unreadable listing"
                ) from None
            ns = {"s": root.tag.partition("}")[0].strip("{")}
            q = "s:" if ns["s"] else ""
            for element in root.findall(f"{q}Contents/{q}Key", ns if ns["s"] else {}):
                yield element.text or "", False
            for element in root.findall(f"{q}CommonPrefixes/{q}Prefix", ns if ns["s"] else {}):
                yield element.text or "", True
            truncated = root.find(f"{q}IsTruncated", ns if ns["s"] else {})
            if truncated is None or (truncated.text or "").lower() != "true":
                return
            next_token = root.find(f"{q}NextContinuationToken", ns if ns["s"] else {})
            token = next_token.text if next_token is not None else None
            if not token:
                return

    # --- workers -----------------------------------------------------------------

    def stage(self, attempt_id: str, slot: str, source: Path) -> Measured:
        key = self._staged_key(attempt_id, slot)
        try:
            with source.open("rb") as reading:
                measured = _digest_copy(reading, None)
        except OSError as exc:
            raise StorageUnavailableError(f"I/O failed: {type(exc).__name__}") from None
        self.put_file(key, source, measured)
        return measured

    def fetch(self, key: str, destination: Path, expected: Measured) -> None:
        self.object_path(key)
        try:
            with self._get(key) as response, destination.open("wb") as writing:
                measured = _digest_copy(response, writing, expected.size_bytes)
        except OSError as exc:
            raise StorageUnavailableError(f"I/O failed: {type(exc).__name__}") from None
        except IntegrityError:
            destination.unlink(missing_ok=True)
            raise
        if measured != expected:
            destination.unlink(missing_ok=True)
            raise IntegrityError("the staged input does not match its record")

    # --- control plane -----------------------------------------------------------

    def promote(self, attempt_id: str, slot: str, key: str, expected: Measured) -> None:
        staged = self._staged_key(attempt_id, slot)
        self.object_path(key)
        if self._already_published(key, expected):
            return
        spool = _Spool(self.spool_dir, expected.size_bytes)
        try:
            try:
                with self._get(staged) as response:
                    while chunk := response.read(CHUNK):
                        spool.write(chunk)
            except StagedMissingError:
                # A concurrent call may have published it and cleared staging in between.
                if self._already_published(key, expected):
                    return
                raise
            except TooLargeError:
                raise IntegrityError("the staged output is larger than declared") from None
            measured = spool.seal()
            if measured != expected:
                raise IntegrityError("the staged output does not match the declared size and hash")
            self.put_file(key, spool.path, measured)
        finally:
            spool.abort()

    def stage_upload(self, attempt_id: str, slot: str, max_bytes: int) -> S3StagedUpload:
        key = self._staged_key(attempt_id, slot)
        self.check(writable=(STAGING,))
        return S3StagedUpload(self, key, max_bytes)

    def _already_published(self, key: str, expected: Measured) -> bool:
        try:
            self.verify(key, expected)
        except (StagedMissingError, IntegrityError):
            return False
        return True

    def upload(self, max_bytes: int) -> S3Upload:
        self.check()
        return S3Upload(self, max_bytes)

    def verify(self, key: str, expected: Measured) -> None:
        self.object_path(key)
        with self._get(key) as response:
            length = response.headers.get("Content-Length")
            if length is not None and length.isdigit() and int(length) != expected.size_bytes:
                raise IntegrityError("the object has another size than its record")
            try:
                measured = _digest_copy(response, None, expected.size_bytes)
            except IntegrityError:
                raise IntegrityError("the object has another size than its record") from None
        if measured != expected:
            raise IntegrityError("the object does not match its record")

    def readable_path(self, key: str) -> Path:
        self.object_path(key)
        name = key.partition("/")[2]
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageUnavailableError(f"cache I/O failed: {type(exc).__name__}") from None
        target = self.cache_dir / name
        with self._client.expect(self._client.request("HEAD", key)) as head:
            size = int(head.headers.get("Content-Length", "-1"))
        with contextlib.suppress(OSError):
            if target.is_file() and target.stat().st_size == size:
                os.utime(target)
                return target
        partial = self.cache_dir / f".{name}.{uuid.uuid4().hex}.part"
        try:
            with self._get(key) as response, partial.open("wb") as writing:
                _digest_copy(response, writing)
            os.replace(partial, target)
        except OSError as exc:
            raise StorageUnavailableError(f"cache I/O failed: {type(exc).__name__}") from None
        finally:
            partial.unlink(missing_ok=True)
        return target

    def delete(self, key: str) -> None:
        self.object_path(key)
        self._client.expect(self._client.request("DELETE", key), missing_ok=True).close()
        (self.cache_dir / key.partition("/")[2]).unlink(missing_ok=True)

    def discard_staging(self, attempt_id: str) -> None:
        if not _UUID.fullmatch(attempt_id):
            raise UnsafeObjectError("not an attempt ID")
        for name, _ in list(self._list(f"{STAGING}/{attempt_id}/")):
            self._client.expect(self._client.request("DELETE", name), missing_ok=True).close()

    def staged_attempts(self) -> list[str]:
        attempts = set()
        for prefix, is_prefix in self._list(f"{STAGING}/", delimiter="/"):
            if is_prefix:
                name = prefix.removeprefix(f"{STAGING}/").rstrip("/")
                if _UUID.fullmatch(name):
                    attempts.add(name)
        return sorted(attempts)

    def remove_stale_temporaries(self, older_than_seconds: float) -> int:
        """Remove abandoned spool files and old cache files from the local scratch directories."""
        oldest = time.time() - older_than_seconds
        removed = 0
        candidates = list(self.spool_dir.glob(".spool-*"))
        if self.cache_dir.is_dir():
            candidates += [p for p in self.cache_dir.iterdir() if p.is_file()]
        for path in candidates:
            try:
                if path.stat().st_mtime < oldest:
                    path.unlink()
                    removed += 1
            except FileNotFoundError:
                continue
        return removed
