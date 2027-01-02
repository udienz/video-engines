"""Settings the owner manages in the dashboard: destinations, credentials, and options.

Design: docs/decisions/mvp-publishing-destinations.md and mvp-managed-configuration.md.
Every route needs the owner session, writes also need Origin and CSRF (``CurrentOwner``).
A credential is write-only: no response carries it, and the audit events record only that it
was set or cleared.
"""

from __future__ import annotations

import os
import time
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, SecretStr, StringConstraints, field_validator

from ve_api import chat_routes, image_routes, vision_routes
from ve_api.owner_auth import CurrentOwner
from ve_api.studio import production
from ve_api.visual_assets.router_client import RouterError
from ve_contracts import protection as protection_contract
from ve_contracts.narration import (
    F5_NFE_DEFAULT,
    LIBRA_LANGUAGES,
    LIBRA_VOICES,
    NFE_MAX,
    NFE_MIN,
    VOICE_MODELS,
)
from ve_orchestrator import (
    app_settings,
    credentials,
    destinations,
    instagram,
    notifications,
    publish_metadata,
)
from ve_orchestrator.app_settings import DEFINITIONS
from ve_orchestrator.errors import NotFoundError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.publication import UPLOAD_PLATFORMS
from ve_orchestrator.vault import VaultOpenError, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.schema import ACCOUNT_PLATFORMS, PUBLISHING_PLATFORMS

router = APIRouter(prefix="/v1/owner", tags=["owner-configuration"])

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]
Platform = Literal[PUBLISHING_PLATFORMS]  # type: ignore[valid-type]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Readiness = Literal["ready", "disabled", "credential_missing", "credential_rejected"]

# Credentials that are not tied to a destination: name to the label the dashboard shows.
SERVICE_CREDENTIALS = {
    "notify.telegram_bot_token": "Telegram bot token (HOLD notifications)",
    "notify.webhook_url": "Notification webhook URL",
    "backup.restic_password": "Restic repository password (backup)",
    "youtube.client_id": "Google OAuth client ID (YouTube)",
    "youtube.client_secret": "Google OAuth client secret (YouTube)",
    instagram.APP_ID: "Meta app ID (Instagram)",
    instagram.APP_SECRET: "Meta app secret (Instagram)",
    instagram.LOGIN_CONFIG_ID: "Facebook Login for Business configuration ID (Instagram)",
    "footage.pexels_api_key": "Pexels API key (stock footage)",
    "footage.pixabay_api_key": "Pixabay API key (stock footage)",
    "visual.acquire_router_api_key": "Acquisition router API key (Visual: Akuisisi)",
    "visual.smithsonian_api_key": "Smithsonian Open Access (optional, api.data.gov/signup)",
    "visual.sketchfab_api_token": "Sketchfab API token (sketchfab.com/settings/password)",
    production.IMAGE_KEY: "Image router API key (Studio AI pictures)",
    production.FALLBACK_KEY: "Second image provider API key (Studio AI pictures)",
}
# Credentials that also live as a file on the host and as a copy outside the server, because
# restoring from a backup must not depend on the database. See
# docs/decisions/mvp-managed-configuration.md.
NEEDS_COPIES = frozenset({"backup.restic_password"})


# Where a stored key is sent. Only the owner may change these: whoever picks the address receives
# the key, so an operator who may not read credentials may not redirect them either.
OWNER_ONLY_SETTINGS = frozenset(
    {
        "studio.image.base_url",
        app_settings.FALLBACK_URL_KEY,
        "visual.acquire.router_base_url",
    }
)


class DestinationOut(BaseModel):
    id: str
    platform: Platform
    brand_id: str
    # It takes the videos of every brand that has no destination of its own on this platform.
    serves_every_brand: bool
    label: str
    enabled: bool
    # An automatic private upload is allowed here, without a per-video approval.
    auto_private: bool
    readiness: Readiness
    credential_updated_at: datetime | None
    # Values for fields the handoff leaves empty: license, embeddable, and so on.
    defaults: dict[str, str | bool | int]
    # The shared account it publishes through, on a platform where the login is shared.
    account_id: str | None


class DestinationCreate(BaseModel):
    id: Identifier
    platform: Platform
    # Left out, the destination serves every brand. Name one to limit it to that brand.
    brand_id: Identifier | None = None
    label: Label
    # The shared account to publish through, where the platform has one.
    account_id: Identifier | None = None


class DestinationChange(BaseModel):
    label: Label | None = None
    enabled: bool | None = None
    auto_private: bool | None = None
    # A name with a null value is removed from the defaults.
    defaults: dict[str, str | bool | int | None] | None = None
    account_id: Identifier | None = None


class CredentialIn(BaseModel):
    value: SecretStr

    @field_validator("value")
    @classmethod
    def _clean(cls, secret: SecretStr) -> SecretStr:
        """A pasted value often ends in a newline or a space, which the platform would refuse."""
        text = secret.get_secret_value().strip()
        if not text or len(text.encode()) > credentials.MAX_VALUE_BYTES:
            raise ValueError("a value of 1 to 8000 bytes")
        return SecretStr(text)


Freshness = Literal["current", "stale", "never"]


class CredentialState(BaseModel):
    name: str
    label: str
    present: bool
    updated_at: datetime | None
    # Only for a credential that needs copies: is the file on the host, and the owner's
    # confirmation of a copy outside the server, as new as the value?
    file_copy: Freshness | None = None
    outside_copy: Freshness | None = None


class ManagedSetting(BaseModel):
    key: str
    group: str
    description: str
    hint: str
    stored: str | None
    environment: str | None
    effective: str | None
    allowed_values: list[str] | None = None
    kind: str
    default: str | None = None
    nullable: bool = True
    required: bool = False
    scope: list[str] = ["read", "write", "reset"]
    recovery: str | None = None
    # How the dashboard presents it (``setting_labels``): where, how prominent, in plain words.
    category: str
    level: str
    title: str
    help: str = ""
    unit: str = ""
    # Where the effective value comes from: the owner's choice, the environment, or the default.
    source: str


class ManagedSettingIn(BaseModel):
    """``None`` clears the stored value, so the environment value applies again."""

    value: str | None = Field(default=None, max_length=200)


class VoiceEngineOption(BaseModel):
    engine: str
    # The one model the engine's worker offers.
    model: str
    # The preset voices of the engine; empty when it has none (Libra only).
    voices: list[str]
    # Legacy response hint; production options expose Libra only.
    uses_nfe: bool


class ProductionOptions(BaseModel):
    """The values the Studio production settings accept, for the dashboard's dropdowns.

    They come from the same constants the settings are checked against, so the form cannot offer
    what the API refuses.
    """

    voice_engines: list[VoiceEngineOption]
    nfe_min: int
    nfe_max: int
    nfe_default: int
    renderers: list[str]
    image_strategies: list[str]
    # Platforms with an uploader in the control plane; a destination on any other one is listed
    # but never uploaded, so the form does not offer it.
    publishing_platforms: list[str]
    # Platforms whose destinations publish through a shared account.
    account_platforms: list[str]
    caption_max_chars: int
    thumb_offset_min_ms: int
    thumb_offset_max_ms: int
    # The ISO codes the narration model speaks, which a Studio request may name.
    languages: list[str]


class VaultState(BaseModel):
    available: bool


def _destination(d: destinations.Destination) -> DestinationOut:
    return DestinationOut(
        id=d.id,
        platform=d.platform,
        brand_id=d.brand_id,
        serves_every_brand=d.brand_id == destinations.EVERY_BRAND,
        label=d.label,
        enabled=d.enabled,
        auto_private=d.auto_private,
        defaults=d.defaults,
        account_id=d.account_id,
        readiness=d.readiness,
        credential_updated_at=(
            datetime.fromisoformat(d.credential_updated_at) if d.credential_updated_at else None
        ),
    )


@router.get("/destinations")
def list_destinations(request: Request, who: CurrentOwner) -> list[DestinationOut]:
    with request.app.state.engine.connect() as conn:
        return [_destination(d) for d in destinations.list_all(conn)]


@router.post("/destinations", status_code=201)
def create_destination(
    request: Request, body: DestinationCreate, who: CurrentOwner
) -> DestinationOut:
    with request.app.state.engine.begin() as conn:
        created = destinations.create(
            conn,
            destination_id=body.id,
            platform=body.platform,
            brand_id=body.brand_id or destinations.EVERY_BRAND,
            label=body.label,
            actor=who.actor,
        )
        if body.account_id is not None:
            created = destinations.change(
                conn, body.id, actor=who.actor, account_id=body.account_id
            )
    return _destination(created)


@router.patch("/destinations/{destination_id}")
def change_destination(
    request: Request, destination_id: Identifier, body: DestinationChange, who: CurrentOwner
) -> DestinationOut:
    with request.app.state.engine.begin() as conn:
        changed = destinations.change(
            conn,
            destination_id,
            actor=who.actor,
            label=body.label,
            enabled=body.enabled,
            auto_private=body.auto_private,
            defaults=body.defaults,
            account_id=body.account_id,
        )
    return _destination(changed)


@router.delete("/destinations/{destination_id}", status_code=204)
def delete_destination(request: Request, destination_id: Identifier, who: CurrentOwner) -> None:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        destinations.remove(conn, destination_id, actor=who.actor)


@router.put("/destinations/{destination_id}/credential")
def set_destination_credential(
    request: Request, destination_id: Identifier, body: CredentialIn, who: CurrentOwner
) -> DestinationOut:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        if destinations.get(conn, destination_id).platform in ACCOUNT_PLATFORMS:
            raise UnprocessableError(
                "This platform signs in through a shared account, not per destination",
                code="destination.uses_account",
            )
        credentials.store(
            conn,
            request.app.state.vault,
            credentials.destination_credential_name(destination_id),
            body.value.get_secret_value(),
            actor=who.actor,
        )
        return _destination(destinations.get(conn, destination_id))


@router.delete("/destinations/{destination_id}/credential")
def clear_destination_credential(
    request: Request, destination_id: Identifier, who: CurrentOwner
) -> DestinationOut:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        destinations.get(conn, destination_id)
        credentials.clear(
            conn, credentials.destination_credential_name(destination_id), actor=who.actor
        )
        return _destination(destinations.get(conn, destination_id))


@router.get("/credentials")
def list_credentials(request: Request, who: CurrentOwner) -> list[CredentialState]:
    who.require_owner()
    with request.app.state.engine.connect() as conn:
        stored = credentials.present(conn)
        kept = credentials.copies(conn)
    return [
        CredentialState(
            name=name,
            label=label,
            present=name in stored,
            updated_at=datetime.fromisoformat(stored[name]) if name in stored else None,
            file_copy=kept[name].file if name in NEEDS_COPIES and name in kept else None,
            outside_copy=kept[name].confirmation if name in NEEDS_COPIES and name in kept else None,
        )
        for name, label in SERVICE_CREDENTIALS.items()
    ]


def _known(name: str) -> str:
    if name not in SERVICE_CREDENTIALS:
        raise NotFoundError("No credential with this name", code="credential.not_found")
    return name


@router.put("/credentials/{name}", status_code=204)
def set_credential(request: Request, name: str, body: CredentialIn, who: CurrentOwner) -> None:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        credentials.store(
            conn,
            request.app.state.vault,
            _known(name),
            body.value.get_secret_value(),
            actor=who.actor,
        )


@router.delete("/credentials/{name}", status_code=204)
def clear_credential(request: Request, name: str, who: CurrentOwner) -> None:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        credentials.clear(conn, _known(name), actor=who.actor)


@router.post("/credentials/{name}/confirm", status_code=204)
def confirm_credential(request: Request, name: str, who: CurrentOwner) -> None:
    """The owner says a copy exists outside the server (a password manager)."""
    who.require_owner()
    if _known(name) not in NEEDS_COPIES:
        raise NotFoundError("This credential has no outside copy", code="credential.not_found")
    with request.app.state.engine.begin() as conn:
        credentials.confirm(conn, name, actor=who.actor)


@router.get("/vault")
def vault_state(request: Request, who: CurrentOwner) -> VaultState:
    who.require_owner()
    return VaultState(available=request.app.state.vault is not None)


def _host_allows_publishing() -> bool:
    """What the host says alone, without the owner's pause: false means it cannot be turned on."""
    raw = os.environ.get("VE_PUBLISHING_ENABLED", "true").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def environment_values(request: Request) -> dict[str, str | None]:
    settings = request.app.state.settings
    visual = request.app.state.visual
    values: dict[str, str | None] = {
        "publish.youtube.privacy": app_settings.PRIVACY_DEFAULT,
        "studio.publish.privacy": app_settings.STUDIO_PUBLISH_PRIVACY,
        app_settings.SKILL_REPAIR_KEY: str(app_settings.SKILL_REPAIR_DEFAULT),
        app_settings.SESSION_LIMIT_KEY: str(app_settings.SESSION_LIMIT_DEFAULT),
        app_settings.PUBLISHING_SWITCH_KEY: "true" if _host_allows_publishing() else "false",
        app_settings.SESSION_HOURS_KEY: str(settings.owner_session_seconds // 3600),
        app_settings.LONG_LIMIT_KEY: str(app_settings.LONG_LIMIT_DEFAULT),
        app_settings.SUBMISSION_LIMIT_KEY: str(app_settings.SUBMISSION_LIMIT_DEFAULT),
        app_settings.AI_PRICE_KEY: str(app_settings.AI_PRICE_DEFAULT),
        app_settings.VIDEO_TOKENS_KEY: str(app_settings.VIDEO_TOKENS_DEFAULT),
        "studio.image.strategy": app_settings.IMAGE_STRATEGY_DEFAULT,
        "studio.render.renderer": app_settings.RENDERER_DEFAULT,
        app_settings.NEARBY_PICTURE_KEY: "true",
        app_settings.ANIMATION_2D_KEY: app_settings.text_of(settings.studio_animation_2d_enabled),
        "publish.youtube.category_id": app_settings.CATEGORY_DEFAULT,
        app_settings.TIKTOK_ENABLED_KEY: "false",
        app_settings.TIKTOK_MEDIA_ORIGIN_KEY: None,
        app_settings.TIKTOK_MEDIA_TTL_KEY: str(app_settings.TIKTOK_MEDIA_TTL_DEFAULT),
        "protection.logo.width_percent": app_settings.text_of(
            protection_contract.WIDTH_PERCENT_DEFAULT
        ),
        "protection.logo.opacity": app_settings.text_of(protection_contract.OPACITY_DEFAULT),
        "intake.workflow_key": settings.intake_workflow_key,
        "intake.render_workflow_key": settings.intake_render_workflow_key,
        **{k: app_settings.text_of(v) for k, v in app_settings.NOTIFY_DEFAULTS.items()},
        "notify.telegram_chat_id": request.app.state.notify_environment.telegram_chat_id,
        "notify.dashboard_base_url": request.app.state.notify_environment.dashboard_base_url,
        app_settings.ACQUIRE_TOKENS_KEY: str(visual.acquire_max_tokens),
        app_settings.ACQUIRE_MINUTES_KEY: str(max(1, visual.acquire_max_active_seconds // 60)),
        app_settings.ACQUIRE_DOWNLOAD_KEY: str(visual.acquire_max_download_bytes // 1024**2),
        app_settings.GATE_MEMORY_KEY: (
            None
            if visual.min_available_memory_bytes is None
            else str(max(1, visual.min_available_memory_bytes // 1024**3))
        ),
        app_settings.GATE_DISK_KEY: str(max(1, visual.min_free_disk_bytes // 1024**3)),
        app_settings.IMPORT_ITEMS_KEY: str(visual.max_batch_items),
        app_settings.IMPORT_FILE_KEY: str(visual.max_item_bytes // 1024**2),
        app_settings.IMPORT_TEXTURE_KEY: str(visual.max_texture_dimension),
        app_settings.PREVIEW_SECONDS_KEY: f"{visual.preview_seconds:g}",
        app_settings.PREVIEW_SIZE_KEY: f"{visual.preview_width}x{visual.preview_height}",
        "visual.acquire.enabled": app_settings.text_of(request.app.state.visual.acquire_enabled),
        "visual.acquire.router_base_url": request.app.state.visual.acquire_router_base_url or None,
        "visual.acquire.router_model": request.app.state.visual.acquire_router_model or None,
        **{
            app_settings.MODEL3D_PREFIX + name: app_settings.text_of(value)
            for name, value in asdict(app_settings.Model3D()).items()
        },
    }
    execution = request.app.state.execution
    for key in DEFINITIONS:
        if key.startswith(app_settings.TIMEOUT_PREFIX):
            name = key.removeprefix(app_settings.TIMEOUT_PREFIX)
            values[key] = app_settings.text_of(execution.timeouts_seconds.get(name))
        elif key.startswith(app_settings.EXEC_PREFIX):
            values[key] = app_settings.text_of(getattr(execution, key.removeprefix("exec.")))
    return values


@router.get("/managed-settings")
def list_managed_settings(request: Request, who: CurrentOwner) -> list[ManagedSetting]:
    env = environment_values(request)
    with request.app.state.engine.connect() as conn:
        stored = app_settings.stored(conn)

    def present(key: str, d: app_settings.Definition) -> ManagedSetting:
        shown = app_settings.label(key)
        value = app_settings.text_of(stored.get(key))
        return ManagedSetting(
            key=key,
            group=d.group,
            description=d.description,
            hint=d.hint,
            stored=value,
            environment=env.get(key),
            effective=app_settings.text_of(stored.get(key, env.get(key))),
            allowed_values=list(d.allowed_values) if d.allowed_values is not None else None,
            kind=d.kind,
            default=app_settings.text_of(d.default),
            nullable=d.nullable,
            required=d.required,
            scope=list(d.scope),
            recovery=d.recovery,
            category=shown.category,
            level=shown.level,
            title=shown.title,
            help=shown.help,
            unit=shown.unit,
            source="ui" if value is not None else "environment" if env.get(key) else "default",
        )

    return [
        present(key, d)
        for key, d in DEFINITIONS.items()
        if d.group != app_settings.HUMANOID_GROUP  # /visual-assets/humanoids reads and writes these
    ]


@router.get("/production-options")
def production_options(who: CurrentOwner) -> ProductionOptions:
    return ProductionOptions(
        voice_engines=[
            VoiceEngineOption(
                engine=engine,
                model=model,
                voices=list(LIBRA_VOICES) if engine == "libra" else [],
                uses_nfe=False,
            )
            for engine, model in VOICE_MODELS.items()
        ],
        nfe_min=NFE_MIN,
        nfe_max=NFE_MAX,
        nfe_default=F5_NFE_DEFAULT,
        renderers=list(app_settings.RENDERERS),
        image_strategies=list(app_settings.IMAGE_STRATEGIES),
        publishing_platforms=list(UPLOAD_PLATFORMS),
        account_platforms=list(ACCOUNT_PLATFORMS),
        caption_max_chars=instagram.CAPTION_CHARS,
        thumb_offset_min_ms=publish_metadata.NUMBER_FIELDS["thumb_offset_ms"][0],
        thumb_offset_max_ms=publish_metadata.NUMBER_FIELDS["thumb_offset_ms"][1],
        languages=list(LIBRA_LANGUAGES),
    )


@router.put("/managed-settings/{key}", status_code=204)
def set_managed_setting(
    request: Request, key: str, body: ManagedSettingIn, who: CurrentOwner
) -> None:
    if key in OWNER_ONLY_SETTINGS:
        who.require_owner()
    if key.startswith("studio.humanoid."):
        # A version is checked against its stored bytes, which only its own route does.
        raise UnprocessableError(
            "Choose the character in Visual Asset Studio", code="setting.managed_elsewhere"
        )
    value = body.value.strip() if body.value is not None else None
    with request.app.state.engine.begin() as conn:
        app_settings.put(conn, key, value or None, actor=who.actor)


class ZernioCredentialState(BaseModel):
    configured: bool
    updated_at: datetime | None = None


zernio_router = APIRouter(prefix="/v1/owner/zernio", tags=["owner-configuration"])


@zernio_router.get("/credential")
def zernio_credential_state(request: Request, who: CurrentOwner) -> ZernioCredentialState:
    """Readback status only: never the API key, never a provider call."""
    who.require_owner()
    with request.app.state.engine.connect() as conn:
        state = credentials.zernio_key_status(conn)
    return ZernioCredentialState(
        configured=bool(state["configured"]),
        updated_at=state["updated_at"],  # type: ignore[arg-type]
    )


@zernio_router.put("/credential", status_code=204)
def set_zernio_credential(request: Request, body: CredentialIn, who: CurrentOwner) -> None:
    """Save or replace the Zernio API key write-only; zero external calls."""
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        credentials.store_zernio_key(
            conn, request.app.state.vault, body.value.get_secret_value(), actor=who.actor
        )


@zernio_router.delete("/credential", status_code=204)
def clear_zernio_credential(request: Request, who: CurrentOwner) -> None:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        credentials.clear(conn, credentials.ZERNIO_CREDENTIAL_NAME, actor=who.actor)


class NotificationTestResult(BaseModel):
    outcome: Literal["sent", "failed", "no_channel"]
    # The senders that were tried ("telegram", "webhook"); empty when nothing is configured.
    channels: list[str]
    notification_id: int | None
    error_code: str | None


@router.post("/notifications/test")
def send_test_notification(request: Request, who: CurrentOwner) -> NotificationTestResult:
    """Send one test message through the same senders as every other notification."""
    now = utcnow()
    with request.app.state.engine.begin() as conn:
        settings = notifications.resolved_settings(
            conn, request.app.state.notify_environment, request.app.state.vault
        )
        with request.app.state.http_factory() as http:
            senders = notifications.senders_from_settings(settings, http)
            channels = [sender.name for sender in senders]
            notification_id: int | None = None
            error: str | None = None
            if senders:  # with no channel there is nothing to test, and no row to leave pending
                notification_id = notifications.enqueue_test(conn, now=now)
                error = notifications.send_now(conn, notification_id, senders, settings, now=now)
        outcome: Literal["sent", "failed", "no_channel"] = (
            "no_channel" if not senders else "failed" if error else "sent"
        )
        audit.record(
            conn,
            actor=who.actor,
            action="notification.test",
            entity_type="notification",
            entity_id=str(notification_id) if notification_id else "none",
            after={"outcome": outcome, "channels": channels, "error_code": error},
        )
    return NotificationTestResult(
        outcome=outcome, channels=channels, notification_id=notification_id, error_code=error
    )


class ImageRouterTestResult(BaseModel):
    outcome: Literal["ok", "failed"]
    # image.base_url_missing, image.key_missing, image.key_unreadable, image.unreachable,
    # image.key_rejected, image.http_error, image.bad_response, image.model_not_image
    error_code: str | None
    # The model ids the router lists, for the model field; empty when the test failed.
    models: list[str]


@router.get("/model3d-vision-route")
def read_model3d_vision_route(
    request: Request, who: CurrentOwner
) -> vision_routes.VisionRouteSettings:
    who.require_owner()
    state = request.app.state
    with state.engine.connect() as conn:
        return vision_routes.view(conn, state.vault, state.visual)


@router.put("/model3d-vision-route", status_code=204)
def save_model3d_vision_route(
    request: Request, body: vision_routes.VisionRouteInput, who: CurrentOwner
) -> None:
    who.require_owner()
    state = request.app.state
    with state.engine.begin() as conn:
        vision_routes.save(conn, state.vault, body, who.actor)


@router.delete("/model3d-vision-route", status_code=204)
def clear_model3d_vision_route(request: Request, who: CurrentOwner) -> None:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        vision_routes.clear(conn, who.actor)


@router.post("/model3d-vision-route/models")
def list_model3d_vision_models(
    request: Request,
    who: CurrentOwner,
    body: vision_routes.VisionModelsInput | None = None,
) -> vision_routes.VisionModelsResult:
    who.require_owner()
    state = request.app.state
    with state.engine.connect() as conn:
        candidate = vision_routes.candidate(conn, state.vault, state.visual, body)
    if candidate.error_code:
        return vision_routes.VisionModelsResult(
            outcome="failed", error_code=candidate.error_code, models=[]
        )
    try:
        with state.http_factory() as http:
            models = vision_routes.fetch_models(http, candidate.base_url, candidate.api_key)
    except RouterError as exc:
        return vision_routes.VisionModelsResult(outcome="failed", error_code=exc.code, models=[])
    return vision_routes.VisionModelsResult(outcome="ok", error_code=None, models=models)


@router.post("/model3d-vision-route/test")
def test_model3d_vision_route(
    request: Request,
    who: CurrentOwner,
    body: vision_routes.VisionRouteInput | None = None,
) -> vision_routes.VisionTestResult:
    who.require_owner()
    state = request.app.state
    with state.engine.connect() as conn:
        candidate = vision_routes.candidate(conn, state.vault, state.visual, body)
    if candidate.error_code:
        return vision_routes.VisionTestResult(
            outcome="failed",
            error_code=candidate.error_code,
            model=candidate.model,
            source=candidate.source,
            latency_ms=0,
            vision_verified=False,
        )
    started = time.monotonic()
    try:
        vision_routes.run_probe(
            candidate,
            rng=getattr(state, "vision_probe_rng", None),
            transport=getattr(state, "vision_probe_transport", None),
        )
    except RouterError as exc:
        return vision_routes.VisionTestResult(
            outcome="failed",
            error_code=vision_routes.vision_error_code(exc),
            model=candidate.model,
            source=candidate.source,
            latency_ms=vision_routes.elapsed_ms(started),
            vision_verified=False,
        )
    return vision_routes.VisionTestResult(
        outcome="ok",
        error_code=None,
        model=candidate.model,
        source=candidate.source,
        latency_ms=vision_routes.elapsed_ms(started),
        vision_verified=True,
    )


@router.get("/chat-routes")
def read_chat_routes(request: Request, who: CurrentOwner) -> chat_routes.ChatSettings:
    who.require_owner()
    state = request.app.state
    with state.engine.connect() as conn:
        return chat_routes.view(conn, state.vault, state.visual)


@router.put("/chat-routes", status_code=204)
def save_chat_routes(request: Request, body: chat_routes.Routes, who: CurrentOwner) -> None:
    who.require_owner()
    state = request.app.state
    with state.engine.begin() as conn:
        chat_routes.save(conn, state.vault, state.visual, body, who.actor)


@router.post("/chat-routes/test")
def verify_chat_route(
    request: Request, body: chat_routes.RouteProbe, who: CurrentOwner
) -> ImageRouterTestResult:
    who.require_owner()
    state = request.app.state
    with state.engine.connect() as conn:
        row = chat_routes.materialize(conn, state.vault, state.visual, [body])[0]
    try:
        with state.http_factory() as http:
            models = production.list_models(http, row["base_url"], row["api_key"])
    except production.RouterTestError as exc:
        return ImageRouterTestResult(
            outcome="failed", error_code=exc.code.replace("image.", "chat."), models=[]
        )
    return ImageRouterTestResult(
        outcome="ok", error_code=None, models=[m for m in models if row["api_key"] not in m]
    )


@router.get("/image-routes")
def read_image_routes(request: Request, who: CurrentOwner) -> image_routes.ImageSettings:
    who.require_owner()
    with request.app.state.engine.connect() as conn:
        return image_routes.view(conn)


@router.put("/image-routes/{source}", status_code=204)
def save_image_route(
    request: Request,
    source: image_routes.Source,
    body: chat_routes.RouteInput,
    who: CurrentOwner,
) -> None:
    """Store the address, the model and the key in one transaction."""
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        image_routes.save(conn, request.app.state.vault, source, body, who.actor)


@router.delete("/image-routes/{source}", status_code=204)
def clear_image_route(request: Request, source: image_routes.Source, who: CurrentOwner) -> None:
    who.require_owner()
    with request.app.state.engine.begin() as conn:
        image_routes.clear(conn, source, who.actor)


@router.post("/image-router/test")
def test_image_router(
    request: Request,
    who: CurrentOwner,
    source: image_routes.Source = "primary",
    body: chat_routes.RouteProbe | None = None,
) -> ImageRouterTestResult:
    """Ask an image router for its models. The key never leaves here.

    Without a body the saved connection is tested. With one, the unsaved form is: a typed key is
    used as is, and the saved key only for the address it was saved with. Nothing is stored.
    """
    who.require_owner()
    error: str | None = None
    models: list[str] = []
    names = image_routes.NAMES[source]
    typed = body.api_key.get_secret_value() if body and body.api_key else None
    with request.app.state.engine.connect() as conn:
        stored = app_settings.stored(conn)
        base_url = body.base_url if body else stored.get(names.base_url)
        image_model = (body.model or None) if body else stored.get(names.model)
        key = typed
        if key is None and (body is None or image_routes.same_address(conn, source, body.base_url)):
            try:
                key = credentials.read(conn, request.app.state.vault, names.credential)
            except (VaultUnavailableError, VaultOpenError):
                error = "image.key_unreadable"
    if not base_url:
        error = "image.base_url_missing"
    elif error is None and not key:
        error = "image.key_missing"
    if error is None and key:
        try:
            with request.app.state.http_factory() as http:
                models = production.list_models(http, str(base_url), key, image_model)
        except production.RouterTestError as exc:
            error = exc.code
    outcome: Literal["ok", "failed"] = "failed" if error else "ok"
    with request.app.state.engine.begin() as conn:
        audit.record(
            conn,
            actor=who.actor,
            action="studio.image_router.tested",
            entity_type="setting",
            entity_id=names.base_url,
            after={"outcome": outcome, "error_code": error, "models": len(models)},
        )
    return ImageRouterTestResult(outcome=outcome, error_code=error, models=models)
