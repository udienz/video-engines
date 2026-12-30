"""Structured logging with correlation IDs.

Every record carries the service name and whichever correlation IDs are bound
in the current context (request, workflow, task, attempt, worker, artifact).
Values under secret-like keys are redacted before they reach any handler.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from ve_shared.config import LogFormat, LogLevel

CORRELATION_KEYS = (
    "request_id",
    "workflow_id",
    "task_id",
    "attempt_id",
    "worker_id",
    "artifact_id",
    "correlation_id",  # a submitter's own ID for a run of its pipeline
)

REDACTED = "[REDACTED]"
_SECRET_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
    "credential",
    "database_url",
    "redis_url",
    "dsn",
    "zernio",
    "x-api-key",
    "upload_url",
    "uploadurl",
    "presigned",
    "set-cookie",
    "refresh_token",
    "access_token",
)

_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_URL_QUERY = re.compile(r"(?i)(https?://[^\s?#)]+)\?[^\s)\]\"']*")
_HEADER = re.compile(r"(?i)\b(authorization|cookie|set-cookie|x-api-key|x-auth-token)\s*[:=]\s*[^\s,;]+")
_QUERY_PARAM = re.compile(
    r"(?i)([?&](?:token|sig|signature|key|api_key|access_token|refresh_token|id_token|"
    r"code|state|client_secret|x-amz-[a-z-]+)=)[^&\s]+"
)
_KEY_VALUE = re.compile(
    r"(?i)\b([a-z0-9_.-]*(?:token|secret|password|api[_-]?key|apikey|signature|"
    r"credential|cookie|authorization|code_verifier|state)[a-z0-9_.-]*)\s*([:=])\s*"
    r"([^\s,;&}\]]+)"
)
_ZERNIO_KEY = re.compile(r"\bsk_[A-Za-z0-9_-]{8,}\b")


def scrub_text(text: str) -> str:
    """Remove bearer tokens, signed URL queries, sensitive headers and API keys from text."""
    value = _BEARER.sub("Bearer " + REDACTED, text)
    value = _URL_QUERY.sub(lambda m: m.group(1) + "?" + REDACTED, value)
    value = _HEADER.sub(lambda m: m.group(1) + ": " + REDACTED, value)
    value = _QUERY_PARAM.sub(lambda m: m.group(1) + REDACTED, value)
    value = _KEY_VALUE.sub(lambda m: m.group(1) + m.group(2) + REDACTED, value)
    return _ZERNIO_KEY.sub(REDACTED, value)

_correlation: ContextVar[Mapping[str, str] | None] = ContextVar("ve_correlation", default=None)


def current_correlation() -> dict[str, str]:
    return dict(_correlation.get() or {})


@contextmanager
def bind_correlation(**ids: str | None) -> Iterator[None]:
    """Bind correlation IDs for the duration of the block (nesting merges)."""
    unknown = set(ids) - set(CORRELATION_KEYS)
    if unknown:
        raise ValueError(f"unknown correlation keys: {sorted(unknown)}")
    merged = {**(_correlation.get() or {}), **{k: v for k, v in ids.items() if v is not None}}
    token = _correlation.set(merged)
    try:
        yield
    finally:
        _correlation.reset(token)


def is_secret_key(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in _SECRET_KEY_PARTS)


def redact(value: Any) -> Any:
    """Return a copy of ``value`` with secret-like keys masked, recursively."""
    if isinstance(value, Mapping):
        return {str(k): REDACTED if is_secret_key(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return scrub_text(value)
    return value


class JsonFormatter(logging.Formatter):
    """One JSON object per line."""

    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "service": self.service,
            "msg": scrub_text(record.getMessage()),
        }
        payload.update(
            {key: scrub_text(str(value)) for key, value in current_correlation().items()}
        )
        fields = getattr(record, "fields", None)
        if isinstance(fields, Mapping):
            payload["fields"] = redact(fields)
        if record.exc_info and record.exc_info[0] is not None:
            payload["exc_type"] = record.exc_info[0].__name__
            payload["exc"] = scrub_text(self.formatException(record.exc_info))
        return json.dumps(payload, default=str, ensure_ascii=False)


class ConsoleFormatter(logging.Formatter):
    """Readable single-line output for local development."""

    def __init__(self, service: str) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        line = scrub_text(super().format(record))
        extras = current_correlation()
        fields = getattr(record, "fields", None)
        if isinstance(fields, Mapping):
            extras.update({str(k): str(v) for k, v in redact(fields).items()})
        if extras:
            line += " " + " ".join(
                f"{k}={scrub_text(str(v))}" for k, v in sorted(extras.items())
            )
        return scrub_text(line)


class _HideCallbackQuery(logging.Filter):
    """Keep secrets out of access lines: a login callback's query and a TikTok media grant token."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:  # client, method, path, version, status
            path, mark, _ = str(args[2]).partition("?")
            if mark and path.endswith("/callback"):
                record.args = (*args[:2], f"{path}?{REDACTED}", *args[3:])
            elif path.startswith("/tiktok-media/"):
                record.args = (*args[:2], f"/tiktok-media/{REDACTED}", *args[3:])
        return True


def configure_logging(service: str, level: LogLevel = "INFO", fmt: LogFormat = "json") -> None:
    """Route all logging (including uvicorn's) through one stdout handler."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service) if fmt == "json" else ConsoleFormatter(service))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # The HTTP client logs every request URL at INFO, and some URLs carry a secret: a Telegram
    # bot token, a webhook address, an upload session. Only its warnings are logged.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True
    logging.getLogger("uvicorn.access").filters[:] = [_HideCallbackQuery()]
