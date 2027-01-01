"""Routes for editorial packages from outside, and the owner's view of who sends them.

``/v1/studio/editorial`` takes a token with scope ``editorial_submit`` and nothing else; such a
token opens no other route. ``/v1/owner/studio/editorial-clients`` makes and revokes the tokens.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from functools import partial
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from ve_api.owner_auth import CurrentOwner, OwnerOnly
from ve_api.studio import (
    external,
    external_pictures,
    ingest,
    preflight,
    profiles,
    schedule,
    skills,
    visuals,
)
from ve_api.studio import progress as studio_progress
from ve_api.studio.credentials import CurrentEditorialClient, enroll, revoke
from ve_api.studio.queue import SUPERSEDED_SQL
from ve_api.studio.routes import _availability, _key
from ve_api.studio.scene_owner import MAX_SIDE, MIN_SIDE
from ve_contracts.narration import LIBRA_LANGUAGES
from ve_contracts.registry import load_schema
from ve_orchestrator import app_settings
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError

router = APIRouter(prefix="/v1/studio/editorial", tags=["studio-editorial"])
owner_router = APIRouter(prefix="/v1/owner/studio", tags=["owner-studio"])

ACTOR_PREFIX = f"system:studio-{external.SCOPE}:"
REPOSITORY = "https://github.com/udienz/video-engines/blob/main"
GUIDES = {
    "client_guide": f"{REPOSITORY}/docs/architecture/editorial-submission.md",
    "document_reference": f"{REPOSITORY}/runner/templates/studio-files.md",
    "example_client": f"{REPOSITORY}/examples/editorial-submission/submit.py",
}
_CODE = re.compile(r"^[a-z][a-z0-9_]*([.:][a-z0-9_]+)+$")
# The body is read as a stream so its size is refused early; this keeps its schema in OpenAPI.
_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    key: value
                    for key, value in load_schema("editorial-submission", 1).items()
                    if not key.startswith("$")
                }
            }
        },
    }
}


def _context(request: Request) -> external.Context:
    state = request.app.state
    return external.Context(
        engine=state.engine,
        store=state.store,
        storage=state.storage,
        checker=state.settings.studio_checker,
        availability=partial(_availability, request=request),
        skills=partial(skills.catalogue, state.settings),
    )


async def _read(request: Request, most: int | None = None) -> bytes:
    """The body, up to ``most`` bytes or else the owner's limit for a package."""

    def limit() -> int:
        with request.app.state.engine.connect() as conn:
            return app_settings.submission_limit_bytes(conn)

    if most is None:
        most = await asyncio.to_thread(limit)
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > most:
            raise UnprocessableError(
                f"The body is larger than {most} bytes",
                code="studio.submission_too_large",
                http_status=413,
                details={"max_request_bytes": most},
            )
    return bytes(body)


# --- capabilities and titles --------------------------------------------------------------------


class SubmissionPreset(BaseModel):
    preset_key: str
    title: str
    brand_id: str
    format: str
    language: str
    width: int
    height: int
    fps: int
    target_seconds: int
    min_seconds: int
    max_seconds: int
    # Styles the render workers can draw right now.
    visual_styles: list[str]


class SubmissionProfile(BaseModel):
    profile_key: str
    title: str
    preset_key: str


class SubmissionSkill(BaseModel):
    name: str
    description: str
    visual_styles: list[str]


class SubmissionDocument(BaseModel):
    path: str
    media_type: str
    required: bool
    about: str


class SubmissionLimits(BaseModel):
    max_request_bytes: int
    max_files: int
    max_document_bytes: int
    max_input_characters: int
    max_pictures: int
    # One picture is one request, with its own limit: max_request_bytes is for the package.
    max_picture_bytes: int
    # All pictures of one Video together; a file shown in two scenes counts once.
    max_total_picture_bytes: int
    picture_media_types: list[str]
    min_picture_side: int
    max_picture_side: int


class SubmissionTemplate(BaseModel):
    template: str
    title: str
    purpose: str
    projections: list[str]


class Capabilities(BaseModel):
    api_version: Literal[1] = 1
    envelope: str = "editorial-submission@1"
    mode: str = "automatic"
    presets: list[SubmissionPreset]
    profiles: list[SubmissionProfile]
    production_skills: list[SubmissionSkill]
    languages: list[str]
    documents: list[SubmissionDocument]
    limits: SubmissionLimits
    science_templates: list[SubmissionTemplate]
    schemas: dict[str, Any]
    guides: dict[str, str]
    limitations: list[str]


LIMITATIONS = [
    "Short presets only.",
    "A scene shows a JPEG or PNG you upload, a finished 3D model, or a picture that Studio makes "
    "with its image router. Shapes drawn with code (compose@1, scene templates) are never shown. "
    "Pictures need visual_style auto or full-3d. Video, audio and links to a file cannot be sent.",
    "Library pictures and illustrations cannot be chosen. A 3D model is named in "
    "visual-requirements.json, or else by the scene's picture text: Studio takes it from its "
    "library, finds it in a free catalog or generates it, and shows a picture when it cannot.",
    "A vector or model scene moves with the narration only when its visual has a choreography; "
    "a still model turns rigidly when every beat asks it to, and the still picture is shown when "
    "the movement cannot be made.",
    "A submission makes one new Video. Revisions and translations are made in Studio.",
]


@router.get("/capabilities")
def capabilities(request: Request, caller: CurrentEditorialClient) -> Capabilities:
    """What a submission may ask for now, and the shape of its documents."""
    settings = request.app.state.settings
    with request.app.state.engine.connect() as conn:
        live = _availability(conn, request)
        rows = conn.execute(
            text(
                "SELECT preset_key, title, brand_id, format, defaults FROM studio_preset "
                "WHERE active ORDER BY preset_key"
            )
        ).all()
        keys = {row.preset_key for row in rows}
        offered = [
            SubmissionProfile(
                profile_key=row["profile_key"], title=row["title"], preset_key=row["preset_key"]
            )
            for row in profiles.list_all(conn)
            if row["archived_at"] is None
            and row["preset_key"] in keys
            and (row["configuration"] or {}).get("mode") in (None, "automatic")
        ]
        bounds = {kind: preflight.duration_bounds(conn, kind) for kind in ("short", "long")}
        chosen = [meta for meta in skills.catalogue(settings, conn) if skills.selectable(meta)]
        max_bytes = app_settings.submission_limit_bytes(conn)
    envelope = load_schema("editorial-submission", 1)
    drawn = {
        "auto": True,
        "cartoon-2d": live["animation_2d_available"],
        "cartoon-2.5d": live["animation_2_5d_available"],
        "full-3d": live["three_d_available"],
    }
    schemas = {
        "editorial-submission@1": envelope,
        "visual-requirements@1": load_schema("visual-requirements", 1),
    }
    folder = settings.studio_checker.parents[1] / "schemas"
    for name in ("scenes.v1", "video", "family", "topic"):
        path = folder / f"{name}.schema.json"
        if path.is_file():
            schemas[name] = json.loads(path.read_text(encoding="utf-8"))
    return Capabilities(
        presets=[
            SubmissionPreset(
                preset_key=row.preset_key,
                title=row.title,
                brand_id=row.brand_id,
                format=row.format,
                **{
                    name: row.defaults[name]
                    for name in ("language", "width", "height", "fps", "target_seconds")
                },
                min_seconds=bounds[row.format][0],
                max_seconds=bounds[row.format][1],
                visual_styles=[style for style, ready in drawn.items() if ready],
            )
            for row in rows
        ],
        profiles=offered,
        production_skills=[
            SubmissionSkill(
                name=meta.name,
                description=meta.description,
                visual_styles=skills.compatible_styles(meta),
            )
            for meta in chosen
        ],
        languages=list(LIBRA_LANGUAGES),
        documents=[
            SubmissionDocument(
                path=item.path,
                media_type=item.media_type,
                required=item.required,
                about=item.about,
            )
            for item in external.DOCUMENTS
        ],
        limits=SubmissionLimits(
            max_request_bytes=max_bytes,
            max_files=envelope["properties"]["files"]["maxItems"],
            max_document_bytes=min(max_bytes, ingest.MAX_DOCUMENT_BYTES),
            max_input_characters=50000,
            max_pictures=envelope["properties"]["pictures"]["maxItems"],
            max_picture_bytes=external_pictures.MAX_BYTES,
            max_total_picture_bytes=external_pictures.MAX_TOTAL_BYTES,
            picture_media_types=list(external_pictures.MEDIA_TYPES),
            min_picture_side=MIN_SIDE,
            max_picture_side=MAX_SIDE,
        ),
        science_templates=[],  # drawn with code, so no package shows them
        schemas=schemas,
        guides=GUIDES,
        limitations=LIMITATIONS,
    )


class Titles(BaseModel):
    language: str
    format: str
    titles: list[str]
    # Pass it as ``after`` for the next page; null on the last one.
    next_after: str | None
    # A title is refused when it equals a listed one without case and punctuation. Whether two
    # topics mean the same is for the sender to judge.
    comparison: Literal["normalized_exact"] = "normalized_exact"


@router.get("/topics")
def topics(
    request: Request,
    caller: CurrentEditorialClient,
    language: Annotated[str | None, Query(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")] = None,
    format: Annotated[Literal["short", "long"] | None, Query()] = None,
    preset: Annotated[str | None, Query(max_length=63)] = None,
    after: Annotated[str, Query(max_length=2000)] = "",
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> Titles:
    """Titles a new Video may not repeat, with those a schedule accepted but has not made yet.

    A title is unique per language and format. ``preset`` only fills in those two.
    """
    with request.app.state.engine.connect() as conn:
        if preset is not None:
            row = conn.execute(
                text(
                    "SELECT format, defaults->>'language' AS language FROM studio_preset "
                    "WHERE preset_key = :p AND active"
                ),
                {"p": preset},
            ).one_or_none()
            if row is None:
                raise NotFoundError(
                    "No active preset with this key", code="studio.preset_not_found"
                )
            language, format = language or row.language, format or row.format
        language, video_format = language or "id", format or "short"
        found = schedule.existing_titles(
            conn, language, video_format, limit=limit + 1, after=after.replace("\x00", "")
        )
    page = found[:limit]
    return Titles(
        language=language,
        format=video_format,
        titles=page,
        next_after=page[-1] if len(found) > limit else None,
    )


# --- pictures -----------------------------------------------------------------------------------


class UploadedPicture(BaseModel):
    # What ``pictures[].sha256`` of a submission names.
    sha256: str
    media_type: str
    width: int
    height: int
    size_bytes: int


@router.post(
    "/pictures",
    status_code=201,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                kind: {"schema": {"type": "string", "format": "binary"}}
                for kind in external_pictures.MEDIA_TYPES
            },
        }
    },
    responses={200: {"description": "This picture was already uploaded"}},
)
async def upload_picture(
    request: Request, response: Response, caller: CurrentEditorialClient
) -> UploadedPicture:
    """Store the raw bytes of one picture, before the submission that shows it.

    It is a POST and not a PUT because the edge proxy forwards only GET and POST to these routes.
    Sending the same bytes again is safe. The type is read from the bytes, not from the header.
    """
    raw = await _read(request, external_pictures.MAX_BYTES)
    state = request.app.state
    made = await asyncio.to_thread(
        external_pictures.receive, state.engine, state.store, state.storage, raw, caller.actor
    )
    response.status_code = 201 if made.created else 200
    return UploadedPicture(
        sha256=made.sha256,
        media_type=made.look.media_type,
        width=made.look.width,
        height=made.look.height,
        size_bytes=made.size_bytes,
    )


# --- preflight and submission -------------------------------------------------------------------


class Problem(BaseModel):
    code: str
    message: str
    path: str | None = None
    field: str | None = None


class PreflightReport(BaseModel):
    ok: bool
    # A preflight reserves nothing: another Video can take the title or identity before the send.
    advisory: Literal[True] = True
    video_id: str | None
    title: str | None
    plan: preflight.VisualPlan | None
    problems: list[Problem]
    advice: list[str]


@router.post("/preflight", openapi_extra=_BODY)
async def check_submission(request: Request, caller: CurrentEditorialClient) -> PreflightReport:
    """Every check of a submission without storing it. The body is the one to submit later."""
    raw = await _read(request)
    report = await asyncio.to_thread(external.preflight, _context(request), raw, caller)
    return PreflightReport(
        ok=not report.problems,
        video_id=report.video_id,
        title=report.title,
        plan=report.plan,
        problems=[Problem(**item) for item in report.problems],
        advice=report.advice,
    )


class NextStep(BaseModel):
    code: Literal["wait", "owner_visual", "owner_recover", "owner_publish", "closed", "none"]
    message: str


class SubmissionView(BaseModel):
    submission_id: UUID
    client: str
    status: Literal["in_production", "waiting_owner", "blocked", "failed", "closed", "finished"]
    video_id: str
    title: str
    video_url: str
    preset_key: str
    language: str
    submitted_at: datetime
    progress: studio_progress.Progress | None
    reason_code: str | None
    # Required visuals nothing in the library satisfies yet.
    waiting_visuals: list[str]
    next_step: NextStep
    # What the sender said about itself; not verified.
    source: dict[str, str]


class SubmissionResult(SubmissionView):
    replayed: bool


_NEXT = {
    "wait": "Studio is producing this Video. Nothing to do; ask again later.",
    "owner_visual": "A required visual is missing. The owner attaches or requests it on the Video.",
    "owner_recover": "Production stopped. The owner retries it on the Video page.",
    "owner_publish": "The Video is ready. The owner decides about publishing on the Video page.",
    "closed": "The Video was closed. Send a new submission to make another one.",
    "none": "Production is finished.",
}


def _step(
    editorial_status: str, progress: studio_progress.Progress | None, visuals_wait: bool
) -> tuple[str, str]:
    """The status of a submission and the code of its next step."""
    if editorial_status in ("rejected", "superseded"):
        return "closed", "closed"
    if progress is None:
        return "finished", "none"
    if progress.state in ("queued", "working"):
        return "in_production", "wait"
    if progress.state == "rejected":
        return "closed", "closed"
    if progress.state == "waiting_owner":
        return "waiting_owner", "owner_publish" if progress.step == "publish" else "owner_recover"
    if visuals_wait:
        return "blocked", "owner_visual"
    return ("failed" if progress.state == "failed" else "blocked"), "owner_recover"


def _views(
    conn: Connection,
    base_url: str | None,
    *,
    actor: str | None = None,
    request_id: UUID | None = None,
    before: datetime | None = None,
    limit: int = 1,
) -> list[SubmissionView]:
    rows = conn.execute(
        text(
            "SELECT r.request_id, r.actor, r.created_at, r.preset_key, r.language, "  # noqa: S608
            "v.video_id, v.video_revision, v.editorial_status, f.title, "
            "d.input->'external' AS source, "
            "(SELECT COALESCE(a.reason_code, t.hold_reason) FROM studio_task t "
            "LEFT JOIN studio_task_attempt a ON a.task_id = t.task_id "
            "WHERE t.video_id = r.video_id AND t.status IN ('hold', 'failed') "
            f"AND NOT {SUPERSEDED_SQL} "
            "ORDER BY t.created_at DESC, a.generation DESC LIMIT 1) AS reason "
            "FROM studio_request r JOIN studio_video v USING (video_id) "
            "JOIN studio_family f USING (family_id) "
            "JOIN studio_task d ON d.request_id = r.request_id AND d.kind = 'develop' "
            "WHERE starts_with(r.actor, :prefix) "
            "AND (CAST(:a AS text) IS NULL OR r.actor = :a) "
            "AND (CAST(:r AS uuid) IS NULL OR r.request_id = :r) "
            "AND (CAST(:b AS timestamptz) IS NULL OR r.created_at < :b) "
            "ORDER BY r.created_at DESC LIMIT :n"
        ),
        {"prefix": ACTOR_PREFIX, "a": actor, "r": request_id, "b": before, "n": limit},
    ).all()
    progress = studio_progress.read(conn, [row.video_id for row in rows])
    found = []
    for row in rows:
        now = progress.get(row.video_id)
        _, waiting = visuals.gate(conn, row.video_id, row.video_revision)
        status, step = _step(row.editorial_status, now, bool(waiting))
        stopped = status in ("blocked", "failed")
        found.append(
            SubmissionView(
                submission_id=row.request_id,
                client=row.actor.removeprefix(ACTOR_PREFIX),
                status=status,  # type: ignore[arg-type]
                video_id=row.video_id,
                title=row.title,
                video_url=f"{(base_url or '').rstrip('/')}/#/studio/{row.video_id}",
                preset_key=row.preset_key,
                language=row.language,
                submitted_at=row.created_at,
                progress=now,
                reason_code=row.reason
                if stopped and row.reason and _CODE.match(row.reason)
                else None,
                waiting_visuals=[item["concept"] for item in waiting],
                next_step=NextStep(code=step, message=_NEXT[step]),  # type: ignore[arg-type]
                source=row.source or {},
            )
        )
    return found


def _base_url(conn: Connection, request: Request) -> str | None:
    """The dashboard's address: a link without a host is of no use to an outside agent."""
    return (
        app_settings.effective(
            conn,
            "notify.dashboard_base_url",
            request.app.state.notify_environment.dashboard_base_url,
        )
        or request.app.state.settings.owner_public_origin
    )


def _own(request: Request, submission_id: UUID, actor: str) -> SubmissionView:
    with request.app.state.engine.connect() as conn:
        found = _views(conn, _base_url(conn, request), actor=actor, request_id=submission_id)
    if not found:
        raise NotFoundError("No such submission", code="studio.submission_not_found")
    return found[0]


@router.post(
    "/submissions",
    status_code=201,
    openapi_extra=_BODY,
    responses={200: {"description": "The same submission was already accepted"}},
)
async def submit(
    request: Request,
    response: Response,
    caller: CurrentEditorialClient,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> SubmissionResult:
    """Accept one finished editorial package as a new Video.

    201 for a new one, 200 for the same body under the same key, 409 when the key, title or an
    identity is taken. A refused submission stores nothing and its key can be used again.
    """
    key = _key(idempotency_key)
    raw = await _read(request)

    def work() -> tuple[bool, SubmissionView]:
        outcome = external.submit(_context(request), raw, caller, key)
        view = _own(request, outcome.request_id, f"{caller.actor.type}:{caller.actor.id}")
        return outcome.replayed, view

    replayed, view = await asyncio.to_thread(work)
    response.status_code = 200 if replayed else 201
    return SubmissionResult(**view.model_dump(), replayed=replayed)


@router.get("/submissions/{submission_id}")
def read_submission(
    request: Request, submission_id: UUID, caller: CurrentEditorialClient
) -> SubmissionView:
    """Where a submission of this client stands. Another client's looks like a missing one."""
    return _own(request, submission_id, f"{caller.actor.type}:{caller.actor.id}")


# --- the owner ----------------------------------------------------------------------------------


class EditorialClient(BaseModel):
    name: str
    active: bool
    created_at: datetime
    revoked_at: datetime | None
    submissions: int
    last_submission_at: datetime | None


class EditorialClientNew(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]


class EditorialClientToken(BaseModel):
    name: str
    # Shown in this answer only; the server keeps its hash.
    token: str


@owner_router.get("/editorial-clients")
def list_clients(request: Request, who: CurrentOwner) -> list[EditorialClient]:
    """Every client that has or had a token, active ones first."""
    with request.app.state.engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT c.name, bool_or(c.revoked_at IS NULL) AS active, "
                "max(c.created_at) AS created_at, "
                "CASE WHEN bool_or(c.revoked_at IS NULL) THEN NULL ELSE max(c.revoked_at) END "
                "AS revoked_at, "
                "(SELECT count(*) FROM studio_request r WHERE r.actor = :prefix || c.name) "
                "AS submissions, "
                "(SELECT max(r.created_at) FROM studio_request r "
                "WHERE r.actor = :prefix || c.name) AS last_submission_at "
                "FROM studio_runner_credential c WHERE c.scopes = :s "
                "GROUP BY c.name ORDER BY active DESC, c.name LIMIT 200"
            ),
            {"s": external.SCOPE, "prefix": ACTOR_PREFIX},
        ).all()
    return [EditorialClient(**row._mapping) for row in rows]


@owner_router.post("/editorial-clients", status_code=201)
def create_client(
    request: Request, response: Response, body: EditorialClientNew, who: OwnerOnly
) -> EditorialClientToken:
    """Make a token for a client. A revoked client gets a new token under its old name."""
    with request.app.state.engine.begin() as conn:
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"studio.credential:{body.name}"},
        )
        taken = conn.execute(
            text(
                "SELECT scopes FROM studio_runner_credential WHERE name = :n "
                "AND (revoked_at IS NULL OR scopes <> :s) LIMIT 1"
            ),
            {"n": body.name, "s": external.SCOPE},
        ).scalar_one_or_none()
        if taken is not None:
            raise ConflictError(
                "This name is in use. Choose another name, or revoke this client first",
                code="studio.client_exists",
            )
        token = enroll(conn, body.name, external.SCOPE, who.actor)
    response.headers["Cache-Control"] = "no-store"
    return EditorialClientToken(name=body.name, token=token)


@owner_router.delete("/editorial-clients/{name}", status_code=204)
def revoke_client(request: Request, name: str, who: OwnerOnly) -> None:
    """Stop a client at once. The Videos it sent stay."""
    with request.app.state.engine.begin() as conn:
        live = conn.execute(
            text(
                "SELECT 1 FROM studio_runner_credential WHERE name = :n AND scopes = :s "
                "AND revoked_at IS NULL"
            ),
            {"n": name, "s": external.SCOPE},
        ).first()
        if live is None:
            raise NotFoundError("No active client with this name", code="studio.client_not_found")
        revoke(conn, name, who.actor)


@owner_router.get("/submissions")
def list_submissions(
    request: Request,
    who: CurrentOwner,
    client: Annotated[str | None, Query(max_length=63)] = None,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[SubmissionView]:
    """What outside clients sent, newest first. ``before`` continues from the last one shown."""
    with request.app.state.engine.connect() as conn:
        return _views(
            conn,
            _base_url(conn, request),
            actor=f"{ACTOR_PREFIX}{client}" if client else None,
            before=before,
            limit=limit,
        )
