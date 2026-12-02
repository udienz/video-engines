"""Uploading an approved handoff to its platform.

Design: docs/architecture/publishing-adapters.md. The database already refuses a ``publication``
without an approval, so this module only acts on handoffs a person made. It runs in the control
plane and holds the only copy of a platform credential outside the vault; a worker never sees one.

One ``publication_attempt`` row follows each handoff. A failure before the video leaves is retried
with a wait. A failure while the bytes are on the way is not: the platform may have kept the video,
and a second upload would publish it twice, so the owner decides.

The adapter for YouTube follows the documented REST endpoints. It has been tested only against a
fake HTTP transport, never against YouTube itself.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

import httpx
from sqlalchemy import Connection, Engine, select, text, update
from sqlalchemy.dialects.postgresql import insert

from ve_artifacts import ArtifactStore
from ve_orchestrator import app_settings, credentials, notifications
from ve_orchestrator.credentials import destination_credential_name
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.vault import Vault, VaultOpenError, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.schema import publication_attempt

log = logging.getLogger(__name__)
SYSTEM = audit.Actor("system", "publisher")

# Defaults, not confirmed by measurement.
MAX_ATTEMPTS = 5
BACKOFF_BASE_SECONDS = 60.0
BACKOFF_CAP_SECONDS = 3600.0
# An upload that has not finished after this long is taken as lost (for example a crash).
STALE_UPLOAD_SECONDS = 6 * 3600.0
PASS_LIMIT = 5

YOUTUBE_CLIENT_ID = "youtube.client_id"
YOUTUBE_CLIENT_SECRET = "youtube.client_secret"  # noqa: S105 - a credential name, not a value


# --- adapter contract ------------------------------------------------------------------------


@dataclass(frozen=True)
class Video:
    path: Path
    title: str
    description: str = ""
    media_type: str = "video/mp4"


@dataclass(frozen=True)
class Options:
    privacy: str
    category_id: str


@dataclass(frozen=True)
class Secrets:
    """What an adapter needs to act for one destination. Never logged, never audited."""

    token: str
    client_id: str
    client_secret: str


@dataclass(frozen=True)
class Remote:
    id: str
    url: str


class UploadError(Exception):
    """An upload failed. ``code`` is stable; ``retry`` says whether waiting can help."""

    def __init__(self, code: str, *, retry: bool = False, rejects_credential: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retry = retry
        self.rejects_credential = rejects_credential


class Adapter(Protocol):
    platform: str

    def upload(self, video: Video, options: Options, secrets: Secrets) -> Remote: ...


# --- YouTube ---------------------------------------------------------------------------------

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
CHUNK_BYTES = 8 * 1024 * 1024
TIMEOUT = httpx.Timeout(10.0, read=120.0, write=120.0)

_REJECTED = {"invalid_grant", "unauthorized_client"}


def _error_reason(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, str):
        return error
    errors = error.get("errors") if isinstance(error, dict) else None
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        return str(errors[0].get("reason", ""))
    return ""


def _chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as handle:
        while block := handle.read(CHUNK_BYTES):
            yield block


class YouTubeAdapter:
    platform = "youtube"

    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    def upload(self, video: Video, options: Options, secrets: Secrets) -> Remote:
        access = self._access_token(secrets)
        size = video.path.stat().st_size
        location = self._start(access, video, options, size)
        return self._send(location, video, size)

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._http.request(method, url, timeout=TIMEOUT, **kwargs)
        except httpx.HTTPError:
            raise UploadError("publish.network", retry=True) from None

    def _access_token(self, secrets: Secrets) -> str:
        response = self._request(
            "POST",
            GOOGLE_TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": secrets.token,
                "client_id": secrets.client_id,
                "client_secret": secrets.client_secret,
            },
        )
        if response.status_code == 200:
            token = response.json().get("access_token")
            if isinstance(token, str) and token:
                return token
            raise UploadError("publish.token_refused")
        reason = _error_reason(response)
        if response.status_code in (400, 401) and reason in _REJECTED:
            raise UploadError("credential.rejected", rejects_credential=True)
        if response.status_code in (400, 401) and reason == "invalid_client":
            raise UploadError("publish.client_rejected")
        if response.status_code == 429 or response.status_code >= 500:
            raise UploadError("publish.platform_unavailable", retry=True)
        raise UploadError("publish.token_refused")

    def _start(self, access: str, video: Video, options: Options, size: int) -> str:
        response = self._request(
            "POST",
            YOUTUBE_UPLOAD_URL,
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers={
                "Authorization": f"Bearer {access}",
                "X-Upload-Content-Type": video.media_type,
                "X-Upload-Content-Length": str(size),
            },
            json={
                "snippet": {
                    "title": video.title[:100],
                    "description": video.description,
                    "categoryId": options.category_id,
                },
                "status": {
                    "privacyStatus": options.privacy,
                    "selfDeclaredMadeForKids": False,
                },
            },
        )
        if response.status_code == 200:
            location = response.headers.get("location")
            if location:
                return str(location)
            raise UploadError("publish.platform_unavailable", retry=True)
        reason = _error_reason(response)
        if response.status_code == 401:
            raise UploadError("credential.rejected", rejects_credential=True)
        if response.status_code == 403 and reason in ("quotaExceeded", "uploadLimitExceeded"):
            raise UploadError("publish.quota_exceeded", retry=True)
        if response.status_code == 403:
            raise UploadError("publish.forbidden")
        if response.status_code == 429 or response.status_code >= 500:
            raise UploadError("publish.platform_unavailable", retry=True)
        raise UploadError("publish.invalid_request")

    def _send(self, location: str, video: Video, size: int) -> Remote:
        try:
            response = self._http.put(
                location,
                content=_chunks(video.path),
                headers={"Content-Type": video.media_type, "Content-Length": str(size)},
                timeout=TIMEOUT,
            )
        except httpx.HTTPError:
            raise UploadError("publish.upload_interrupted") from None
        if response.status_code in (200, 201):
            try:
                found = response.json().get("id")
            except ValueError:
                found = None
            if isinstance(found, str) and found:
                return Remote(found, f"https://www.youtube.com/watch?v={found}")
        # The bytes may have arrived: the owner checks the channel before trying again.
        raise UploadError("publish.upload_interrupted")


# --- the pass --------------------------------------------------------------------------------

_CANDIDATE = text(
    """
    SELECT p.id AS publication_id, p.artifact_id, p.destination, d.platform, x.object_key,
           coalesce(r.package ->> 'title', w.display_name) AS title,
           t.id AS attempt_id, coalesce(t.attempts, 0) AS attempts
    FROM publication p
    JOIN publishing_destination d ON d.id = p.destination
    JOIN artifact x ON x.id = p.artifact_id
    JOIN task_attempt a ON a.id = x.produced_by_attempt_id
    JOIN task_instance ti ON ti.id = a.task_id
    JOIN workflow_instance i ON i.id = ti.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN publication_attempt t ON t.publication_id = p.id
    WHERE d.platform = ANY(:platforms)
      AND (t.id IS NULL OR (t.state = 'RETRY_WAIT' AND t.next_attempt_at <= :now))
    ORDER BY p.created_at, p.id
    LIMIT 1
    FOR UPDATE OF p SKIP LOCKED
    """
)


def _audit(conn: Connection, action: str, publication_id: UUID, **after: Any) -> None:
    audit.record(
        conn,
        actor=SYSTEM,
        action=action,
        entity_type="publication",
        entity_id=publication_id,
        after=after,
    )


def _options(conn: Connection) -> Options:
    stored = app_settings.stored(conn)
    return Options(
        privacy=str(stored.get("publish.youtube.privacy", app_settings.PRIVACY_DEFAULT)),
        category_id=str(stored.get("publish.youtube.category_id", app_settings.CATEGORY_DEFAULT)),
    )


def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (attempts - 1)))


def _finish_failed(
    conn: Connection, row: Any, code: str, *, rejected: bool = False, attempts: int, now: datetime
) -> None:
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == row.publication_id)
        .values(state="FAILED", error_code=code, next_attempt_at=None, updated_at=now)
    )
    _audit(conn, "publication.failed", row.publication_id, error_code=code, attempts=attempts)
    if rejected:
        credentials.mark_rejected(conn, destination_credential_name(row.destination), actor=SYSTEM)
    notifications.enqueue_publication_failed(
        conn,
        row.publication_id,
        {
            "title": row.title,
            "destination": row.destination,
            "error_code": code,
            "attempts": attempts,
        },
        now=now,
    )


def _claim(conn: Connection, platforms: list[str], now: datetime) -> Any | None:
    row = conn.execute(_CANDIDATE, {"platforms": platforms, "now": now}).one_or_none()
    if row is None:
        return None
    if row.attempt_id is None:
        conn.execute(
            insert(publication_attempt).values(
                publication_id=row.publication_id, state="UPLOADING", attempts=1
            )
        )
    else:
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.id == row.attempt_id)
            .values(
                state="UPLOADING",
                attempts=publication_attempt.c.attempts + 1,
                error_code=None,
                next_attempt_at=None,
                updated_at=now,
            )
        )
    _audit(conn, "publication.upload_started", row.publication_id, destination=row.destination)
    return row


def _secrets(conn: Connection, vault: Vault, platform: str, destination: str) -> Secrets | None:
    if platform != "youtube":
        return None
    token = credentials.read(conn, vault, destination_credential_name(destination))
    client_id = credentials.read(conn, vault, YOUTUBE_CLIENT_ID)
    client_secret = credentials.read(conn, vault, YOUTUBE_CLIENT_SECRET)
    if token is None or client_id is None or client_secret is None:
        return None
    return Secrets(token, client_id, client_secret)


def run_pass(
    engine: Engine,
    vault: Vault | None,
    adapters: Mapping[str, Adapter],
    store: ArtifactStore,
    *,
    now: datetime | None = None,
) -> int:
    """Upload what is waiting, a few at a time. Returns how many uploads were tried."""
    if vault is None or not adapters:
        return 0
    now = now or utcnow()
    _reap(engine, now)
    tried = 0
    for _ in range(PASS_LIMIT):
        with engine.begin() as conn:
            row = _claim(conn, sorted(adapters), now)
            if row is None:
                return tried
            attempts = row.attempts + 1
            try:
                secrets = _secrets(conn, vault, row.platform, row.destination)
                options = _options(conn)
            except (VaultOpenError, VaultUnavailableError):
                secrets, options = None, _options(conn)
            if secrets is None:
                _finish_failed(conn, row, "publish.credential_missing", attempts=attempts, now=now)
                tried += 1
                continue
        tried += 1
        _upload(engine, adapters[row.platform], store, row, secrets, options, attempts, now)
    return tried


def _upload(
    engine: Engine,
    adapter: Adapter,
    store: ArtifactStore,
    row: Any,
    secrets: Secrets,
    options: Options,
    attempts: int,
    now: datetime,
) -> None:
    failure: UploadError | None = None
    remote: Remote | None = None
    code = "publish.error"
    try:
        remote = adapter.upload(
            Video(store.readable_path(row.object_key), row.title), options, secrets
        )
    except UploadError as exc:
        failure = exc
        code = exc.code
    except (FileNotFoundError, PermissionError):
        failure, code = UploadError("publish.artifact_unreadable"), "publish.artifact_unreadable"
    except Exception:
        log.exception("upload failed", extra={"fields": {"destination": row.destination}})
        failure = UploadError("publish.error")
    with engine.begin() as conn:
        if remote is not None:
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == row.publication_id)
                .values(
                    state="PUBLISHED",
                    remote_id=remote.id,
                    remote_url=remote.url,
                    error_code=None,
                    next_attempt_at=None,
                    updated_at=now,
                )
            )
            _audit(
                conn,
                "publication.published",
                row.publication_id,
                destination=row.destination,
                remote_id=remote.id,
            )
        elif failure is not None and failure.retry and attempts < MAX_ATTEMPTS:
            wait = _backoff(attempts)
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == row.publication_id)
                .values(
                    state="RETRY_WAIT",
                    error_code=code,
                    next_attempt_at=now + wait,
                    updated_at=now,
                )
            )
            _audit(conn, "publication.retry_wait", row.publication_id, error_code=code)
        else:
            rejected = failure is not None and failure.rejects_credential
            _finish_failed(conn, row, code, rejected=rejected, attempts=attempts, now=now)


def _reap(engine: Engine, now: datetime) -> None:
    """An upload that never reported back is taken as lost, not retried (see the module note)."""
    with engine.begin() as conn:
        lost = conn.execute(
            select(publication_attempt.c.publication_id, publication_attempt.c.attempts).where(
                publication_attempt.c.state == "UPLOADING",
                publication_attempt.c.updated_at < now - timedelta(seconds=STALE_UPLOAD_SECONDS),
            )
        ).all()
        for item in lost:
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == item.publication_id)
                .values(state="FAILED", error_code="publish.upload_interrupted", updated_at=now)
            )
            _audit(
                conn,
                "publication.failed",
                item.publication_id,
                error_code="publish.upload_interrupted",
                attempts=item.attempts,
            )


def retry(conn: Connection, publication_id: UUID, *, actor: audit.Actor, reason: str) -> None:
    """The owner tries a failed upload again, after checking the channel for a half-done one."""
    state = conn.execute(
        select(publication_attempt.c.state)
        .where(publication_attempt.c.publication_id == publication_id)
        .with_for_update()
    ).scalar_one_or_none()
    if state is None:
        raise NotFoundError("No upload for this handoff", code="publication.not_found")
    if state != "FAILED":
        raise ConflictError(
            "Only a failed upload can be tried again",
            code="publication.not_failed",
            details={"state": state},
        )
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == publication_id)
        .values(state="RETRY_WAIT", next_attempt_at=utcnow(), attempts=1)
    )
    audit.record(
        conn,
        actor=actor,
        action="publication.retried",
        entity_type="publication",
        entity_id=publication_id,
        reason=reason,
    )


def client_credentials_present(conn: Connection) -> bool:
    stored = credentials.present(conn)
    return YOUTUBE_CLIENT_ID in stored and YOUTUBE_CLIENT_SECRET in stored
