"""Studio routes: the owner's (session, CSRF) and the agent's (token with scope ``request``).

Both create requests through the same function; an agent is forced to mode automatic.
"""

from __future__ import annotations

import json
import re
import zipfile
from contextlib import suppress
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import text

from ve_api import videos
from ve_api.owner_auth import CurrentOwner
from ve_api.preferences import owner_locale
from ve_api.studio import costs, hold_reasons, targets, visuals
from ve_api.studio import production as studio_production
from ve_api.studio import profiles as studio_profiles
from ve_api.studio import progress as studio_progress
from ve_api.studio import renderers as studio_renderers
from ve_api.studio import requests as studio_requests
from ve_api.studio import skills as studio_skills
from ve_api.studio import workflow as studio_workflow
from ve_api.studio.credentials import CurrentStudioAgent
from ve_api.studio.models import RequestOutcome, StudioRequestV1
from ve_api.studio.preflight import (
    VisualPlan,
    duration_bounds,
    inspect_request,
    preset_defaults,
    studio_availability,
    visual_styles,
)
from ve_api.studio.queue import LAST_CODE_SQL, SUPERSEDED_SQL
from ve_artifacts import StorageError
from ve_orchestrator import app_settings, destinations
from ve_orchestrator.errors import NotFoundError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

owner_router = APIRouter(prefix="/v1/owner/studio", tags=["owner-studio"])
agent_router = APIRouter(prefix="/v1/studio", tags=["studio"])

KEY = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class RequestView(BaseModel):
    request_id: UUID
    status: str
    video_id: str | None
    replayed: bool
    # What the plan took from the brief, or decided against it; empty on a replay or a read.
    notes: list[str] = []


class PresetView(BaseModel):
    preset_key: str
    title: str
    brand_id: str
    format: str
    defaults: dict[str, object]
    min_seconds: int = Field(description="Shortest target length this preset accepts.")
    max_seconds: int = Field(description="Longest target length this preset accepts now.")
    preselected: bool = Field(
        description="The preset a new form opens on: the owner's last one, else a short format."
    )
    visual_styles: dict[str, str] = Field(
        description="Visual style labels with availability from live render worker capabilities."
    )


class StudioProfileIn(BaseModel):
    """A profile the owner saves: the name and the settings, validated against its preset."""

    title: Annotated[str, Field(min_length=1, max_length=200)]
    preset_key: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]
    configuration: studio_profiles.StudioProfileConfig = Field(
        default_factory=studio_profiles.StudioProfileConfig
    )


class StudioProfileView(BaseModel):
    """A profile as the dashboard shows it: chosen settings over the preset's own defaults."""

    profile_key: str
    title: str
    preset_key: str
    preset_title: str
    brand_id: str
    format: str
    # False when the preset sync deactivated the base preset; the profile stays, but cannot run.
    preset_active: bool
    width: int
    height: int
    category: str | None
    editorial_instructions: str | None
    target_duration_seconds: int
    visual_style: str
    language: str
    production_skill: str | None
    destination_ids: list[str]
    mode: str
    archived_at: datetime | None


class StudioProfileCopy(BaseModel):
    title: Annotated[str, Field(min_length=1, max_length=200)] | None = None


def _profile_view(row: dict[str, Any]) -> StudioProfileView:
    defaults = row["preset_defaults"]
    configuration = row["configuration"] or {}
    return StudioProfileView(
        profile_key=row["profile_key"],
        title=row["title"],
        preset_key=row["preset_key"],
        preset_title=row["preset_title"],
        brand_id=row["brand_id"],
        format=row["format"],
        preset_active=bool(row["preset_active"]),
        width=int(defaults["width"]),
        height=int(defaults["height"]),
        category=configuration.get("category"),
        editorial_instructions=configuration.get("editorial_instructions"),
        target_duration_seconds=int(
            configuration.get("target_duration_seconds", defaults["target_seconds"])
        ),
        visual_style=configuration.get("visual_style") or "auto",
        language=configuration.get("language") or defaults["language"],
        production_skill=configuration.get("production_skill"),
        destination_ids=targets.chosen(configuration),
        mode=configuration.get("mode") or defaults["gate_policy"],
        archived_at=row["archived_at"],
    )


def _profile_preset(conn: Any, preset_key: str) -> dict[str, Any]:
    row = (
        conn.execute(
            text(
                "SELECT preset_key, title, brand_id, format, defaults, active FROM studio_preset "
                "WHERE preset_key = :p AND active"
            ),
            {"p": preset_key},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise UnprocessableError("No active preset with this key", code="studio.preset_not_found")
    return dict(row)


@owner_router.get("/profiles")
def list_profiles(request: Request, who: CurrentOwner) -> list[StudioProfileView]:
    """Every profile, active ones first; archived ones stay visible so they can be restored."""
    with request.app.state.engine.connect() as conn:
        return [_profile_view(row) for row in studio_profiles.list_all(conn)]


@owner_router.post("/profiles", status_code=201)
def create_profile(request: Request, body: StudioProfileIn, who: CurrentOwner) -> StudioProfileView:
    with request.app.state.engine.begin() as conn:
        preset = _profile_preset(conn, body.preset_key)
        values = studio_profiles.validate(
            conn,
            preset=preset,
            config=body.configuration,
            skills=studio_skills.catalogue(request.app.state.settings, conn),
        )
        row = studio_profiles.create(
            conn,
            actor=who.actor,
            title=body.title,
            preset_key=body.preset_key,
            values=values,
        )
        return _profile_view(row)


@owner_router.put("/profiles/{profile_key}")
def update_profile(
    request: Request, profile_key: str, body: StudioProfileIn, who: CurrentOwner
) -> StudioProfileView:
    """Edit a profile. Earlier schedules and requests keep the snapshot they were saved with."""
    with request.app.state.engine.begin() as conn:
        preset = _profile_preset(conn, body.preset_key)
        values = studio_profiles.validate(
            conn,
            preset=preset,
            config=body.configuration,
            skills=studio_skills.catalogue(request.app.state.settings, conn),
        )
        row = studio_profiles.update(
            conn,
            actor=who.actor,
            profile_key=profile_key,
            title=body.title,
            preset_key=body.preset_key,
            values=values,
        )
        return _profile_view(row)


@owner_router.post("/profiles/{profile_key}/duplicate", status_code=201)
def duplicate_profile(
    request: Request, profile_key: str, body: StudioProfileCopy, who: CurrentOwner
) -> StudioProfileView:
    with request.app.state.engine.begin() as conn:
        row = studio_profiles.duplicate(
            conn, actor=who.actor, profile_key=profile_key, title=body.title
        )
        return _profile_view(row)


@owner_router.post("/profiles/{profile_key}/archive")
def archive_profile(request: Request, profile_key: str, who: CurrentOwner) -> StudioProfileView:
    with request.app.state.engine.begin() as conn:
        return _profile_view(
            studio_profiles.archive(conn, actor=who.actor, profile_key=profile_key)
        )


@owner_router.post("/profiles/{profile_key}/restore")
def restore_profile(request: Request, profile_key: str, who: CurrentOwner) -> StudioProfileView:
    with request.app.state.engine.begin() as conn:
        return _profile_view(
            studio_profiles.restore(conn, actor=who.actor, profile_key=profile_key)
        )


class ProductionSkillView(BaseModel):
    """One installed, user-invocable skill a Studio request may follow.

    ``available`` is the one eligibility rule (``skills.selectable``): false for an internal
    skill and for installed bytes that no longer match the digest pinned in
    ``runner/provenance.json``. An unavailable skill is listed so the owner sees why it cannot be
    chosen, never run as a silent fallback. ``compatible_styles`` narrows the selector when the
    skill declares ``styles`` in its frontmatter; an empty list means every style.
    """

    name: str
    description: str
    available: bool
    digest: str | None
    styles: list[str]
    compatible_styles: list[str]
    origin: str = "system"
    version: int | None = None


def _production_skills(request: Request, conn: Any) -> list[ProductionSkillView]:
    return [
        ProductionSkillView(
            name=meta.name,
            description=meta.description,
            available=studio_skills.selectable(meta),
            digest=meta.digest,
            styles=list(meta.styles),
            compatible_styles=studio_skills.compatible_styles(meta),
            origin=meta.origin,
            version=meta.version,
        )
        for meta in studio_skills.catalogue(request.app.state.settings, conn)
    ]


def _key(value: str | None) -> str:
    if not value or not KEY.match(value):
        raise UnprocessableError(
            "Idempotency-Key is required: 1 to 128 characters of A-Z a-z 0-9 . _ : -",
            code="studio.idempotency_key_invalid",
        )
    return value


def _availability(conn: Any, request: Request) -> dict[str, bool]:
    return studio_availability(
        conn,
        animation_2d_enabled=app_settings.animation_2d_enabled(
            conn, request.app.state.settings.studio_animation_2d_enabled
        ),
        lease_seconds=request.app.state.execution.lease_seconds,
    )


def _create(
    request: Request,
    response: Response,
    body: StudioRequestV1,
    key: str | None,
    actor: audit.Actor,
    forced_mode: str | None,
    profile_key: str | None = None,
    subject: str | None = None,
) -> RequestView:
    with request.app.state.engine.begin() as conn:
        availability = _availability(conn, request)
        outcome = studio_requests.create_request(
            conn,
            actor=actor,
            key=_key(key),
            body=body,
            forced_mode=forced_mode,
            profile_key=profile_key,
            animation_2d_available=availability["animation_2d_available"],
            animation_2_5d_available=availability["animation_2_5d_available"],
            three_d_available=availability["three_d_available"],
            skills=studio_skills.catalogue(request.app.state.settings, conn),
            locale=owner_locale(conn, subject) if subject else "id",
        )
    response.status_code = 200 if outcome.replayed else 201
    return _view(outcome)


def _view(outcome: RequestOutcome) -> RequestView:
    return RequestView(
        request_id=outcome.request_id,
        status=outcome.status,
        video_id=outcome.video_id,
        replayed=outcome.replayed,
        notes=list(outcome.notes),
    )


@owner_router.get("/presets")
def list_presets(request: Request, who: CurrentOwner) -> list[PresetView]:
    with request.app.state.engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT preset_key, title, brand_id, format, defaults FROM studio_preset "
                "WHERE active ORDER BY preset_key"
            )
        ).all()
        first = conn.scalar(
            text(
                "SELECT p.preset_key FROM studio_preset p LEFT JOIN studio_request r "
                "ON r.preset_key = p.preset_key AND r.actor = :a WHERE p.active "
                "GROUP BY p.preset_key, p.format ORDER BY max(r.created_at) DESC NULLS LAST, "
                "p.format = 'short' DESC, p.preset_key LIMIT 1"
            ),
            {"a": f"{who.actor.type}:{who.actor.id}"},
        )
        bounds = {row.format: duration_bounds(conn, row.format) for row in rows}
        availability = _availability(conn, request)
    return [
        PresetView(
            **row._mapping,
            min_seconds=bounds[row.format][0],
            max_seconds=bounds[row.format][1],
            preselected=row.preset_key == first,
            visual_styles=visual_styles(
                availability["animation_2d_available"],
                availability["animation_2_5d_available"],
                availability["three_d_available"],
            ),
        )
        for row in rows
    ]


@owner_router.post("/preflight")
def preflight(
    request: Request, body: StudioRequestV1, who: CurrentOwner, profile_key: str | None = None
) -> VisualPlan:
    with request.app.state.engine.connect() as conn:
        availability = _availability(conn, request)
        if profile_key:
            body, _profile = studio_profiles.apply_to_request(conn, body, profile_key)
        return inspect_request(
            preset_defaults(conn, body),
            body,
            animation_2d_available=availability["animation_2d_available"],
            animation_2_5d_available=availability["animation_2_5d_available"],
            three_d_available=availability["three_d_available"],
            skills=studio_skills.catalogue(request.app.state.settings, conn),
            locale=owner_locale(conn, who.subject),
        )


@owner_router.get("/production-skills")
def list_production_skills(request: Request, who: CurrentOwner) -> list[ProductionSkillView]:
    """The verified production skills the Studio Create form and the schedules may choose."""
    with request.app.state.engine.connect() as conn:
        return _production_skills(request, conn)


@owner_router.post("/requests", status_code=201)
def owner_create_request(
    request: Request,
    response: Response,
    body: StudioRequestV1,
    who: CurrentOwner,
    idempotency_key: Annotated[str | None, Header()] = None,
    profile_key: str | None = None,
) -> RequestView:
    return _create(
        request, response, body, idempotency_key, who.actor, None, profile_key, who.subject
    )


@owner_router.get("/requests/{request_id}")
def owner_read_request(request: Request, request_id: UUID, who: CurrentOwner) -> RequestView:
    with request.app.state.engine.connect() as conn:
        return _view(studio_requests.read_request(conn, request_id))


@agent_router.post("/preflight")
def agent_preflight(
    request: Request, body: StudioRequestV1, caller: CurrentStudioAgent
) -> VisualPlan:
    with request.app.state.engine.connect() as conn:
        availability = _availability(conn, request)
        return inspect_request(
            preset_defaults(conn, body),
            body,
            studio_requests.AGENT_MODE,
            animation_2d_available=availability["animation_2d_available"],
            animation_2_5d_available=availability["animation_2_5d_available"],
            three_d_available=availability["three_d_available"],
            skills=studio_skills.catalogue(request.app.state.settings, conn),
        )


@agent_router.post("/requests", status_code=201)
def agent_create_request(
    request: Request,
    response: Response,
    body: StudioRequestV1,
    caller: CurrentStudioAgent,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> RequestView:
    return _create(
        request, response, body, idempotency_key, caller.actor, studio_requests.AGENT_MODE
    )


@agent_router.get("/requests/{request_id}")
def agent_read_request(
    request: Request, request_id: UUID, caller: CurrentStudioAgent
) -> RequestView:
    with request.app.state.engine.connect() as conn:
        return _view(studio_requests.read_request(conn, request_id, caller.actor))


class GateRow(BaseModel):
    gate: str
    video_revision: int
    status: str
    decided_by: str | None
    reason: str | None
    problems: list[str] | None = None
    # Editorial documents the gate found missing or unusable, so the page can name them.
    document_gaps: list[str] | None = None


class TaskRow(BaseModel):
    task_id: UUID
    kind: str
    status: str
    attempts: int
    max_attempts: int
    hold_reason: str | None
    # What the hold means and what to do about it; only a held task has one.
    hold_help: hold_reasons.HoldHelp | None = None
    # Queued, but a cost or token limit keeps it from starting until the owner raises the limit.
    over_limit: bool = False
    # A later task of the same kind succeeded, so this one no longer decides the next step.
    superseded: bool = False
    # What the server lets the owner do with this task now; the page renders only these.
    allowed_actions: list[str] = []
    created_at: datetime
    updated_at: datetime


class DocumentRow(BaseModel):
    path: str
    kind: str
    version: int


class AssetRow(BaseModel):
    path: str
    role: str
    locked: bool
    created_at: datetime


class InputRow(BaseModel):
    request_id: UUID
    input_type: str
    input_text: str
    created_at: datetime


class BlockedVisual(BaseModel):
    """One required visual of the current revision that no approved asset satisfies yet."""

    requirement_key: str
    concept: str
    category: str
    state: str
    reason: str
    demand_id: str | None = None


class StudioVideoDetail(BaseModel):
    video_id: str
    title: str
    family_slug: str
    topic_id: str
    preset_key: str
    language: str
    mode: str
    # ``git`` for a Video edited in video-editorial and only imported read-only.
    owner: str
    # A Video from a shadow schedule: it stops at the script gate until the owner promotes it.
    shadow: bool
    # Where the Video stops on its own: "publish" (the automatic private upload takes it) or
    # "ready" (the owner approves the publication in the Terbit tab). See workflow.stop_at_for.
    stop_at: Literal["ready", "publish"]
    # A destination of the preset's brand uploads privately without approval (``auto_private``).
    # Without one, a "publish" Video also waits for the owner at the publish approval.
    auto_private: bool
    editorial_status: str
    video_revision: int
    next_package_seq: int
    input: InputRow | None
    # Empty when every required visual is in place; the owner sees what waits and where to act.
    visual_wait: list[BlockedVisual] = []
    gates: list[GateRow]
    tasks: list[TaskRow]
    documents: list[DocumentRow]
    assets: list[AssetRow]
    production: dict[str, Any] | None
    progress: studio_progress.Progress | None
    cost_usd: float
    voice: dict[str, Any] | None


def _task_actions(status: str, superseded: bool = False) -> list[str]:
    """What the owner may do with a task in this state. ``cancel`` and ``retry`` match the API."""
    if superseded:
        # A later task of the same kind already succeeded: this one is history, not a next step.
        return []
    if status == "hold":
        return ["retry", "cancel"]
    if status == "queued":
        return ["cancel"]
    return []


@owner_router.get("/videos/{video_id}")
def owner_read_video(request: Request, video_id: str, who: CurrentOwner) -> StudioVideoDetail:
    """The Video's Studio state with its gates, tasks, latest documents, and production status."""
    with request.app.state.engine.connect() as conn:
        video = conn.execute(
            text(
                "SELECT v.*, f.title, f.family_slug, f.topic_id FROM studio_video v "
                "JOIN studio_family f USING (family_id) WHERE v.video_id = :v"
            ),
            {"v": video_id},
        ).one_or_none()
        if video is None:
            raise NotFoundError("No such Studio video", code="studio.video_not_found")
        first = conn.execute(
            text(
                "SELECT request_id, input_type, input_text, created_at FROM studio_request "
                "WHERE video_id = :v ORDER BY created_at LIMIT 1"
            ),
            {"v": video_id},
        ).one_or_none()
        gates = conn.execute(
            text(
                "SELECT gate, video_revision, status, decided_by, reason, "
                "COALESCE(report #> '{send,errors}', report #> '{server,problems}') AS problems, "
                "(SELECT array_agg(d ->> 'path') FROM jsonb_array_elements("
                "COALESCE(report -> 'documents', '[]'::jsonb)) d) AS document_gaps "
                "FROM studio_gate "
                "WHERE video_id = :v ORDER BY created_at"
            ),
            {"v": video_id},
        ).all()
        tasks = conn.execute(
            text(
                "SELECT task_id, kind, status, attempts, max_attempts, "  # noqa: S608 - static SQL only
                "CASE WHEN status IN ('hold', 'failed') THEN COALESCE(NULLIF(hold_reason, ''), "
                f"{LAST_CODE_SQL}) END AS hold_reason, "
                f"{LAST_CODE_SQL} AS hold_code, {SUPERSEDED_SQL} AS superseded, "
                "created_at, updated_at FROM studio_task t WHERE video_id = :v ORDER BY created_at"
            ),
            {"v": video_id},
        ).all()
        documents = conn.execute(
            text(
                "SELECT DISTINCT ON (path) path, kind, version FROM studio_document "
                "WHERE scope_type = 'video' AND scope_id = :v ORDER BY path, version DESC"
            ),
            {"v": video_id},
        ).all()
        assets = conn.execute(
            text(
                "SELECT path, role, locked, created_at FROM studio_asset "
                "WHERE scope_type = 'video' AND scope_id = :v AND superseded_by IS NULL "
                "ORDER BY path"
            ),
            {"v": video_id},
        ).all()
        cost_usd = conn.execute(
            text("SELECT COALESCE(sum(usd), 0) FROM studio_cost WHERE video_id = :v"),
            {"v": video_id},
        ).scalar_one()
        voice = conn.execute(
            text("SELECT defaults->'voice' FROM studio_preset WHERE preset_key = :p"),
            {"p": video.preset_key},
        ).scalar_one_or_none()
        brand = conn.execute(
            text("SELECT brand_id FROM studio_preset WHERE preset_key = :p"),
            {"p": video.preset_key},
        ).scalar_one_or_none()
        auto_private = brand is not None and any(
            d.enabled and d.auto_private
            for d in destinations.for_brand(destinations.list_all(conn), brand).values()
        )
        _, visual_wait = visuals.gate(conn, video_id, video.video_revision)
        production: dict[str, Any] | None
        try:
            production = videos.read(conn, video_id).model_dump(mode="json")
        except NotFoundError:
            production = None
        progress = studio_progress.read(conn, [video_id]).get(video_id)
        waiting = any(t.status == "queued" and t.kind in costs.AI_KINDS for t in tasks)
        over_limit = waiting and costs.holds(conn, video_id, video.preset_key, utcnow())
    return StudioVideoDetail(
        video_id=video_id,
        title=video.title,
        family_slug=video.family_slug,
        topic_id=video.topic_id,
        preset_key=video.preset_key,
        language=video.language,
        mode=video.mode,
        owner=video.owner,
        shadow=bool((video.gate_policy or {}).get("shadow")),
        stop_at="publish" if (video.gate_policy or {}).get("stop_at") == "publish" else "ready",
        auto_private=bool(auto_private),
        editorial_status=video.editorial_status,
        video_revision=video.video_revision,
        next_package_seq=video.next_package_seq,
        input=InputRow(**first._mapping) if first else None,
        visual_wait=[BlockedVisual(**item) for item in visual_wait],
        gates=[GateRow(**g._mapping) for g in gates],
        tasks=[
            TaskRow(
                **t._mapping,
                hold_help=hold_reasons.help_for(t.hold_code) if t.status == "hold" else None,
                over_limit=over_limit and t.status == "queued" and t.kind in costs.AI_KINDS,
                allowed_actions=_task_actions(t.status, t._mapping["superseded"]),
            )
            for t in tasks
        ],
        documents=[DocumentRow(**d._mapping) for d in documents],
        assets=[AssetRow(**a._mapping) for a in assets],
        production=production,
        progress=progress,
        cost_usd=float(cost_usd),
        voice=voice,
    )


class VoiceUsed(BaseModel):
    engine: str | None
    model: str | None
    voice: str | None
    nfe: int | None
    # ``render``: what the finished render spoke; ``workflow``: what the TTS task is set to;
    # ``setting``: the owner's voice profile (studio.tts.*) the next package will use.
    source: Literal["render", "workflow", "setting"]


class RendererUsed(BaseModel):
    name: str
    # ``render``: the renderer that made the video; ``bundle``: the one the package asks for.
    source: Literal["render", "bundle"]
    # The renderer the package asked for when it was not the one that ran: ``auto`` (the worker
    # picked it from what it carries) or a backend that was not available.
    requested: str | None = None
    # Why this backend: ``auto``, a capability gap named by the worker, or a producer note.
    reason: str | None = None


class RendererOption(BaseModel):
    """One backend as the deployed workers advertise it."""

    name: str
    available: bool
    # What this backend draws here (its own list, from the worker advertisement).
    features: list[str] = []
    templates: list[str] = []


class RendererOptions(BaseModel):
    """The backends Studio may ask for, plus ``auto`` resolved from these capabilities."""

    renderers: list[RendererOption]
    auto: bool = True


class CastMember(BaseModel):
    """One person of the Video and the model that draws them, as the render bundle records it."""

    id: str
    character: str | None = None
    # The registered model; null when the built-in figure draws this person.
    asset: str | None = None
    version: int | None = None
    # Why the first choice does not draw them, a stable code of ``runner/scripts/casting.py``.
    reason: str | None = None


class ProductionInfo(BaseModel):
    """Which voice, renderer, and picture models make the Video."""

    workflow_key: str | None
    tts: VoiceUsed | None
    renderer: RendererUsed | None
    # Models of the Video's AI pictures, from their provenance; empty when none is recorded.
    image_models: list[str] = []
    # The owner's voice profile: none set, set, incomplete (Libra without a voice) or invalid (a
    # value no worker accepts); the last two are not applied.
    voice_setting: Literal["none", "set", "incomplete", "invalid"] = "none"
    # The voice the owner chose for this Video; null means the global setting applies.
    tts_override: VoiceUsed | None = None
    # Other backends a render worker offers right now, for a recovery the owner can choose.
    renderer_alternatives: list[str] = []
    # Who draws each person of the Video's current render bundle; empty when it shows nobody.
    cast: list[CastMember] = []


MAX_BUNDLE_DOCUMENT = 2 * 1024 * 1024  # bundle.json is a few kilobytes


def _bundle_document(conn: Any, request: Request, video_id: str) -> dict[str, Any] | None:
    """``bundle.json`` of the Video's current render bundle, or None if it cannot be read."""
    row = conn.execute(
        text(
            "SELECT x.object_key, x.storage_provider FROM studio_asset a "
            "JOIN artifact x ON x.id = a.artifact_id WHERE a.scope_type = 'video' "
            "AND a.scope_id = :v AND a.path = :p AND a.superseded_by IS NULL"
        ),
        {"v": video_id, "p": f"videos/{video_id}/{studio_workflow.BUNDLE_PATH}"},
    ).one_or_none()
    if row is None or row.storage_provider != request.app.state.storage.provider:
        return None
    try:
        path = request.app.state.store.readable_path(row.object_key)
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("bundle.json")
            if info.file_size > MAX_BUNDLE_DOCUMENT:
                return None
            document = json.loads(archive.read(info))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, StorageError):
        return None
    return document if isinstance(document, dict) else None


def _bundle_renderer(document: dict[str, Any]) -> tuple[str, str | None] | None:
    """The renderer a bundle asks for and why it is not the one the setting asked for
    (``renderer_reason``), or None when it names an unknown one."""
    renderer = document.get("renderer", "remotion")
    reason = document.get("renderer_reason")
    if renderer not in app_settings.RENDERERS:
        return None
    return renderer, reason if isinstance(reason, str) and len(reason) <= 40 else None


def _bundle_cast(document: dict[str, Any]) -> list[CastMember]:
    """The people the bundle records; an entry this version cannot read is left out."""
    found = document.get("cast")
    members = []
    for entry in found if isinstance(found, list) else []:
        with suppress(ValidationError):
            members.append(CastMember.model_validate(entry))
    return members


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


@owner_router.get("/renderers")
def owner_renderers(request: Request, who: CurrentOwner) -> RendererOptions:
    """The render backends this deployment can draw with, as the workers advertise them.

    Settings shows the same list, so the owner sees what each backend draws here (its features and
    3D templates) before asking for one; ``auto`` is resolved at render time from the same data.
    """
    with request.app.state.engine.connect() as conn:
        options = studio_renderers.options(conn, request.app.state.execution.lease_seconds)
    return RendererOptions(renderers=[RendererOption(**option) for option in options])


@owner_router.get("/videos/{video_id}/production-info")
def owner_production_info(request: Request, video_id: str, who: CurrentOwner) -> ProductionInfo:
    """The voice and renderer of the latest production, or of the one the Video would start."""
    with request.app.state.engine.connect() as conn:
        if (
            conn.execute(
                text("SELECT 1 FROM studio_video WHERE video_id = :v"), {"v": video_id}
            ).first()
            is None
        ):
            raise NotFoundError("No such Studio video", code="studio.video_not_found")
        # A Studio package is sent with the Video's ID as its package ID.
        latest = conn.execute(
            text(
                "SELECT i.id, i.definition_version_id, w.key FROM intake_record r "
                "JOIN workflow_instance i ON i.id = r.workflow_instance_id "
                "JOIN workflow_definition w ON w.id = i.workflow_id "
                "WHERE r.package_id = :v ORDER BY r.created_at DESC LIMIT 1"
            ),
            {"v": video_id},
        ).one_or_none()
        rendered: dict[str, Any] = {}
        if latest is not None:
            key, version_id = latest.key, latest.definition_version_id
            rendered = (
                conn.execute(
                    text(
                        "SELECT x.provenance FROM artifact x "
                        "JOIN task_attempt a ON a.id = x.produced_by_attempt_id "
                        "JOIN task_instance t ON t.id = a.task_id "
                        "WHERE t.workflow_instance_id = :i AND x.provenance ? 'renderer' "
                        "ORDER BY x.created_at DESC LIMIT 1"
                    ),
                    {"i": latest.id},
                ).scalar_one_or_none()
                or {}
            )
        else:
            settings = request.app.state.settings
            key = app_settings.effective(
                conn, "intake.render_workflow_key", settings.intake_render_workflow_key
            ) or app_settings.effective(conn, "intake.workflow_key", settings.intake_workflow_key)
            version_id = conn.execute(
                text("SELECT active_version_id FROM workflow_definition WHERE key = :k"),
                {"k": key},
            ).scalar_one_or_none()
        stored = app_settings.stored(conn)
        override = conn.execute(
            text("SELECT tts_override FROM studio_video WHERE video_id = :v"), {"v": video_id}
        ).scalar_one()
        profile = override or studio_production.voice_profile(stored)
        parameters = conn.execute(
            text(
                "SELECT spec -> 'parameters' FROM workflow_version_node "
                "WHERE definition_version_id = :d AND task_type = 'media.tts' "
                "ORDER BY node_id LIMIT 1"
            ),
            {"d": version_id},
        ).scalar_one_or_none()
        document = _bundle_document(conn, request, video_id) or {}
        bundle = _bundle_renderer(document) if document and not rendered.get("renderer") else None
        models = studio_production.image_models(conn, video_id)
        alternatives = [
            option["name"]
            for option in studio_renderers.options(conn, request.app.state.execution.lease_seconds)
            if option["available"]
        ]
    return describe(
        key,
        rendered,
        parameters,
        bundle[0] if bundle else None,
        bundle_reason=bundle[1] if bundle else None,
        # Nothing sent yet: the next package speaks with the owner's profile, not the workflow's.
        planned=profile if latest is None else None,
        image_models=models,
        voice_setting=studio_production.voice_state(stored),
        override=override,
        alternatives=alternatives,
    ).model_copy(update={"cast": _bundle_cast(document)})


def describe(
    key: str | None,
    rendered: dict[str, Any],
    parameters: Any,
    bundle: str | None,
    *,
    bundle_reason: str | None = None,
    planned: dict[str, Any] | None = None,
    image_models: list[str] | None = None,
    voice_setting: Literal["none", "set", "incomplete", "invalid"] = "none",
    override: dict[str, Any] | None = None,
    alternatives: list[str] | None = None,
) -> ProductionInfo:
    """What the render spoke and drew wins over the owner's voice profile (before the first
    send), and that over what the workflow and the bundle ask for."""
    tts: VoiceUsed | None = None
    for found, source in (
        (rendered.get("narration"), "render"),
        (planned, "setting"),
        (parameters, "workflow"),
    ):
        if isinstance(found, dict) and _text(found.get("engine")):
            nfe = found.get("nfe")
            tts = VoiceUsed(
                engine=_text(found.get("engine")),
                model=_text(found.get("model")),
                voice=_text(found.get("voice")),
                nfe=nfe if isinstance(nfe, int) else None,
                source=source,  # type: ignore[arg-type]
            )
            break
    renderer: RendererUsed | None = None
    requested = _text(rendered.get("renderer_requested"))
    if _text(rendered.get("renderer")):
        renderer = RendererUsed(
            name=rendered["renderer"],
            source="render",
            requested=requested,
            reason=(
                _text(rendered.get("renderer_fallback"))
                or ("auto" if requested == "auto" else None)
                or bundle_reason
            ),
        )
    elif bundle:
        renderer = RendererUsed(name=bundle, source="bundle", requested=None, reason=bundle_reason)
    return ProductionInfo(
        workflow_key=key,
        tts=tts,
        renderer=renderer,
        renderer_alternatives=alternatives or [],
        image_models=image_models or [],
        voice_setting=voice_setting,
        tts_override=(
            VoiceUsed(
                engine=_text(override.get("engine")),
                model=_text(override.get("model")),
                voice=_text(override.get("voice")),
                nfe=override["nfe"] if isinstance(override.get("nfe"), int) else None,
                source="setting",
            )
            if override
            else None
        ),
    )
