"""The single bounded HTTP client for the engine's main AI router (9router) in acquisition.

One OpenAI-compatible endpoint, one strict JSON-schema answer per request, at most one retry, and
a conservative token reservation made before each call. No provider SDK, no subprocess, no CLI
(plan section 26, F-A1/F-A7; VR5). The API key is never logged and never put in an error string.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

log = logging.getLogger("ve_api.visual_assets.router")

MAX_RESPONSE_BYTES = 256 * 1024
SAFE_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$")


class RouterError(RuntimeError):
    """A model call refusal; ``code`` is stable and ``detail`` is safe to store."""

    def __init__(
        self,
        code: str,
        message: str,
        detail: dict[str, Any] | None = None,
        *,
        attempts: int = 1,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail or {}
        self.attempts = attempts


@dataclass(frozen=True)
class RouterTarget:
    base_url: str
    model: str
    api_key: str = field(repr=False)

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
) -> ModelReply:
    """One strict structured call, retried at most once on a transient or malformed answer."""
    target = target.validated()
    started = time.monotonic()
    body = {
        "model": target.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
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
    attempts = max(1, max_attempts)
    for attempt in range(1, attempts + 1):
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
        if response.status_code == 429 or response.status_code >= 500:
            last = RouterError(
                "acquire.router_http",
                "The router refused the call transiently",
                {"status": response.status_code},
                attempts=attempt,
            )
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
