from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

import httpx
from fastapi import FastAPI

from ve_api import SERVICE_NAME, auth_state, seed
from ve_api.auth_routes import router as auth_settings_router
from ve_api.config import ApiSettings
from ve_api.footage import router as footage_router
from ve_api.inventory import router as inventory_router
from ve_api.inventory_owner import router as inventory_owner_router
from ve_api.inventory_owner import videos_router as inventory_videos_router
from ve_api.managed import router as managed_router
from ve_api.managed import zernio_router
from ve_api.oauth import router as oauth_router
from ve_api.operations import router as operations_router
from ve_api.preferences import router as preferences_router
from ve_api.public_media import router as public_media_router
from ve_api.publication_metadata import router as publication_metadata_router
from ve_api.publishing_accounts import router as publishing_accounts_router
from ve_api.routes import router
from ve_api.skill_routes import router as skill_router
from ve_api.studio.audio_owner import router as studio_audio_router
from ve_api.studio.chase_preview import router as chase_router
from ve_api.studio.external_routes import owner_router as studio_external_owner_router
from ve_api.studio.external_routes import router as studio_external_router
from ve_api.studio.music_owner import router as studio_music_router
from ve_api.studio.owner import router as studio_owner_actions_router
from ve_api.studio.queue import run_recovery_loop
from ve_api.studio.routes import agent_router as studio_agent_router
from ve_api.studio.routes import owner_router as studio_owner_router
from ve_api.studio.runner import router as studio_runner_router
from ve_api.studio.scene_owner import router as studio_scene_router
from ve_api.support_report import router as support_router
from ve_api.telegram_control import run_telegram_loop
from ve_api.telegram_routes import router as telegram_router
from ve_api.tiktok_routes import media_router as tiktok_media_router
from ve_api.tiktok_routes import router as tiktok_router
from ve_api.users import router as users_router
from ve_api.video_protection import router as video_protection_router
from ve_api.video_protection import run_protection_loop
from ve_api.visual_assets import humanoids, previews
from ve_api.visual_assets.acquire_routes import router as visual_acquire_router
from ve_api.visual_assets.demands import router as visual_demands_router
from ve_api.visual_assets.imports import Deps
from ve_api.visual_assets.jobs import (
    run_coordinator,
    run_generators,
    run_optimizer,
    storage_dir_of,
)
from ve_api.visual_assets.routes import router as visual_assets_router
from ve_api.visual_assets.settings import VisualAssetSettings
from ve_api.visual_assets.work_routes import router as visual_work_router
from ve_api.zernio_oauth import router as zernio_oauth_router
from ve_api.zernio_profiles import router as zernio_profiles_router
from ve_orchestrator import switches
from ve_orchestrator.app_settings import ExecutionView
from ve_orchestrator.artifacts import StorageSettings, storage_check
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.notifications import NotificationSettings
from ve_orchestrator.vault import Vault
from ve_persistence.db import make_engine
from ve_persistence.readiness import schema_check
from ve_shared.config import load_settings
from ve_shared.health import postgres_check
from ve_shared.service import create_service_app


def create_app(settings: ApiSettings, storage: StorageSettings | None = None) -> FastAPI:
    timeout = settings.dependency_timeout_seconds
    storage = storage or load_settings(StorageSettings)
    store = storage.store()
    visual = load_settings(VisualAssetSettings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Run the visual asset coordinator beside the API when it is turned on."""
        stop = asyncio.Event()
        task: asyncio.Task[None] | None = None
        optimizer: asyncio.Task[None] | None = None
        generators: asyncio.Task[None] | None = None
        recovery: asyncio.Task[None] | None = None
        telegram: asyncio.Task[None] | None = None
        protecting: asyncio.Task[None] | None = None
        if visual.jobs_enabled:
            deps = _visual_deps(app, visual)
            task = asyncio.create_task(run_coordinator(deps, stop, storage_dir_of()))
            generators = asyncio.create_task(run_generators(deps, stop, storage_dir_of()))
            optimizer = asyncio.create_task(run_optimizer(deps, stop, storage_dir_of()))
            logging.getLogger(SERVICE_NAME).info("visual asset coordinator started")
        # Expired editorial leases and eligible repairs settle without a runner claiming a task;
        # the same bounded pass runs on the claim path, so this is a lifecycle hook, not a service.
        recovery = asyncio.create_task(run_recovery_loop(app, stop))
        # One-tap Telegram decisions poll from the API: no public webhook route, no ingress change.
        telegram = asyncio.create_task(run_telegram_loop(app, stop))
        protecting = asyncio.create_task(run_protection_loop(app, stop))
        # Existing OIDC deployments keep their configured owner without a manual data step.
        try:
            auth_state.ensure_configured_owner(app.state.engine, settings)
        except Exception:
            logging.getLogger(SERVICE_NAME).warning(
                "owner provisioning deferred; database may not be ready", exc_info=True
            )
        # A new installation can take its first request without a manual loading step.
        try:
            if settings.seed_defaults:
                await asyncio.to_thread(seed.run, app.state.engine, settings)
        except Exception:
            logging.getLogger(SERVICE_NAME).warning(
                "installation defaults deferred to the next start", exc_info=True
            )
        # The approved characters of a new release join the registry without a manual import.
        try:
            if visual.seed_humanoids:
                await asyncio.to_thread(humanoids.seed, _visual_deps(app, visual))
        except Exception:
            logging.getLogger(SERVICE_NAME).warning(
                "humanoid registration deferred to the next start", exc_info=True
            )
        try:
            yield
        finally:
            stop.set()
            for running in (task, generators, optimizer, recovery, telegram, protecting):
                if running is not None:
                    running.cancel()
                    await asyncio.gather(running, return_exceptions=True)

    app = create_service_app(
        service=SERVICE_NAME,
        version=version("ve-api"),
        checks=[
            postgres_check(settings.database_url.get_secret_value(), timeout),
            schema_check(settings.database_url.get_secret_value(), timeout),
            storage_check(store),
        ],
        dependency_timeout_seconds=timeout,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.visual = visual
    app.state.execution = load_settings(ExecutionSettings)
    app.state.execution_view = ExecutionView(app.state.execution)
    app.state.engine = make_engine(settings.database_url.get_secret_value())
    switches.configure(app.state.engine)
    try:
        auth_state.ensure_configured_owner(app.state.engine, settings)
    except Exception:
        logging.getLogger(SERVICE_NAME).debug("owner provisioning deferred", exc_info=True)
    app.state.store = store
    app.state.storage = storage
    app.state.notify_environment = NotificationSettings()
    app.state.vault = Vault(settings.credential_key) if settings.credential_key else None
    app.state.http_factory = lambda: httpx.Client(timeout=10)
    app.state.owner_access_jwks_cache = {}
    app.state.owner_access_jwks_lock = threading.Lock()
    app.include_router(router)
    app.include_router(auth_settings_router)
    app.include_router(users_router)
    app.include_router(footage_router)
    app.include_router(inventory_router)
    app.include_router(inventory_owner_router)
    app.include_router(inventory_videos_router)
    app.include_router(operations_router)
    app.include_router(managed_router)
    app.include_router(zernio_router)
    app.include_router(zernio_profiles_router)
    app.include_router(zernio_oauth_router)
    app.include_router(preferences_router)
    app.include_router(support_router)
    app.include_router(public_media_router)
    app.include_router(oauth_router)
    app.include_router(publishing_accounts_router)
    app.include_router(publication_metadata_router)
    app.include_router(video_protection_router)
    app.include_router(studio_owner_router)
    app.include_router(skill_router)
    app.include_router(studio_owner_actions_router)
    app.include_router(studio_scene_router)
    # The demand and acquisition routes come before the asset routes:
    # ``/demands``, ``/acquisitions`` and ``/humanoids`` must not be read as asset ids.
    app.include_router(visual_demands_router)
    app.include_router(visual_acquire_router)
    app.include_router(humanoids.router)
    app.include_router(visual_assets_router)
    app.include_router(visual_work_router)
    app.include_router(studio_audio_router)
    app.include_router(chase_router)
    app.include_router(studio_music_router)
    app.include_router(studio_agent_router)
    app.include_router(studio_external_router)
    app.include_router(studio_external_owner_router)
    app.include_router(studio_runner_router)
    app.include_router(tiktok_router)
    app.include_router(tiktok_media_router)
    app.include_router(telegram_router)
    return app


def _visual_deps(app: FastAPI, visual: VisualAssetSettings) -> Deps:
    """The coordinator's view of the same rows, store and bounds the routes use."""
    return Deps(
        engine=app.state.engine,
        store=app.state.store,
        storage=app.state.storage,
        settings=visual,
        owner=previews.owner_of(app.state.settings),
        vault=getattr(app.state, "vault", None),
    )
