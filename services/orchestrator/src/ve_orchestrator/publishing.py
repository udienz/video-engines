"""Uploading an approved handoff to its platform.

Design: docs/architecture/publishing-adapters.md. The database already refuses a ``publication``
without an approval, so this module only acts on handoffs a person made. It runs in the control
plane and holds the only copy of a platform credential outside the vault; a worker never sees one.

One ``publication_attempt`` row follows each handoff. A failure before the video leaves is retried
with a wait. A failure while the bytes are on the way is not: the platform may have kept the video,
and a second upload would publish it twice. The attempt becomes ``UNCERTAIN``, and nothing tries it
again until the owner records what the channel shows (``resolve``): not uploaded makes it
``FAILED``, which may be retried; uploaded makes it ``PUBLISHED`` with the platform's video ID.

The transaction that records ``PUBLISHED`` also makes the video final when this is its first
upload to the brand's YouTube destination (``ve_orchestrator.video_finality``).

A platform that prepares an upload before it can be public has its own pass over the same rows,
with the helpers below: ``ve_orchestrator.staged`` (Instagram).

The adapter for YouTube follows the documented REST endpoints. It has been tested only against a
fake HTTP transport, never against YouTube itself.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

import httpx
from sqlalchemy import Connection, Engine, select, text, update
from sqlalchemy.dialects.postgresql import insert

from ve_artifacts import ArtifactStore
from ve_orchestrator import (
    app_settings,
    credentials,
    description_extras,
    description_footer,
    destinations,
    footage_credits,
    notifications,
    protection,
    publication,
    publish_metadata,
    video_finality,
)
from ve_orchestrator.credentials import destination_credential_name
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.vault import Vault, VaultOpenError, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.schema import artifact, publication_attempt, publication_plan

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
    metadata: publish_metadata.Metadata
    publish_at: datetime | None = None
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
    """An upload failed. ``code`` is stable; ``retry`` says whether waiting can help, and ``wait``
    how long when the usual backoff is too short."""

    def __init__(
        self,
        code: str,
        *,
        retry: bool = False,
        rejects_credential: bool = False,
        wait: timedelta | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.retry = retry
        self.rejects_credential = rejects_credential
        self.wait = wait


class Adapter(Protocol):
    platform: str

    def upload(self, video: Video, options: Options, secrets: Secrets) -> Remote: ...

    def set_thumbnail(
        self, remote_id: str, path: Path, media_type: str, secrets: Secrets
    ) -> None: ...

    def add_to_playlist(self, remote_id: str, playlist_id: str, secrets: Secrets) -> None: ...


# --- YouTube ---------------------------------------------------------------------------------

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
# videos.list and videos.update do not accept the upload scope; a destination connected before the
# owner could change metadata must be connected again to get this one.
YOUTUBE_SCOPE = "https://www.googleapis.com/auth/youtube"
YOUTUBE_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
YOUTUBE_UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
YOUTUBE_THUMBNAIL_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
YOUTUBE_PLAYLIST_ITEMS_URL = "https://www.googleapis.com/youtube/v3/playlistItems"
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


LICENSES = {"standard": "youtube", "creative_commons": "creativeCommon"}


def _resource(video: Video, options: Options) -> dict[str, Any]:
    """The video resource sent with the upload. A field with no value is left out."""
    m = video.metadata
    snippet: dict[str, Any] = {
        "title": video.title[:100],
        "categoryId": m.category_id or options.category_id,
    }
    for name, value in (
        ("description", m.description),
        ("defaultLanguage", m.language),
        ("defaultAudioLanguage", m.audio_language),
    ):
        if value is not None:
            snippet[name] = value
    if m.tags:
        snippet["tags"] = list(m.tags)
    # A scheduled video must be private until YouTube publishes it at the chosen time.
    status: dict[str, Any] = {"privacyStatus": "private" if video.publish_at else options.privacy}
    if video.publish_at is not None:
        status["publishAt"] = video.publish_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if m.license is not None:
        status["license"] = LICENSES[m.license]
    for name, flag in (
        ("embeddable", m.embeddable),
        ("publicStatsViewable", m.public_stats_viewable),
        ("containsSyntheticMedia", m.contains_synthetic_media),
        ("selfDeclaredMadeForKids", m.made_for_kids),
    ):
        if flag is not None:
            status[name] = flag
    resource = {"snippet": snippet, "status": status}
    # YouTube takes translations only for a video that names its default language.
    if m.language and m.localizations:
        own = m.language.split("-")[0].lower()
        others = {
            language: {"title": item["title"], "description": item.get("description", "")}
            for language, item in m.localizations.items()
            if language.split("-")[0].lower() != own
        }
        if others:
            resource["localizations"] = others
    return resource


# The fields the owner may change on a video that is already published (agreed 2026-12-09, see
# docs/architecture/publishing-adapters.md). The platform's other fields are sent back unchanged.
METADATA_FIELDS = (
    "title",
    "description",
    "tags",
    "category_id",
    "license",
    "embeddable",
    "public_stats_viewable",
    "contains_synthetic_media",
)
_SNIPPET_KEEP = (
    "title",
    "description",
    "tags",
    "categoryId",
    "defaultLanguage",
    "defaultAudioLanguage",
)
_STATUS_KEEP = (
    "privacyStatus",
    "license",
    "embeddable",
    "publicStatsViewable",
    "selfDeclaredMadeForKids",
    "containsSyntheticMedia",
    "publishAt",
)
_LICENSE_NAMES = {value: key for key, value in LICENSES.items()}


def metadata_view(resource: Mapping[str, Any]) -> dict[str, Any]:
    """The agreed fields of a YouTube video resource, under our own names."""
    snippet, status = resource.get("snippet") or {}, resource.get("status") or {}
    return {
        "title": snippet.get("title"),
        "description": snippet.get("description"),
        "tags": list(snippet.get("tags") or []),
        "category_id": snippet.get("categoryId"),
        "license": _LICENSE_NAMES.get(str(status.get("license"))),
        "embeddable": status.get("embeddable"),
        "public_stats_viewable": status.get("publicStatsViewable"),
        "contains_synthetic_media": status.get("containsSyntheticMedia"),
    }


def _merged_resource(
    remote_id: str, current: Mapping[str, Any], changes: Mapping[str, Any]
) -> dict[str, Any]:
    """What ``videos.update`` receives: everything it would otherwise erase, plus the changes.

    The API replaces every mutable field of a part that is left out, so the current values of the
    snippet and status are sent back, and only the agreed fields differ.
    """
    snippet = {k: v for k, v in (current.get("snippet") or {}).items() if k in _SNIPPET_KEEP}
    status = {k: v for k, v in (current.get("status") or {}).items() if k in _STATUS_KEEP}
    if "title" in changes:
        snippet["title"] = str(changes["title"])[:100]
    if "description" in changes:
        snippet["description"] = changes["description"]
    if "tags" in changes:
        snippet["tags"] = list(changes["tags"])
    if "category_id" in changes:
        snippet["categoryId"] = changes["category_id"]
    if "license" in changes:
        status["license"] = LICENSES[changes["license"]]
    for ours, theirs in (
        ("embeddable", "embeddable"),
        ("public_stats_viewable", "publicStatsViewable"),
        ("contains_synthetic_media", "containsSyntheticMedia"),
    ):
        if ours in changes:
            status[theirs] = changes[ours]
    return {"id": remote_id, "snippet": snippet, "status": status}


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
        resource = _resource(video, options)
        params = {"uploadType": "resumable", "part": ",".join(resource)}
        if video.metadata.notify_subscribers is False:
            params["notifySubscribers"] = "false"
        response = self._request(
            "POST",
            YOUTUBE_UPLOAD_URL,
            params=params,
            headers={
                "Authorization": f"Bearer {access}",
                "X-Upload-Content-Type": video.media_type,
                "X-Upload-Content-Length": str(size),
            },
            json=resource,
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

    def update_metadata(
        self, remote_id: str, changes: Mapping[str, Any], secrets: Secrets
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Change the agreed fields of a published video; returns (before, after) of those fields.

        Reads the video, sends it back with the changes, and reports what the platform now holds.
        Nothing but the agreed fields differs from what was read.
        """
        access = self._access_token(secrets)
        headers = {"Authorization": f"Bearer {access}"}
        listed = self._request(
            "GET",
            YOUTUBE_VIDEOS_URL,
            params={"part": "snippet,status", "id": remote_id},
            headers=headers,
        )
        self._check_update(listed)
        items = listed.json().get("items") or []
        if not items:
            raise UploadError("publish.video_not_found")
        current = items[0]
        sent = self._request(
            "PUT",
            YOUTUBE_VIDEOS_URL,
            params={"part": "snippet,status"},
            headers=headers,
            json=_merged_resource(remote_id, current, changes),
        )
        self._check_update(sent)
        return metadata_view(current), metadata_view(sent.json())

    @staticmethod
    def _check_update(response: httpx.Response) -> None:
        if response.status_code == 200:
            return
        reason = _error_reason(response)
        if response.status_code == 401:
            raise UploadError("credential.rejected", rejects_credential=True)
        if response.status_code == 403 and reason == "insufficientPermissions":
            raise UploadError("publish.scope_insufficient")
        if response.status_code == 403 and reason in ("quotaExceeded", "rateLimitExceeded"):
            raise UploadError("publish.quota_exceeded", retry=True)
        if response.status_code == 403:
            raise UploadError("publish.forbidden")
        if response.status_code == 404:
            raise UploadError("publish.video_not_found")
        if response.status_code == 429 or response.status_code >= 500:
            raise UploadError("publish.platform_unavailable", retry=True)
        raise UploadError("publish.invalid_request")

    def read_metadata(self, remote_id: str, secrets: Secrets) -> dict[str, Any]:
        """The agreed fields as the platform shows them now."""
        access = self._access_token(secrets)
        listed = self._request(
            "GET",
            YOUTUBE_VIDEOS_URL,
            params={"part": "snippet,status", "id": remote_id},
            headers={"Authorization": f"Bearer {access}"},
        )
        self._check_update(listed)
        items = listed.json().get("items") or []
        if not items:
            raise UploadError("publish.video_not_found")
        return metadata_view(items[0])

    def set_thumbnail(self, remote_id: str, path: Path, media_type: str, secrets: Secrets) -> None:
        access = self._access_token(secrets)
        response = self._request(
            "POST",
            YOUTUBE_THUMBNAIL_URL,
            params={"videoId": remote_id, "uploadType": "media"},
            headers={"Authorization": f"Bearer {access}", "Content-Type": media_type},
            content=path.read_bytes(),
        )
        if response.status_code == 200:
            return
        if response.status_code == 401:
            raise UploadError("credential.rejected", rejects_credential=True)
        if response.status_code == 403:
            raise UploadError("publish.thumbnail_forbidden")
        # The video may still be processing, so a refusal soon after the upload is tried again.
        if response.status_code in (400, 404, 429) or response.status_code >= 500:
            raise UploadError("publish.thumbnail_not_ready", retry=True)
        raise UploadError("publish.thumbnail_refused")

    def add_to_playlist(self, remote_id: str, playlist_id: str, secrets: Secrets) -> None:
        access = self._access_token(secrets)
        response = self._request(
            "POST",
            YOUTUBE_PLAYLIST_ITEMS_URL,
            params={"part": "snippet"},
            headers={"Authorization": f"Bearer {access}"},
            json={
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": remote_id},
                }
            },
        )
        if response.status_code == 404:
            raise UploadError("publish.playlist_not_found")
        self._check_update(response)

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
           t.error_code AS previous_error,
           coalesce(r.package ->> 'title', w.display_name) AS title,
           r.package || coalesce(um.metadata, '{}'::jsonb) AS package, r.assets AS assets,
           r.submitter_credential_id AS submitter_id,
           d.defaults AS defaults, d.account_id, acc.remote_id AS account_remote_id,
           coalesce(src.provenance, x.provenance) -> 'timeline' AS timeline,
           ap.decision AS approval_decision,
           pl.overrides AS overrides, pl.publish_at AS publish_at, pl.footer AS footer,
           t.id AS attempt_id, coalesce(t.attempts, 0) AS attempts
    FROM publication p
    JOIN publishing_destination d ON d.id = p.destination
    LEFT JOIN publishing_account acc ON acc.id = d.account_id
    JOIN approval ap ON ap.id = p.approval_id
    JOIN artifact x ON x.id = p.artifact_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN media_protection mp ON mp.protected_artifact_id = x.id
    LEFT JOIN artifact src ON src.id = mp.source_artifact_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN LATERAL (
        SELECT u.metadata FROM intake_metadata_update u
        WHERE u.intake_record_id = r.id ORDER BY u.id DESC LIMIT 1
    ) um ON true
    LEFT JOIN publication_plan pl ON pl.publication_id = p.id
    LEFT JOIN publication_attempt t ON t.publication_id = p.id
    WHERE d.platform = ANY(:platforms)
      AND (t.id IS NULL OR (t.state = 'RETRY_WAIT' AND t.next_attempt_at <= :now))
      -- YouTube keeps the chosen time itself; elsewhere the video leaves shortly before it.
      AND (d.platform = 'youtube' OR pl.publish_at IS NULL OR pl.publish_at <= :horizon)
    ORDER BY p.created_at, p.id
    LIMIT 1
    FOR UPDATE OF p SKIP LOCKED
    """
)


# How long before the chosen time a held upload starts, so the platform has prepared it by then.
HOLD_LEAD = timedelta(minutes=15)
# A held upload later than this is not sent by itself any more: the moment is gone.
HOLD_GRACE = timedelta(hours=24)


def audit_step(conn: Connection, action: str, publication_id: UUID, **after: Any) -> None:
    audit.record(
        conn,
        actor=SYSTEM,
        action=action,
        entity_type="publication",
        entity_id=publication_id,
        after=after,
    )


def youtube_privacy(stored: Mapping[str, Any]) -> str:
    """Who can watch a video the owner approved, unless it is scheduled."""
    return str(stored.get("publish.youtube.privacy", app_settings.PRIVACY_DEFAULT))


def _options(conn: Connection) -> Options:
    stored = app_settings.stored(conn)
    return Options(
        privacy=youtube_privacy(stored),
        category_id=str(stored.get("publish.youtube.category_id", app_settings.CATEGORY_DEFAULT)),
    )


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (attempts - 1)))


# The bytes may have reached the platform: only the owner can say whether they did.
INTERRUPTED = "publish.upload_interrupted"


def finish_failed(
    conn: Connection,
    row: Any,
    code: str,
    *,
    rejected: bool = False,
    attempts: int,
    now: datetime,
    uncertain: bool = False,
) -> None:
    """End an upload as ``FAILED``, or ``UNCERTAIN`` when it was interrupted on the way."""
    state = "UNCERTAIN" if uncertain or code == INTERRUPTED else "FAILED"
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == row.publication_id)
        .values(state=state, error_code=code, next_attempt_at=None, updated_at=now)
    )
    action = "publication.uncertain" if state == "UNCERTAIN" else "publication.failed"
    audit_step(conn, action, row.publication_id, error_code=code, attempts=attempts)
    if rejected:
        name = destinations.credential_name(row.platform, row.destination, row.account_id)
        if name is not None:
            credentials.mark_rejected(conn, name, actor=SYSTEM)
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


def claim(conn: Connection, platforms: list[str], now: datetime) -> Any | None:
    row = conn.execute(
        _CANDIDATE, {"platforms": platforms, "now": now, "horizon": now + HOLD_LEAD}
    ).one_or_none()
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
                # A new attempt never continues with an earlier container.
                container_id=None,
                container_created_at=None,
                publish_requested_at=None,
                sent_caption=None,
                checks=0,
            )
        )
    audit_step(conn, "publication.upload_started", row.publication_id, destination=row.destination)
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
    if not publication.publishing_enabled() or vault is None or not adapters:
        return 0
    now = now or utcnow()
    _reap(engine, sorted(adapters), now)
    tried = 0
    for _ in range(PASS_LIMIT):
        with engine.begin() as conn:
            row = claim(conn, sorted(adapters), now)
            if row is None:
                break
            attempts = row.attempts + 1
            try:
                secrets = _secrets(conn, vault, row.platform, row.destination)
                options = _options(conn)
            except (VaultOpenError, VaultUnavailableError):
                secrets, options = None, _options(conn)
            if secrets is None:
                finish_failed(conn, row, "publish.credential_missing", attempts=attempts, now=now)
                tried += 1
                continue
            if row.publish_at is not None and row.publish_at <= now:
                # Publishing now would ignore the time the owner chose.
                finish_failed(conn, row, "publish.schedule_passed", attempts=attempts, now=now)
                tried += 1
                continue
            if protection.enabled() and protection.of_deliverable(conn, row.artifact_id) is None:
                # Queued before protection existed: these bytes must not leave.
                finish_failed(conn, row, "publish.unprotected", attempts=attempts, now=now)
                tried += 1
                continue
        tried += 1
        _upload(engine, adapters[row.platform], store, row, secrets, options, attempts, now)
    return (
        tried
        + _thumbnails(engine, vault, adapters, store, now)
        + _playlists(engine, vault, adapters, now)
    )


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
        metadata = publish_metadata.resolve(row.overrides, row.package, row.defaults)
        limit = publish_metadata.MAX_DESCRIPTION_BYTES
        if row.platform == "youtube":
            with engine.connect() as conn:
                credits = footage_credits.for_assets(conn, store, row.assets, row.submitter_id)
                titles = _scene_titles(conn, store, row.assets)
            # Chapters and hashtags only take the room the footer leaves.
            bare = description_footer.compose(metadata.description, row.footer, limit)
            footed = len((bare or "").encode()) - len((metadata.description or "").encode())
            described = description_extras.extend(
                metadata.description, metadata.tags, row.timeline, titles, limit - footed
            )
            described = description_footer.compose(described, row.footer, limit)
            try:
                described = footage_credits.append_to(described, credits, limit)
            except footage_credits.CreditsError:
                # The required credits matter more than our own chapters and hashtags.
                described = footage_credits.append_to(bare, credits, limit)
            metadata = replace(metadata, description=described)
        else:
            described = description_footer.compose(metadata.description, row.footer, limit)
            metadata = replace(metadata, description=described)
        if metadata.localizations and row.footer:
            metadata = replace(
                metadata,
                localizations={
                    language: {
                        **item,
                        "description": description_footer.compose(
                            item.get("description"), row.footer, limit
                        )
                        or "",
                    }
                    for language, item in metadata.localizations.items()
                },
            )
        publish_at = row.publish_at
        if row.approval_decision == "AUTO_APPROVED":
            # An automatic upload is private and unscheduled whatever the plan, the package, or
            # the global setting say (docs/architecture/automatic-private-handoff.md).
            options = replace(options, privacy="private")
            publish_at = None
        video = Video(store.readable_path(row.object_key), row.title, metadata, publish_at)
        remote = adapter.upload(video, options, secrets)
    except footage_credits.CreditsError as exc:
        failure, code = UploadError(exc.code), exc.code
    except UnprocessableError as exc:
        failure, code = UploadError(exc.code), exc.code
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
            record_published(
                conn,
                row,
                remote,
                now=now,
                **_thumbnail_start(row, metadata, now),
                **_playlist_start(metadata, now),
            )
        elif failure is not None and failure.retry and attempts < MAX_ATTEMPTS:
            wait = backoff(attempts)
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
            audit_step(conn, "publication.retry_wait", row.publication_id, error_code=code)
        else:
            rejected = failure is not None and failure.rejects_credential
            finish_failed(conn, row, code, rejected=rejected, attempts=attempts, now=now)


def record_published(
    conn: Connection, row: Any, remote: Remote, *, now: datetime, **more: Any
) -> None:
    """The video is at the platform: its ID, the video's finality, and the owner's notice."""
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == row.publication_id)
        .values(
            state="PUBLISHED",
            remote_id=remote.id,
            remote_url=remote.url or None,
            error_code=None,
            next_attempt_at=None,
            updated_at=now,
            **more,
        )
    )
    audit_step(
        conn,
        "publication.published",
        row.publication_id,
        destination=row.destination,
        remote_id=remote.id,
    )
    video_finality.on_published(conn, row.publication_id, SYSTEM)
    notifications.enqueue_studio_published(conn, row.publication_id, now=now)


THUMBNAIL_ROLE = "thumbnail"
THUMBNAIL_MAX_ATTEMPTS = 5
THUMBNAIL_WAIT_SECONDS = 120.0
THUMBNAIL_CLAIM_SECONDS = 600.0


def _thumbnail_asset(assets: Any) -> UUID | None:
    """The artifact of the handoff's thumbnail asset, if it brought one."""
    for item in assets or []:
        if isinstance(item, dict) and item.get("role") == THUMBNAIL_ROLE:
            try:
                return UUID(str(item["artifact_id"]))
            except (KeyError, ValueError):
                # A malformed asset must only cost the thumbnail, never the upload.
                return None
    return None


def _scene_titles(conn: Connection, store: ArtifactStore, assets: Any) -> dict[str, str]:
    """The on-screen text of each scene of the render bundle, for the chapters of a long video."""
    for item in assets or []:
        if isinstance(item, dict) and item.get("role") == footage_credits.BUNDLE_ROLE:
            try:
                key = conn.execute(
                    select(artifact.c.object_key).where(artifact.c.id == UUID(item["artifact_id"]))
                ).scalar_one_or_none()
                return description_extras.scene_titles(str(store.readable_path(key))) if key else {}
            except (KeyError, ValueError, FileNotFoundError, PermissionError):
                return {}
    return {}


def _thumbnail_start(
    row: Any, metadata: publish_metadata.Metadata, now: datetime
) -> dict[str, Any]:
    if metadata.thumbnail is False or _thumbnail_asset(row.assets) is None:
        return {}
    return {"thumbnail_state": "PENDING", "thumbnail_next_at": now, "thumbnail_attempts": 0}


_THUMBNAIL_DUE = text(
    """
    SELECT t.publication_id, t.remote_id, t.thumbnail_attempts, p.destination, d.platform,
           coalesce(r.package ->> 'title', w.display_name) AS title, r.assets AS assets
    FROM publication_attempt t
    JOIN publication p ON p.id = t.publication_id
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval ap ON ap.id = p.approval_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    WHERE t.state = 'PUBLISHED' AND t.thumbnail_state = 'PENDING'
      AND t.thumbnail_next_at <= :now AND d.platform = ANY(:platforms)
    ORDER BY t.updated_at
    LIMIT 1
    FOR UPDATE OF t SKIP LOCKED
    """
)


def _thumbnails(
    engine: Engine,
    vault: Vault,
    adapters: Mapping[str, Adapter],
    store: ArtifactStore,
    now: datetime,
) -> int:
    """Set the thumbnails of uploaded videos. The video stays published when this fails."""
    done = 0
    for _ in range(PASS_LIMIT):
        with engine.begin() as conn:
            row = conn.execute(_THUMBNAIL_DUE, {"now": now, "platforms": sorted(adapters)}).first()
            if row is None:
                break
            # Claim it, so a second pass or process does not take the same one while this works.
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == row.publication_id)
                .values(thumbnail_next_at=now + timedelta(seconds=THUMBNAIL_CLAIM_SECONDS))
            )
            try:
                secrets = _secrets(conn, vault, row.platform, row.destination)
            except (VaultOpenError, VaultUnavailableError):
                secrets = None  # recorded below as a failure, so it cannot block the next one
            image = conn.execute(
                select(artifact.c.object_key, artifact.c.media_type).where(
                    artifact.c.id == _thumbnail_asset(row.assets)
                )
            ).first()
        done += 1
        code: str | None = None
        retry_it = False
        rejected = False
        try:
            if secrets is None or image is None:
                raise UploadError(
                    "publish.credential_missing"
                    if secrets is None
                    else "publish.artifact_unreadable"
                )
            adapters[row.platform].set_thumbnail(
                row.remote_id,
                store.readable_path(image.object_key),
                image.media_type or "image/png",
                secrets,
            )
        except UploadError as exc:
            code, retry_it, rejected = exc.code, exc.retry, exc.rejects_credential
        except (FileNotFoundError, PermissionError):
            code = "publish.artifact_unreadable"
        except Exception:
            log.exception("thumbnail failed", extra={"fields": {"destination": row.destination}})
            code = "publish.error"
        _thumbnail_result(engine, row, code, retry_it, rejected, now)
    return done


def _thumbnail_result(
    engine: Engine, row: Any, code: str | None, retry_it: bool, rejected: bool, now: datetime
) -> None:
    attempts = row.thumbnail_attempts + 1
    where = publication_attempt.c.publication_id == row.publication_id
    with engine.begin() as conn:
        if code is None:
            conn.execute(
                update(publication_attempt)
                .where(where)
                .values(
                    thumbnail_state="SET",
                    thumbnail_attempts=attempts,
                    thumbnail_error=None,
                    thumbnail_next_at=None,
                )
            )
            audit_step(conn, "publication.thumbnail_set", row.publication_id)
        elif retry_it and attempts < THUMBNAIL_MAX_ATTEMPTS:
            wait = timedelta(seconds=THUMBNAIL_WAIT_SECONDS * 2 ** (attempts - 1))
            conn.execute(
                update(publication_attempt)
                .where(where)
                .values(
                    thumbnail_attempts=attempts,
                    thumbnail_error=code,
                    thumbnail_next_at=now + wait,
                )
            )
        else:
            conn.execute(
                update(publication_attempt)
                .where(where)
                .values(
                    thumbnail_state="FAILED",
                    thumbnail_attempts=attempts,
                    thumbnail_error=code,
                    thumbnail_next_at=None,
                )
            )
            audit_step(conn, "publication.thumbnail_failed", row.publication_id, error_code=code)
            if rejected:
                credentials.mark_rejected(
                    conn, destination_credential_name(row.destination), actor=SYSTEM
                )
            notifications.enqueue_thumbnail_failed(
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


def _playlist_start(metadata: publish_metadata.Metadata, now: datetime) -> dict[str, Any]:
    if metadata.playlist_id is None:
        return {}
    return {
        "playlist_id": metadata.playlist_id,
        "playlist_state": "PENDING",
        "playlist_next_at": now,
        "playlist_attempts": 0,
    }


_PLAYLIST_DUE = text(
    """
    SELECT t.publication_id, t.remote_id, t.playlist_id, t.playlist_attempts, p.destination,
           d.platform
    FROM publication_attempt t
    JOIN publication p ON p.id = t.publication_id
    JOIN publishing_destination d ON d.id = p.destination
    WHERE t.state = 'PUBLISHED' AND t.playlist_state = 'PENDING'
      AND t.playlist_next_at <= :now AND d.platform = ANY(:platforms)
    ORDER BY t.updated_at
    LIMIT 1
    FOR UPDATE OF t SKIP LOCKED
    """
)


def _playlists(engine: Engine, vault: Vault, adapters: Mapping[str, Adapter], now: datetime) -> int:
    """Add uploaded videos to their playlist. The video stays published when this fails."""
    done = 0
    for _ in range(PASS_LIMIT):
        with engine.begin() as conn:
            row = conn.execute(_PLAYLIST_DUE, {"now": now, "platforms": sorted(adapters)}).first()
            if row is None:
                break
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == row.publication_id)
                .values(playlist_next_at=now + timedelta(seconds=THUMBNAIL_CLAIM_SECONDS))
            )
            try:
                secrets = _secrets(conn, vault, row.platform, row.destination)
            except (VaultOpenError, VaultUnavailableError):
                secrets = None
        done += 1
        code: str | None = None
        retry_it = False
        try:
            if secrets is None:
                raise UploadError("publish.credential_missing")
            adapters[row.platform].add_to_playlist(row.remote_id, row.playlist_id, secrets)
        except UploadError as exc:
            code, retry_it = exc.code, exc.retry
        except Exception:
            log.exception("playlist failed", extra={"fields": {"destination": row.destination}})
            code = "publish.error"
        attempts = row.playlist_attempts + 1
        values: dict[str, Any] = {"playlist_attempts": attempts, "playlist_error": code}
        if code is None:
            values.update(playlist_state="ADDED", playlist_next_at=None)
        elif retry_it and attempts < THUMBNAIL_MAX_ATTEMPTS:
            wait = timedelta(seconds=THUMBNAIL_WAIT_SECONDS * 2 ** (attempts - 1))
            values.update(playlist_next_at=now + wait)
        else:
            values.update(playlist_state="FAILED", playlist_next_at=None)
        with engine.begin() as conn:
            conn.execute(
                update(publication_attempt)
                .where(publication_attempt.c.publication_id == row.publication_id)
                .values(**values)
            )
            if values.get("playlist_state") == "ADDED":
                audit_step(conn, "publication.playlist_added", row.publication_id)
            elif values.get("playlist_state") == "FAILED":
                audit_step(conn, "publication.playlist_failed", row.publication_id, error_code=code)
    return done


_LOST = text(
    """
    SELECT t.publication_id, t.attempts, p.destination, d.platform, d.account_id,
           coalesce(r.package ->> 'title', w.display_name) AS title
    FROM publication_attempt t
    JOIN publication p ON p.id = t.publication_id
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval ap ON ap.id = p.approval_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    WHERE t.state = 'UPLOADING' AND t.updated_at < :before AND d.platform = ANY(:platforms)
    FOR UPDATE OF t SKIP LOCKED
    """
)


def lost_uploads(conn: Connection, platforms: list[str], before: datetime) -> list[Any]:
    return list(conn.execute(_LOST, {"before": before, "platforms": platforms}).all())


def _reap(engine: Engine, platforms: list[str], now: datetime) -> None:
    """An upload that never reported back is taken as lost, not retried (see the module note)."""
    with engine.begin() as conn:
        for item in lost_uploads(conn, platforms, now - timedelta(seconds=STALE_UPLOAD_SECONDS)):
            finish_failed(conn, item, INTERRUPTED, attempts=item.attempts, now=now)


MIN_SCHEDULE_LEAD = timedelta(minutes=15)  # a default, not confirmed with YouTube


def check_schedule(publish_at: datetime, now: datetime | None = None) -> datetime:
    """The time as UTC, or ``schedule.too_soon``. A time without a zone is refused too."""
    if publish_at.tzinfo is None:
        raise UnprocessableError("The time needs a time zone", code="schedule.no_zone")
    when = publish_at.astimezone(UTC)
    if when < (now or utcnow()) + MIN_SCHEDULE_LEAD:
        raise UnprocessableError(
            "Choose a time at least 15 minutes from now",
            code="schedule.too_soon",
            details={"minutes": int(MIN_SCHEDULE_LEAD.total_seconds() // 60)},
        )
    return when


def save_plan(
    conn: Connection,
    publication_id: UUID,
    *,
    overrides: dict[str, Any],
    publish_at: datetime | None,
    actor: audit.Actor,
    target_plan: dict[str, Any] | None = None,
    snapshot_version: str | None = None,
) -> None:
    """Keep how the owner wants one handoff published, in the transaction of the handoff."""
    clean = publish_metadata.check_overrides(overrides)
    when = check_schedule(publish_at) if publish_at is not None else None
    values: dict[str, Any] = {"overrides": clean, "publish_at": when}
    if target_plan is not None:
        values["target_plan"] = target_plan
    if snapshot_version is not None:
        values["snapshot_version"] = snapshot_version
    conn.execute(
        insert(publication_plan)
        .values(publication_id=publication_id, created_by=actor.id, **values)
        .on_conflict_do_update(index_elements=[publication_plan.c.publication_id], set_=values)
    )
    _check_footer_fits(conn, publication_id)
    audit.record(
        conn,
        actor=actor,
        action="publication.planned",
        entity_type="publication",
        entity_id=publication_id,
        after={"edited": sorted(clean), "publish_at": when.isoformat() if when else None},
    )


def _check_footer_fits(conn: Connection, publication_id: UUID) -> None:
    """Refuse an edited description that leaves no room for the footer, before it is queued."""
    row = conn.execute(
        text(
            "SELECT pl.overrides, pl.footer, r.package, d.defaults, d.platform FROM publication p "
            "JOIN publication_plan pl ON pl.publication_id = p.id "
            "JOIN approval a ON a.id = p.approval_id "
            "JOIN publishing_destination d ON d.id = p.destination "
            "LEFT JOIN intake_record r ON r.workflow_instance_id = a.workflow_instance_id "
            "WHERE p.id = :p"
        ),
        {"p": publication_id},
    ).one()
    if row.platform != "youtube":
        return  # a caption is shortened to fit (ve_orchestrator.instagram.caption)
    description = publish_metadata.resolve(row.overrides, row.package, row.defaults).description
    description_footer.compose(description, row.footer, publish_metadata.MAX_DESCRIPTION_BYTES)


def retry(
    conn: Connection,
    publication_id: UUID,
    *,
    actor: audit.Actor,
    reason: str,
    publish_at: datetime | None = None,
) -> None:
    """The owner tries a failed upload again, after checking the channel for a half-done one.

    A new time replaces the old one, which matters when the old one has passed.
    """
    publication.require_publishing()
    found = conn.execute(
        text("SELECT artifact_id FROM publication WHERE id = :p"), {"p": publication_id}
    ).scalar_one_or_none()
    if found is not None:
        protection.require_protected(conn, found)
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
    if publish_at is not None:
        automatic = conn.execute(
            text(
                "SELECT 1 FROM publication p JOIN approval a ON a.id = p.approval_id "
                "WHERE p.id = :p AND a.decision = 'AUTO_APPROVED'"
            ),
            {"p": publication_id},
        ).first()
        if automatic is not None:
            raise ConflictError(
                "An automatic private upload cannot be scheduled",
                code="publication.auto_unschedulable",
            )
        when = check_schedule(publish_at)
        changed = conn.execute(
            update(publication_plan)
            .where(publication_plan.c.publication_id == publication_id)
            .values(publish_at=when)
        ).rowcount
        if not changed:
            conn.execute(
                insert(publication_plan).values(
                    publication_id=publication_id, publish_at=when, created_by=actor.id
                )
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


# For Instagram the owner gives the code in the address of the Reel, which is what they can see.
REMOTE_URLS = {
    "youtube": "https://www.youtube.com/watch?v={id}",
    "instagram": "https://www.instagram.com/reel/{id}/",
}


def resolve(
    conn: Connection,
    publication_id: UUID,
    *,
    uploaded: bool,
    remote_id: str | None,
    actor: audit.Actor,
    reason: str,
) -> None:
    """The owner records what the channel shows for an uncertain upload.

    Not uploaded: the attempt fails and may be retried. Uploaded: it is published with the video
    ID the owner found, and the video may become final, as after any upload.
    """
    if actor.type != "user":
        raise ConflictError("Only a person can resolve an upload", code="approval.requires_owner")
    found = conn.execute(
        text(
            "SELECT t.state, d.platform, d.defaults, x.assets, x.package, pl.overrides "
            "FROM publication_attempt t "
            "JOIN publication p ON p.id = t.publication_id "
            "JOIN publishing_destination d ON d.id = p.destination "
            "JOIN approval a ON a.id = p.approval_id "
            "LEFT JOIN intake_record x ON x.workflow_instance_id = a.workflow_instance_id "
            "LEFT JOIN publication_plan pl ON pl.publication_id = p.id "
            "WHERE t.publication_id = :p FOR UPDATE OF t"
        ),
        {"p": publication_id},
    ).one_or_none()
    if found is None:
        raise NotFoundError("No upload for this handoff", code="publication.not_found")
    if found.state != "UNCERTAIN":
        raise ConflictError(
            "Only an uncertain upload is resolved",
            code="publication.not_uncertain",
            details={"state": found.state},
        )
    now = utcnow()
    is_tiktok = found.platform == "tiktok"
    if not uploaded:
        if is_tiktok:
            from ve_orchestrator import tiktok_publishing

            tiktok_publishing.resolve_owner(
                conn, publication_id, uploaded=False, remote_id=None, now=now
            )
        conn.execute(
            update(publication_attempt)
            .where(publication_attempt.c.publication_id == publication_id)
            .values(state="FAILED", updated_at=now)
        )
        audit.record(
            conn,
            actor=actor,
            action="publication.resolved",
            entity_type="publication",
            entity_id=publication_id,
            after={"uploaded": False},
            reason=reason,
        )
        return
    if not remote_id:
        raise UnprocessableError(
            "Give the platform's ID of the video you found",
            code="publication.remote_id_required",
        )
    if is_tiktok:
        from ve_orchestrator import tiktok_publishing

        tiktok_publishing.resolve_owner(
            conn, publication_id, uploaded=True, remote_id=remote_id, now=now
        )
    template = REMOTE_URLS.get(found.platform)
    url = template.format(id=remote_id) if template is not None else None
    metadata = publish_metadata.resolve(found.overrides, found.package, found.defaults)
    # Only YouTube takes a thumbnail and a playlist after the upload.
    after = (
        {**_thumbnail_start(found, metadata, now), **_playlist_start(metadata, now)}
        if found.platform == "youtube"
        else {}
    )
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == publication_id)
        .values(
            state="PUBLISHED",
            remote_id=remote_id,
            remote_url=url,
            error_code=None,
            updated_at=now,
            **after,
        )
    )
    audit.record(
        conn,
        actor=actor,
        action="publication.resolved",
        entity_type="publication",
        entity_id=publication_id,
        after={"uploaded": True, "remote_id": remote_id},
        reason=reason,
    )
    video_finality.on_published(conn, publication_id, actor)
    notifications.enqueue_studio_published(conn, publication_id, now=now)


def retry_thumbnail(
    conn: Connection, publication_id: UUID, *, actor: audit.Actor, reason: str
) -> None:
    """The owner tries a failed thumbnail again, after removing what refused it."""
    publication.require_publishing()
    found = conn.execute(
        select(publication_attempt.c.state, publication_attempt.c.thumbnail_state)
        .where(publication_attempt.c.publication_id == publication_id)
        .with_for_update()
    ).one_or_none()
    if found is None:
        raise NotFoundError("No upload for this handoff", code="publication.not_found")
    if (found.state, found.thumbnail_state) != ("PUBLISHED", "FAILED"):
        raise ConflictError(
            "Only a failed thumbnail of a published video can be tried again",
            code="publication.thumbnail_not_failed",
            details={"state": found.state, "thumbnail_state": found.thumbnail_state},
        )
    now = utcnow()
    conn.execute(
        update(publication_attempt)
        .where(publication_attempt.c.publication_id == publication_id)
        .values(
            thumbnail_state="PENDING",
            thumbnail_next_at=now,
            thumbnail_attempts=0,
            thumbnail_error=None,
            updated_at=now,
        )
    )
    audit.record(
        conn,
        actor=actor,
        action="publication.thumbnail_retried",
        entity_type="publication",
        entity_id=publication_id,
        reason=reason,
    )


def client_credentials_present(conn: Connection) -> bool:
    stored = credentials.present(conn)
    return YOUTUBE_CLIENT_ID in stored and YOUTUBE_CLIENT_SECRET in stored
