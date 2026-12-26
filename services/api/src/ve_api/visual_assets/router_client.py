"""The single bounded HTTP client for the engine's main AI router (9router) in acquisition.

Ordered OpenAI-compatible endpoints, one strict JSON-schema answer per request, bounded retries and
a conservative token reservation made before each call. No provider SDK, no subprocess, no CLI
(plan section 26, F-A1/F-A7; VR5). The API key is never logged and never put in an error string.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

log = logging.getLogger("ve_api.visual_assets.router")

MAX_RESPONSE_BYTES = 256 * 1024
SAFE_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$")
MAX_RETRY_AFTER_SECONDS = 24 * 3600.0


class RouterError(RuntimeError):
    """A model call refusal; ``code`` is stable and ``detail`` is safe to store."""

    def __init__(
        self,
        code: str,
        message: str,
        detail: dict[str, Any] | None = None,
        *,
        attempts: int = 1,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail or {}
        self.attempts = attempts
        self.retry_after_seconds = retry_after_seconds


def retry_after_seconds(response: httpx.Response) -> float | None:
    """A provider retry hint in seconds, from either the delay or the HTTP-date form.

    A missing or malformed hint is ``None``: the caller falls back to its own backoff instead of
    treating garbage as a zero delay.
    """
    raw = (response.headers.get("retry-after") or "").strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
    except ValueError:
        try:
            when = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - datetime.now(UTC)).total_seconds()
    if seconds != seconds:  # NaN
        return None
    return min(MAX_RETRY_AFTER_SECONDS, max(0.0, seconds))


def transient_status(status: int) -> str | None:
    """The reason code for a retryable provider answer, or ``None`` when it is permanent.

    429 and an overloaded or unavailable gateway are transient; a policy refusal (401, 403, 404,
    422) or 501 is not. The code names the class, so a caller never guesses from the status again.
    """
    if status == 429:
        return "acquire.router_rate_limited"
    if status in (408, 425):
        return "acquire.router_timeout"
    if 500 <= status < 600 and status != 501:
        return "acquire.router_unavailable"
    return None


@dataclass(frozen=True)
class RouterTarget:
    base_url: str
    model: str
    api_key: str = field(repr=False)
    fallbacks: tuple[RouterTarget, ...] = ()

    def validated(self) -> RouterTarget:
        if not self.base_url.startswith(("http://", "https://")):
            raise RouterError("acquire.router_unconfigured", "The router base URL is not set")
        if not SAFE_MODEL.fullmatch(self.model):
            raise RouterError("acquire.router_unconfigured", "The router model id is not set")
        if not self.api_key:
            raise RouterError("acquire.router_unconfigured", "The router key is not configured")
        return self


@dataclass(frozen=True)
class ModelReply:
    """What one model call cost and returned. Usage stays unknown when the router omits it."""

    data: dict[str, Any]
    usage: dict[str, Any]
    model: str | None
    attempts: int
    wall_seconds: float


def _usage(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"reported": False}
    out: dict[str, Any] = {"reported": True}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = raw.get(key)
        if isinstance(value, int) and value >= 0:
            out[key] = value
    return out


def _endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base + ("/chat/completions" if base.endswith("/v1") else "/v1/chat/completions")


def complete_json(
    target: RouterTarget,
    *,
    step: str,
    system: str,
    payload: dict[str, Any],
    schema: type[BaseModel],
    timeout_seconds: float = 30.0,
    max_output_tokens: int = 768,
    transport: httpx.BaseTransport | None = None,
    max_attempts: int = 2,
    can_retry: Callable[[], bool] | None = None,
    images: tuple[bytes, ...] = (),
) -> ModelReply:
    """Share one attempt budget across transient failover and one same-route schema retry."""
    target = target.validated()
    started = time.monotonic()
    question = json.dumps(payload, ensure_ascii=False)
    # JPEG bytes, for a step that looks at pictures. Without one the content stays plain text.
    content: Any = question
    if images:
        content = [
            {"type": "text", "text": question},
            *(
                {
                    "type": "image_url",
                    "image_url": {
                        "url": "data:image/jpeg;base64," + base64.b64encode(image).decode()
                    },
                }
                for image in images
            ),
        ]
    body = {
        "model": target.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": step,
                "strict": True,
                "schema": schema.model_json_schema(),
            },
        },
        "max_tokens": max_output_tokens,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {target.api_key}", "Content-Type": "application/json"}
    last: RouterError | None = None
    remaining = iter(target.fallbacks)
    attempts = min(max(1, max_attempts), max(2, 1 + len(target.fallbacks)))
    for attempt in range(1, attempts + 1):
        if last and can_retry is not None and not can_retry():
            raise RouterError("acquire.lease_lost", "Acquisition lease lost", attempts=attempt - 1)
        if last and last.code != "acquire.output_schema":
            alternate = next(remaining, None)
            if alternate is not None:
                target = alternate.validated()
                body["model"] = target.model
                headers["Authorization"] = f"Bearer {target.api_key}"
        try:
            with httpx.Client(timeout=timeout_seconds, transport=transport) as client:
                response = client.post(_endpoint(target.base_url), json=body, headers=headers)
        except httpx.TimeoutException:
            last = RouterError(
                "acquire.router_timeout",
                "The router did not answer in time",
                attempts=attempt,
            )
            continue
        except httpx.HTTPError as exc:
            last = RouterError(
                "acquire.router_unreachable",
                "The router could not be reached",
                {"error": type(exc).__name__},
                attempts=attempt,
            )
            continue
        if (transient := transient_status(response.status_code)) is not None:
            hint = retry_after_seconds(response)
            last = RouterError(
                transient,
                "The router refused the call transiently",
                {
                    "status": response.status_code,
                    **({"retry_after": hint} if hint is not None else {}),
                },
                attempts=attempt,
                retry_after_seconds=hint,
            )
            if hint is not None:  # never retry earlier than the provider asked
                break
            continue
        if response.status_code != 200:
            raise RouterError(
                "acquire.router_http",
                "The router refused the call",
                {"status": response.status_code},
                attempts=attempt,
            )
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise RouterError(
                "acquire.output_too_large",
                "The router response is too large",
                attempts=attempt,
            )
        try:
            envelope = response.json()
            content = envelope["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("content")
            data = json.loads(content)
            parsed = schema.model_validate(data).model_dump(mode="json")
        except (KeyError, IndexError, TypeError, ValueError, ValidationError):
            if attempt > 1:
                raise RouterError(
                    "acquire.output_schema",
                    "The model answer does not match the step schema",
                    attempts=attempt,
                ) from None
            last = RouterError(
                "acquire.output_schema",
                "The model answer does not match the step schema",
                attempts=attempt,
            )
            continue
        return ModelReply(
            data=parsed,
            usage=_usage(envelope.get("usage")),
            model=envelope.get("model") if isinstance(envelope.get("model"), str) else None,
            attempts=attempt,
            wall_seconds=round(time.monotonic() - started, 3),
        )
    if last is None:
        raise RouterError("acquire.router_unreachable", "The router did not answer")
    raise last
