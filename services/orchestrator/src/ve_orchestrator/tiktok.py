"""TikTok Accounts API v1.3: media rules, caption, payload, transport, and login calls.

Contract: docs/architecture/publishing-adapters.md. Only the Business Organic Accounts API is
used (base ``https://business-api.tiktok.com/open_api/v1.3``); the advertising SDK, advertiser
tokens, ``open.tiktokapis.com/v2`` fields and Instagram container uploads are never used.

Media is fetched by TikTok from a short-lived URL the control plane issues. The adapter sends the
JSON ``business/video/publish/`` call once; a response without a usable task ID leaves the
outcome unknown, which the state machine records as ``UNCERTAIN`` instead of sending again.

Tested only against local fake transports, never against TikTok itself.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from ve_orchestrator import description_footer, footage_credits, publish_metadata
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.publishing import UploadError

PLATFORM = "tiktok"
APP_ID = "tiktok.app_id"
APP_SECRET = "tiktok.app_secret"  # noqa: S105 - a credential name, not a value

API_ORIGIN = "https://business-api.tiktok.com"
API_URL = f"{API_ORIGIN}/open_api/v1.3"
PUBLISH_URL = f"{API_URL}/business/video/publish/"
STATUS_URL = f"{API_URL}/business/publish/status/"
SETTINGS_URL = f"{API_URL}/business/video/settings/"
OAUTH_AUTHORIZE_URL = "https://business-api.tiktok.com/portal/auth"
OAUTH_TOKEN_URL = f"{API_URL}/tt_user/oauth2/token/"
TOKEN_INFO_URL = f"{API_URL}/tt_user/token_info/get/"
REFRESH_URL = f"{API_URL}/tt_user/oauth2/refresh_token/"
REVOKE_URL = f"{API_URL}/tt_user/oauth2/revoke/"

TIMEOUT = httpx.Timeout(10.0, read=60.0, write=60.0)

# --- account policies and media limits ---------------------------------------------------------

# TikTok rate limits documented for the Accounts API: 6 videos per minute and 15 per day per
# account. A lower operational limit may be enforced by settings; these are the ceilings.
QUOTA_PER_MINUTE = 6
QUOTA_PER_DAY = 15
QUOTA_DAY_SECONDS = 24 * 3600

# Media limits of a TikTok video post (docs/architecture/publishing-adapters.md). The account's
# maximum duration comes from /business/video/settings/; offline it is unknown and only the 600 s
# ceiling is applied, with a warning.
MIN_SIDE_PX = 360
MIN_FPS = Fraction(23)
MAX_FPS = Fraction(60)
MAX_BYTES = 1_000_000_000
MIN_DURATION_MS = Decimal(3000)
MAX_DURATION_MS = Decimal(600_000)

CAPTION_UTF16_LIMIT = 2200
MAX_MENTIONS = 30
CAPTION_HASHTAGS = 30

MEDIA_ORIGIN_KEY = "publish.tiktok.media_origin"
MEDIA_TTL_KEY = "publish.tiktok.media_ttl_minutes"
ENABLED_KEY = "publish.tiktok.enabled"

DEFAULT_MEDIA_TTL_MINUTES = 90
MIN_MEDIA_TTL_MINUTES = 30
MAX_MEDIA_TTL_MINUTES = 1440

# Stable validation codes (docs/architecture/publishing-adapters.md).
UNREADABLE = "tiktok.unreadable"
AUDIO_MISSING = "tiktok.audio_missing"
RESOLUTION_TOO_SMALL = "tiktok.resolution_too_small"
FPS_OUT_OF_RANGE = "tiktok.fps_out_of_range"
FILE_TOO_LARGE = "tiktok.file_too_large"
DURATION_TOO_SHORT = "tiktok.duration_too_short"
DURATION_EXCEEDED = "tiktok.duration_exceeded"
CAPTION_TOO_LONG = "tiktok.caption_too_long"
MENTION_LIMIT = "tiktok.mention_limit"
THUMBNAIL_OFFSET_OUT_OF_RANGE = "tiktok.thumbnail_offset_out_of_range"
MODE_MISSING = "tiktok.mode_missing"
DISCLOSURE_MISSING = "tiktok.disclosure_missing"
MEDIA_ORIGIN_MISSING = "tiktok.media_origin_missing"
SENDING_DISABLED = "tiktok.sending_disabled"
PERMISSION_MISSING = "tiktok.permission_missing"
ACCOUNT_LIMIT_UNAVAILABLE = "tiktok.account_limit_unavailable"

Mention = re.compile(r"(?<![A-Za-z0-9_@])@[A-Za-z0-9_](?:[A-Za-z0-9_.]{0,22}[A-Za-z0-9_])?")


@dataclass(frozen=True)
class Issue:
    """One validation finding, with the actual value, limit and recovery action."""

    code: str
    field: str
    message: str
    actual: Any = None
    limit: Any = None
    action: str = ""
    warning: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "field": self.field,
            "message": self.message,
            "actual": self.actual,
            "limit": self.limit,
            "action": self.action,
            "severity": "warning" if self.warning else "error",
        }


def issue_from_error(exc: UnprocessableError, field: str = "caption") -> Issue:
    details = exc.details or {}
    return Issue(
        code=exc.code,
        field=str(details.get("field") or field),
        message=str(exc),
        actual=details.get("actual"),
        limit=details.get("limit"),
        action=str(details.get("action") or "Fix the value and try again"),
    )


def raise_issues(issues: Sequence[Issue]) -> None:
    """Raise the first failing finding as an engine exception with stable code and details."""
    failures = [issue for issue in issues if not issue.warning]
    if not failures:
        return
    first = failures[0]
    raise UnprocessableError(
        first.message,
        code=first.code,
        details={
            "field": first.field,
            "actual": first.actual,
            "limit": first.limit,
            "action": first.action,
            "issues": [issue.as_dict() for issue in failures],
        },
    )


# --- media probing and validation --------------------------------------------------------------


@dataclass(frozen=True)
class MediaProbe:
    width: int
    height: int
    fps: Fraction | None
    duration_ms: Decimal | None
    size_bytes: int
    has_audio: bool
    format_name: str = ""
    audio_codec: str = ""


def _fraction(value: Any) -> Fraction | None:
    if not isinstance(value, str) or not value or value in ("0/0", "N/A"):
        return None
    try:
        found = Fraction(value)
    except (ValueError, ZeroDivisionError):
        return None
    return found if found > 0 else None


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "N/A":
        return None
    try:
        found = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return found if found >= 0 else None


def probe_document(document: Mapping[str, Any], *, size_bytes: int) -> MediaProbe:
    """Read the first video stream and audio presence from an ffprobe JSON document."""
    streams = [s for s in document.get("streams") or [] if isinstance(s, Mapping)]
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise UnprocessableError(
            "This file has no readable video stream",
            code=UNREADABLE,
            details={
                "field": "file",
                "actual": "no video stream",
                "limit": "an MP4 with one video stream",
                "action": "Choose a readable MP4 output",
            },
        )
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    fps = _fraction(video.get("avg_frame_rate")) or _fraction(video.get("r_frame_rate"))
    fmt = document.get("format") or {}
    duration_s = _decimal(fmt.get("duration"))
    if duration_s is None:
        duration_s = _decimal(video.get("duration"))
    duration_ms = duration_s * 1000 if duration_s is not None else None
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    return MediaProbe(
        width=width,
        height=height,
        fps=fps,
        duration_ms=duration_ms,
        size_bytes=size_bytes,
        has_audio=has_audio,
        audio_codec=next(
            (str(s.get("codec_name")) for s in streams if s.get("codec_type") == "audio"), ""
        ),
        format_name=str(fmt.get("format_name") or ""),
    )


def probe_file(path: Path) -> MediaProbe:
    """Probe an authorized local file with ffprobe. Never accepts a URL."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise UnprocessableError(
            "ffprobe is not installed, so the video cannot be checked",
            code=UNREADABLE,
            details={
                "field": "file",
                "actual": "ffprobe missing",
                "limit": "a readable MP4",
                "action": "Install ffprobe on the control plane",
            },
        )
    try:
        size = path.stat().st_size
        result = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            [
                ffprobe,
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        result = None
        size = 0
    if result is None or result.returncode != 0:
        raise UnprocessableError(
            "This file cannot be read as a video",
            code=UNREADABLE,
            details={
                "field": "file",
                "actual": "ffprobe could not read the file",
                "limit": "a readable MP4",
                "action": "Choose a readable MP4 output",
            },
        )
    try:
        document = json.loads(result.stdout)
    except ValueError:
        raise UnprocessableError(
            "This file cannot be read as a video",
            code=UNREADABLE,
            details={
                "field": "file",
                "actual": "unreadable probe output",
                "limit": "a readable MP4",
                "action": "Choose a readable MP4 output",
            },
        ) from None
    if not isinstance(document, Mapping):
        raise UnprocessableError("This file cannot be read as a video", code=UNREADABLE)
    return probe_document(document, size_bytes=size)


def validate_media(
    media: MediaProbe,
    *,
    max_video_post_duration_sec: int | None = None,
    require_audio: bool = True,
) -> list[Issue]:
    """All TikTok media findings, in a stable order. Warnings are not failures."""
    issues: list[Issue] = []
    if media.format_name and "mp4" not in media.format_name.lower():
        issues.append(
            Issue(
                UNREADABLE,
                "file",
                "The file is not an MP4 video",
                actual=media.format_name,
                limit="MP4",
                action="Choose the MP4 deliverable produced by the engine",
            )
        )
    if media.size_bytes > MAX_BYTES:
        issues.append(
            Issue(
                FILE_TOO_LARGE,
                "file",
                f"The file is larger than {MAX_BYTES} bytes",
                actual=media.size_bytes,
                limit=MAX_BYTES,
                action="Use a smaller approved encode",
            )
        )
    if min(media.width, media.height) < MIN_SIDE_PX:
        issues.append(
            Issue(
                RESOLUTION_TOO_SMALL,
                "resolution",
                f"Each side must be at least {MIN_SIDE_PX} pixels; this is {media.width} x "
                f"{media.height}",
                actual={"width": media.width, "height": media.height},
                limit=MIN_SIDE_PX,
                action=f"Use a video whose width and height are at least {MIN_SIDE_PX} px",
            )
        )
    if media.fps is None or not (MIN_FPS <= media.fps <= MAX_FPS):
        actual_fps = None if media.fps is None else float(media.fps)
        issues.append(
            Issue(
                FPS_OUT_OF_RANGE,
                "fps",
                f"Frame rate must be {MIN_FPS} to {MAX_FPS} fps; this is {actual_fps}",
                actual=actual_fps,
                limit={"min": float(MIN_FPS), "max": float(MAX_FPS)},
                action="Use a video encoded between 23 and 60 fps",
            )
        )
    if media.duration_ms is None:
        issues.append(
            Issue(
                UNREADABLE,
                "duration",
                "The video duration cannot be read",
                actual=None,
                limit={"min_ms": int(MIN_DURATION_MS), "max_ms": int(MAX_DURATION_MS)},
                action="Choose a readable MP4 output",
            )
        )
    else:
        if media.duration_ms < MIN_DURATION_MS:
            issues.append(
                Issue(
                    DURATION_TOO_SHORT,
                    "duration",
                    f"The video is shorter than {int(MIN_DURATION_MS)} ms",
                    actual=float(media.duration_ms / 1000),
                    limit={"min_seconds": float(MIN_DURATION_MS / 1000)},
                    action="Use a video of at least 3 seconds",
                )
            )
        ceiling = MAX_DURATION_MS
        if max_video_post_duration_sec is not None:
            ceiling = min(MAX_DURATION_MS, Decimal(max_video_post_duration_sec) * 1000)
        if media.duration_ms > ceiling:
            issues.append(
                Issue(
                    DURATION_EXCEEDED,
                    "duration",
                    f"The video is longer than the account limit of {ceiling / 1000} seconds",
                    actual=float(media.duration_ms / 1000),
                    limit={"max_seconds": float(ceiling / 1000)},
                    action="Use a shorter video or raise the account's duration allowance",
                )
            )
        elif max_video_post_duration_sec is None:
            issues.append(
                Issue(
                    ACCOUNT_LIMIT_UNAVAILABLE,
                    "account_duration_limit",
                    "The account's maximum video duration is not available offline; the 600-second "
                    "ceiling was checked",
                    actual=float(media.duration_ms / 1000),
                    limit={"max_seconds": 600},
                    action="Run the account check online to confirm the account duration limit",
                    warning=True,
                )
            )
    if require_audio and not media.has_audio:
        issues.append(
            Issue(
                AUDIO_MISSING,
                "audio",
                "The video has no audio stream",
                actual="no audio",
                limit="one audio stream",
                action="Use an approved video with its audio track",
            )
        )
    return issues


def validate_thumbnail_offset(offset_ms: int | None, duration_ms: Decimal | None) -> list[Issue]:
    if offset_ms is None:
        return []
    if duration_ms is None:
        return [
            Issue(
                UNREADABLE,
                "thumbnail_offset",
                "The video duration cannot be read for the cover offset",
                action="Choose a readable MP4 output",
            )
        ]
    if offset_ms < 0 or Decimal(offset_ms) >= duration_ms:
        return [
            Issue(
                THUMBNAIL_OFFSET_OUT_OF_RANGE,
                "thumbnail_offset",
                "The cover offset must be at least 0 and shorter than the video",
                actual=offset_ms,
                limit={"min_ms": 0, "max_ms": float(duration_ms - 1)},
                action="Pick a frame within the video, or clear the cover offset",
            )
        ]
    return []


# --- caption -----------------------------------------------------------------------------------


def caption_length(value: str) -> int:
    """UTF-16 code units, how TikTok and JavaScript count caption length."""
    return len(value.encode("utf-16-le")) // 2


def mention_count(value: str) -> int:
    return len(Mention.findall(value))


def _caption_error(
    code: str,
    message: str,
    *,
    actual: Any = None,
    limit: Any = None,
    action: str = "Shorten the description or remove mentions",
    field: str = "caption",
) -> UnprocessableError:
    return UnprocessableError(
        message,
        code=code,
        details={"field": field, "actual": actual, "limit": limit, "action": action},
    )


def _with_hashtags(text: str, tags: Sequence[str]) -> str:
    present = {word.lower() for word in re.findall(r"(?<!\S)#(\w+)", text)}
    line = ""
    for tag in tags:
        word = re.sub(r"\W", "", tag)
        if not word or word.lower() in present or len(present) >= CAPTION_HASHTAGS:
            continue
        longer = f"{line} #{word}" if line else f"#{word}"
        if caption_length(f"{text}\n\n{longer}" if text else longer) > CAPTION_UTF16_LIMIT:
            break
        present.add(word.lower())
        line = longer
    return "\n\n".join(part for part in (text, line) if part)


def caption(
    metadata: publish_metadata.Metadata,
    credits: list[footage_credits.Credit],
    footer: dict[str, Any] | None,
) -> str:
    """The final caption: description, required credits, footer, hashtags, within TikTok limits.

    Credits and footer are kept whole; a caption that does not fit raises
    ``tiktok.caption_too_long`` so the owner shortens the description instead.
    """
    description = (metadata.description or "").strip()
    try:
        description_footer.compose("", footer, CAPTION_UTF16_LIMIT, caption_length)
    except UnprocessableError as exc:
        actual = int((exc.details or {}).get("bytes", 0))
        raise _caption_error(
            CAPTION_TOO_LONG,
            "The footer is longer than TikTok allows",
            actual=actual,
            limit=CAPTION_UTF16_LIMIT,
            action="Shorten the description footer in Settings",
        ) from None
    try:
        text = (
            description_footer.compose(description, footer, CAPTION_UTF16_LIMIT, caption_length)
            or ""
        )
    except UnprocessableError as exc:
        actual = int((exc.details or {}).get("bytes", 0))
        raise _caption_error(
            CAPTION_TOO_LONG,
            f"The caption is {actual} of {CAPTION_UTF16_LIMIT} UTF-16 units; shorten it",
            actual=actual,
            limit=CAPTION_UTF16_LIMIT,
        ) from None
    bare = text
    if credits:
        try:
            text = (
                footage_credits.append_to(text, credits, CAPTION_UTF16_LIMIT, caption_length) or ""
            )
        except footage_credits.CreditsError:
            raise _caption_error(
                CAPTION_TOO_LONG,
                "Required credits do not fit in the TikTok caption; shorten the description",
                actual=caption_length(bare),
                limit=CAPTION_UTF16_LIMIT,
                action="Shorten the description or the footer so the required credits fit",
            ) from None
    size = caption_length(text)
    if size > CAPTION_UTF16_LIMIT:
        raise _caption_error(
            CAPTION_TOO_LONG,
            f"The caption is {size} UTF-16 units; TikTok allows {CAPTION_UTF16_LIMIT}",
            actual=size,
            limit=CAPTION_UTF16_LIMIT,
        )
    result = _with_hashtags(text, metadata.tags or ())
    mentions = mention_count(result)
    if mentions > MAX_MENTIONS:
        raise _caption_error(
            MENTION_LIMIT,
            f"The caption has {mentions} mentions; TikTok allows {MAX_MENTIONS}",
            actual=mentions,
            limit=MAX_MENTIONS,
            action=f"Remove {mentions - MAX_MENTIONS} mentions from the description",
        )
    return result


# --- payload -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class TargetPlan:
    """The immutable choices of one TikTok publication, bound to its artifact and account."""

    mode: Literal["public", "draft"]
    caption: str
    brand_organic: bool = False
    branded_content: bool = False
    ai_generated: bool = False
    disable_comment: bool = False
    disable_duet: bool = False
    disable_stitch: bool = False
    thumbnail_offset_ms: int | None = None


def disable_flags(
    *,
    account_comment_disabled: bool = False,
    account_duet_disabled: bool = False,
    account_stitch_disabled: bool = False,
    allow_comment: bool = True,
    allow_duet: bool = True,
    allow_stitch: bool = True,
) -> dict[str, bool]:
    """``account_disabled or not owner_allows`` for each interaction flag."""
    return {
        "disable_comment": bool(account_comment_disabled or not allow_comment),
        "disable_duet": bool(account_duet_disabled or not allow_duet),
        "disable_stitch": bool(account_stitch_disabled or not allow_stitch),
    }


def build_post_info(plan: TargetPlan) -> dict[str, Any]:
    """The ``post_info`` object sent for the chosen mode. No unlisted field is ever included."""
    if plan.mode == "draft":
        return {"upload_to_draft": True}
    if plan.mode != "public":
        raise _caption_error(
            MODE_MISSING,
            "Choose whether this TikTok post is public or a draft",
            field="mode",
            action="Select public or draft",
        )
    info: dict[str, Any] = {
        "caption": plan.caption,
        "is_brand_organic": bool(plan.brand_organic),
        "is_branded_content": bool(plan.branded_content),
        "is_ai_generated": bool(plan.ai_generated),
        "disable_comment": bool(plan.disable_comment),
        "disable_duet": bool(plan.disable_duet),
        "disable_stitch": bool(plan.disable_stitch),
        "upload_to_draft": False,
    }
    if plan.thumbnail_offset_ms is not None:
        info["thumbnail_offset"] = int(plan.thumbnail_offset_ms)
    return info


def build_payload(business_id: str, video_url: str, plan: TargetPlan) -> dict[str, Any]:
    return {
        "business_id": business_id,
        "video_url": video_url,
        "post_info": build_post_info(plan),
    }


def validate_mode(mode: Any) -> Issue | None:
    if mode not in ("public", "draft"):
        return Issue(
            MODE_MISSING,
            "mode",
            "Choose public or draft for the TikTok publication",
            actual=mode,
            limit=["public", "draft"],
            action="Select public or draft before approving",
        )
    return None


def validate_disclosure(ai_generated: Any) -> Issue | None:
    if not isinstance(ai_generated, bool):
        return Issue(
            DISCLOSURE_MISSING,
            "ai_generated",
            "State whether this video is AI-generated",
            actual=ai_generated,
            limit="true or false",
            action="Choose the AI-generated label before approving",
        )
    return None


# --- transport ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Access:
    """What one call needs to act for an account. Never logged, audited or returned."""

    token: str


@dataclass(frozen=True)
class PublishAccepted:
    share_id: str
    request_id: str | None = None


@dataclass(frozen=True)
class Status:
    status: str
    post_ids: tuple[str, ...] = ()
    fail_reason: str | None = None
    request_id: str | None = None


@dataclass(frozen=True)
class VideoSettings:
    max_video_post_duration_sec: int | None
    comment_disabled: bool = False
    duet_disabled: bool = False
    stitch_disabled: bool = False
    privacy_level_options: tuple[str, ...] = ()
    public_allowed: bool = True
    draft_allowed: bool = True


class PublishUnknownError(Exception):
    """The publish call may have reached TikTok but no usable task ID came back."""

    def __init__(self, request_id: str | None = None) -> None:
        super().__init__("publish outcome unknown")
        self.request_id = request_id


def _retry_after(response: httpx.Response) -> timedelta | None:
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    try:
        seconds = int(raw)
    except ValueError:
        return None
    return timedelta(seconds=max(seconds, 1)) if seconds > 0 else None


def _body(response: httpx.Response) -> Mapping[str, Any] | None:
    try:
        found = response.json()
    except ValueError:
        return None
    return found if isinstance(found, Mapping) else None


def _message(body: Mapping[str, Any] | None) -> str:
    if not body:
        return ""
    return str(body.get("message") or body.get("msg") or "").lower()


def _auth_like(text: str) -> bool:
    return any(word in text for word in ("token", "auth", "unauthor", "permission", "scope"))


def _rate_like(text: str, status: int) -> bool:
    return status == 429 or "rate" in text or "too many" in text or "limit" in text


def _business_refusal(response: httpx.Response, body: Mapping[str, Any] | None) -> UploadError:
    text = _message(body)
    code = body.get("code") if body else None
    if _rate_like(text, response.status_code):
        return UploadError("publish.quota_exceeded", retry=True, wait=_retry_after(response))
    if response.status_code in (401, 403) or _auth_like(text):
        return UploadError("credential.rejected", rejects_credential=True)
    if "permission" in text or "scope" in text:
        return UploadError("publish.forbidden")
    if code is not None and isinstance(code, int) and code != 0:
        return UploadError("publish.platform_refused")
    if response.status_code >= 500:
        return UploadError("publish.platform_unavailable", retry=True)
    return UploadError("publish.invalid_request")


def _same_origin(response: httpx.Response, expected: str) -> bool:
    location = response.headers.get("location")
    if not location:
        return False
    target = urlsplit(str(response.url.join(location)))
    source = urlsplit(expected)
    return (target.scheme, target.hostname, target.port) == (
        source.scheme,
        source.hostname,
        source.port,
    )


class TikTokAdapter:
    platform = PLATFORM

    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    @property
    def http(self) -> httpx.Client:
        """The client used for account token refreshes outside a request call."""
        return self._http

    def _headers(self, access: Access) -> dict[str, str]:
        return {"Access-Token": access.token, "Content-Type": "application/json"}

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._http.request(
                method,
                url,
                headers=self._headers(kwargs.pop("access")),
                timeout=TIMEOUT,
                follow_redirects=False,
                **kwargs,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise UploadError("publish.network", retry=True) from None
        except httpx.HTTPError:
            raise UploadError("publish.platform_unavailable", retry=True) from None

    # --- account checks ---

    def settings(self, access: Access, business_id: str) -> VideoSettings:
        response = self._request(
            "GET", SETTINGS_URL, access=access, params={"business_id": business_id}
        )
        if response.status_code != 200:
            raise _business_refusal(response, _body(response))
        body = _body(response)
        if body is None:
            raise UploadError("publish.platform_unavailable", retry=True)
        code = body.get("code")
        if code not in (None, 0, "0"):
            raise _business_refusal(response, body)
        data = body.get("data")
        if not isinstance(data, Mapping):
            raise UploadError("publish.invalid_response", retry=True)
        duration = data.get("max_video_post_duration_sec")
        max_duration = duration if isinstance(duration, int) and duration > 0 else None
        privacy = data.get("privacy_level_options")
        options = tuple(str(x) for x in privacy) if isinstance(privacy, list) else ()

        def first_bool(keys: Sequence[str], default: bool = False) -> bool:
            for key in keys:
                value = data.get(key)
                if isinstance(value, bool):
                    return value
            return default

        public_allowed = first_bool(("can_publish", "publish_allowed", "public_allowed"), True)
        draft_allowed = first_bool(
            ("can_upload_to_draft", "can_draft", "draft_allowed", "upload_to_draft"), True
        )
        return VideoSettings(
            max_video_post_duration_sec=max_duration,
            comment_disabled=first_bool(("comment_disabled", "is_comment_disabled")),
            duet_disabled=first_bool(("duet_disabled", "is_duet_disabled")),
            stitch_disabled=first_bool(("stitch_disabled", "is_stitch_disabled")),
            privacy_level_options=options,
            public_allowed=public_allowed,
            draft_allowed=draft_allowed,
        )

    # --- publishing ---

    def publish(
        self, access: Access, business_id: str, video_url: str, plan: TargetPlan
    ) -> PublishAccepted:
        payload = build_payload(business_id, video_url, plan)
        try:
            response = self._http.post(
                PUBLISH_URL,
                json=payload,
                headers=self._headers(access),
                timeout=TIMEOUT,
                follow_redirects=False,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise UploadError("publish.network", retry=True) from None
        except httpx.HTTPError:
            raise PublishUnknownError from None
        body = _body(response)
        request_id = str(body.get("request_id")) if body and body.get("request_id") else None
        if 300 <= response.status_code < 400:
            raise PublishUnknownError(request_id)
        if response.status_code in (401, 403):
            raise _business_refusal(response, body)
        if response.status_code == 429:
            raise _business_refusal(response, body)
        if response.status_code >= 500 or response.status_code == 408:
            raise PublishUnknownError(request_id)
        if response.status_code >= 400:
            raise _business_refusal(response, body)
        if body is None:
            raise PublishUnknownError(request_id)
        code = body.get("code")
        if code not in (None, 0, "0"):
            raise _business_refusal(response, body)
        data = body.get("data")
        share = data.get("share_id") if isinstance(data, Mapping) else None
        if not isinstance(share, str) or not share.strip():
            raise PublishUnknownError(request_id)
        return PublishAccepted(share.strip(), request_id)

    def status(self, access: Access, business_id: str, publish_id: str) -> Status:
        response = self._request(
            "GET",
            STATUS_URL,
            access=access,
            params={"business_id": business_id, "publish_id": publish_id},
        )
        if response.status_code != 200:
            raise _business_refusal(response, _body(response))
        body = _body(response)
        if body is None:
            raise UploadError("publish.platform_unavailable", retry=True)
        request_id = str(body.get("request_id")) if body.get("request_id") else None
        code = body.get("code")
        if code not in (None, 0, "0"):
            raise _business_refusal(response, body)
        data = body.get("data")
        if not isinstance(data, Mapping):
            raise UploadError("publish.invalid_response", retry=True)
        raw_status = data.get("status") or data.get("publish_status")
        if not isinstance(raw_status, str) or not raw_status:
            raise UploadError("publish.invalid_response", retry=True)
        posts = data.get("post_ids")
        if isinstance(posts, str):
            posts = [posts]
        ids = tuple(
            str(item).strip()
            for item in (posts or [])
            if isinstance(item, str) and str(item).strip()
        )
        reason = data.get("fail_reason")
        if reason is None:
            reason = data.get("reason") or data.get("error_message")
        return Status(
            status=raw_status.strip().upper(),
            post_ids=ids,
            fail_reason=str(reason) if reason not in (None, "") else None,
            request_id=request_id,
        )


# --- OAuth calls for an account ----------------------------------------------------------------


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_in: int | None
    open_id: str | None = None
    scope: tuple[str, ...] = ()


@dataclass(frozen=True)
class AccountInfo:
    open_id: str | None
    scope: tuple[str, ...] = ()
    expires_in: int | None = None


def login_url(*, app_id: str, redirect_uri: str, state: str) -> str:
    return str(
        httpx.URL(OAUTH_AUTHORIZE_URL).copy_merge_params(
            {"app_id": app_id, "redirect_uri": redirect_uri, "state": state}
        )
    )


def _oauth_post(http: httpx.Client, url: str, body: dict[str, Any]) -> Mapping[str, Any]:
    try:
        response = http.post(url, json=body, timeout=TIMEOUT, follow_redirects=False)
    except httpx.HTTPError:
        raise UploadError("publish.network", retry=True) from None
    found = _body(response)
    if response.status_code != 200:
        raise _business_refusal(response, found)
    if found is None:
        raise UploadError("publish.invalid_response", retry=True)
    code = found.get("code")
    if code not in (None, 0, "0"):
        text = _message(found)
        if _auth_like(text):
            raise UploadError("credential.rejected", rejects_credential=True)
        raise UploadError("publish.platform_refused")
    return found


def _token_set(found: Mapping[str, Any]) -> TokenSet:
    data = found.get("data")
    if not isinstance(data, Mapping):
        data = found
    access = data.get("access_token")
    if not isinstance(access, str) or not access.strip():
        raise UploadError("credential.rejected")
    refresh = data.get("refresh_token")
    expires = data.get("expires_in")
    open_id = data.get("open_id") or data.get("business_id")
    scopes = data.get("scope")
    if isinstance(scopes, str):
        scope = tuple(s for s in re.split(r"[\s,]+", scopes) if s)
    elif isinstance(scopes, list):
        scope = tuple(str(s) for s in scopes)
    else:
        scope = ()
    return TokenSet(
        access_token=access.strip(),
        refresh_token=(
            str(refresh).strip() if isinstance(refresh, str) and refresh.strip() else None
        ),
        expires_in=expires if isinstance(expires, int) and expires > 0 else None,
        open_id=str(open_id).strip() if open_id not in (None, "") else None,
        scope=scope,
    )


def exchange_code(http: httpx.Client, *, app_id: str, app_secret: str, code: str) -> TokenSet:
    found = _oauth_post(
        http,
        OAUTH_TOKEN_URL,
        {
            "app_id": app_id,
            "secret": app_secret,
            "auth_code": code,
            "grant_type": "authorization_code",
        },
    )
    return _token_set(found)


def refresh_access(
    http: httpx.Client, *, app_id: str, app_secret: str, refresh_token: str
) -> TokenSet:
    found = _oauth_post(
        http,
        REFRESH_URL,
        {
            "app_id": app_id,
            "secret": app_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
    )
    return _token_set(found)


def token_info(
    http: httpx.Client, *, app_id: str, app_secret: str, access_token: str
) -> AccountInfo:
    try:
        response = http.get(
            TOKEN_INFO_URL,
            params={"app_id": app_id, "secret": app_secret, "access_token": access_token},
            timeout=TIMEOUT,
            follow_redirects=False,
        )
    except httpx.HTTPError:
        raise UploadError("publish.network", retry=True) from None
    found = _body(response)
    if response.status_code != 200:
        raise _business_refusal(response, found)
    if found is None:
        raise UploadError("publish.invalid_response", retry=True)
    code = found.get("code")
    if code not in (None, 0, "0"):
        text = _message(found)
        if _auth_like(text):
            raise UploadError("credential.rejected", rejects_credential=True)
        raise UploadError("publish.platform_refused")
    data = found.get("data")
    if not isinstance(data, Mapping):
        data = found
    open_id = data.get("open_id") or data.get("business_id")
    scopes = data.get("scope")
    if isinstance(scopes, str):
        scope = tuple(s for s in re.split(r"[\s,]+", scopes) if s)
    elif isinstance(scopes, list):
        scope = tuple(str(s) for s in scopes)
    else:
        scope = ()
    expires = data.get("expires_in") or data.get("expire_in")
    return AccountInfo(
        open_id=str(open_id).strip() if open_id not in (None, "") else None,
        scope=scope,
        expires_in=expires if isinstance(expires, int) and expires > 0 else None,
    )


def revoke_access(http: httpx.Client, *, app_id: str, app_secret: str, access_token: str) -> bool:
    try:
        _oauth_post(
            http,
            REVOKE_URL,
            {"app_id": app_id, "secret": app_secret, "access_token": access_token},
        )
    except UploadError:
        return False
    return True
