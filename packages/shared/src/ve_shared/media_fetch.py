"""Short-lived signed links for a platform that fetches an approved deliverable by URL.

Meta's direct upload endpoint now rejects long Reels while still saying the container is being
processed; a container made with ``video_url`` finishes normally. That URL must be reachable from
the internet but only for a short time and only for that one approved artifact. The token is
signed with a key both the API and the orchestrator already hold (``VE_CREDENTIAL_KEY``), so no
extra secret or database row is needed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac

_PURPOSE = b"video-engines.instagram-media-fetch.v1\0"
# One hour is enough for Meta to download it; a new container mints a new link.
TTL_SECONDS = 3600
SOURCE_PREFIX = "/v1/owner/publishing/instagram/source"


def _key(secret: str) -> bytes:
    return hashlib.sha256(_PURPOSE + secret.encode()).digest()


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _decode(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode())


def mint(secret: str, artifact_id: str, expires_at: int) -> str:
    """The token that lets a platform fetch one artifact until ``expires_at`` (Unix seconds)."""
    body = _encode(f"{artifact_id}.{expires_at}".encode())
    signature = hmac.new(_key(secret), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_encode(signature)}"


def open(secret: str, token: str, now: int) -> str | None:
    """The artifact ID in a valid, unexpired token; ``None`` for anything else."""
    try:
        body, signature = token.split(".", 1)
        expected = hmac.new(_key(secret), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(_decode(signature), expected):
            return None
        artifact_id, expires = _decode(body).decode().rsplit(".", 1)
        if int(expires) < now or not artifact_id:
            return None
    except (ValueError, UnicodeDecodeError, binascii.Error):
        return None
    return artifact_id


def source_url(secret: str, public_origin: str, artifact_id: str, now: int) -> str:
    """The public address Meta fetches one artifact from, valid for ``TTL_SECONDS``."""
    token = mint(secret, artifact_id, now + TTL_SECONDS)
    return f"{public_origin.rstrip('/')}/api{SOURCE_PREFIX}/{token}.mp4"
