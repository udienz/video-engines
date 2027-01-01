"""Settings edited in the dashboard. The database wins; the environment is the initial value.

Design: docs/decisions/mvp-managed-configuration.md. Only keys listed in ``DEFINITIONS`` can
be stored, so a typo cannot create a setting nothing reads. Clearing a key returns to the
environment value.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit
from zoneinfo import available_timezones

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, delete, func, select
from sqlalchemy.dialects.postgresql import insert

from ve_contracts import choreography, humanoid, protection
from ve_contracts.model import MAX_MODEL_BYTES, MAX_TEXTURE_EDGE
from ve_contracts.narration import ENGINES, LIBRA_VOICES, VOICE_MODELS
from ve_contracts.render_limits import DEFAULT_SECONDS
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.setting_labels import GROUP_CATEGORY, LABELS, Label
from ve_persistence import audit
from ve_persistence.schema import app_setting

log = logging.getLogger(__name__)

Kind = Literal["text", "number", "integer", "boolean"]

_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
_CHAT_ID = re.compile(r"^(-?[0-9]{1,20}|@[A-Za-z0-9_]{5,32})$")
# A model name of an OpenAI-compatible image router: "gpt-image-1", "openai/dall-e-3".
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$")


def _identifier(value: str) -> bool:
    return bool(_IDENTIFIER.match(value))


def _chat_id(value: str) -> bool:
    return bool(_CHAT_ID.match(value))


def _web_url(value: str) -> bool:
    parts = urlsplit(value)
    return len(value) <= 200 and parts.scheme in ("http", "https") and bool(parts.hostname)


def _privacy(value: Any) -> bool:
    return value in ("private", "unlisted", "public")


def _category(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and not value.startswith("0")
        and len(value) <= 3
    )


def _private_only(value: Any) -> bool:
    return bool(value == STUDIO_PUBLISH_PRIVACY)


def _https_origin(value: Any) -> bool:
    """An HTTPS origin without a path, query, credentials, or fragment."""
    if not isinstance(value, str) or len(value) > 253 or value != value.strip():
        return False
    parts = urlsplit(value)
    return (
        parts.scheme == "https"
        and bool(parts.hostname)
        and parts.path in ("",)
        and not parts.query
        and not parts.fragment
        and not parts.username
        and not parts.password
    )


def _always(_: Any) -> bool:
    return True


SKILLS_REPO_DEFAULT = "https://github.com/udienz/video-skills"
_REPO_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def _repo_url(value: str) -> bool:
    return bool(re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+?(?:\.git)?/?", value))


def _repo_ref(value: str) -> bool:
    return bool(_REPO_REF.match(value)) and ".." not in value


def _model(value: Any) -> bool:
    return bool(_MODEL.match(value))


def _price(value: Any) -> bool:
    return bool(0 <= value <= 100)


def _one_of(*allowed: str) -> Callable[[Any], bool]:
    return lambda value: value in allowed


def _blank_or(valid: Callable[[Any], bool]) -> Callable[[Any], bool]:
    """An optional setting: an empty value means it is not set."""
    return lambda value: value == "" or valid(value)


def _positive(value: Any) -> bool:
    return bool(value > 0)


def _not_negative(value: Any) -> bool:
    return bool(value >= 0)


@dataclass(frozen=True)
class Definition:
    key: str
    description: str
    valid: Callable[[Any], bool]
    hint: str
    group: str
    kind: Kind = "text"
    # The 422 code of a refused value; a setting may name its own when a plain "invalid" would
    # hide why (``studio.publish.privacy`` refuses anything but private on purpose).
    invalid_code: str = "setting.invalid"
    allowed_values: tuple[str, ...] | None = None
    # RCV-01 metadata: safe default, nullability/requirement, owner capabilities and recovery.
    default: Any = None
    nullable: bool = True
    required: bool = False
    scope: tuple[str, ...] = ("read", "write", "reset")
    recovery: str | None = None


# The scalar execution values the owner may change. The bounds come from ExecutionSettings
# itself, so a value that model refuses is refused here too. priority_levels, dispatch_queue,
# pull_nodes, and the assignment_* intervals stay in the environment: the first is a mapping, the
# others name infrastructure or tune a transport.
_EXEC_NUMBERS: dict[str, tuple[Kind, str]] = {
    "heartbeat_interval_seconds": ("number", "Heartbeat interval of a worker (seconds)"),
    "lease_seconds": ("number", "Lease of a running task (seconds)"),
    "lease_grace_seconds": ("number", "Grace after a lease expires (seconds)"),
    "max_executions": ("integer", "Runs per task, the first plus retries"),
    "backoff_base_seconds": ("number", "First wait before a retry (seconds)"),
    "backoff_factor": ("number", "Growth of the wait between retries"),
    "backoff_jitter": ("number", "Random share added to the wait (0 to 1)"),
    "backoff_cap_seconds": ("number", "Longest wait before a retry (seconds)"),
    "aging_per_minute": ("number", "Priority gained per minute of waiting"),
    "aging_cap": ("number", "Most priority a wait can add"),
    "worker_concurrency": ("integer", "Tasks one worker runs at once"),
    "telemetry_stale_seconds": ("number", "Age at which worker telemetry is ignored (seconds)"),
    "cancel_grace_seconds": ("number", "Time a worker gets to stop after a cancel (seconds)"),
    "weight_headroom": ("number", "Scheduling weight: free capacity"),
    "weight_load": ("number", "Scheduling weight: current load"),
    "weight_locality": ("number", "Scheduling weight: data already on the node"),
    "weight_device": ("number", "Scheduling weight: suitable device"),
    "tick_interval_seconds": ("number", "Scheduler pass interval (seconds)"),
    "dispatch_batch": ("integer", "Tasks placed per pass"),
    "hold_reminder_seconds": ("number", "Time before a reminder for a held task (seconds)"),
}
PRIVACY_DEFAULT = "private"
# Studio's automatic uploads are private and nothing else (docs/decisions/
# studio-automatic-private-only.md); a public or unlisted video needs a person.
STUDIO_PUBLISH_PRIVACY = "private"
CATEGORY_DEFAULT = "27"  # Education on YouTube
# TikTok Accounts API settings (docs/architecture/publishing-adapters.md). Sending starts off
# until the owner turns it on; the media origin stays empty until an owned HTTPS origin exists.
TIKTOK_ENABLED_KEY = "publish.tiktok.enabled"
TIKTOK_MEDIA_ORIGIN_KEY = "publish.tiktok.media_origin"
TIKTOK_MEDIA_TTL_KEY = "publish.tiktok.media_ttl_minutes"
TIKTOK_MEDIA_TTL_DEFAULT = 90
TIKTOK_MEDIA_TTL_MIN = 30
TIKTOK_MEDIA_TTL_MAX = 1440
# Studio production defaults (docs/architecture/studio.md, "Production settings"): an AI picture
# first, stock footage as the fallback, and the first renderer the worker carries that can draw
# the bundle: a named one fails on a worker without it.
IMAGE_STRATEGIES = ("ai_first", "stock_first")
IMAGE_STRATEGY_DEFAULT = "ai_first"
# The optional second image provider (services/image-local/README.md); empty is off.
FALLBACK_URL_KEY = "studio.image.fallback_base_url"
FALLBACK_MODEL_KEY = "studio.image.fallback_model"
RENDERERS = ("hyperframes", "remotion", "auto")
RENDERER_DEFAULT = "auto"
ANIMATION_2D_KEY = "studio.animation.2d_enabled"
# A scene left without a picture shows that of the nearest scene instead of holding the package.
NEARBY_PICTURE_KEY = "studio.package.nearby_picture"
BOOLEAN_VALUES = ("true", "false")
ZONES = tuple(sorted(available_timezones()))
HOURS = tuple(str(i) for i in range(1, 24))
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _clock(value: str) -> bool:
    return re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value) is not None


NOTIFY_DEFAULTS: dict[str, bool | str | int] = {
    "notify.critical": True,
    "notify.action": True,
    "notify.failure": True,
    "notify.publication": True,
    "notify.recovery": True,
    "notify.completion": True,
    "notify.quiet": False,
    "notify.daily": False,
    "notify.weekly": False,
    "notify.repeat": False,
    "notify.timezone": "Asia/Jakarta",
    "notify.quiet_start": "22:00",
    "notify.quiet_hours": 8,
    "notify.daily_at": "07:00",
    "notify.weekly_at": "07:00",
    "notify.weekday": "Monday",
}

SYSTEM_GROUP = "Sistem"
PRODUCTION_GROUP = "Studio: Produksi"
SKILL_REPAIR_KEY = "studio.skill.repair_attempts"
SKILL_REPAIR_DEFAULT = 2
SKILL_REPAIR_OPTIONS = (0, 1, 2)
# Time limit of a session that writes documents (develop, revise, translate).
SESSION_LIMIT_KEY = "studio.session.limit_minutes"
SESSION_LIMIT_DEFAULT = 60
# The runner unit stops a pass after two hours, which caps the largest choice.
SESSION_LIMIT_OPTIONS = (30, 45, 60, 90)
# Switches the owner can only turn off; the environment value still wins when it is off
# (``ve_orchestrator.switches``). Publishing here is the whole path to a destination: a public
# video still needs a person's approval, and this switch never turns that on.
PUBLISHING_SWITCH_KEY = "features.publishing"
SWITCH_KEYS = (PUBLISHING_SWITCH_KEY,)
# How long an owner login lasts (hours). The API's own ceiling is one day.
SESSION_HOURS_KEY = "system.session_hours"
SESSION_HOURS_OPTIONS = (4, 8, 12, 24)
# Longest narration of a long video. The largest choice keeps its narration inside the default
# time limit of the tts task class (measured: about 3.6 seconds of work per second of speech).
LONG_LIMIT_KEY = "studio.render.long_limit_minutes"
LONG_LIMIT_DEFAULT = 15
LONG_LIMIT_OPTIONS = (10, 15, 20)
# Largest editorial submission an outside agent may send, in KiB. The edge proxy refuses a body
# over 2 MiB before the API sees it, so every choice stays below that.
SUBMISSION_LIMIT_KEY = "studio.submission.max_kib"
SUBMISSION_LIMIT_DEFAULT = 1536
SUBMISSION_LIMIT_OPTIONS = (256, 512, 1024, 1536, 1920)
# Rupiah for a million AI tokens, for sessions whose provider reports no price of its own.
AI_PRICE_KEY = "studio.token.price_idr"
AI_PRICE_DEFAULT = 230
AI_PRICE_MAX = 10_000_000
# Millions of AI tokens, input and output together; 0 means no limit. The Video default is about
# twice the 90th percentile measured in production for a short Video (5.8 million): it stops a
# runaway, not ordinary work.
DAILY_TOKENS_KEY = "studio.token.daily_million"
VIDEO_TOKENS_KEY = "studio.token.video_million"
VIDEO_TOKENS_DEFAULT = 12
ACQUIRE_GROUP = "Visual: Akuisisi"
PROTECTION_GROUP = "Proteksi video"
# The 3D models a video needs: who checks them, and how long the package waits (visual_assets).
MODEL3D_GROUP = "Visual: Model 3D"
# The limits the owner edits in Visual Asset Studio > Settings. The render worker takes no larger
# model or texture, so those two only go down from its own bounds.
VISUAL_LIMITS_GROUP = "Visual: Batas"
IMPORT_ITEMS_KEY = "visual.import.max_items"
IMPORT_FILE_KEY = "visual.import.max_file_mb"
IMPORT_TEXTURE_KEY = "visual.import.max_texture"
PREVIEW_SECONDS_KEY = "visual.preview.seconds"
PREVIEW_SIZE_KEY = "visual.preview.size"
IMPORT_FILE_MB_MAX = MAX_MODEL_BYTES // 1024**2
TEXTURE_EDGES = (1024, 2048, MAX_TEXTURE_EDGE)
PREVIEW_SIZES = ("1080x1920", "1920x1080")  # the two shapes every preview template can draw
# The caps are those of ``AcquireLimits``: an owner tightens a limit, never widens it past the cap.
ACQUIRE_TOKENS_KEY = "visual.acquire.max_tokens"
ACQUIRE_MINUTES_KEY = "visual.acquire.max_minutes"
ACQUIRE_DOWNLOAD_KEY = "visual.acquire.max_download_mb"
GATE_MEMORY_KEY = "visual.gate.min_memory_gb"
GATE_DISK_KEY = "visual.gate.min_disk_gb"
MODEL3D_PREFIX = "visual.model3d."


@dataclass(frozen=True)
class Model3D:
    """Who looks at a 3D model before use, how long a package waits for one, and whether a model
    that no catalog has is generated."""

    judge_model: str = ""
    wait_minutes: int = 45
    generate: bool = True
    # Added to the wait of a demand whose model is being generated.
    generate_minutes: int = 20
    # How long Hullyeah may take to shrink a catalog model. No Video waits for it.
    shrink_minutes: int = 45
    # The most faces a catalogue model may have before it is shrunk to the render budget.
    max_source_triangles: int = 50_000
    # The most faces a 3D model may have when it is rendered, in the API and the render worker.
    max_render_triangles: int = 50_000
    # Turns per minute of a still model whose beat asks it to rotate rigidly.
    spin_rpm: float = 5.6


def model3d(stored_values: dict[str, Any]) -> Model3D:
    """The effective settings: what the owner stored over the defaults above."""
    return Model3D(
        **{
            name: stored_values[MODEL3D_PREFIX + name]
            for name in Model3D.__dataclass_fields__
            if MODEL3D_PREFIX + name in stored_values
        }
    )


# A voice value that does not fit the selected production engine.
TTS_COMBINATION_CODE = "studio.tts_combination_invalid"
VOICE_KEYS = ("studio.tts.model", "studio.tts.voice")
# Who draws each person of a story (ve_api.visual_assets.humanoids owns the routes that write it).
HUMANOID_GROUP = "Visual: Karakter"
HUMANOID_KEYS = {name: f"studio.humanoid.{name}" for name in humanoid.CHARACTERS}
HUMANOID_COLOUR_KEYS = {name: f"{key}_colours" for name, key in HUMANOID_KEYS.items()}
HUMANOID_PROCEDURAL = "procedural"
_UUID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
_COLOUR = rf"(?:{'|'.join(humanoid.SLOTS)})=#[0-9a-fA-F]{{6}}"
_COLOURS = re.compile(rf"^{_COLOUR}(?:,{_COLOUR})*$")
EXEC_PREFIX = "exec."
TIMEOUT_PREFIX = "exec.timeout."


def _default_timeouts() -> dict[str, int]:
    factory = ExecutionSettings.model_fields["timeouts_seconds"].default_factory
    return dict(factory())  # type: ignore[call-arg,misc]


def _definitions() -> dict[str, Definition]:
    found = [
        Definition(
            "intake.workflow_key",
            "The published workflow an accepted editorial package starts",
            _identifier,
            "lowercase letters, digits, - and _",
            "Intake",
        ),
        Definition(
            "intake.render_workflow_key",
            "The published workflow a package with a render bundle starts; empty: the one above",
            _identifier,
            "lowercase letters, digits, - and _",
            "Intake",
        ),
        Definition(
            "notify.telegram_chat_id",
            "Telegram chat that receives HOLD notifications",
            _chat_id,
            "a number, or @name",
            "Notifikasi",
        ),
        Definition(
            "notify.dashboard_base_url",
            "Dashboard address linked from notifications",
            _web_url,
            "an http or https address",
            "Notifikasi",
        ),
        *(
            Definition(
                key,
                label,
                _always,
                "choose a value",
                "Notifikasi",
                "boolean",
                allowed_values=BOOLEAN_VALUES,
            )
            for key, label in (
                ("notify.critical", "Critical interruptions and restoration"),
                ("notify.action", "Decisions requiring attention"),
                ("notify.failure", "Task failures and holds"),
                ("notify.publication", "Publication results"),
                ("notify.recovery", "Automatic recovery in summaries"),
                ("notify.completion", "Completed videos in summaries"),
                ("notify.quiet", "Enable quiet hours"),
                ("notify.daily", "Send daily digest"),
                ("notify.weekly", "Send weekly digest"),
                ("notify.repeat", "Repeat reminders while tasks remain held"),
            )
        ),
        Definition(
            "notify.timezone",
            "Notification time zone",
            ZONES.__contains__,
            "choose a value",
            "Notifikasi",
            "text",
            allowed_values=ZONES,
        ),
        Definition(
            "notify.quiet_start",
            "Quiet hours start",
            _clock,
            "HH:MM",
            "Notifikasi",
            "text",
            allowed_values=None,
        ),
        Definition(
            "notify.quiet_hours",
            "Quiet duration (hours)",
            lambda n: str(n) in HOURS,
            "choose a value",
            "Notifikasi",
            "integer",
            allowed_values=HOURS,
        ),
        Definition(
            "notify.daily_at",
            "Daily delivery time",
            _clock,
            "HH:MM",
            "Notifikasi",
            "text",
            allowed_values=None,
        ),
        Definition(
            "notify.weekly_at",
            "Weekly delivery time",
            _clock,
            "HH:MM",
            "Notifikasi",
            "text",
            allowed_values=None,
        ),
        Definition(
            "notify.weekday",
            "Weekly delivery day",
            WEEKDAYS.__contains__,
            "choose a value",
            "Notifikasi",
            "text",
            allowed_values=WEEKDAYS,
        ),
    ]
    found += [
        Definition(
            "studio.skills.repo_url",
            "GitHub repository whose skills/ folder is installed and kept current; empty: off",
            _blank_or(_repo_url),
            "an https://github.com/owner/repo address, or empty",
            "Studio",
            default=SKILLS_REPO_DEFAULT,
            recovery="Clear the value to stop syncing; the installed skills stay as they are",
        ),
        Definition(
            "studio.skills.repo_ref",
            "Branch of the skills repository to follow",
            _repo_ref,
            "a branch name such as main",
            "Studio",
            default="main",
            nullable=False,
        ),
        Definition(
            "studio.skills.sync_minutes",
            "Minutes between checks of the skills repository",
            lambda value: isinstance(value, int) and 1 <= value <= 1440,
            "whole minutes from 1 to 1440",
            "Studio",
            "integer",
            default=15,
            nullable=False,
        ),
        Definition(
            "studio.cost.daily_usd",
            "Most Studio may spend on AI tasks in one day (UTC), in US dollars; empty: no limit",
            _positive,
            "a number of dollars, more than 0",
            "Studio",
            "number",
        ),
        Definition(
            "studio.cost.preset_daily_usd",
            "Most one Studio preset may spend on AI tasks in one day (UTC); empty: no limit",
            _positive,
            "a number of dollars, more than 0",
            "Studio",
            "number",
        ),
        Definition(
            "studio.cost.video_usd",
            "Most one Video may cost in all its AI tasks; empty: no limit",
            _positive,
            "a number of dollars, more than 0",
            "Studio",
            "number",
        ),
        Definition(
            DAILY_TOKENS_KEY,
            "Most AI tokens Studio may use in one day (UTC), in millions; empty or 0: no limit",
            _not_negative,
            "a number of million tokens, 0 or more",
            "Studio",
            "number",
        ),
        Definition(
            VIDEO_TOKENS_KEY,
            "Most AI tokens one Video may use in all its AI tasks, in millions; "
            f"empty: {VIDEO_TOKENS_DEFAULT}, 0: no limit",
            _not_negative,
            "a number of million tokens, 0 or more",
            "Studio",
            "number",
        ),
        Definition(
            "studio.schedule.backlog_limit",
            "Most Videos one schedule leaves open (not yet at intake) before it stops starting "
            "new topics; empty: 3. A Video waiting for you never stops the next topic",
            _positive,
            "a number of Videos, more than 0; empty keeps 3",
            "Studio",
            "number",
        ),
        Definition(
            "studio.publish.privacy",
            "Who can see a Studio video that goes out without your approval; only private "
            "is allowed, a public or unlisted video needs your approval",
            _private_only,
            "private only: a public or unlisted video needs your approval in the Terbit tab",
            "Studio",
            invalid_code="studio.publish_privacy_not_allowed",
        ),
        Definition(
            "studio.image.base_url",
            "Address of the OpenAI-compatible image router (9Router) the Studio runner calls, "
            "ending in /v1; its key is the credential studio.image_api_key",
            _web_url,
            "an http or https address, such as http://127.0.0.1:20128/v1",
            PRODUCTION_GROUP,
        ),
        Definition(
            "studio.image.model",
            "Image model the router is asked for",
            _model,
            "a model name the router lists, such as gpt-image-1",
            PRODUCTION_GROUP,
        ),
        Definition(
            "studio.image.price_usd",
            "Price of one AI image in US dollars, for the cost ledger (the router reports none)",
            _price,
            "a number of dollars from 0 to 100",
            PRODUCTION_GROUP,
            "number",
        ),
        Definition(
            AI_PRICE_KEY,
            "Price of a million AI tokens in rupiah, to estimate the cost of sessions whose "
            "provider reports no price; 0 shows no estimate",
            lambda value: bool(0 <= value <= AI_PRICE_MAX),
            f"a number of rupiah from 0 to {AI_PRICE_MAX}",
            PRODUCTION_GROUP,
            "number",
        ),
        Definition(
            "studio.image.strategy",
            "Where a scene picture comes from first: an AI image, or stock footage",
            _one_of(*IMAGE_STRATEGIES),
            "ai_first or stock_first",
            PRODUCTION_GROUP,
        ),
        Definition(
            FALLBACK_URL_KEY,
            "Second image provider the runner may call when the first one fails: a local GPU when "
            "the cloud is out of quota, or the cloud when the local engine is busy; empty disables "
            "it; its key is the credential studio.image_fallback_api_key",
            _blank_or(_web_url),
            "an http or https address ending in /v1, or empty for no fallback",
            PRODUCTION_GROUP,
        ),
        Definition(
            FALLBACK_MODEL_KEY,
            "Image model of the second provider; empty when no fallback is configured",
            _blank_or(_model),
            "a model name the second provider lists, or empty",
            PRODUCTION_GROUP,
        ),
        Definition(
            "studio.render.renderer",
            "Renderer a Studio package asks for: hyperframes, remotion, or auto for the first "
            "enabled backend that draws every feature the bundle needs",
            _one_of(*RENDERERS),
            "hyperframes, remotion, or auto",
            PRODUCTION_GROUP,
        ),
        Definition(
            ANIMATION_2D_KEY,
            "Allow Studio 2D animation after acceptance; a compatible online worker is still "
            "required",
            lambda value: type(value) is bool,
            "true or false; reset restores the server default",
            PRODUCTION_GROUP,
            "boolean",
            allowed_values=BOOLEAN_VALUES,
        ),
        Definition(
            NEARBY_PICTURE_KEY,
            "Let a scene without a picture show the picture of the nearest scene, with a warning; "
            "photos and evidence still hold the package",
            lambda value: type(value) is bool,
            "true or false",
            PRODUCTION_GROUP,
            "boolean",
            allowed_values=BOOLEAN_VALUES,
        ),
        Definition(
            "studio.tts.engine",
            "Voice engine of Studio renders; empty: the voice of the production workflow",
            _one_of(*ENGINES),
            "libra",
            PRODUCTION_GROUP,
        ),
        Definition(
            "studio.tts.model",
            "Voice model of that engine: each engine has one, and it must be that engine's",
            _one_of(*VOICE_MODELS.values()),
            "the model of the engine: "
            + ", ".join(f"{model} ({engine})" for engine, model in VOICE_MODELS.items()),
            PRODUCTION_GROUP,
        ),
        Definition(
            "studio.tts.voice",
            "Preset voice (Libra only; refused for another engine)",
            _one_of(*LIBRA_VOICES),
            "a Libra voice: " + ", ".join(LIBRA_VOICES),
            PRODUCTION_GROUP,
        ),
        Definition(
            SKILL_REPAIR_KEY,
            "Maximum AI attempts to resolve ambiguous skill document references",
            lambda value: type(value) is int and value in SKILL_REPAIR_OPTIONS,
            "Choose a listed attempt limit; zero disables AI assistance",
            "Skill",
            "integer",
            allowed_values=tuple(map(str, SKILL_REPAIR_OPTIONS)),
        ),
        Definition(
            SESSION_LIMIT_KEY,
            "Minutes a Studio session may write documents (develop, revise, translate)",
            lambda value: type(value) is int and value in SESSION_LIMIT_OPTIONS,
            "Choose a listed number of minutes",
            PRODUCTION_GROUP,
            "integer",
            allowed_values=tuple(map(str, SESSION_LIMIT_OPTIONS)),
        ),
        Definition(
            PUBLISHING_SWITCH_KEY,
            "Whether this install may hand a video to a destination; off pauses every upload",
            _always,
            "true, or false to pause",
            SYSTEM_GROUP,
            "boolean",
            allowed_values=BOOLEAN_VALUES,
            recovery="Set it back to true, or clear it, to resume uploads",
        ),
        Definition(
            SESSION_HOURS_KEY,
            "Hours an owner login lasts before the password is asked again",
            lambda value: type(value) is int and value in SESSION_HOURS_OPTIONS,
            "Choose a listed number of hours; applies to the next login",
            SYSTEM_GROUP,
            "integer",
            allowed_values=tuple(map(str, SESSION_HOURS_OPTIONS)),
        ),
        Definition(
            LONG_LIMIT_KEY,
            "Longest long video a render accepts, in minutes of narration",
            lambda value: type(value) is int and value in LONG_LIMIT_OPTIONS,
            "Choose a listed number of minutes; applies to the next package",
            PRODUCTION_GROUP,
            "integer",
            allowed_values=tuple(map(str, LONG_LIMIT_OPTIONS)),
        ),
        Definition(
            SUBMISSION_LIMIT_KEY,
            "Largest editorial submission an outside agent may send, in KiB",
            lambda value: type(value) is int and value in SUBMISSION_LIMIT_OPTIONS,
            "Choose a listed size; the edge proxy refuses anything over 2048 KiB",
            PRODUCTION_GROUP,
            "integer",
            allowed_values=tuple(map(str, SUBMISSION_LIMIT_OPTIONS)),
        ),
        Definition(
            "visual.acquire.enabled",
            "Let acquisition jobs call the router; off keeps the factory path only",
            lambda value: type(value) is bool,
            "true or false; reset restores the server default",
            ACQUIRE_GROUP,
            "boolean",
            allowed_values=BOOLEAN_VALUES,
        ),
        Definition(
            "visual.acquire.router_base_url",
            "Address of the OpenAI-compatible acquisition router (9Router), ending in /v1; its "
            "key is the credential visual.acquire_router_api_key",
            _web_url,
            "an http or https address ending in /v1, such as http://9router:20128/v1",
            ACQUIRE_GROUP,
        ),
        Definition(
            "visual.acquire.router_model",
            "Model the acquisition router is asked for, one model id the router lists; the router "
            "alone picks its provider fallback",
            _model,
            "a model name the router lists, such as kgw/kilo-auto/free",
            ACQUIRE_GROUP,
        ),
        Definition(
            MODEL3D_PREFIX + "judge_model",
            "Model override for recipe authoring / inherited vision",
            _blank_or(_model),
            "Used for current text recipe authoring; also used to check images only in inherited "
            "mode. Blank uses the shared Text Router's configured model.",
            MODEL3D_GROUP,
        ),
        Definition(
            MODEL3D_PREFIX + "wait_minutes",
            "Longest time a video waits for its 3D models before it uses pictures (minutes)",
            lambda value: type(value) is int and 0 <= value <= 240,
            "0 to 240; 0 does not wait",
            MODEL3D_GROUP,
            "integer",
        ),
        Definition(
            MODEL3D_PREFIX + "generate",
            "Generate a 3D model (Sculta) when the library and the catalogs have none",
            _always,
            "choose a value",
            MODEL3D_GROUP,
            "boolean",
            allowed_values=BOOLEAN_VALUES,
        ),
        Definition(
            MODEL3D_PREFIX + "generate_minutes",
            "Extra time a video waits for a generated 3D model (minutes)",
            lambda value: type(value) is int and 5 <= value <= 120,
            "5 to 120",
            MODEL3D_GROUP,
            "integer",
        ),
        Definition(
            MODEL3D_PREFIX + "shrink_minutes",
            "Time limit to shrink a catalog model over the triangle budget (minutes)",
            lambda value: type(value) is int and 5 <= value <= 1440,
            "5 to 1440",
            MODEL3D_GROUP,
            "integer",
        ),
        Definition(
            MODEL3D_PREFIX + "max_source_triangles",
            "Most faces a catalog model may have before it is shrunk to the render budget",
            lambda value: type(value) is int and 50_000 <= value <= 500_000,
            "50000 to 500000",
            MODEL3D_GROUP,
            "integer",
        ),
        Definition(
            MODEL3D_PREFIX + "max_render_triangles",
            "Most faces a 3D model may have when it is rendered; a larger catalog model is shrunk"
            " to fit",
            lambda value: type(value) is int and 50_000 <= value <= 500_000,
            "50000 to 500000",
            MODEL3D_GROUP,
            "integer",
        ),
        Definition(
            MODEL3D_PREFIX + "spin_rpm",
            "Turns per minute of a still model whose choreography asks it to rotate rigidly",
            lambda value: (
                not isinstance(value, bool)
                and isinstance(value, int | float)
                and math.isfinite(value)
                and choreography.RPM_MIN <= value <= choreography.RPM_MAX
            ),
            f"{choreography.RPM_MIN:g} to {choreography.RPM_MAX:g}",
            MODEL3D_GROUP,
            "number",
        ),
        Definition(
            IMPORT_ITEMS_KEY,
            "Most items one import takes",
            lambda value: 1 <= value <= 500,
            "1 to 500",
            VISUAL_LIMITS_GROUP,
            "integer",
        ),
        Definition(
            IMPORT_FILE_KEY,
            "Largest file one import item may have (MB)",
            lambda value: 1 <= value <= IMPORT_FILE_MB_MAX,
            f"1 to {IMPORT_FILE_MB_MAX}; the render worker takes no larger model",
            VISUAL_LIMITS_GROUP,
            "integer",
        ),
        Definition(
            IMPORT_TEXTURE_KEY,
            "Longest side of a texture in an imported 3D model (pixels)",
            lambda value: value in TEXTURE_EDGES,
            ", ".join(map(str, TEXTURE_EDGES)),
            VISUAL_LIMITS_GROUP,
            "integer",
            allowed_values=tuple(map(str, TEXTURE_EDGES)),
        ),
        Definition(
            PREVIEW_SECONDS_KEY,
            "Length of a preview clip (seconds)",
            lambda value: 1 <= value <= 20,
            "1 to 20",
            VISUAL_LIMITS_GROUP,
            "integer",
        ),
        Definition(
            PREVIEW_SIZE_KEY,
            "Shape of a preview clip (width x height)",
            _one_of(*PREVIEW_SIZES),
            " or ".join(PREVIEW_SIZES),
            VISUAL_LIMITS_GROUP,
            allowed_values=PREVIEW_SIZES,
        ),
        Definition(
            ACQUIRE_TOKENS_KEY,
            "Most AI tokens one model search may use",
            lambda value: 1000 <= value <= 60_000,
            "1000 to 60000",
            ACQUIRE_GROUP,
            "integer",
        ),
        Definition(
            ACQUIRE_MINUTES_KEY,
            "Longest time one model search may take (minutes)",
            lambda value: 1 <= value <= 15,
            "1 to 15",
            ACQUIRE_GROUP,
            "integer",
        ),
        Definition(
            ACQUIRE_DOWNLOAD_KEY,
            "Largest model file a model search may download (MB)",
            lambda value: 1 <= value <= IMPORT_FILE_MB_MAX,
            f"1 to {IMPORT_FILE_MB_MAX}",
            ACQUIRE_GROUP,
            "integer",
        ),
        Definition(
            GATE_MEMORY_KEY,
            "Free memory that must remain before more asset work starts (GB); empty: a quarter of "
            "the machine",
            lambda value: 1 <= value <= 64,
            "1 to 64",
            VISUAL_LIMITS_GROUP,
            "integer",
        ),
        Definition(
            GATE_DISK_KEY,
            "Free disk that must remain before more asset work starts (GB)",
            lambda value: 1 <= value <= 500,
            "1 to 500",
            VISUAL_LIMITS_GROUP,
            "integer",
        ),
        Definition(
            "protection.logo.width_percent",
            "Width of the shared logo, as a percent of the video's width; a wide video uses "
            "three quarters of it",
            lambda value: protection.WIDTH_PERCENT_MIN <= value <= protection.WIDTH_PERCENT_MAX,
            "4 to 8",
            PROTECTION_GROUP,
            "number",
        ),
        Definition(
            "protection.logo.opacity",
            "How solid the shared logo is drawn; it is raised where it would fade into the picture",
            lambda value: protection.OPACITY_MIN <= value <= protection.OPACITY_MAX,
            "0.5 to 1",
            PROTECTION_GROUP,
            "number",
        ),
        Definition(
            "publish.youtube.privacy",
            "Who can see a video right after it is uploaded to YouTube",
            _privacy,
            "private, unlisted, or public",
            "Publikasi",
        ),
        Definition(
            "publish.youtube.category_id",
            "YouTube category ID of an uploaded video",
            _category,
            "a number, such as 27 (Education) or 22 (People and Blogs)",
            "Publikasi",
        ),
        Definition(
            TIKTOK_ENABLED_KEY,
            "Allow new TikTok sends through the Accounts API; status checks continue when off",
            lambda value: type(value) is bool,
            "true or false; off by default",
            "Publikasi",
            "boolean",
            allowed_values=BOOLEAN_VALUES,
        ),
        Definition(
            TIKTOK_MEDIA_ORIGIN_KEY,
            "Owned HTTPS origin where TikTok may fetch approved media; empty until set",
            _blank_or(_https_origin),
            "an https origin without a path, such as https://media.example.org, or empty",
            "Publikasi",
        ),
        Definition(
            TIKTOK_MEDIA_TTL_KEY,
            "How long a TikTok media transfer link stays valid (minutes)",
            lambda value: (
                type(value) is int and TIKTOK_MEDIA_TTL_MIN <= value <= TIKTOK_MEDIA_TTL_MAX
            ),
            f"{TIKTOK_MEDIA_TTL_MIN} to {TIKTOK_MEDIA_TTL_MAX}; {TIKTOK_MEDIA_TTL_DEFAULT} is the "
            f"default and {TIKTOK_MEDIA_TTL_MIN} the operational floor",
            "Publikasi",
            "integer",
        ),
    ]
    for name, key in HUMANOID_KEYS.items():
        found += [
            Definition(
                key,
                f"Registered model that draws a {name} in new videos; empty: the approved one",
                lambda value: value == HUMANOID_PROCEDURAL or bool(_UUID.match(value)),
                "a visual asset version, or procedural for the built-in figure",
                HUMANOID_GROUP,
            ),
            Definition(
                HUMANOID_COLOUR_KEYS[name],
                f"Colours of that {name}; empty: the colours of the model",
                lambda value: bool(_COLOURS.match(value)),
                "slot=#rrggbb pairs separated by commas, such as top=#33aa66",
                HUMANOID_GROUP,
            ),
        ]
    for name, (kind, description) in _EXEC_NUMBERS.items():
        found.append(
            Definition(
                EXEC_PREFIX + name,
                description,
                _always,
                "a number",
                "Notifikasi" if name == "hold_reminder_seconds" else "Eksekusi",
                kind,
            )
        )
    for task_class in _default_timeouts():
        found.append(
            Definition(
                TIMEOUT_PREFIX + task_class,
                f"Execution time limit of {task_class} tasks (seconds)",
                _positive,
                "whole seconds, more than 0",
                "Batas waktu",
                "integer",
            )
        )
    return {d.key: d for d in found}


DEFINITIONS: dict[str, Definition] = _definitions()


def stored(conn: Connection) -> dict[str, Any]:
    rows = conn.execute(select(app_setting.c.key, app_setting.c.value)).all()
    return {
        r.key: r.value
        for r in rows
        if r.key in DEFINITIONS
        and isinstance(r.value, str | int | float)
        and (DEFINITIONS[r.key].kind != "boolean" or isinstance(r.value, bool))
    }


def text_of(value: Any) -> str | None:
    """A stored or environment value as the text a form shows."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return None if value is None else str(value)


def effective(conn: Connection, key: str, environment_value: str | None) -> str | None:
    """The stored value if there is one, otherwise the environment value."""
    return text_of(stored(conn).get(key, environment_value))


def animation_2d_enabled(conn: Connection, environment_default: bool) -> bool:
    """One effective value for all Studio admission paths, with the existing host default."""
    value = stored(conn).get(ANIMATION_2D_KEY)
    return value if isinstance(value, bool) else environment_default


def token_price_idr(conn: Connection) -> float:
    """Rupiah for a million tokens; 0 means the owner wants no estimate."""
    return float(stored(conn).get(AI_PRICE_KEY, AI_PRICE_DEFAULT))


def session_seconds(conn: Connection, environment_seconds: int) -> int:
    """How long a new owner login lasts: the owner's choice, else the host's value."""
    hours = stored(conn).get(SESSION_HOURS_KEY)
    return int(hours) * 3600 if hours else environment_seconds


def label(key: str) -> Label:
    """How the dashboard presents a key; an unlisted one is an advanced setting of its group."""
    found = LABELS.get(key)
    if found:
        return found
    d = DEFINITIONS[key]
    return Label(GROUP_CATEGORY.get(d.group, "sistem"), "advanced", d.description)


def long_limit_seconds(conn: Connection) -> int:
    """The longest narration of a long video, for the request checks and the render workflow."""
    return int(stored(conn).get(LONG_LIMIT_KEY) or LONG_LIMIT_DEFAULT) * 60


def render_limit_seconds(conn: Connection, video_format: str) -> int:
    """The longest narration the render accepts, whatever length was asked."""
    return long_limit_seconds(conn) if video_format == "long" else DEFAULT_SECONDS


def submission_limit_bytes(conn: Connection) -> int:
    """The largest editorial submission the API reads, headers not counted."""
    return int(stored(conn).get(SUBMISSION_LIMIT_KEY) or SUBMISSION_LIMIT_DEFAULT) * 1024


def parse(definition: Definition, raw: str) -> Any:
    """The typed value a form field holds, or ``setting.invalid``."""
    try:
        if definition.kind == "integer":
            value: Any = int(raw)
        elif definition.kind == "number":
            value = float(raw)
            if not math.isfinite(value):
                raise ValueError(raw)
            if value == int(value) and "." not in raw and "e" not in raw.lower():
                value = int(value)
        elif definition.kind == "boolean":
            if raw not in BOOLEAN_VALUES:
                raise ValueError(raw)
            value = raw == "true"
        else:
            value = raw
    except (ValueError, OverflowError):
        raise UnprocessableError(
            f"Not a valid value: {definition.hint}",
            code="setting.invalid",
            details={"key": definition.key},
        ) from None
    if not definition.valid(value):
        raise UnprocessableError(
            f"Not a valid value: {definition.hint}",
            code=definition.invalid_code,
            details={"key": definition.key},
        )
    return value


def _check_voice_fits_engine(stored_values: dict[str, Any], key: str) -> None:
    """A voice model, voice, or step count must fit the engine that is stored.

    Setting the engine is never refused for what is stored beside it: the dashboard changes the
    engine first and then the values that go with it, in one save. While no engine is stored there
    is nothing to compare with.
    """
    engine = stored_values.get("studio.tts.engine")
    if engine not in VOICE_MODELS:
        return
    value = stored_values.get(key)
    fits = {
        "studio.tts.model": value == VOICE_MODELS[engine],
        "studio.tts.voice": engine == "libra",
    }.get(key, True)
    if not fits:
        raise UnprocessableError(
            f"This value does not fit the voice engine {engine}",
            code=TTS_COMBINATION_CODE,
            details={"key": key, "engine": engine},
        )


def put(conn: Connection, key: str, raw: str | None, *, actor: audit.Actor) -> None:
    """Store a value, or clear it with ``None`` so the environment value applies again."""
    definition = DEFINITIONS.get(key)
    if definition is None:
        raise UnprocessableError("This setting cannot be managed here", code="setting.unknown")
    previous = conn.execute(select(app_setting.c.value).where(app_setting.c.key == key)).first()
    value = None if raw is None else parse(definition, raw)
    if value is not None and key in VOICE_KEYS:
        _check_voice_fits_engine({**stored(conn), key: value}, key)
    if value is not None and key.startswith(EXEC_PREFIX):
        # The execution model has its own bounds; a value it refuses is refused here.
        _check_execution(_execution_overrides({**stored(conn), key: value}))
    if value is None:
        conn.execute(delete(app_setting).where(app_setting.c.key == key))
    else:
        conn.execute(
            insert(app_setting)
            .values(key=key, value=value, updated_by=actor.id)
            .on_conflict_do_update(
                index_elements=["key"],
                set_={"value": value, "updated_by": actor.id, "updated_at": func.now()},
            )
        )
    before = previous.value if previous else None
    if before == value:
        return
    audit.record(
        conn,
        actor=actor,
        action="setting.changed",
        entity_type="setting",
        entity_id=key,
        before={"value": before},
        after={"value": value},
    )


# --- execution settings --------------------------------------------------------------------


def _execution_overrides(values: dict[str, Any]) -> dict[str, Any]:
    """The ``ExecutionSettings`` fields that stored ``exec.*`` values change."""
    overrides: dict[str, Any] = {}
    timeouts: dict[str, Any] = {}
    for key, value in values.items():
        if key.startswith(TIMEOUT_PREFIX):
            timeouts[key.removeprefix(TIMEOUT_PREFIX)] = value
        elif key.startswith(EXEC_PREFIX):
            overrides[key.removeprefix(EXEC_PREFIX)] = value
    if timeouts:
        overrides["timeouts_seconds"] = timeouts
    return overrides


def _apply(base: ExecutionSettings, overrides: dict[str, Any]) -> ExecutionSettings:
    merged = base.model_dump()
    if "timeouts_seconds" in overrides:
        overrides = {
            **overrides,
            "timeouts_seconds": {**base.timeouts_seconds, **overrides["timeouts_seconds"]},
        }
    return ExecutionSettings(**{**merged, **overrides})


def _check_execution(overrides: dict[str, Any]) -> None:
    try:
        _apply(ExecutionSettings(), overrides)
    except ValidationError as exc:
        field = ".".join(str(p) for p in exc.errors()[0]["loc"])
        raise UnprocessableError(
            "The execution settings refuse this value",
            code="setting.invalid",
            details={"field": field},
        ) from None


def execution(conn: Connection, base: ExecutionSettings) -> ExecutionSettings:
    """The environment's execution settings with the stored ones laid over them.

    A stored set the model refuses (for example after the model's bounds changed) is ignored
    and logged, so a bad value cannot stop the scheduler.
    """
    overrides = _execution_overrides(stored(conn))
    if not overrides:
        return base
    try:
        return _apply(base, overrides)
    except ValidationError:
        log.warning("stored execution settings are not valid; using the environment values")
        return base


class ExecutionView:
    """Execution settings re-read from the database at most every ``ttl`` seconds.

    For services that ask for the settings on every request. A read that fails keeps the last
    good value, so a database blip does not change how work is scheduled.
    """

    def __init__(self, base: ExecutionSettings, ttl: float = 5.0) -> None:
        self.base = base
        self._ttl = ttl
        self._lock = threading.Lock()
        self._expires = 0.0
        self._current = base

    def get(self, engine: Engine) -> ExecutionSettings:
        with self._lock:
            now = time.monotonic()
            if now >= self._expires:
                try:
                    with engine.connect() as conn:
                        self._current = execution(conn, self.base)
                except Exception:
                    log.warning("could not read the stored execution settings", exc_info=True)
                self._expires = now + self._ttl
            return self._current
