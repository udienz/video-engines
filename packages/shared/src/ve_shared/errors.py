"""Error classes with stable reason codes.

State transitions and API responses must depend on ``code``, never on the
human-readable message (Implementation Guide, section 8).
"""

from __future__ import annotations

from typing import Any


class VideoEnginesError(Exception):
    """Base error carrying a stable machine-readable code."""

    code: str = "internal.error"
    http_status: int = 500

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        self.details: dict[str, Any] = details or {}

    def to_payload(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class ConfigurationError(VideoEnginesError):
    """Configuration is missing or invalid. Raised at startup; the process exits."""

    code = "config.invalid"
    http_status = 500
