"""The dedicated visual-check route: one encrypted endpoint, model and key that change together.

A saved dedicated route is used for every picture question (contact sheets, previews, motion and
drawings). Without one, vision uses the pre-existing shared chat route and its optional model
override. The credential is never exposed by an API response, log line or audit event, and a
stored key is only reused for the same canonical address. Text recipe authoring stays on the
shared route; see ``visual_assets.looks.legacy_router``.
"""

from __future__ import annotations

import io
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from PIL import Image, ImageDraw
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from sqlalchemy import Connection, select

from ve_api import chat_routes
from ve_api.studio import production
from ve_api.visual_assets import router_client
from ve_api.visual_assets.router_client import SAFE_MODEL, RouterError, RouterTarget
from ve_orchestrator import app_settings, credentials
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.vault import Vault, VaultOpenError, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.schema import credential

NAME = "visual.model3d.vision_route"
URL_LIMIT = chat_routes.URL_LIMIT
MODEL_LIMIT = 100
MAX_VALUE_BYTES = credentials.MAX_VALUE_BYTES

Mode = Literal["inherit", "dedicated"]
Source = Literal["dedicated", "chat_primary", "legacy_acquire", "unconfigured"]
Status = Literal["ready", "missing", "invalid", "credential_unreadable"]


def _stored_payload(base_url: str, model: str, api_key: str) -> str:
    return json.dumps(
        {"version": 1, "base_url": base_url, "model": model, "api_key": api_key},
        separators=(",", ":"),
        ensure_ascii=True,
    )


# The encrypted value is one JSON envelope. A worst-case URL and key can double in size through
# JSON escaping, so the accepted key length leaves room for the envelope within the credential cap.
_SKELETON_BYTES = len(_stored_payload("", "", "").encode())
KEY_LIMIT = (MAX_VALUE_BYTES - _SKELETON_BYTES - 2 * URL_LIMIT - MODEL_LIMIT) // 2


def _clean_key(value: SecretStr | None) -> SecretStr | None:
    if value is None:
        return None
    key = value.get_secret_value().strip()
    if not key or not key.isascii() or not key.isprintable() or len(key) > KEY_LIMIT:
        raise ValueError("Provide a valid bearer key")
    return SecretStr(key)


class VisionAddressInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(max_length=URL_LIMIT)
    api_key: SecretStr | None = None

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        return chat_routes.Endpoint.validate_url(value)

    @field_validator("api_key")
    @classmethod
    def check_key(cls, value: SecretStr | None) -> SecretStr | None:
        return _clean_key(value)


class VisionRouteInput(VisionAddressInput):
    model: str = Field(pattern=SAFE_MODEL.pattern)


class VisionModelsInput(VisionAddressInput):
    """A draft address for listing models; a list needs no model id."""


class StoredRoute(BaseModel):
    """The decrypted shape of ``visual.model3d.vision_route``. No extra fields are tolerated."""

    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    base_url: str = Field(max_length=URL_LIMIT)
    model: str = Field(pattern=SAFE_MODEL.pattern)
    api_key: SecretStr

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        return chat_routes.Endpoint.validate_url(value)

    @field_validator("api_key")
    @classmethod
    def check_key(cls, value: SecretStr) -> SecretStr:
        key = value.get_secret_value()
        if (
            not key
            or key != key.strip()
            or not key.isascii()
            or not key.isprintable()
            or len(key) > KEY_LIMIT
        ):
            raise ValueError("Provide a valid bearer key")
        return value


class DedicatedView(BaseModel):
    base_url: str
    model: str
    key_present: bool


class EffectiveView(BaseModel):
    source: Source
    base_url: str
    model: str
    key_present: bool
    fallback_count: int


class VisionRouteSettings(BaseModel):
    mode: Mode
    dedicated: DedicatedView | None
    effective: EffectiveView | None
    status: Status
    error_code: str | None
    url_limit: int
    model_pattern: str
    key_limit: int


class VisionModelsResult(BaseModel):
    outcome: Literal["ok", "failed"]
    error_code: str | None
    models: list[str]


class VisionTestResult(BaseModel):
    outcome: Literal["ok", "failed"]
    error_code: str | None
    model: str
    source: Source
    latency_ms: int
    vision_verified: bool


@dataclass(frozen=True)
class Dedicated:
    state: Literal["absent", "ready", "invalid", "credential_unreadable"]
    route: StoredRoute | None = None
    error_code: str | None = None


@dataclass(frozen=True)
class Resolved:
    mode: Mode
    dedicated: StoredRoute | None
    effective: EffectiveView | None
    target: RouterTarget | None
    source: Source
    status: Status
    error_code: str | None


@dataclass(frozen=True)
class Candidate:
    base_url: str
    model: str
    api_key: str = field(repr=False)
    source: Source
    error_code: str | None = None


def _address(value: str) -> tuple[str, str, int, str]:
    parts = urlsplit(value)
    scheme = parts.scheme.lower()
    port = parts.port or (443 if scheme == "https" else 80)
    return (scheme, (parts.hostname or "").lower(), port, parts.path.rstrip("/"))


def read_dedicated(conn: Connection, vault: Vault | None) -> Dedicated:
    """The dedicated row, if any, without ever falling back to another route on corruption."""
    if NAME not in credentials.present(conn):
        return Dedicated("absent")
    try:
        raw = credentials.read(conn, vault, NAME)
    except (VaultUnavailableError, VaultOpenError):
        return Dedicated("credential_unreadable", error_code="vision.key_unreadable")
    if raw is None:
        return Dedicated("absent")
    try:
        route = StoredRoute.model_validate(json.loads(raw))
    except (ValueError, TypeError, ValidationError):
        return Dedicated("invalid", error_code="vision.unconfigured")
    return Dedicated("ready", route=route)


def _classified(base_url: str, model: str, api_key: str) -> tuple[Status, str | None]:
    if not base_url and not model and not api_key:
        return "missing", "vision.unconfigured"
    url_ok = base_url.startswith(("http://", "https://"))
    model_ok = bool(SAFE_MODEL.fullmatch(model))
    if url_ok and model_ok:
        if api_key:
            return "ready", None
        return "missing", "vision.key_missing"
    return "invalid", "vision.unconfigured"


def _inherit(conn: Connection, vault: Vault | None, settings: Any) -> Resolved:
    values = app_settings.stored(conn)
    judge = app_settings.model3d(values).judge_model
    try:
        raw = credentials.read(conn, vault, chat_routes.NAME)
    except (VaultUnavailableError, VaultOpenError):
        return Resolved(
            "inherit",
            None,
            None,
            None,
            "chat_primary",
            "credential_unreadable",
            "vision.key_unreadable",
        )
    if raw:
        try:
            entries = json.loads(raw)
        except (ValueError, TypeError):
            entries = None
        if not isinstance(entries, list):
            return Resolved(
                "inherit", None, None, None, "chat_primary", "invalid", "vision.unconfigured"
            )
        if entries:
            if not all(
                isinstance(entry, dict)
                and isinstance(entry.get("base_url"), str)
                and isinstance(entry.get("model"), str)
                and isinstance(entry.get("api_key"), str)
                for entry in entries
            ):
                return Resolved(
                    "inherit", None, None, None, "chat_primary", "invalid", "vision.unconfigured"
                )
            first = entries[0]
            base_url = first["base_url"]
            model = judge or first["model"]
            api_key = first["api_key"]
            fallbacks = tuple(
                RouterTarget(entry["base_url"], entry["model"], entry["api_key"])
                for entry in entries[1:]
            )
            fallback_count = 0 if judge else len(fallbacks)
            status, error_code = _classified(base_url, model, api_key)
            effective = EffectiveView(
                source="chat_primary",
                base_url=base_url,
                model=model,
                key_present=bool(api_key),
                fallback_count=fallback_count,
            )
            target = (
                RouterTarget(base_url, model, api_key, () if judge else fallbacks)
                if status == "ready"
                else None
            )
            return Resolved("inherit", None, effective, target, "chat_primary", status, error_code)
    present = credentials.present(conn)
    legacy_key_name = "visual.acquire_router_api_key"
    base_url = str(
        values.get("visual.acquire.router_base_url")
        or getattr(settings, "acquire_router_base_url", None)
        or ""
    )
    model = str(
        values.get("visual.acquire.router_model")
        or getattr(settings, "acquire_router_model", None)
        or ""
    )
    try:
        api_key = credentials.read(conn, vault, legacy_key_name) or ""
    except (VaultUnavailableError, VaultOpenError):
        source: Source = (
            "legacy_acquire" if base_url or model or legacy_key_name in present else "unconfigured"
        )
        visible = (
            EffectiveView(
                source="legacy_acquire",
                base_url=base_url,
                model=judge or model,
                key_present=legacy_key_name in present,
                fallback_count=0,
            )
            if source == "legacy_acquire"
            else None
        )
        return Resolved(
            "inherit",
            None,
            visible,
            None,
            source,
            "credential_unreadable",
            "vision.key_unreadable",
        )
    model = judge or model
    if not base_url and not model and not api_key:
        return Resolved(
            "inherit", None, None, None, "unconfigured", "missing", "vision.unconfigured"
        )
    status, error_code = _classified(base_url, model, api_key)
    effective = EffectiveView(
        source="legacy_acquire",
        base_url=base_url,
        model=model,
        key_present=bool(api_key),
        fallback_count=0,
    )
    target = RouterTarget(base_url, model, api_key, ()) if status == "ready" else None
    return Resolved("inherit", None, effective, target, "legacy_acquire", status, error_code)


def resolve(conn: Connection, vault: Vault | None, settings: Any) -> Resolved:
    dedicated = read_dedicated(conn, vault)
    if dedicated.state == "ready" and dedicated.route is not None:
        route = dedicated.route
        effective = EffectiveView(
            source="dedicated",
            base_url=route.base_url,
            model=route.model,
            key_present=True,
            fallback_count=0,
        )
        target = RouterTarget(route.base_url, route.model, route.api_key.get_secret_value(), ())
        return Resolved("dedicated", route, effective, target, "dedicated", "ready", None)
    if dedicated.state == "credential_unreadable":
        return Resolved(
            "dedicated",
            None,
            None,
            None,
            "dedicated",
            "credential_unreadable",
            "vision.key_unreadable",
        )
    if dedicated.state == "invalid":
        return Resolved(
            "dedicated", None, None, None, "dedicated", "invalid", "vision.unconfigured"
        )
    return _inherit(conn, vault, settings)


def view(conn: Connection, vault: Vault | None, settings: Any) -> VisionRouteSettings:
    resolved = resolve(conn, vault, settings)
    dedicated = (
        DedicatedView(
            base_url=resolved.dedicated.base_url,
            model=resolved.dedicated.model,
            key_present=True,
        )
        if resolved.mode == "dedicated" and resolved.dedicated is not None
        else None
    )
    return VisionRouteSettings(
        mode=resolved.mode,
        dedicated=dedicated,
        effective=resolved.effective,
        status=resolved.status,
        error_code=resolved.error_code,
        url_limit=URL_LIMIT,
        model_pattern=SAFE_MODEL.pattern,
        key_limit=KEY_LIMIT,
    )


def save(conn: Connection, vault: Vault | None, body: VisionRouteInput, actor: audit.Actor) -> None:
    """Store address, model and key as one encrypted value in the caller's transaction.

    The existing row is locked first, so a concurrent save cannot swap the address between the
    same-address check and the single credential write.
    """
    conn.execute(
        select(credential.c.name).where(credential.c.name == NAME).with_for_update()
    ).first()
    key = body.api_key.get_secret_value() if body.api_key is not None else None
    if key is None:
        raw = credentials.read(conn, vault, NAME)
        route: StoredRoute | None = None
        if raw is not None:
            try:
                route = StoredRoute.model_validate(json.loads(raw))
            except (ValueError, TypeError, ValidationError):
                route = None
        if route is None or _address(route.base_url) != _address(body.base_url):
            raise UnprocessableError("Enter the key for this address", code="vision.key_missing")
        key = route.api_key.get_secret_value()
    payload = _stored_payload(body.base_url, body.model, key)
    if len(payload.encode("utf-8")) > MAX_VALUE_BYTES:
        raise UnprocessableError("The vision connection is too large", code="vision.unconfigured")
    credentials.store(conn, vault, NAME, payload, actor=actor)


def clear(conn: Connection, actor: audit.Actor) -> None:
    """Remove only the dedicated credential; absent is already clear."""
    locked = conn.execute(
        select(credential.c.name).where(credential.c.name == NAME).with_for_update()
    ).first()
    if locked is not None:
        credentials.clear(conn, NAME, actor=actor)


def candidate(
    conn: Connection,
    vault: Vault | None,
    settings: Any,
    draft: VisionAddressInput | None,
) -> Candidate:
    """Resolve the route for a model list or vision test, saved or unsaved, without writing."""
    if draft is None:
        resolved = resolve(conn, vault, settings)
        if resolved.status != "ready" or resolved.target is None:
            effective = resolved.effective
            return Candidate(
                base_url=effective.base_url if effective else "",
                model=effective.model if effective else "",
                api_key="",
                source=resolved.source,
                error_code=resolved.error_code or "vision.unconfigured",
            )
        return Candidate(
            base_url=resolved.target.base_url,
            model=resolved.target.model,
            api_key=resolved.target.api_key,
            source=resolved.source,
        )
    base_url = draft.base_url
    model = getattr(draft, "model", "") or ""
    key = draft.api_key.get_secret_value() if draft.api_key is not None else None
    if key is None:
        dedicated = read_dedicated(conn, vault)
        if dedicated.state == "credential_unreadable":
            return Candidate(
                base_url=base_url,
                model=model,
                api_key="",
                source="dedicated",
                error_code="vision.key_unreadable",
            )
        if (
            dedicated.state == "ready"
            and dedicated.route is not None
            and _address(dedicated.route.base_url) == _address(base_url)
        ):
            key = dedicated.route.api_key.get_secret_value()
    if key is None:
        return Candidate(
            base_url=base_url,
            model=model,
            api_key="",
            source="dedicated",
            error_code="vision.key_missing",
        )
    return Candidate(base_url=base_url, model=model, api_key=key, source="dedicated")


# --- model listing ----------------------------------------------------------------------------


_LIST_CODES = {
    "image.unreachable": "vision.unreachable",
    "image.key_rejected": "vision.key_rejected",
    "image.http_error": "vision.http_error",
    "image.bad_response": "vision.invalid_response",
    "image.model_not_image": "vision.model_unavailable",
}


def list_error_code(code: str) -> str:
    return _LIST_CODES.get(code, "vision.http_error")


def fetch_models(http: httpx.Client, base_url: str, api_key: str) -> list[str]:
    try:
        models = production.list_models(http, base_url, api_key)
    except production.RouterTestError as exc:
        raise RouterError(
            list_error_code(exc.code), "The router model list could not be read"
        ) from None
    return [model for model in models if api_key not in model]


# --- real vision probe ------------------------------------------------------------------------

SHAPES = ("circle", "square", "triangle", "diamond")
COLORS = ("red", "green", "blue", "orange")
COLOR_RGB = {
    "red": (200, 30, 40),
    "green": (25, 140, 45),
    "blue": (30, 65, 190),
    "orange": (235, 120, 0),
}
PROBE_COMBOS = tuple((shape, color) for shape in SHAPES for color in COLORS)
PROBE_WIDTH, PROBE_HEIGHT = 384, 256
PROBE_TIMEOUT_SECONDS = 30.0
PROBE_MAX_TOKENS = 1024


class ProbeShape(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shape: Literal["circle", "square", "triangle", "diamond"]
    color: Literal["red", "green", "blue", "orange"]


class ProbeAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shapes: list[ProbeShape] = Field(min_length=3, max_length=3)


PROBE_PROMPT = (
    "You verify that a vision model can read an image. The image shows three coloured geometric "
    "shapes side by side on a plain background. Report them in left-to-right order. Answer only "
    "JSON. shapes: exactly three entries, each with the shape and colour of one shape, chosen from "
    "the allowed values."
)
PROBE_PAYLOAD = {"task": "describe_the_three_shapes_left_to_right", "count": 3}


@dataclass(frozen=True)
class Probe:
    jpeg: bytes
    expected: tuple[tuple[str, str], ...]


def _draw_shape(draw: ImageDraw.ImageDraw, shape: str, color: str, cx: int, cy: int) -> None:
    fill = COLOR_RGB[color]
    if shape == "circle":
        draw.ellipse((cx - 54, cy - 54, cx + 54, cy + 54), fill=fill)
    elif shape == "square":
        draw.rectangle((cx - 50, cy - 50, cx + 50, cy + 50), fill=fill)
    elif shape == "triangle":
        draw.polygon(((cx, cy - 56), (cx - 54, cy + 50), (cx + 54, cy + 50)), fill=fill)
    else:
        draw.polygon(((cx, cy - 56), (cx + 56, cy), (cx, cy + 56), (cx - 56, cy)), fill=fill)


def build_probe(rng: Any | None = None) -> Probe:
    """Three distinct shape/colour pairs in random left-to-right order as a 384x256 RGB JPEG."""
    generator = rng if rng is not None else secrets.SystemRandom()
    chosen = tuple(generator.sample(PROBE_COMBOS, 3))
    image = Image.new("RGB", (PROBE_WIDTH, PROBE_HEIGHT), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    for index, (shape, color) in enumerate(chosen):
        _draw_shape(draw, shape, color, 64 + 128 * index, 128)
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=92)
    return Probe(jpeg=out.getvalue(), expected=chosen)


def run_probe(
    candidate: Candidate,
    *,
    rng: Any | None = None,
    transport: httpx.BaseTransport | None = None,
) -> None:
    """Ask one bounded vision question and fail unless the answer matches the image exactly."""
    if candidate.error_code:
        raise RouterError(candidate.error_code, "The vision route is not usable")
    target = RouterTarget(candidate.base_url, candidate.model, candidate.api_key, ())
    probe = build_probe(rng)
    reply = router_client.complete_json(
        target,
        step="vision_probe",
        system=PROBE_PROMPT,
        payload=PROBE_PAYLOAD,
        schema=ProbeAnswer,
        timeout_seconds=PROBE_TIMEOUT_SECONDS,
        max_output_tokens=PROBE_MAX_TOKENS,
        transport=transport,
        max_attempts=1,
        images=(probe.jpeg,),
    )
    try:
        answer = ProbeAnswer.model_validate(reply.data)
    except (TypeError, ValueError, ValidationError):
        raise RouterError(
            "vision.invalid_response", "The model answer does not match the probe schema"
        ) from None
    actual = [{"shape": item.shape, "color": item.color} for item in answer.shapes]
    expected = [{"shape": shape, "color": color} for shape, color in probe.expected]
    if actual != expected:
        raise RouterError(
            "vision.image_check_failed",
            "The model did not describe the image correctly",
        )


_ROUTER_CODES = {
    "acquire.router_timeout": "vision.timeout",
    "acquire.router_unreachable": "vision.unreachable",
    "acquire.router_rate_limited": "vision.rate_limited",
    "acquire.router_unavailable": "vision.http_error",
    "acquire.output_too_large": "vision.output_too_large",
    "acquire.output_schema": "vision.invalid_response",
    "acquire.router_unconfigured": "vision.unconfigured",
    "vision.image_check_failed": "vision.image_check_failed",
}


def vision_error_code(exc: RouterError) -> str:
    if exc.code.startswith("vision."):
        return exc.code
    if exc.code == "acquire.router_http":
        status = exc.detail.get("status")
        if status in (401, 403):
            return "vision.key_rejected"
        if status == 404:
            return "vision.model_unavailable"
        if status == 429:
            return "vision.rate_limited"
        if status in (408, 425):
            return "vision.timeout"
        return "vision.http_error"
    return _ROUTER_CODES.get(exc.code, "vision.invalid_response")


def elapsed_ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)
