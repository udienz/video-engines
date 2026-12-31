"""The submitter's HTTP surface: register assets, then submit the package that uses them."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from datetime import datetime
from typing import Annotated, Any
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Header, Path, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ve_api import auth_state, bootstrap, intake, intake_status, seed, videos
from ve_api.asset_store import store_asset
from ve_api.auth import CurrentSubmitter
from ve_api.config import ApiSettings
from ve_api.owner_auth import CurrentOwner, password_login, rate_limit
from ve_api.owner_auth import callback as owner_callback
from ve_api.owner_auth import login as owner_login
from ve_orchestrator import app_settings
from ve_orchestrator.definitions import authoring
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.instances import create_instance
from ve_persistence.schema import owner_session as owner_session_table
from ve_persistence.schema import workflow_definition, workflow_definition_version, workflow_draft
from ve_shared.errors import VideoEnginesError

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1")


class OwnerApiError(VideoEnginesError):
    http_status = 400


class WorkflowCreate(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")
    display_name: str = Field(min_length=1, max_length=256)
    description: str | None = None


class DraftPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    schema_version: int


class RollbackRequest(BaseModel):
    version_id: UUID
    reason: str | None = None


class InstanceRequest(BaseModel):
    request: dict[str, Any] = Field(default_factory=dict)


class OwnerSession(BaseModel):
    subject: str
    display_name: str
    csrf_token: str
    role: str
    method: str
    login: str | None = None


class OwnerEnvironment(BaseModel):
    """What this host runs, so the dashboard marks a rehearsal before and after signing in."""

    environment: str
    production: bool
    session_seconds: int
    auth_mode: str
    auth_methods: list[str]
    password_enabled: bool
    oidc_enabled: bool


class PasswordLogin(BaseModel):
    login: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


class FirstOwner(BaseModel):
    token: str = Field(min_length=1, max_length=128)
    login: str = Field(pattern=r"^[A-Za-z0-9._@-]{1,64}$")
    display_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class WorkflowCreated(BaseModel):
    workflow_id: UUID


class Draft(BaseModel):
    revision: int
    schema_version: int
    payload: dict[str, Any]


class DraftSaved(BaseModel):
    revision: int


class Published(BaseModel):
    version_id: UUID
    version_number: int


class Version(BaseModel):
    id: UUID
    version_number: int
    published_at: datetime


class RolledBack(BaseModel):
    changed: bool


class InstanceCreated(BaseModel):
    instance_id: UUID


@router.get(
    "/owner/login",
    status_code=302,
    response_class=RedirectResponse,
    responses={302: {"description": "Redirect to the authentik authorization endpoint"}},
    tags=["owner-auth"],
)
async def login(request: Request) -> RedirectResponse:
    return await owner_login(request)


@router.get(
    "/owner/callback",
    status_code=303,
    response_class=RedirectResponse,
    responses={303: {"description": "Set the owner session and redirect to the dashboard"}},
    tags=["owner-auth"],
)
async def login_callback(request: Request, code: str, state: str) -> RedirectResponse:
    try:
        return await owner_callback(request, code, state)
    except VideoEnginesError as exc:
        # A browser is the only caller of this route. Answering JSON leaves the owner on a page with
        # nothing to read and no way back, so send the reason code to the sign-in screen instead.
        return RedirectResponse(f"/#/masuk?{urlencode({'error': exc.code})}", status_code=303)


@router.get("/owner/session")
def owner_session(request: Request, who: CurrentOwner) -> OwnerSession:
    csrf = request.cookies.get("ve_owner_csrf")
    if not csrf:
        raise OwnerApiError("CSRF cookie is missing", code="auth.csrf_missing", http_status=401)
    return OwnerSession(
        subject=who.subject,
        display_name=who.display_name or request.app.state.settings.owner_display_name,
        csrf_token=csrf,
        role=who.role,
        method=who.method,
        login=who.login,
    )


@router.get("/owner/environment")
def owner_environment(request: Request) -> OwnerEnvironment:
    """What this host runs. Public: the sign-in page marks a rehearsal before anyone signs in."""
    settings: ApiSettings = request.app.state.settings
    with request.app.state.engine.connect() as conn:
        methods = auth_state.enabled_methods(conn, settings)
        mode = auth_state.auth_mode(conn, settings)
        session_seconds = app_settings.session_seconds(conn, settings.owner_session_seconds)
    return OwnerEnvironment(
        environment=settings.environment,
        production=settings.production,
        session_seconds=session_seconds,
        auth_mode=mode,
        auth_methods=methods,
        password_enabled="password" in methods,
        oidc_enabled="oidc" in methods,
    )


@router.post(
    "/owner/login/password",
    status_code=204,
    responses={401: {"description": "The login or passphrase is incorrect"}},
    tags=["owner-auth"],
)
def owner_password_login(request: Request, body: PasswordLogin) -> Response:
    return password_login(request, body.login, body.password)


@router.post("/setup/owner", status_code=204, tags=["owner-auth"])
def create_first_owner(request: Request, body: FirstOwner) -> Response:
    """Create the first owner with the one-time link the host printed, and sign them in."""
    rate_limit(request, "setup", 10)
    engine, settings = request.app.state.engine, request.app.state.settings
    bootstrap.bootstrap_owner(
        engine,
        login=body.login,
        display_name=body.display_name,
        password=body.password,
        setup_token=body.token,
    )
    if settings.seed_defaults:
        try:
            seed.run(engine, settings)
        except Exception:
            # The account is made; the next API start adds what is missing.
            log.exception("defaults not added after the first owner was created")
    return password_login(request, body.login, body.password)


@router.post("/owner/logout", status_code=204)
def owner_logout(request: Request, who: CurrentOwner) -> Response:
    token = request.cookies.get("ve_owner_session")
    if token:
        with request.app.state.engine.begin() as conn:
            conn.execute(
                owner_session_table.delete().where(
                    owner_session_table.c.token_sha256 == hashlib.sha256(token.encode()).hexdigest()
                )
            )
    response = Response(status_code=204)
    response.delete_cookie("ve_owner_session", path="/")
    response.delete_cookie("ve_owner_csrf", path="/")
    return response


@router.post("/owner/workflows", status_code=201)
def create_owner_workflow(
    request: Request, body: WorkflowCreate, who: CurrentOwner
) -> WorkflowCreated:
    try:
        with request.app.state.engine.begin() as conn:
            workflow_id = authoring.create_workflow(
                conn,
                key=body.key,
                display_name=body.display_name,
                description=body.description,
                actor=who.actor,
            )
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint != "uq_workflow_definition_key":
            raise
        raise ConflictError("Workflow key already exists", code="workflow.key_conflict") from None
    return WorkflowCreated(workflow_id=workflow_id)


def _owned_workflow(conn: Any, workflow_id: UUID, subject: str) -> Any:
    row = conn.execute(
        select(workflow_definition).where(
            workflow_definition.c.id == workflow_id, workflow_definition.c.owner_subject == subject
        )
    ).one_or_none()
    if row is None:
        from ve_orchestrator.errors import NotFoundError

        raise NotFoundError("Workflow not found", code="workflow.not_found")
    return row


@router.get("/owner/workflows/{workflow_id}/draft")
def get_draft(request: Request, response: Response, workflow_id: UUID, who: CurrentOwner) -> Draft:
    with request.app.state.engine.connect() as conn:
        _owned_workflow(conn, workflow_id, who.subject)
        row = (
            conn.execute(select(workflow_draft).where(workflow_draft.c.workflow_id == workflow_id))
            .mappings()
            .one_or_none()
        )
    if row is None:
        from ve_orchestrator.errors import NotFoundError

        raise NotFoundError("Draft not found", code="draft.not_found")
    response.headers["ETag"] = f'"{row["revision"]}"'
    return Draft(
        revision=row["revision"], schema_version=row["schema_version"], payload=row["payload"]
    )


@router.put("/owner/workflows/{workflow_id}/draft")
def put_draft(
    request: Request,
    response: Response,
    workflow_id: UUID,
    body: DraftPayload,
    who: CurrentOwner,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> DraftSaved:
    if if_match is None:
        raise OwnerApiError("If-Match is required", code="draft.if_match_required", http_status=428)
    expected = None if if_match == "*" else _parse_revision_etag(if_match)
    with request.app.state.engine.begin() as conn:
        _owned_workflow(conn, workflow_id, who.subject)
        revision = authoring.save_draft(
            conn,
            workflow_id=workflow_id,
            payload=body.model_dump(),
            expected_revision=expected,
            actor=who.actor,
        )
    response.headers["ETag"] = f'"{revision}"'
    return DraftSaved(revision=revision)


@router.post("/owner/workflows/{workflow_id}/publish")
def publish(
    request: Request,
    workflow_id: UUID,
    who: CurrentOwner,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Published:
    if if_match is None:
        raise OwnerApiError("If-Match is required", code="draft.if_match_required", http_status=428)
    expected_revision = _parse_revision_etag(if_match)
    with request.app.state.engine.begin() as conn:
        _owned_workflow(conn, workflow_id, who.subject)
        result = authoring.publish_draft(
            conn, workflow_id=workflow_id, expected_revision=expected_revision, actor=who.actor
        )
    return Published(version_id=result.id, version_number=result.version_number)


def _parse_revision_etag(value: str) -> int:
    match = re.fullmatch(r'"(0|[1-9][0-9]*)"', value)
    if match is None:
        raise OwnerApiError("If-Match is not a draft revision ETag", code="draft.etag_invalid")
    return int(match.group(1))


@router.get("/owner/workflows/{workflow_id}/versions")
def list_versions(request: Request, workflow_id: UUID, who: CurrentOwner) -> list[Version]:
    with request.app.state.engine.connect() as conn:
        _owned_workflow(conn, workflow_id, who.subject)
        rows = (
            conn.execute(
                select(workflow_definition_version)
                .where(workflow_definition_version.c.workflow_id == workflow_id)
                .order_by(workflow_definition_version.c.version_number)
            )
            .mappings()
            .all()
        )
    return [
        Version(
            id=row["id"],
            version_number=row["version_number"],
            published_at=row["published_at"],
        )
        for row in rows
    ]


@router.post("/owner/workflows/{workflow_id}/rollback")
def rollback(
    request: Request, workflow_id: UUID, body: RollbackRequest, who: CurrentOwner
) -> RolledBack:
    with request.app.state.engine.begin() as conn:
        _owned_workflow(conn, workflow_id, who.subject)
        changed = authoring.reactivate_version(
            conn,
            workflow_id=workflow_id,
            version_id=body.version_id,
            actor=who.actor,
            reason=body.reason,
        )
    return RolledBack(changed=changed)


@router.post("/owner/workflows/{workflow_id}/instances", status_code=201)
def create_owner_instance(
    request: Request, workflow_id: UUID, body: InstanceRequest, who: CurrentOwner
) -> InstanceCreated:
    with request.app.state.engine.begin() as conn:
        workflow = _owned_workflow(conn, workflow_id, who.subject)
        instance_id = create_instance(conn, workflow.key, actor=who.actor, request=body.request)
    return InstanceCreated(instance_id=instance_id)


ARTIFACT_TYPE = r"^[a-z][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)+$"


@router.put("/assets/{sha256}")
async def register_asset(
    request: Request,
    response: Response,
    who: CurrentSubmitter,
    sha256: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")],
    artifact_type: Annotated[str, Query(max_length=128, pattern=ARTIFACT_TYPE)],
    content_type: Annotated[str | None, Header(max_length=128)] = None,
) -> dict[str, Any]:
    """Upload one asset as the raw request body. Repeating it returns the same artifact."""
    asset = await store_asset(
        request,
        sha256=sha256,
        artifact_type=artifact_type,
        content_type=content_type,
        actor=who.actor,
    )
    response.status_code = 201 if asset.created else 200
    return {
        "artifact_id": str(asset.artifact_id),
        "artifact_type": asset.artifact_type,
        "sha256": asset.sha256,
        "size_bytes": asset.size_bytes,
        "artifact_ref": f"artifact:{asset.artifact_id}@sha256:{asset.sha256}",
    }


@router.post("/intake")
async def submit_package(request: Request, who: CurrentSubmitter) -> JSONResponse:
    """Accept one package revision. The reply is an ``intake-result`` v1 document."""
    settings: ApiSettings = request.app.state.settings
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > settings.intake_max_body_bytes:
            raise UnprocessableError(
                "The request is larger than the configured limit",
                code="intake.too_large",
                http_status=413,
            )
    with request.app.state.engine.connect() as conn:
        workflow_key = app_settings.effective(
            conn, "intake.workflow_key", settings.intake_workflow_key
        )
        render_workflow_key = app_settings.effective(
            conn, "intake.render_workflow_key", settings.intake_render_workflow_key
        )
    outcome = await asyncio.to_thread(
        intake.submit,
        intake.Intake(
            engine=request.app.state.engine,
            store=request.app.state.store,
            provider=request.app.state.storage.provider,
            workflow_key=workflow_key,
            render_workflow_key=render_workflow_key,
        ),
        bytes(body),
        actor=who.actor,
        credential_id=who.credential_id,
    )
    return JSONResponse(
        status_code=outcome.http_status,
        content=outcome.result.model_dump(mode="json", exclude_none=True),
    )


@router.get("/intake/{package_id}/{revision}")
async def package_status(
    request: Request,
    who: CurrentSubmitter,
    package_id: Annotated[str, Path(min_length=1, max_length=200)],
    revision: Annotated[str, Path(min_length=1, max_length=200)],
) -> intake_status.IntakeStatus:
    """Where a package this credential sent stands. Another package looks like a missing one."""

    def read() -> intake_status.IntakeStatus:
        with request.app.state.engine.connect() as conn:
            return intake_status.read(conn, package_id, revision, who.credential_id)

    return await asyncio.to_thread(read)


@router.get("/videos/{video_id}")
async def video_status(
    request: Request,
    who: CurrentSubmitter,
    video_id: Annotated[str, Path(min_length=1, max_length=64)],
) -> videos.VideoStatus:
    """A video and every package revision of it, for any submitter."""

    def read() -> videos.VideoStatus:
        with request.app.state.engine.connect() as conn:
            return videos.read(conn, video_id)

    return await asyncio.to_thread(read)
