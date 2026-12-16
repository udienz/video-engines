"""HTTP surface of the Worker Gateway (protocol version 1).

Workers call these endpoints with their own bearer token. Each attempt call carries
the generation the worker was given at claim; a stale generation is rejected, so a
replaced or fenced worker cannot change anything.
"""

from __future__ import annotations

import asyncio
import time
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import Connection, Engine, text
from starlette.requests import ClientDisconnect

from ve_artifacts import StorageError
from ve_orchestrator import artifacts
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.execution import attempts as core
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.metrics import TRANSFER_BYTES, TRANSFER_FAILURES, TRANSFER_SECONDS
from ve_shared.errors import VideoEnginesError
from ve_worker_gateway import attempts as ops
from ve_worker_gateway import workers
from ve_worker_gateway.auth import CurrentWorker
from ve_worker_gateway.schemas import (
    ArtifactHandoff,
    ArtifactResponse,
    ClaimResponse,
    CompleteRequest,
    FailRequest,
    Generation,
    HeartbeatResponse,
    ProgressRequest,
    RegisterRequest,
    RegisterResponse,
    StagedObject,
    StartResponse,
    StateResponse,
    WorkerHeartbeat,
)

router = APIRouter(prefix="/v1")


def _engine(request: Request) -> Engine:
    engine: Engine = request.app.state.engine
    return engine


def _settings(request: Request) -> ExecutionSettings:
    view = getattr(request.app.state, "execution_view", None)
    if view is not None:
        current: ExecutionSettings = view.get(request.app.state.engine)
        return current
    settings: ExecutionSettings = request.app.state.execution
    return settings


EngineDep = Annotated[Engine, Depends(_engine)]
SettingsDep = Annotated[ExecutionSettings, Depends(_settings)]
GenerationHeader = Annotated[int, Header(alias="X-VE-Generation", ge=1)]
SlotName = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]


@router.post("/workers/register")
def register_worker(
    body: RegisterRequest, who: CurrentWorker, engine: EngineDep, cfg: SettingsDep
) -> RegisterResponse:
    with engine.begin() as conn:
        workers.register(conn, who, body)
    return RegisterResponse(
        worker_id=who.worker_id,
        node=who.node_name,
        heartbeat_interval_seconds=cfg.heartbeat_interval_seconds,
        lease_seconds=cfg.lease_seconds,
    )


@router.post("/workers/heartbeat", status_code=204)
def worker_heartbeat(body: WorkerHeartbeat, who: CurrentWorker, engine: EngineDep) -> None:
    with engine.begin() as conn:
        workers.heartbeat(conn, who, body)


@router.get("/assignments/next", response_model=None)
async def next_assignment(
    who: CurrentWorker,
    engine: EngineDep,
    cfg: SettingsDep,
    wait: Annotated[float, Query(ge=0)] = 25,
) -> Any:
    """Long-poll for the next attempt placed on this worker. 204 when none came in time.

    The pull counterpart of the dispatch agent's wake-up (see the remote render worker
    architecture): a worker the control plane cannot reach asks for its work instead.
    """
    deadline = time.monotonic() + min(wait, cfg.assignment_wait_max_seconds)
    while True:
        message = await asyncio.to_thread(_next, engine, who)
        if message is not None:
            return message
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return Response(status_code=204)
        await asyncio.sleep(min(cfg.assignment_poll_seconds, remaining))


def _next(engine: Engine, who: Any) -> dict[str, Any] | None:
    with engine.begin() as conn:
        return ops.next_assignment(conn, who)


@router.post("/attempts/{attempt_id}/claim")
def claim(
    attempt_id: UUID, who: CurrentWorker, engine: EngineDep, cfg: SettingsDep
) -> ClaimResponse:
    with engine.begin() as conn:
        result, inputs = ops.claim(conn, who, attempt_id, cfg)
    return ClaimResponse(
        task_id=result.task_id,
        attempt_id=result.attempt_id,
        generation=result.generation,
        timeout_seconds=result.timeout_seconds,
        lease_expires_at=result.lease_expires_at,
        heartbeat_interval_seconds=cfg.heartbeat_interval_seconds,
        spec=result.spec,
        inputs=inputs,
    )


@router.post("/attempts/{attempt_id}/start")
def start(
    attempt_id: UUID, body: Generation, who: CurrentWorker, engine: EngineDep, cfg: SettingsDep
) -> StartResponse:
    with engine.begin() as conn:
        deadline = core.start(conn, attempt_id, who.worker_id, body.generation, cfg)
    return StartResponse(deadline_at=deadline)


@router.post("/attempts/{attempt_id}/heartbeat")
def attempt_heartbeat(
    attempt_id: UUID, body: Generation, who: CurrentWorker, engine: EngineDep, cfg: SettingsDep
) -> HeartbeatResponse:
    with engine.begin() as conn:
        result = core.heartbeat(conn, attempt_id, who.worker_id, body.generation, cfg)
    return HeartbeatResponse(
        lease_expires_at=result.lease_expires_at,
        cancel_requested=result.cancel_requested,
        cancel_grace_seconds=result.cancel_grace_seconds,
    )


@router.post("/attempts/{attempt_id}/progress", status_code=204)
def progress(
    attempt_id: UUID, body: ProgressRequest, who: CurrentWorker, engine: EngineDep
) -> None:
    with engine.begin() as conn:
        core.report_progress(
            conn,
            attempt_id,
            who.worker_id,
            body.generation,
            phase=body.phase,
            percent=body.percent,
        )


@router.get("/attempts/{attempt_id}/inputs/{name}")
def download_input(
    attempt_id: UUID,
    name: SlotName,
    generation: GenerationHeader,
    who: CurrentWorker,
    request: Request,
    engine: EngineDep,
) -> FileResponse:
    """Stream one declared input of a task this worker holds. The worker verifies the hash."""
    with engine.begin() as conn:
        item = ops.input_of(conn, who, attempt_id, generation, name)
    try:
        path = request.app.state.store.readable_path(item.object_key)
    except StorageError as exc:
        TRANSFER_FAILURES.labels("download", exc.code).inc()
        raise artifacts.api_error(exc) from None
    TRANSFER_BYTES.labels("download").inc(item.size_bytes or 0)
    return FileResponse(
        path,
        media_type="application/octet-stream",
        headers={"X-VE-SHA256": item.sha256, "Cache-Control": "no-store"},
    )


@router.put("/attempts/{attempt_id}/staged/{slot}")
async def upload_staged(
    attempt_id: UUID,
    slot: SlotName,
    generation: GenerationHeader,
    who: CurrentWorker,
    request: Request,
    engine: EngineDep,
    sha256: Annotated[str, Header(alias="X-VE-SHA256", pattern=r"^[0-9a-f]{64}$")],
) -> StagedObject:
    """Receive one output into the attempt's staging area, and count what it cost."""
    started = time.monotonic()
    try:
        received = await _receive_staged(attempt_id, slot, generation, who, request, engine, sha256)
    except ClientDisconnect:
        TRANSFER_FAILURES.labels("upload", "client.disconnected").inc()
        raise
    except VideoEnginesError as exc:
        TRANSFER_FAILURES.labels("upload", exc.code).inc()
        raise
    TRANSFER_SECONDS.labels("upload").observe(time.monotonic() - started)
    TRANSFER_BYTES.labels("upload").inc(received.size_bytes)
    return received


async def _receive_staged(
    attempt_id: UUID,
    slot: str,
    generation: int,
    who: Any,
    request: Request,
    engine: Engine,
    sha256: str,
) -> StagedObject:
    """Receive one output into the attempt's staging area, verified against the declared hash.

    Nothing is visible under the slot until the whole body arrived and matched. The handoff
    call that follows promotes it exactly as for a worker that staged it directly.
    """
    await asyncio.to_thread(_check_slot, engine, who, attempt_id, generation, slot)
    storage = request.app.state.storage
    try:
        upload = request.app.state.store.stage_upload(
            str(attempt_id), slot, storage.max_artifact_bytes
        )
    except StorageError as exc:
        raise artifacts.api_error(exc) from None
    try:
        async for chunk in request.stream():
            await asyncio.to_thread(upload.write, chunk)
        measured = await asyncio.to_thread(upload.seal)
        if measured.sha256 != sha256:
            raise UnprocessableError(
                "The received bytes do not match the declared hash",
                code="artifact.integrity_mismatch",
            )
        # The slot was checked before the first byte; a fence that arrived meanwhile must
        # still win, so the generation is checked again before the slot becomes visible.
        await asyncio.to_thread(_check_slot, engine, who, attempt_id, generation, slot)
        await asyncio.to_thread(upload.commit)
    except StorageError as exc:
        raise artifacts.api_error(exc) from None
    finally:
        await asyncio.to_thread(upload.abort)  # a no-op after commit
    return StagedObject(slot=slot, size_bytes=measured.size_bytes, sha256=measured.sha256)


def _check_slot(engine: Engine, who: Any, attempt_id: UUID, generation: int, slot: str) -> None:
    with engine.begin() as conn:
        ops.output_slot(conn, who, attempt_id, generation, slot)


@router.post("/attempts/{attempt_id}/artifacts")
def hand_off_artifact(
    attempt_id: UUID, body: ArtifactHandoff, who: CurrentWorker, request: Request, engine: EngineDep
) -> ArtifactResponse:
    artifact_id = ops.hand_off_artifact(
        engine, request.app.state.store, request.app.state.storage, who, attempt_id, body
    )
    return ArtifactResponse(artifact_id=artifact_id, state="PROMOTED")


@router.post("/attempts/{attempt_id}/complete")
def complete(
    attempt_id: UUID,
    body: CompleteRequest,
    who: CurrentWorker,
    request: Request,
    engine: EngineDep,
    cfg: SettingsDep,
) -> StateResponse:
    with engine.begin() as conn:
        reports = ops.read_reports(conn, request.app.state.store, body.outputs)
        core.complete(
            conn,
            attempt_id,
            who.worker_id,
            body.generation,
            body.outputs,
            reports=reports,
            settings=cfg,
        )
        # After the fencing checks, in the same transaction: a refusal here changes nothing.
        artifacts.require_own_outputs(conn, attempt_id, body.outputs)
        return StateResponse(task_state=_task_state(conn, attempt_id))


@router.post("/attempts/{attempt_id}/fail")
def fail(
    attempt_id: UUID, body: FailRequest, who: CurrentWorker, engine: EngineDep, cfg: SettingsDep
) -> StateResponse:
    with engine.begin() as conn:
        state = core.fail(
            conn,
            attempt_id,
            who.worker_id,
            body.generation,
            cfg,
            failure_class=body.failure_class,
            reason_code=body.reason_code,
            detail=body.detail,
        )
    return StateResponse(task_state=state.value)


@router.post("/attempts/{attempt_id}/cancelled")
def cancelled(
    attempt_id: UUID, body: Generation, who: CurrentWorker, engine: EngineDep
) -> StateResponse:
    with engine.begin() as conn:
        state = core.confirm_cancelled(conn, attempt_id, who.worker_id, body.generation)
    return StateResponse(task_state=state.value)


def _task_state(conn: Connection, attempt_id: UUID) -> str:
    return str(
        conn.execute(
            text(
                "SELECT t.state FROM task_instance t JOIN task_attempt a ON a.task_id = t.id "
                "WHERE a.id = :a"
            ),
            {"a": attempt_id},
        ).scalar_one()
    )
