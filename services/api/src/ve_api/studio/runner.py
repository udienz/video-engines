"""The runner protocol: claim a task, keep the lease, fetch files, upload assets, finish.

Only a token with scope ``runner`` may call these routes. Every call after the claim names the
attempt and its generation; a stale one is 409 ``attempt.stale`` (see ``queue``).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from ve_api.asset_store import store_asset
from ve_api.studio import (
    animation,
    costs,
    handoff,
    ingest,
    materialize,
    preflight,
    production,
    queue,
    recovery,
    scenes,
    workflow,
)
from ve_api.studio import (
    skills as studio_skills,
)
from ve_api.studio.credentials import CurrentStudioRunner
from ve_api.visual_assets import looks
from ve_api.visual_assets.router_client import RouterError
from ve_contracts.models import StudioCompleteV1
from ve_orchestrator import app_settings
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import NotFoundError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/studio/runner", tags=["studio-runner"])

Kind = Literal["discover", "develop", "revise", "package", "translate", "scene_visual"]
ALL_KINDS = ["discover", "develop", "revise", "package", "translate", "scene_visual"]
MAX_WAIT_SECONDS = 30
POLL_SECONDS = 1.0


class HeartbeatBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation: Annotated[int, Field(ge=1)]


class HeartbeatView(BaseModel):
    lease_expires_at: datetime
    cancel_requested: bool


class FailBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation: Annotated[int, Field(ge=1)]
    failure_class: Literal["retryable", "input", "fatal"]
    reason_code: Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[a-z0-9._:-]+$")]
    detail: Annotated[str, Field(max_length=2000)] | None = None
    # The text of the documents a refused result held, so the repair run starts from them.
    files: dict[str, str] | None = Field(default=None, max_length=60)

    @field_validator("files")
    @classmethod
    def _small(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is not None and sum(len(v) for v in value.values()) > recovery.REPAIR_FILES_LIMIT:
            raise ValueError("too much text")
        return value


def _claim_view(conn: Any, claimed: queue.Claim, vault: Any) -> dict[str, Any]:
    files = materialize.build_manifest(conn, claimed.task_id)
    view: dict[str, Any] = {
        "attempt_id": str(claimed.attempt_id),
        "task_id": str(claimed.task_id),
        "kind": claimed.kind,
        "generation": claimed.generation,
        "lease_expires_at": claimed.lease_expires_at.isoformat(),
        "timeout_seconds": claimed.timeout_seconds,
        "input": materialize.without_repair_files(claimed.input),
        "materialize": [
            {"path": f.path, "sha256": f.sha256, "size": f.size, "kind": f.kind} for f in files
        ],
    }
    if claimed.video_id:
        view["video_id"] = claimed.video_id
    # What the attempt may still spend, and what each engine has cost so far. The runner uses it
    # only when its engine choice is automatic; a manual choice always wins.
    view["budget"] = costs.budget(conn, utcnow())
    # The dashboard's production settings, the image key included for a picture task. Only this
    # answer carries them: they are not stored with the task and not audited.
    from ve_api import chat_routes

    settings = production.for_claim(conn, vault, claimed.kind)
    if claimed.kind != "package" and (routes := chat_routes.configured(conn, vault)):
        settings = {**(settings or {}), "chat": routes}
    if settings is not None:
        if claimed.kind == "package" and animation.profile_for_style(
            claimed.input.get("visual_style", "")
        ):
            settings["renderer"] = animation.PROFILE["renderer"]
        view["production"] = settings
    return view


@router.post("/claim", response_model=None)
def claim(
    request: Request,
    caller: CurrentStudioRunner,
    kinds: Annotated[list[Kind] | None, Query()] = None,
    wait: Annotated[int, Query(ge=0, le=MAX_WAIT_SECONDS)] = 0,
) -> Response | dict[str, Any]:
    """Claim the next task. Long-polls for up to ``wait`` seconds; 204 when there is none."""
    chosen: list[str] = list(kinds) if kinds else list(ALL_KINDS)
    deadline = time.monotonic() + wait
    with request.app.state.engine.begin() as conn:
        queue.mark_runner_seen(conn, utcnow())
    while True:
        with request.app.state.engine.begin() as conn:
            claimed = queue.claim(conn, caller.name, chosen, utcnow())
            if claimed is not None:
                view = _claim_view(conn, claimed, request.app.state.vault)
                if claimed.kind == "develop" and "existing_slugs" in view["input"]:
                    # Listed when the request was made; Videos made since then are taken too.
                    listed = view["input"]["existing_slugs"]
                    view["input"] = {
                        **view["input"],
                        "existing_slugs": sorted({*listed, *ingest.existing_slugs(conn)}),
                    }
                return view
        if time.monotonic() >= deadline:
            return Response(status_code=204)
        time.sleep(POLL_SECONDS)


@router.post("/attempts/{attempt_id}/heartbeat")
def heartbeat(
    request: Request, attempt_id: UUID, body: HeartbeatBody, caller: CurrentStudioRunner
) -> HeartbeatView:
    with request.app.state.engine.begin() as conn:
        queue.mark_runner_seen(conn, utcnow())
        lease, cancelled = queue.heartbeat(conn, attempt_id, body.generation, utcnow())
    return HeartbeatView(lease_expires_at=lease, cancel_requested=cancelled)


class PhotoLookBody(HeartbeatBody):
    """``wanted``: what the photo must show, the search terms of its scene."""

    wanted: list[Annotated[str, Field(max_length=80)]] = Field(default=[], max_length=10)
    kind: Literal["photo", "ai", "library"] = "photo"
    # "ai": asked about words and malformed parts. "library": the same, once for the life of an
    # illustration that an earlier Video made; the answer is kept by its hash.


class PhotoLookView(BaseModel):
    """``checked`` is false when no picture reader answered; then nothing is known of the photo."""

    checked: bool
    problem: str | None = None


@router.post("/attempts/{attempt_id}/photo-looks/{sha256}")
def look_at_photo(
    request: Request,
    attempt_id: UUID,
    sha256: str,
    body: PhotoLookBody,
    caller: CurrentStudioRunner,
) -> PhotoLookView:
    """Look at one photo of the claim: for text somebody else put on it, and for its object.

    The session chose it by its source text. An unreachable picture reader refuses nothing.
    """
    state = request.app.state
    with state.engine.begin() as conn:
        attempt = queue.current_attempt(conn, attempt_id, body.generation)
        files = materialize.build_manifest(conn, attempt.task_id)
    match = next((f for f in files if f.sha256 == sha256 and f.object_key), None)
    if match is None:
        raise NotFoundError("No such file in this claim", code="studio.file_not_found")
    picture = state.store.readable_path(match.object_key).read_bytes()
    try:
        if body.kind == "library":
            return PhotoLookView(checked=True, problem=_library_problem(state, sha256, picture))
        problem = (
            looks.ai_picture_problem(state, picture)
            if body.kind == "ai"
            else looks.photo_problem(state, picture, body.wanted)
        )
        return PhotoLookView(checked=True, problem=problem)
    except (RouterError, OSError, ValueError) as exc:
        log.warning("photo not looked at: %s", getattr(exc, "code", type(exc).__name__))
        return PhotoLookView(checked=False)


def _library_problem(state: Any, sha256: str, picture: bytes) -> str | None:
    """The problem of a library illustration: asked once, then read from what was kept.

    A refused illustration is quarantined, so no later Video is offered it. Raises ``RouterError``
    when nobody can look; nothing is kept then and the picture is used as before.
    """
    with state.engine.begin() as conn:
        kept = conn.execute(
            text("SELECT problem FROM illustration_look WHERE sha256 = :s"), {"s": sha256}
        ).first()
    if kept is not None:
        return str(kept.problem) if kept.problem else None
    problem = looks.ai_picture_problem(state, picture)
    with state.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO illustration_look (sha256, problem) VALUES (:s, :p) "
                "ON CONFLICT DO NOTHING"
            ),
            {"s": sha256, "p": problem},
        )
        if problem:
            moved = conn.execute(
                text(
                    "UPDATE visual_asset_version SET status = 'quarantined', reason = :why "
                    "WHERE sha256 = :s AND status = 'approved' AND manifest ? 'generated' "
                    "RETURNING id"
                ),
                {"s": sha256, "why": f"refused when looked at again: {problem}"[:300]},
            ).all()
            for row in moved:
                audit.record(
                    conn,
                    actor=audit.Actor("system", "studio-runner:illustration-look"),
                    action="visual_asset.version.quarantined",
                    entity_type="visual_asset_version",
                    entity_id=row.id,
                    reason_code="illustration.refused",
                    after={"status": "quarantined"},
                )
    return problem


@router.get("/attempts/{attempt_id}/files/{sha256}", response_model=None)
def get_file(
    request: Request,
    attempt_id: UUID,
    sha256: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")] | str,
    generation: Annotated[int, Query(ge=1)],
    caller: CurrentStudioRunner,
) -> Response:
    """The bytes of one file of the claim's ``materialize`` list."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise NotFoundError("No such file", code="studio.file_not_found")
    with request.app.state.engine.begin() as conn:
        attempt = queue.current_attempt(conn, attempt_id, generation)
        files = materialize.build_manifest(conn, attempt.task_id)
    match = next((f for f in files if f.sha256 == sha256), None)
    if match is None:
        raise NotFoundError("No such file in this claim", code="studio.file_not_found")
    if match.body is not None:
        return Response(match.body, media_type="application/octet-stream")
    if match.object_key is None:
        raise NotFoundError("No such file in this claim", code="studio.file_not_found")
    return FileResponse(request.app.state.store.readable_path(match.object_key))


@router.put("/attempts/{attempt_id}/assets/{sha256}")
async def put_asset(
    request: Request,
    response: Response,
    attempt_id: UUID,
    sha256: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")] | str,
    caller: CurrentStudioRunner,
    x_ve_generation: Annotated[int, Header(ge=1)],
    x_ve_path: Annotated[str, Header()],
    content_type: Annotated[str | None, Header(max_length=128)] = None,
) -> dict[str, Any]:
    """Upload one asset before ``complete``. The path must be an asset path of the allowlist."""
    placed = ingest.place(x_ve_path)
    if not placed.is_asset:
        raise ingest.bad_path(x_ve_path, "is not an asset path")

    def check() -> None:
        with request.app.state.engine.connect() as conn:
            attempt = queue.current_attempt(conn, attempt_id, x_ve_generation)
            if attempt.kind == "develop" and attempt.video_id is None:
                # A taken name is judged once, by ``complete``, which excludes it and runs the
                # task again. Refusing the bytes here lost the attempt without that; storing them
                # writes no record.
                return
            ingest.check_scope(
                conn,
                attempt.video_id,
                placed,
                workflow.translation_target(conn, attempt),
                unrestricted=ingest.long_form(conn, attempt_id),
            )

    await asyncio.to_thread(check)
    asset = await store_asset(
        request,
        sha256=sha256,
        artifact_type=ingest.artifact_type_for(placed),
        content_type=content_type,
        actor=caller.actor,
    )
    response.status_code = 201 if asset.created else 200
    return {"sha256": asset.sha256, "size_bytes": asset.size_bytes}


@router.post("/attempts/{attempt_id}/complete")
def complete(
    request: Request, attempt_id: UUID, body: StudioCompleteV1, caller: CurrentStudioRunner
) -> dict[str, Any]:
    settings: StorageSettings = request.app.state.storage
    plan: workflow.SendPlan | None = None
    actor = audit.Actor("system", f"studio-runner:{caller.name}")
    with request.app.state.engine.begin() as conn:
        attempt = queue.current_attempt(conn, attempt_id, body.generation)
        queue.refuse_cancelled(attempt)
        if attempt.kind != "package" and any("/package/" in f.path for f in body.files):
            raise ingest.bad_path("package/", "only a package task writes package files")
        if attempt.kind == "scene_visual":
            task_input = conn.execute(
                text("SELECT input FROM studio_task WHERE task_id = :t"), {"t": attempt.task_id}
            ).scalar_one()
            scenes.check_scene_files(
                str(attempt.video_id), task_input["scene_id"], [f.path for f in body.files]
            )
        if attempt.kind == "develop" and attempt.video_id is None:
            # A develop task without a Video may only create new records. A name that already
            # belongs to a Family or Video is the session's mistake, not a final failure: the task
            # runs once more with that name excluded, and holds when the attempts run out.
            repeated = ingest.duplicate_identity(conn, list(body.files))
            if repeated is not None and not ingest.long_form(conn, attempt_id):
                conn.execute(
                    text(
                        "UPDATE studio_task SET input = jsonb_set(input, '{existing_slugs}', "
                        "COALESCE(input->'existing_slugs', '[]'::jsonb) "
                        "|| jsonb_build_array(CAST(:s AS text))) WHERE task_id = :id "
                        "AND NOT COALESCE(input->'existing_slugs', '[]'::jsonb) "
                        "@> jsonb_build_array(CAST(:s AS text))"
                    ),
                    {"s": repeated, "id": attempt.task_id},
                )
                status = queue.fail(
                    conn,
                    attempt,
                    failure_class="retryable",
                    reason_code="studio.duplicate_slug",
                    detail=f"{repeated} already belongs to a Family or Video",
                    now=utcnow(),
                )
                return {"task_id": str(attempt.task_id), "status": status}
        counts = ingest.ingest_files(
            conn,
            settings,
            list(body.files),
            attempt_id=attempt_id,
            video_id=attempt.video_id,
            actor=actor,
            only_video=workflow.translation_target(conn, attempt),
            unrestricted=ingest.long_form(conn, attempt_id),
            join_topic=attempt.kind == "revise"
            or (attempt.kind == "develop" and attempt.video_id is None),
        )
        now = utcnow()
        if attempt.kind == "develop":
            workflow.after_develop(conn, attempt, now)
        elif attempt.kind == "revise":
            workflow.after_revise(conn, attempt, now)
        elif attempt.kind == "translate" and workflow.translation_target(conn, attempt):
            workflow.after_translate(conn, attempt, now)
            counts["video"] = 1
        elif attempt.kind == "package":
            plan = workflow.after_package(conn, attempt, body.reports or {}, now)
        elif attempt.kind == "scene_visual":
            counts["candidates"] = scenes.after_scene_visual(conn, attempt, now)
        elif attempt.kind == "discover":
            repeated = workflow.after_discover(
                conn,
                attempt,
                now,
                **preflight.studio_availability(
                    conn,
                    animation_2d_enabled=app_settings.animation_2d_enabled(
                        conn, request.app.state.settings.studio_animation_2d_enabled
                    ),
                    lease_seconds=request.app.state.execution.lease_seconds,
                ),
                skills=studio_skills.catalogue(request.app.state.settings, conn),
            )
            if repeated is not None:  # run it once more with this title excluded
                conn.execute(
                    text(
                        "UPDATE studio_task SET input = jsonb_set(input, '{existing_titles}', "
                        "COALESCE(input->'existing_titles', '[]'::jsonb) "
                        "|| to_jsonb(CAST(:t AS text))) WHERE task_id = :id"
                    ),
                    {"t": repeated, "id": attempt.task_id},
                )
                status = queue.fail(
                    conn,
                    attempt,
                    failure_class="retryable",
                    reason_code="studio.duplicate_topic",
                    detail=repeated,
                    now=now,
                )
                return {"task_id": str(attempt.task_id), "status": status, **counts}
        if body.reports:
            # Model and prompt of the AI pictures, matched by hash to this task's Video.
            bound = conn.execute(
                text("SELECT video_id FROM studio_task WHERE task_id = :t"),
                {"t": attempt.task_id},
            ).scalar_one_or_none()
            target = workflow.translation_target(conn, attempt) or bound
            production.record_images(conn, target, body.reports.get("images"))
            recovery = body.reports.get("result_recovery")
            if attempt.kind in ("develop", "revise") and recovery in (
                "result.missing",
                "result.invalid",
            ):
                audit.record(
                    conn,
                    actor=actor,
                    action="studio.result.recovered",
                    entity_type="studio_task_attempt",
                    entity_id=str(attempt_id),
                    reason_code=recovery,
                    after={"task_id": str(attempt.task_id), "video_id": bound},
                )
        queue.complete(conn, attempt, usage=body.usage or {}, now=now)
    result: dict[str, Any] = {"task_id": str(attempt.task_id), "status": "succeeded", **counts}
    if plan is not None:  # intake keeps its own transactions, so it runs after this one commits
        result["video_status"] = handoff.send(
            request.app.state.engine,
            request.app.state.store,
            request.app.state.storage.provider,
            plan,
            request.app.state.settings,
            lease_seconds=request.app.state.execution.lease_seconds,
        )
    return result


@router.post("/attempts/{attempt_id}/fail")
def fail(
    request: Request, attempt_id: UUID, body: FailBody, caller: CurrentStudioRunner
) -> dict[str, Any]:
    with request.app.state.engine.begin() as conn:
        attempt = queue.current_attempt(conn, attempt_id, body.generation)
        queue.refuse_cancelled(attempt)
        status = queue.fail(
            conn,
            attempt,
            failure_class=body.failure_class,
            reason_code=body.reason_code,
            detail=body.detail,
            now=utcnow(),
            files=body.files,
        )
    return {"task_id": str(attempt.task_id), "status": status}
