"""The production settings of Studio ("Studio: Produksi" in the dashboard) and where they apply.

- The image router (base URL, model, price, strategy, and its key, an encrypted service credential)
  travels to the runner in the claim of a task that makes pictures, so no file on the runner host
  holds it ([decision](../../../../../docs/decisions/studio-image-key-in-claim.md)).
- The renderer travels in the claim of a ``package`` task; the editorial bundle builder writes it
  into ``bundle.json`` as asked. ``auto`` lets the render worker pick the first enabled backend
  that draws every feature the bundle needs, and a bundle no backend draws fails by name
  (``render.capability_gap``) instead of being swapped for the other renderer (plan §27).
- The voice profile is applied when Studio sends a package: task parameters belong to a workflow
  definition, so Studio publishes a copy of the render workflow with the profile in its
  ``media.tts`` task (``studio-render-<hash>``), the way the voice preview does.
- The model and prompt of each AI image come back in ``reports.images`` of ``complete`` and are kept
  in the provenance of the asset with the same SHA-256.

Design: docs/architecture/studio.md, "Production settings".
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
from typing import Any, Literal

import httpx
from pydantic import ValidationError
from sqlalchemy import Connection, Engine, text

from ve_contracts.models import StudioVoiceProfile
from ve_contracts.narration import VOICE_MODELS
from ve_orchestrator import app_settings, credentials
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.vault import Vault, VaultOpenError, VaultUnavailableError

log = logging.getLogger(__name__)

# Task kinds whose session may make an AI picture (generate_image.py).
PICTURE_KINDS = frozenset({"develop", "revise", "translate", "scene_visual", "package"})
IMAGE_KEY = "studio.image_api_key"
FALLBACK_KEY = "studio.image_fallback_api_key"
DERIVED_PREFIX = "studio-render-"
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
MAX_IMAGES = 100
MAX_PROMPT = 2000
MAX_MODELS = 500
MAX_MODELS_BYTES = 2 * 1024 * 1024
MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$")


def renderer(stored: dict[str, Any]) -> str:
    value = stored.get("studio.render.renderer")
    return value if value in app_settings.RENDERERS else app_settings.RENDERER_DEFAULT


def image_strategy(stored: dict[str, Any]) -> str:
    value = stored.get("studio.image.strategy")
    return value if value in app_settings.IMAGE_STRATEGIES else app_settings.IMAGE_STRATEGY_DEFAULT


def _image_key(conn: Connection, vault: Vault | None) -> str | None:
    """The router key, or None when it is not stored or cannot be opened. Never logged."""
    try:
        return credentials.read(conn, vault, IMAGE_KEY)
    except (VaultUnavailableError, VaultOpenError):
        log.warning("the image router key cannot be opened; claims carry no image settings")
        return None


def image_fallback(conn: Connection, vault: Vault | None, stored: dict[str, Any]) -> dict[str, Any]:
    """The optional second provider a runner may fall back to; an empty dict when it is off.

    Off is any of the three missing: an address and a model without a key (or the other way
    round) would only fail in the runner, so the claim carries nothing and the run stays on the
    primary provider, exactly as before this setting existed.
    """
    base_url = stored.get(app_settings.FALLBACK_URL_KEY)
    model = stored.get(app_settings.FALLBACK_MODEL_KEY)
    if not (base_url and model):
        return {}
    try:
        key = credentials.read(conn, vault, FALLBACK_KEY)
    except (VaultUnavailableError, VaultOpenError):
        log.warning("the fallback image key cannot be opened; the claim carries no fallback")
        return {}
    return {"base_url": base_url, "model": model, "api_key": key} if key else {}


def image_settings(conn: Connection, vault: Vault | None) -> dict[str, Any] | None:
    """What a runner needs to call the image router, key included; None until all are set.

    ``VE_PAID_PROVIDERS=off`` (a test stack) sends none, whatever the settings copied into it say:
    scenes then use library assets, uploads and the local engines only.
    """
    if os.environ.get("VE_PAID_PROVIDERS", "").strip().lower() == "off":
        return None
    stored = app_settings.stored(conn)
    base_url, model = stored.get("studio.image.base_url"), stored.get("studio.image.model")
    if not (base_url and model):
        return None
    key = _image_key(conn, vault)
    if not key:
        return None
    image: dict[str, Any] = {
        "base_url": base_url,
        "model": model,
        "api_key": key,
        "strategy": image_strategy(stored),
    }
    if isinstance(stored.get("studio.image.price_usd"), int | float):
        image["price_usd"] = stored["studio.image.price_usd"]
    fallback = image_fallback(conn, vault, stored)
    if fallback:
        image["fallback"] = fallback
    return image


def for_claim(conn: Connection, vault: Vault | None, kind: str) -> dict[str, Any] | None:
    """The ``production`` block of a claim: only what this kind of task uses.

    The key is in it for a picture task. The claim answers only a ``runner`` token over the API's
    TLS, and it is not stored: the task row and the audit events never see it.
    """
    production: dict[str, Any] = {}
    if kind == "package":
        stored = app_settings.stored(conn)
        production["renderer"] = renderer(stored)
        production["nearby_picture"] = stored.get(app_settings.NEARBY_PICTURE_KEY) is not False
    if kind in PICTURE_KINDS:
        image = image_settings(conn, vault)
        if image is not None:
            production["image"] = image
    return production or None


# --- the voice profile ------------------------------------------------------------------------


def voice_profile(stored: dict[str, Any]) -> dict[str, Any] | None:
    """The owner's voice profile as ``media.tts`` parameters, or None when it cannot be applied.

    None: no engine is set, or the profile is incomplete (Libra without a voice) or invalid (a
    model that is not the engine's, which no worker would accept: ``tts.model_mismatch``).
    The model of an engine is one value, so an unset model is that value; F5 without steps uses
    ``F5_NFE_DEFAULT``; Piper takes the lowest step count that
    its parameter model requires and ignores.
    """
    engine = stored.get("studio.tts.engine")
    if engine not in VOICE_MODELS:
        return None
    candidate: dict[str, Any] = {
        "engine": engine,
        "model": stored.get("studio.tts.model") or VOICE_MODELS[engine],
    }
    candidate["voice"] = stored.get("studio.tts.voice")
    if candidate["model"] != VOICE_MODELS[engine]:
        return None
    try:
        return StudioVoiceProfile.model_validate(candidate).model_dump(exclude_none=True)
    except ValidationError:
        return None


def voice_state(stored: dict[str, Any]) -> Literal["none", "set", "incomplete", "invalid"]:
    """What the dashboard says of the owner's voice profile.

    ``none``: no engine. ``set``: applied to the next package. ``incomplete``: Libra without a
    voice. ``invalid``: an engine, or a model that is not the engine's, which no worker accepts
    (values saved before the dashboard offered lists). Neither of the last two is applied.
    """
    engine = stored.get("studio.tts.engine")
    if not engine:
        return "none"
    if voice_profile(stored) is not None:
        return "set"
    model = stored.get("studio.tts.model")
    if engine not in VOICE_MODELS or (model and model != VOICE_MODELS[engine]):
        return "invalid"
    return "incomplete"


def override_profile(raw: dict[str, Any]) -> dict[str, Any]:
    """A per-Video voice choice as ``media.tts`` parameters; ``ValueError`` when no worker takes it.

    The model of an engine is one value (``VOICE_MODELS``), so an unset model is that value and
    any other is refused, as is a Libra voice that is not offered or F5 steps out of range.
    """
    engine = raw.get("engine")
    if engine not in VOICE_MODELS:
        raise ValueError("engine")
    model = raw.get("model") or VOICE_MODELS[engine]
    if model != VOICE_MODELS[engine]:
        raise ValueError("model")
    candidate: dict[str, Any] = {"engine": engine, "model": model}
    candidate["voice"] = raw.get("voice")
    try:
        return StudioVoiceProfile.model_validate(candidate).model_dump(exclude_none=True)
    except ValidationError:
        raise ValueError("voice") from None


def qc_size_differs(base: dict[str, Any], size: tuple[int, int] | None) -> bool:
    """True when a QC task of ``base`` would judge a frame other than the bundle's own size."""
    if size is None:
        return False
    tasks = base.get("tasks")
    for task in tasks if isinstance(tasks, list) else []:
        if isinstance(task, dict) and task.get("task_type") == "media.qc":
            params = task.get("parameters") or {}
            if (params.get("width"), params.get("height")) != size or (
                params.get("allow_landscape") and size[0] > size[1]
            ):
                return True
    return False


def size_fits_format(size: tuple[int, int], video_format: str) -> bool:
    """A Short is portrait (9:16 family) and a long video is landscape (16:9 family)."""
    return (size[0] > size[1]) == (video_format == "long")


def derived_key(
    base_key: str,
    profile: dict[str, Any] | None,
    render_capability: str | None = None,
    size: tuple[int, int] | None = None,
    max_seconds: int | None = None,
) -> str:
    identity: dict[str, Any] = {"base": base_key, "voice": profile}
    if max_seconds:
        identity["max_seconds"] = max_seconds
    if size:
        identity["qc_size"] = list(size)
    if render_capability:
        identity["render_capability"] = render_capability
    canonical = json.dumps(identity, sort_keys=True)
    return DERIVED_PREFIX + hashlib.sha256(canonical.encode()).hexdigest()[:12]


def derived_definition(
    base: dict[str, Any],
    profile: dict[str, Any] | None,
    key: str,
    *,
    max_seconds: int | None = None,
    render_capability: str | None = None,
    size: tuple[int, int] | None = None,
) -> dict[str, Any] | None:
    """The base workflow with the profile as the parameters of its ``media.tts`` tasks.

    ``size`` is the picture size the render bundle declares. The render worker produces exactly
    that, so QC judges exactly that, whatever renderer or default the base workflow carries.
    ``max_seconds`` is the owner's limit for a long video and replaces the one of the base.
    """
    tasks = base.get("tasks")
    if not isinstance(tasks, list) or not any(
        isinstance(t, dict) and t.get("task_type") == "media.tts" for t in tasks
    ):
        return None
    if render_capability and not any(
        isinstance(t, dict) and t.get("task_type") == "media.render" for t in tasks
    ):
        return None
    derived = copy.deepcopy(base)
    derived["name"] = key
    for task in derived["tasks"]:
        if profile and task.get("task_type") == "media.tts":
            task["parameters"] = dict(profile)
        if max_seconds and task.get("task_type") == "media.render":
            task.setdefault("parameters", {})["max_seconds"] = max_seconds
        if render_capability and task.get("task_type") == "media.render":
            task.setdefault("requires", {})["capabilities"] = [render_capability]
        if size and task.get("task_type") == "media.qc":
            params = task.setdefault("parameters", {})
            params.update(width=size[0], height=size[1], allow_landscape=False)
    return derived


_PUBLISHED = text(
    "SELECT 1 FROM workflow_definition WHERE key = :k AND active_version_id IS NOT NULL"
)


def render_workflow(
    engine: Engine,
    base_key: str | None,
    owner: str | None,
    override: dict[str, Any] | None = None,
    *,
    long_form: bool = False,
    render_capability: str | None = None,
    size: tuple[int, int] | None = None,
) -> str | None:
    """The workflow a Studio package starts: the base one, or its copy with the owner's voice.

    ``override`` is the Video's own voice choice (``studio_video.tts_override``); it wins over the
    global ``studio.tts.*`` profile.

    Long videos also carry the owner's length limit, even without a voice override.
    Without an owner subject or a base with a voice task, the base key is
    returned unchanged. A copy that cannot be published is logged and the base is used, so a
    voice setting never stops a package; the Produksi tab then shows the voice the render used.
    """
    if base_key is None or owner is None:
        return base_key
    with engine.connect() as conn:
        profile = override or voice_profile(app_settings.stored(conn))
        max_seconds = app_settings.long_limit_seconds(conn) if long_form else None
        if profile is None and not long_form and render_capability is None and size is None:
            return base_key
        payload = conn.execute(
            text(
                "SELECT v.payload FROM workflow_definition w "
                "JOIN workflow_definition_version v ON v.id = w.active_version_id WHERE w.key = :k"
            ),
            {"k": base_key},
        ).scalar_one_or_none()
    if not isinstance(payload, dict):
        return base_key
    if profile is None and not long_form and render_capability is None:
        if not qc_size_differs(payload, size):
            return base_key
    elif not qc_size_differs(payload, size):
        size = None
    key = derived_key(base_key, profile, render_capability, size, max_seconds)
    if long_form:
        key += "-long"
    definition = derived_definition(
        payload,
        profile,
        key,
        max_seconds=max_seconds,
        render_capability=render_capability,
        size=size,
    )
    if definition is None:
        return base_key
    from ve_api import workflows

    try:
        workflows.publish(engine, key, definition, owner)
    except (ConflictError, NotFoundError, UnprocessableError) as exc:
        # The key is a hash of the base, voice, size and limits, so a definition that already
        # runs under it is this one, even when another subject published it. Falling back to the
        # base instead would let its QC judge a portrait Video as landscape.
        with engine.connect() as conn:
            published = conn.execute(_PUBLISHED, {"k": key}).first()
        if published is not None:
            return key
        log.warning("the voice profile could not be applied (%s); using %s", exc.code, base_key)
        return base_key
    return key


# --- AI image provenance ----------------------------------------------------------------------


def record_images(conn: Connection, video_id: str | None, reported: Any) -> int:
    """Keep the model and prompt of each reported AI image on the Video's assets with its hash.

    ``reported`` comes from the runner (``reports.images``) and is read as untrusted data: bounded,
    typed, and only matched to assets of the task's own Video.
    """
    if not video_id or not isinstance(reported, list):
        return 0
    done = 0
    for item in reported[:MAX_IMAGES]:
        if not isinstance(item, dict):
            continue
        sha, model, prompt = item.get("sha256"), item.get("model"), item.get("prompt")
        if not (
            isinstance(sha, str)
            and SHA256_HEX.match(sha)
            and isinstance(model, str)
            and MODEL_NAME.match(model)
            and isinstance(prompt, str)
            and len(prompt) <= MAX_PROMPT
        ):
            continue
        done += conn.execute(
            text(
                "UPDATE studio_asset a SET provenance = a.provenance || CAST(:p AS jsonb) "
                "FROM artifact x WHERE x.id = a.artifact_id AND x.sha256 = :s "
                "AND a.scope_type = 'video' AND a.scope_id = :v AND a.superseded_by IS NULL"
            ),
            {
                "s": sha,
                "v": video_id,
                "p": json.dumps({"generator": "ai", "model": model, "prompt": prompt}),
            },
        ).rowcount
    return done


def image_models(conn: Connection, video_id: str) -> list[str]:
    """The models of the AI pictures of a Video, in use or offered as options."""
    rows = conn.execute(
        text(
            "SELECT DISTINCT provenance->>'model' AS model FROM studio_asset "
            "WHERE scope_type = 'video' AND scope_id = :v AND superseded_by IS NULL "
            "AND provenance->>'generator' = 'ai' AND provenance ? 'model' ORDER BY 1"
        ),
        {"v": video_id},
    ).all()
    return [r.model for r in rows if r.model]


# --- the connection test ----------------------------------------------------------------------


class RouterTestError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def list_models(
    http: httpx.Client, base_url: str, key: str, image_model: str | None = None
) -> list[str]:
    """``GET {base_url}/models`` with the key; the model ids, or ``RouterTestError``.

    The key is only in the request header. No error text of the router is passed on, so nothing it
    echoes can reach the owner's screen or a log. ``image_model`` is refused when the router says
    it produces no images (a chat combo such as ``main``); a router that says nothing is trusted.
    """
    try:
        reply = http.get(
            base_url.rstrip("/") + "/models",
            headers={"Authorization": f"Bearer {key}"},
            follow_redirects=False,
        )
    except httpx.HTTPError:
        raise RouterTestError("image.unreachable") from None
    if reply.status_code in (401, 403):
        raise RouterTestError("image.key_rejected")
    if reply.status_code != 200:
        raise RouterTestError("image.http_error")
    if len(reply.content) > MAX_MODELS_BYTES:
        raise RouterTestError("image.bad_response")
    try:
        data = reply.json().get("data")
    except (ValueError, AttributeError):
        raise RouterTestError("image.bad_response") from None
    if not isinstance(data, list):
        raise RouterTestError("image.bad_response")
    items = [
        item
        for item in data
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and MODEL_NAME.match(item["id"])
    ]
    for item in items:
        outputs = item.get("output_modalities")
        if item["id"] == image_model and isinstance(outputs, list) and "image" not in outputs:
            raise RouterTestError("image.model_not_image")
    # Routers list combos next to provider models; the owners' aliases must survive the cap even
    # when the provider catalog alone is larger than MAX_MODELS.
    combos = {item["id"] for item in items if item.get("owned_by") == "combo"}
    return sorted({item["id"] for item in items}, key=lambda name: (name not in combos, name))[
        :MAX_MODELS
    ]
