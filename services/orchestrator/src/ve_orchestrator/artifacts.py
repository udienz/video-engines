"""The Artifact Storage Manager: artifact records and their promotion into the store.

An artifact becomes visible downstream only when it is ``PROMOTED``, and only this module
sets that state. Promotion takes three steps so that no database lock is held while bytes
are copied and an interruption at any point can be repeated or cleaned up:

1. record the artifact as ``PENDING`` with the declared size and SHA-256;
2. copy the bytes into the store while verifying them;
3. in a new transaction, check again that the caller may still publish, then promote.

``recover`` finishes or discards whatever stopped between those steps.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import SettingsConfigDict
from sqlalchemy import Connection, Engine, insert, select, text, update

from ve_artifacts import (
    DEFAULT_PROVIDER,
    ArtifactStore,
    FilesystemStore,
    IntegrityError,
    Measured,
    S3Config,
    S3Store,
    StagedMissingError,
    StorageError,
    StorageUnavailableError,
    TooLargeError,
    Upload,
    object_key,
)
from ve_orchestrator.errors import ConflictError, UnavailableError, UnprocessableError
from ve_orchestrator.execution import attempts as core
from ve_orchestrator.execution.states import ACTIVE_ATTEMPT_STATES
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.schema import artifact
from ve_shared.config import CommonSettings
from ve_shared.errors import VideoEnginesError
from ve_shared.health import DependencyCheck, DependencyCheckError

log = logging.getLogger(__name__)

REASON_ATTEMPT_ENDED = "artifact.attempt_ended"
REASON_UPLOAD_INTERRUPTED = "artifact.upload_interrupted"
SYSTEM = audit.Actor("system", "artifact-storage-manager")


class StorageSettings(CommonSettings):
    """``VE_STORAGE_*``: where the store is and the bounds of its housekeeping."""

    model_config = SettingsConfigDict(env_prefix="VE_STORAGE_", extra="ignore", frozen=True)

    backend: Literal["filesystem", "s3"] = "filesystem"
    dir: Path = Path("/var/lib/video-engines/artifacts")
    # The S3 backend (any S3-compatible server). The keys come from VE_SECRETS_DIR files
    # (ve_storage_s3_access_key, ve_storage_s3_secret_key) or the environment.
    s3_endpoint: str | None = None
    s3_bucket: str = "video-engines-artifacts"
    s3_region: str = "us-east-1"
    s3_access_key: SecretStr | None = None
    s3_secret_key: SecretStr | None = None
    s3_timeout_seconds: float = Field(default=30, gt=0)
    s3_spool_dir: Path | None = None
    s3_cache_dir: Path | None = None
    provider: str = Field(default=DEFAULT_PROVIDER, min_length=1, max_length=64)
    max_artifact_bytes: int = Field(default=50 * 1024**3, gt=0)
    maintenance_interval_seconds: float = Field(default=60, gt=0)
    maintenance_batch: int = Field(default=50, ge=1)
    # An unfinished promotion is left alone this long, so a slow copy is not cut off.
    pending_grace_seconds: float = Field(default=3600, ge=0)
    temporary_max_age_seconds: float = Field(default=3600, ge=0)

    @model_validator(mode="after")
    def _s3_needs_its_settings(self) -> StorageSettings:
        if self.backend == "s3" and not (
            self.s3_endpoint and self.s3_access_key and self.s3_secret_key
        ):
            raise ValueError(
                "VE_STORAGE_BACKEND=s3 needs VE_STORAGE_S3_ENDPOINT, VE_STORAGE_S3_ACCESS_KEY, "
                "and VE_STORAGE_S3_SECRET_KEY"
            )
        return self

    def store(self) -> FilesystemStore | S3Store:
        if self.backend == "s3":
            assert self.s3_endpoint and self.s3_access_key and self.s3_secret_key  # noqa: S101
            return S3Store(
                S3Config(
                    endpoint=self.s3_endpoint,
                    bucket=self.s3_bucket,
                    access_key=self.s3_access_key.get_secret_value(),
                    secret_key=self.s3_secret_key.get_secret_value(),
                    region=self.s3_region,
                    timeout_seconds=self.s3_timeout_seconds,
                    spool_dir=self.s3_spool_dir,
                    cache_dir=self.s3_cache_dir,
                )
            )
        return FilesystemStore(self.dir)


# A probe younger than this is shared by any readiness request that arrives while it runs. An
# older one is treated as hung. A probe takes a fraction of a second, so two requests (the
# container health check and a person with curl) overlap now and then; failing the second one
# at once gave a false 503 (engines#273).
SHARE_PROBE_SECONDS = 2.0


def storage_check(store: ArtifactStore) -> DependencyCheck:
    """Readiness: both areas are the real store and writable.

    A hung network share blocks the thread that touches it, so at most one probe runs at a
    time. A request that arrives while a recent probe runs waits for that probe's answer; while
    a probe is stuck for longer, every later request reports the store unavailable at once.
    """
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="storage-check")
    running: list[tuple[Future[None], float]] = []

    async def run() -> None:
        if running and not running[0][0].done():
            if time.monotonic() - running[0][1] > SHARE_PROBE_SECONDS:
                raise DependencyCheckError(StorageUnavailableError.code)
        else:
            future = pool.submit(store.check, writable=("staging", "objects"))
            running[:] = [(future, time.monotonic())]
        try:
            # shield: one caller timing out must not cancel the probe the others wait for
            await asyncio.shield(asyncio.wrap_future(running[0][0]))
        except StorageError as exc:
            raise DependencyCheckError(exc.code) from None

    return DependencyCheck("storage", run)


def api_error(exc: StorageError) -> VideoEnginesError:
    """The same stable code, with the HTTP status that tells the caller whether to retry."""
    if isinstance(exc, StorageUnavailableError):
        return UnavailableError("Artifact storage is not available", code=exc.code)
    status = 413 if isinstance(exc, TooLargeError) else None
    return UnprocessableError(exc.message, code=exc.code, http_status=status)


@dataclass(frozen=True)
class Record:
    id: UUID
    object_key: str
    state: str
    expected: Measured


# --- state changes ---------------------------------------------------------------------------


def _set_promoted(conn: Connection, record_id: UUID, *, actor: audit.Actor, now: datetime) -> None:
    changed = conn.execute(
        update(artifact)
        .where(artifact.c.id == record_id, artifact.c.state == "PENDING")
        .values(state="PROMOTED", promoted_at=now)
    ).rowcount
    if changed:
        audit.record(
            conn,
            actor=actor,
            action="artifact.promoted",
            entity_type="artifact",
            entity_id=record_id,
            before={"state": "PENDING"},
            after={"state": "PROMOTED"},
        )
        return
    state = conn.execute(select(artifact.c.state).where(artifact.c.id == record_id)).scalar_one()
    if state != "PROMOTED":
        raise ConflictError(
            "The artifact was discarded", code="artifact.conflict", details={"state": state}
        )


def invalidate(conn: Connection, record_id: UUID, *, actor: audit.Actor, reason_code: str) -> bool:
    """Give up on an unfinished artifact. A promoted artifact is never touched."""
    changed = conn.execute(
        update(artifact)
        .where(artifact.c.id == record_id, artifact.c.state == "PENDING")
        .values(state="INVALID")
    ).rowcount
    if changed:
        audit.record(
            conn,
            actor=actor,
            action="artifact.invalidated",
            entity_type="artifact",
            entity_id=record_id,
            before={"state": "PENDING"},
            after={"state": "INVALID"},
            reason_code=reason_code,
        )
    return bool(changed)


def _insert_pending(
    conn: Connection, provider: str, expected: Measured, values: Mapping[str, Any]
) -> Record:
    record_id = uuid.uuid4()
    key = object_key(record_id)
    conn.execute(
        insert(artifact).values(
            id=record_id,
            state="PENDING",
            storage_provider=provider,
            object_key=key,
            size_bytes=expected.size_bytes,
            sha256=expected.sha256,
            **values,
        )
    )
    return Record(record_id, key, "PENDING", expected)


def _check_size(expected: Measured, settings: StorageSettings) -> None:
    if expected.size_bytes > settings.max_artifact_bytes:
        raise UnprocessableError(
            "The artifact is larger than the configured limit",
            code=TooLargeError.code,
            details={"limit_bytes": settings.max_artifact_bytes},
        )


# --- worker outputs ------------------------------------------------------------------------


@dataclass(frozen=True)
class OutputClaim:
    """What a worker says about an output it staged. Nothing here is trusted until verified."""

    slot: str
    artifact_type: str
    expected: Measured
    media_type: str | None = None
    provenance: Mapping[str, Any] | None = None


def _reserve_output(
    conn: Connection,
    attempt_id: UUID,
    worker_id: UUID,
    generation: int,
    output: OutputClaim,
    settings: StorageSettings,
) -> Record:
    attempt, task = core.load_attempt(conn, attempt_id)
    core.require_current(
        attempt,
        task,
        worker_id=worker_id,
        generation=generation,
        operation="artifact",
        states=("RUNNING",),
    )
    slots = {s["name"]: s for s in core.task_spec(conn, task).get("outputs", [])}
    slot = slots.get(output.slot)
    if slot is None or slot["artifact_type"] != output.artifact_type:
        raise UnprocessableError(
            f"Output {output.slot!r} is not declared with type {output.artifact_type!r}",
            code="artifact.not_declared",
            details={"slot": output.slot},
        )
    _check_size(output.expected, settings)
    existing = conn.execute(
        select(artifact).where(
            artifact.c.produced_by_attempt_id == attempt_id,
            artifact.c.output_slot == output.slot,
            artifact.c.state != "INVALID",
        )
    ).one_or_none()
    if existing is not None:
        if Measured(existing.size_bytes, existing.sha256) != output.expected:
            raise ConflictError(
                "That output slot already holds a different artifact",
                code="artifact.conflict",
                details={"slot": output.slot},
            )
        return Record(existing.id, existing.object_key, existing.state, output.expected)
    record = _insert_pending(
        conn,
        settings.provider,
        output.expected,
        {
            "artifact_type": output.artifact_type,
            "media_type": output.media_type,
            "produced_by_attempt_id": attempt_id,
            "output_slot": output.slot,
            "provenance": dict(output.provenance or {}),
        },
    )
    audit.record(
        conn,
        actor=core.worker_actor(worker_id),
        action="artifact.handed_off",
        entity_type="artifact",
        entity_id=record.id,
        after={"state": "PENDING", "slot": output.slot, "attempt_id": str(attempt_id)},
    )
    return record


def hand_off_output(
    engine: Engine,
    store: ArtifactStore,
    settings: StorageSettings,
    *,
    attempt_id: UUID,
    worker_id: UUID,
    generation: int,
    output: OutputClaim,
) -> UUID:
    """Verify and promote a staged output. Repeating the same call returns the same artifact."""
    actor = core.worker_actor(worker_id)
    with engine.begin() as conn:
        record = _reserve_output(conn, attempt_id, worker_id, generation, output, settings)
    if record.state == "PROMOTED":
        return record.id
    try:
        store.promote(str(attempt_id), output.slot, record.object_key, record.expected)
    except StorageUnavailableError as exc:
        raise api_error(exc) from None  # stays PENDING: the same call can be repeated
    except StorageError as exc:
        with engine.begin() as conn:
            invalidate(conn, record.id, actor=actor, reason_code=exc.code)
        raise api_error(exc) from None
    try:
        with engine.begin() as conn:
            attempt, task = core.load_attempt(conn, attempt_id)
            core.require_current(
                attempt,
                task,
                worker_id=worker_id,
                generation=generation,
                operation="artifact",
                states=("RUNNING",),
            )
            _set_promoted(conn, record.id, actor=actor, now=utcnow())
    except ConflictError as exc:
        # The execution was fenced while the bytes were copied: nothing is published.
        _discard(engine, store, record, actor=SYSTEM, reason_code=exc.code)
        raise
    return record.id


def require_own_outputs(conn: Connection, attempt_id: UUID, outputs: Mapping[str, UUID]) -> None:
    """A result may only name artifacts this attempt handed off, each in its own slot."""
    for slot, artifact_id in outputs.items():
        found = conn.execute(
            select(artifact.c.id).where(
                artifact.c.id == artifact_id,
                artifact.c.produced_by_attempt_id == attempt_id,
                artifact.c.output_slot == slot,
            )
        ).first()
        if found is None:
            raise UnprocessableError(
                f"Output {slot!r} was not handed off by this attempt",
                code="result.artifact_invalid",
                details={"slot": slot},
            )


# --- assets registered by a submitter --------------------------------------------------------


@dataclass(frozen=True)
class Asset:
    artifact_id: UUID
    artifact_type: str
    sha256: str
    size_bytes: int
    created: bool


def find_asset(conn: Connection, provider: str, sha256: str, artifact_type: str) -> Asset | None:
    """A promoted asset with this content and type that no task produced."""
    row = conn.execute(
        select(artifact.c.id, artifact.c.size_bytes)
        .where(
            artifact.c.storage_provider == provider,
            artifact.c.sha256 == sha256,
            artifact.c.artifact_type == artifact_type,
            artifact.c.state == "PROMOTED",
            artifact.c.produced_by_attempt_id.is_(None),
        )
        .order_by(artifact.c.created_at, artifact.c.id)
        .limit(1)
    ).one_or_none()
    if row is None:
        return None
    return Asset(row.id, artifact_type, sha256, row.size_bytes, created=False)


def register_asset(
    engine: Engine,
    settings: StorageSettings,
    upload: Upload,
    measured: Measured,
    *,
    artifact_type: str,
    media_type: str | None,
    actor: audit.Actor,
) -> Asset:
    """Publish a sealed upload as a promoted artifact. The same content and type is one asset."""
    lock = {"k": f"asset:{measured.sha256}:{artifact_type}"}
    try:
        # One connection holds the lock across both transactions, until the asset is promoted:
        # a concurrent upload of the same content then finds it instead of registering a twin.
        with engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(hashtextextended(:k, 0))"), lock)
            conn.commit()
            try:
                with conn.begin():
                    existing = find_asset(conn, settings.provider, measured.sha256, artifact_type)
                    if existing is not None:
                        return existing
                    record = _insert_pending(
                        conn,
                        settings.provider,
                        measured,
                        {
                            "artifact_type": artifact_type,
                            "media_type": media_type,
                            "provenance": {"registered_by": actor.id},
                        },
                    )
                    audit.record(
                        conn,
                        actor=actor,
                        action="artifact.registered",
                        entity_type="artifact",
                        entity_id=record.id,
                        after={"state": "PENDING", "sha256": measured.sha256},
                    )
                try:
                    upload.commit(record.object_key)
                except StorageError as exc:
                    raise api_error(exc) from None  # recovery discards the unfinished record
                with conn.begin():
                    _set_promoted(conn, record.id, actor=actor, now=utcnow())
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), lock)
                conn.commit()
        return Asset(record.id, artifact_type, measured.sha256, measured.size_bytes, created=True)
    finally:
        upload.abort()  # a no-op once committed


# --- recovery --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Recovery:
    promoted: int = 0
    invalidated: int = 0
    staging_removed: int = 0
    temporaries_removed: int = 0


def _discard(
    engine: Engine,
    store: ArtifactStore,
    record: Record,
    *,
    actor: audit.Actor,
    reason_code: str,
) -> bool:
    """Invalidate an unfinished artifact, then remove its bytes. They were never published."""
    with engine.begin() as conn:
        discarded = invalidate(conn, record.id, actor=actor, reason_code=reason_code)
    if discarded:
        try:
            store.delete(record.object_key)
        except StorageError as exc:
            log.warning("could not remove", extra={"fields": {"code": exc.code}})
    return discarded


def recover(
    engine: Engine,
    store: ArtifactStore,
    settings: StorageSettings,
    *,
    now: datetime | None = None,
) -> Recovery:
    """One bounded maintenance pass. Safe to run from several instances at once.

    - An interrupted upload whose bytes arrived intact is promoted; otherwise discarded.
    - An unfinished output of an ended attempt is discarded: its task will not use it.
    - Staging of ended attempts and abandoned temporary files are removed.

    Nothing promoted is ever deleted, and staging that no database row explains is left alone.
    """
    now = now or utcnow()
    promoted = invalidated = staging_removed = 0
    before = now - timedelta(seconds=settings.pending_grace_seconds)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT a.id, a.object_key, a.sha256, a.size_bytes, a.produced_by_attempt_id "
                "FROM artifact a LEFT JOIN task_attempt t ON t.id = a.produced_by_attempt_id "
                "WHERE a.state = 'PENDING' AND a.storage_provider = :provider "
                "AND a.created_at <= :before "
                "AND (a.produced_by_attempt_id IS NULL OR t.state <> ALL(:active)) "
                "ORDER BY a.created_at LIMIT :limit"
            ),
            {
                "provider": settings.provider,
                "before": before,
                "active": list(ACTIVE_ATTEMPT_STATES),
                "limit": settings.maintenance_batch,
            },
        ).all()
    for row in rows:
        record = Record(row.id, row.object_key, "PENDING", Measured(row.size_bytes, row.sha256))
        if row.produced_by_attempt_id is None:
            try:
                store.verify(record.object_key, record.expected)
            except (StagedMissingError, IntegrityError):
                reason = REASON_UPLOAD_INTERRUPTED
            else:
                with engine.begin() as conn:
                    _set_promoted(conn, record.id, actor=SYSTEM, now=now)
                promoted += 1
                continue
        else:
            reason = REASON_ATTEMPT_ENDED
        invalidated += _discard(engine, store, record, actor=SYSTEM, reason_code=reason)

    staged = store.staged_attempts()
    if staged:
        with engine.connect() as conn:
            ended = conn.execute(
                text(
                    "SELECT id FROM task_attempt WHERE id = ANY(CAST(:ids AS uuid[])) "
                    "AND state <> ALL(:active) ORDER BY id LIMIT :limit"
                ),
                {
                    "ids": staged,
                    "active": list(ACTIVE_ATTEMPT_STATES),
                    "limit": settings.maintenance_batch,
                },
            ).scalars()
            for attempt_id in ended.all():
                store.discard_staging(str(attempt_id))
                staging_removed += 1
    temporaries = store.remove_stale_temporaries(settings.temporary_max_age_seconds)
    return Recovery(promoted, invalidated, staging_removed, temporaries)
