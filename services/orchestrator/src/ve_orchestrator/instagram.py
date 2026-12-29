"""Instagram Reels through Meta's official Graph API: login, caption, and the calls of an upload.

Design: docs/architecture/publishing-adapters.md. The file goes straight to Meta with the
resumable upload, so no public address of our storage is ever needed. That upload is documented
only for Facebook Login for Business, which is why the login is that one. When that upload
endpoint fails on a long video, ``ve_orchestrator.staged`` may retry the container with a
short-lived signed link (``video_url``) for the same approved artifact.

An upload has two halves. ``create``, ``send`` and ``status`` fill a *container* nobody can see;
``publish`` makes it a public post. Only ``publish`` can leave a doubt, and it says so with
``PublishUnknownError``. ``ve_orchestrator.staged`` decides what follows.

This module has been tested only against a fake HTTP transport, never against Meta itself.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import struct
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from ve_orchestrator import description_footer, footage_credits, publish_metadata
from ve_orchestrator.publishing import UploadError
from ve_orchestrator.publishing_accounts import Choice

PLATFORM = "instagram"
APP_ID = "meta.app_id"
APP_SECRET = "meta.app_secret"  # noqa: S105 - a credential name, not a value
LOGIN_CONFIG_ID = "meta.login_config_id"

GRAPH_VERSION = "v27.0"
GRAPH_URL = f"https://graph.facebook.com/{GRAPH_VERSION}"
LOGIN_URL = f"https://www.facebook.com/{GRAPH_VERSION}/dialog/oauth"
UPLOAD_HOST = "rupload.facebook.com"
UPLOAD_URL = f"https://{UPLOAD_HOST}/ig-api-upload/{GRAPH_VERSION}"
REEL_URL = "https://www.instagram.com/reel/{id}/"

TIMEOUT = httpx.Timeout(10.0, read=120.0, write=120.0)
CHUNK_BYTES = 8 * 1024 * 1024
# The index and duration of an MP4 are in the first box after ftyp when faststart is used.
MP4_HEAD_BYTES = 4 * 1024 * 1024

# Waiting longer than the usual backoff is what helps against a limit.
LIMIT_WAIT = timedelta(hours=6)

CAPTION_CHARS = 2200
CAPTION_HASHTAGS = 30
# The description keeps at least this much of the caption when a video has many credits.
CAPTION_DESCRIPTION_CHARS = 500


# --- the caption ----------


def caption_length(value: str) -> int:
    """UTF-16 units: never less than the characters Instagram counts, so the limit always holds."""
    return len(value.encode("utf-16-le")) // 2


def shorten(value: str, limit: int) -> str:
    """The text cut at a word with an ellipsis when it is longer than ``limit``."""
    if caption_length(value) <= limit:
        return value
    kept = value
    while kept and caption_length(kept) > limit - 1:
        head, _, _ = kept.rpartition(" ")
        kept = head if head else kept[: max(0, limit // 2 - 1)]
        if not head:
            break
    return kept.rstrip() + "…" if kept.strip() else ""


def caption(
    metadata: publish_metadata.Metadata,
    credits: list[footage_credits.Credit],
    footer: dict[str, Any] | None,
) -> str:
    """Description, required credits, channel links, and hashtags when there is room.

    Instagram allows far less text than YouTube. Credits and links are always kept whole; the
    description is shortened, because a caption that is too long must not stop the video.
    """
    description = (metadata.description or "").strip()
    links = description_footer.compose("", footer, CAPTION_CHARS, caption_length) or ""
    kept = min(caption_length(description), CAPTION_DESCRIPTION_CHARS)
    gaps = 2 * caption_length(footage_credits.SEPARATOR)
    owed = CAPTION_CHARS - caption_length(links) - kept - gaps
    block = footage_credits.append_to(None, credits, owed, caption_length) or ""
    room = CAPTION_CHARS - caption_length(links) - caption_length(block) - gaps
    body = "\n\n".join(part for part in (shorten(description, room), block) if part)
    text = description_footer.compose(body, footer, CAPTION_CHARS, caption_length) or ""
    return _with_hashtags(text, metadata.tags or ())


def _with_hashtags(text: str, tags: Sequence[str]) -> str:
    present = {word.lower() for word in re.findall(r"(?<!\S)#(\w+)", text)}
    line = ""
    for tag in tags:
        word = re.sub(r"\W", "", tag)
        if not word or word.lower() in present or len(present) >= CAPTION_HASHTAGS:
            continue
        longer = f"{line} #{word}" if line else f"#{word}"
        if caption_length(f"{text}\n\n{longer}" if text else longer) > CAPTION_CHARS:
            break
        present.add(word.lower())
        line = longer
    return "\n\n".join(part for part in (text, line) if part)


# --- what Meta answers ----------


@dataclass(frozen=True)
class Access:
    """What a call needs to act for one account. Never logged, never audited."""

    token: str
    app_secret: str
    user_id: str


@dataclass(frozen=True)
class Reel:
    path: Path
    caption: str
    share_to_feed: bool = True
    thumb_offset_ms: int | None = None
    ai_generated: bool | None = None


@dataclass(frozen=True)
class Status:
    code: str  # Meta's IN_PROGRESS, FINISHED, PUBLISHED, EXPIRED, ERROR, or our GONE
    error: str | None = None  # our stable code, when ``code`` is ERROR
    retry: bool = False
    transient: bool = False  # ERROR that may still finish; poll this container again


@dataclass(frozen=True)
class Post:
    id: str
    caption: str
    permalink: str | None
    at: datetime


class PublishUnknownError(Exception):
    """Publishing was asked for and no usable answer came: the post may be public."""


NOT_READY = "publish.not_ready"
CONTAINER_GONE = "publish.container_gone"
PROCESSING_FAILED = "publish.processing_failed"
TRUNCATED_MEDIA = "publish.truncated_media"
MEDIA_UNVERIFIED = "publish.media_unverified"

_SUBCODES: Mapping[int, UploadError] = {
    2207042: UploadError("publish.quota_exceeded", retry=True, wait=LIMIT_WAIT),
    2207027: UploadError(NOT_READY, retry=True),
    2207065: UploadError(NOT_READY, retry=True),  # video_status unknown until the type is known
    2207006: UploadError(CONTAINER_GONE, retry=True),
    2207008: UploadError(CONTAINER_GONE, retry=True),
    2207020: UploadError(CONTAINER_GONE, retry=True),
    2207050: UploadError("publish.account_restricted"),
    2207051: UploadError("publish.account_restricted"),
    2207010: UploadError("publish.caption_refused"),
    2207026: UploadError("publish.video_refused"),
}
_THROTTLED = {4, 17, 32, 613}
_UNCLEAR = {-1, 1, 2}  # Meta's "unknown" and "temporary" errors


def _copy(error: UploadError) -> UploadError:
    return UploadError(
        error.code, retry=error.retry, rejects_credential=error.rejects_credential, wait=error.wait
    )


def _error(response: httpx.Response) -> dict[str, Any]:
    try:
        found = response.json().get("error")
    except (ValueError, AttributeError):
        return {}
    return found if isinstance(found, dict) else {}


def _unclear(response: httpx.Response) -> bool:
    """The answer does not say whether the request was carried out."""
    error = _error(response)
    return (
        response.status_code >= 500
        or not error
        or error.get("is_transient") is True
        or (error.get("code") in _UNCLEAR and error.get("error_subcode") not in _SUBCODES)
    )


def _refusal(response: httpx.Response) -> UploadError:
    error = _error(response)
    code, subcode = error.get("code"), error.get("error_subcode")
    if isinstance(subcode, int) and subcode in _SUBCODES:
        return _copy(_SUBCODES[subcode])
    if code == 190:
        return UploadError("credential.rejected", rejects_credential=True)
    if code in _THROTTLED or response.status_code == 429:
        return UploadError("publish.quota_exceeded", retry=True, wait=LIMIT_WAIT)
    if code == 10 or (isinstance(code, int) and 200 <= code < 300):
        return UploadError("publish.forbidden")
    if _unclear(response):
        return UploadError("publish.platform_unavailable", retry=True)
    return UploadError("publish.invalid_request")


def _chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as handle:
        while block := handle.read(CHUNK_BYTES):
            yield block


def _upload_pending(response: httpx.Response) -> bool:
    """Meta's upload gateway can time out after taking the bytes, and still process the container.

    Its status decides whether the upload is usable, not this answer.
    """
    if response.status_code != 400:
        return False
    try:
        debug = response.json().get("debug_info")
    except (ValueError, AttributeError):
        return False
    return isinstance(debug, dict) and debug.get("type") == "ProcessingFailedError"


def _phase_error(video_status: Any) -> bool:
    """Whether Meta's upload or processing phase says the container is broken."""
    if not isinstance(video_status, dict):
        return False
    for name in ("uploading_phase", "processing_phase"):
        phase = video_status.get(name)
        if isinstance(phase, dict) and str(phase.get("status") or "").lower() == "error":
            return True
    return False


def _flag(value: bool) -> str:
    return "true" if value else "false"


def _proof(token: str, app_secret: str) -> str:
    return hmac.new(app_secret.encode(), token.encode(), hashlib.sha256).hexdigest()


def _moov_seconds(moov: bytes) -> float | None:
    pos = 0
    while pos + 8 <= len(moov):
        size, kind = struct.unpack(">I4s", moov[pos : pos + 8])
        header = 8
        if size == 1:
            if pos + 16 > len(moov):
                return None
            size = struct.unpack(">Q", moov[pos + 8 : pos + 16])[0]
            header = 16
        if size < header or pos + size > len(moov):
            return None
        if kind == b"mvhd":
            body = moov[pos + header : pos + size]
            if len(body) < 20:
                return None
            if body[0] == 1:
                if len(body) < 32:
                    return None
                timescale, duration = struct.unpack(">IQ", body[20:32])
            else:
                timescale, duration = struct.unpack(">II", body[12:20])
            return duration / timescale if timescale else None
        pos += size
    return None


def mp4_seconds(head: bytes) -> float | None:
    """The movie duration of an MP4 when its moov box is complete in ``head``."""
    pos = 0
    while pos + 8 <= len(head):
        size, kind = struct.unpack(">I4s", head[pos : pos + 8])
        header = 8
        if size == 1:
            if pos + 16 > len(head):
                return None
            size = struct.unpack(">Q", head[pos + 8 : pos + 16])[0]
            header = 16
        elif size == 0:
            size = len(head) - pos
        if size < header:
            return None
        if kind == b"moov":
            if pos + size > len(head):
                return None
            return _moov_seconds(head[pos + header : pos + size])
        if pos + size > len(head):
            return None
        pos += size
    return None


class InstagramAdapter:
    platform = PLATFORM

    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    def _auth(self, access: Access) -> dict[str, str]:
        return {
            "access_token": access.token,
            "appsecret_proof": _proof(access.token, access.app_secret),
        }

    def _get(self, access: Access, path: str, **params: str) -> dict[str, Any]:
        try:
            response = self._http.get(
                f"{GRAPH_URL}/{path}", params={**params, **self._auth(access)}, timeout=TIMEOUT
            )
        except httpx.HTTPError:
            raise UploadError("publish.network", retry=True) from None
        return self._document(response)

    @staticmethod
    def _document(response: httpx.Response) -> dict[str, Any]:
        if response.status_code != 200:
            raise _refusal(response)
        try:
            found = response.json()
        except ValueError:
            found = None
        if not isinstance(found, dict):
            raise UploadError("publish.platform_unavailable", retry=True)
        return found

    # --- the account ---

    def choices(self, token: str, app_secret: str) -> list[Choice]:
        """The Instagram accounts this login may publish to: one per Facebook Page it covers."""
        found = self._get(
            Access(token, app_secret, ""),
            "me/accounts",
            fields="id,name,instagram_business_account{id,username}",
            limit="100",
        )
        accounts = [
            page["instagram_business_account"]
            for page in found.get("data") or []
            if isinstance(page, dict) and isinstance(page.get("instagram_business_account"), dict)
        ]
        by_id = {
            str(a["id"]): Choice(str(a["id"]), str(a.get("username") or a["id"]))
            for a in accounts
            if a.get("id")
        }
        return sorted(by_id.values(), key=lambda choice: choice.handle)

    def room(self, access: Access) -> bool:
        """Whether the account may publish one more now. The limit is Meta's answer, not ours."""
        found = self._get(
            access, f"{access.user_id}/content_publishing_limit", fields="quota_usage,config"
        )
        rows = found.get("data") or []
        row = rows[0] if rows and isinstance(rows[0], dict) else {}
        total, used = (row.get("config") or {}).get("quota_total"), row.get("quota_usage")
        # An answer without numbers must not stop the video: publishing itself says no if it must.
        return not (isinstance(total, int) and isinstance(used, int) and used >= total)

    # --- filling a container: nothing here is public ---

    def create(self, access: Access, reel: Reel, *, source_url: str | None = None) -> str:
        data = {
            "media_type": "REELS",
            "caption": reel.caption,
            "share_to_feed": _flag(reel.share_to_feed),
        }
        if source_url is not None:
            data["video_url"] = source_url
        else:
            data["upload_type"] = "resumable"
        if reel.thumb_offset_ms is not None:
            data["thumb_offset"] = str(reel.thumb_offset_ms)
        if reel.ai_generated is not None:
            data["is_ai_generated"] = _flag(reel.ai_generated)
        try:
            response = self._http.post(
                f"{GRAPH_URL}/{access.user_id}/media",
                data={**data, **self._auth(access)},
                timeout=TIMEOUT,
            )
        except httpx.HTTPError:
            raise UploadError("publish.network", retry=True) from None
        found = self._document(response).get("id")
        if not found:
            raise UploadError("publish.platform_unavailable", retry=True)
        return str(found)

    def send(self, access: Access, container_id: str, path: Path) -> None:
        """The bytes, straight to Meta. The address is ours to build, so the token goes nowhere
        else whatever an answer says."""
        try:
            response = self._http.post(
                f"{UPLOAD_URL}/{container_id}",
                content=_chunks(path),
                headers={
                    "Authorization": f"OAuth {access.token}",
                    "offset": "0",
                    "file_size": str(path.stat().st_size),
                    "Content-Length": str(path.stat().st_size),
                },
                timeout=TIMEOUT,
            )
        except httpx.HTTPError:
            raise UploadError("publish.network", retry=True) from None
        if _upload_pending(response):
            # A ProcessingFailedError can leave a container that is already dead, while its
            # top-level status still says IN_PROGRESS. Ask now instead of waiting two hours.
            try:
                state = self.status(access, container_id)
            except UploadError:
                return
            if state.code in ("ERROR", "EXPIRED", "GONE") and not state.transient:
                code = state.error or PROCESSING_FAILED
                raise UploadError(code, retry=state.retry or state.code != "ERROR")
            return
        if self._document(response).get("success") is not True:
            raise UploadError("publish.platform_unavailable", retry=True)

    def status(self, access: Access, container_id: str) -> Status:
        try:
            found = self._get(access, container_id, fields="id,status,status_code,video_status")
        except UploadError as exc:
            if exc.code == CONTAINER_GONE:
                return Status("GONE")
            if exc.code != NOT_READY:
                raise
            # A container that failed while Meta was reading its source rejects the video_status
            # field with 2207065 instead of reporting the error. Ask for the plain fields.
            try:
                found = self._get(access, container_id, fields="id,status,status_code")
            except UploadError as plain:
                if plain.code == CONTAINER_GONE:
                    return Status("GONE")
                raise
        if _phase_error(found.get("video_status")):
            # Meta can report an error inside the phases while the top-level status is still
            # IN_PROGRESS, or even FINISHED. The bytes are gone and the container is unusable.
            return Status("ERROR", PROCESSING_FAILED, True)
        code = str(found.get("status_code") or "IN_PROGRESS")
        if code != "ERROR":
            return Status(code)
        named = re.search(r"\b(22070\d\d)\b", str(found.get("status") or ""))
        subcode = int(named.group(1)) if named else None
        if subcode == 2207077:
            # Meta reports this about two minutes after creating a long video_url container and
            # can still finish the same container later (confirmed live 29 Dec 2026).
            return Status(code, PROCESSING_FAILED, True, transient=True)
        known = _SUBCODES.get(subcode) if subcode is not None else None
        if known is not None:
            return Status(code, known.code, known.retry)
        return Status(code, PROCESSING_FAILED, True)

    # --- making it public ---

    def publish(self, access: Access, container_id: str) -> str:
        """The ID of the public post.

        ``UploadError`` means Meta did not publish it. ``PublishUnknownError`` means nobody can say.
        """
        try:
            response = self._http.post(
                f"{GRAPH_URL}/{access.user_id}/media_publish",
                data={"creation_id": container_id, **self._auth(access)},
                timeout=TIMEOUT,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise UploadError("publish.network", retry=True) from None  # it never left
        except httpx.HTTPError:
            raise PublishUnknownError from None
        if response.status_code == 200:
            try:
                found = response.json().get("id")
            except (ValueError, AttributeError):
                found = None
            if found:
                return str(found)
            raise PublishUnknownError
        if _unclear(response):
            raise PublishUnknownError
        raise _refusal(response)

    def permalink(self, access: Access, media_id: str) -> str | None:
        return _instagram_url(self._get(access, media_id, fields="permalink").get("permalink"))

    def media_seconds(self, access: Access, media_id: str) -> float | None:
        """The duration Meta serves for a published Reel, or ``None`` when it cannot be read."""
        try:
            found = self._get(access, media_id, fields="media_url")
        except UploadError:
            return None
        url = found.get("media_url")
        if not isinstance(url, str) or urlsplit(url).scheme != "https":
            return None
        try:
            with self._http.stream(
                "GET",
                url,
                headers={"Range": f"bytes=0-{MP4_HEAD_BYTES - 1}"},
                timeout=TIMEOUT,
                follow_redirects=True,
            ) as response:
                if response.status_code not in (200, 206):
                    return None
                head = bytearray()
                for chunk in response.iter_bytes():
                    head.extend(chunk)
                    seconds = mp4_seconds(bytes(head))
                    if seconds is not None:
                        return seconds
                    if len(head) >= MP4_HEAD_BYTES:
                        return None
        except httpx.HTTPError:
            return None
        return None

    def posts_since(self, access: Access, since: datetime) -> list[Post]:
        """The account's Reels published since then, to find one whose answer was lost."""
        found = self._get(
            access,
            f"{access.user_id}/media",
            fields="id,caption,permalink,timestamp,media_product_type",
            since=str(int(since.timestamp())),
            limit="100",
        )
        posts = []
        for item in found.get("data") or []:
            if not isinstance(item, dict) or item.get("media_product_type") != "REELS":
                continue
            try:
                at = datetime.strptime(str(item["timestamp"]), "%Y-%m-%dT%H:%M:%S%z")
                post_id = str(item["id"])
            except (KeyError, ValueError):
                continue
            if at >= since:
                posts.append(
                    Post(
                        post_id,
                        str(item.get("caption") or ""),
                        _instagram_url(item.get("permalink")),
                        at.astimezone(UTC),
                    )
                )
        return posts


def _instagram_url(value: Any) -> str | None:
    parts = urlsplit(value) if isinstance(value, str) else None
    if parts is None or parts.scheme != "https" or parts.hostname != "www.instagram.com":
        return None
    return str(value)


# --- the login ----------


def login_url(*, app_id: str, config_id: str, redirect_uri: str, state: str) -> str:
    """Where the owner signs in. The permissions are in the login configuration of the Meta app."""
    return str(
        httpx.URL(LOGIN_URL).copy_merge_params(
            {
                "client_id": app_id,
                "config_id": config_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "override_default_response_type": "true",
                "state": state,
            }
        )
    )


def exchange_code(
    http: httpx.Client, *, app_id: str, app_secret: str, redirect_uri: str, code: str
) -> tuple[str, int | None] | None:
    """The token for a login code and its lifetime in seconds, or ``None`` when Meta gives none.

    A web login gives a token that lasts an hour or two, so it is exchanged at once for the one
    that lasts about 60 days. A login configured for a system user token has nothing to exchange:
    what the code gave is kept, with its own lifetime.
    """
    app = {"client_id": app_id, "client_secret": app_secret}
    first = _token(http, {**app, "redirect_uri": redirect_uri, "code": code})
    if first is None:
        return None
    longer = _token(http, {**app, "grant_type": "fb_exchange_token", "fb_exchange_token": first[0]})
    return longer or first


def _token(http: httpx.Client, params: dict[str, str]) -> tuple[str, int | None] | None:
    try:
        response = http.get(f"{GRAPH_URL}/oauth/access_token", params=params, timeout=TIMEOUT)
        found = response.json() if response.status_code == 200 else {}
        token, lifetime = found.get("access_token"), found.get("expires_in")
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    if not isinstance(token, str) or not token.strip():
        return None
    return token.strip(), lifetime if isinstance(lifetime, int) and lifetime > 0 else None
