"""Errors raised by the workflow engine, each with a stable code."""

from __future__ import annotations

from ve_shared.errors import VideoEnginesError


class NotFoundError(VideoEnginesError):
    http_status = 404


class ConflictError(VideoEnginesError):
    http_status = 409


class UnprocessableError(VideoEnginesError):
    http_status = 422


class UnavailableError(VideoEnginesError):
    """The request is valid but the system cannot serve it now (for example, projection drift)."""

    http_status = 503
