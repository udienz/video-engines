"""HTTP surface of the Worker Gateway (protocol version 1).

Workers call these endpoints with their own bearer token. Each attempt call carries
the generation the worker was given at claim; a stale generation is rejected, so a
replaced or fenced worker cannot change anything.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Connection, Engine, text

from ve_orchestrator import artifacts
from ve_orchestrator.execution import attempts as core
from ve_orchestrator.execution.settings import ExecutionSettings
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
) -> StateResponse:
    with engine.begin() as conn:
        reports = ops.read_reports(conn, request.app.state.store, body.outputs)
        core.complete(
            conn, attempt_id, who.worker_id, body.generation, body.outputs, reports=reports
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
