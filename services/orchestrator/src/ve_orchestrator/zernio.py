"""Thin Zernio TikTok adapter over the official Python SDK (API v2).

Contract: docs/architecture/zernio-tiktok-contract-v1.md. Every vendor response is mapped to
small dataclasses; vendor exceptions never escape with their raw message or headers.
Tested only against an injected HTTPX transport, never against Zernio or TikTok.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx
from zernio import Zernio  # type: ignore[import-untyped]
from zernio.v2 import ZernioV2Error  # type: ignore[import-untyped]

PLATFORM = "tiktok"
API_BASE_URL = "https://api.zernio.com/v2"
TIMEOUT_SECONDS = 15
MAX_RETRIES = 0
PUBLIC_PRIVACY = "PUBLIC_TO_EVERYONE"
CHECK_RETRY_AFTER = timedelta(minutes=5)
MAX_CHECK_RETRY = timedelta(hours=1)


class ZernioAdapterError(Exception):
    """Stable, sanitized failure from an adapter call."""

    def __init__(
        self,
        code: str,
        *,
        status: int = 0,
        provider_code: str | None = None,
        retryable: bool = False,
        request_id: str | None = None,
        uncertain: bool = False,
        retry_after: float | None = None,
        accepted: tuple[str, ...] | None = None,
        param: str | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.provider_code = provider_code
        self.retryable = retryable
        self.request_id = request_id
        self.uncertain = uncertain
        self.retry_after = retry_after
        self.accepted = accepted
        self.param = param

    def __repr__(self) -> str:
        return (
            f"ZernioAdapterError(code={self.code!r}, status={self.status!r}, "
            f"retryable={self.retryable!r}, uncertain={self.uncertain!r})"
        )


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    timezone: str | None = None


@dataclass(frozen=True)
class Connection:
    id: str
    platform: str
    profile_id: str
    status: str
    auth_url: str | None = field(default=None, repr=False)
    account_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Account:
    id: str
    platform: str
    profile_id: str
    username: str
    display_name: str | None
    status: str
    platform_status: str | None = None
    is_enabled: bool = True
    is_active: bool = True
    needs_reconnection: bool = False


@dataclass(frozen=True)
class PrivacyOption:
    value: str
    label: str | None = None


@dataclass(frozen=True)
class PublishingLimits:
    platform: str
    can_post_more: bool
    privacy_levels: tuple[PrivacyOption, ...]
    max_video_duration_sec: int | None = None
    interaction_settings: dict[str, bool] = field(default_factory=dict)
    commercial_content_types: tuple[str, ...] = ()

    @property
    def supports_public(self) -> bool:
        return any(option.value == PUBLIC_PRIVACY for option in self.privacy_levels)


@dataclass(frozen=True)
class MediaUpload:
    id: str
    upload_url: str = field(repr=False)
    url: str = field(repr=False)
    expires_in: float


@dataclass(frozen=True)
class CompletedMediaUpload:
    id: str | None
    url: str = field(repr=False)
    status: str


@dataclass(frozen=True)
class ValidationIssue:
    severity: str
    code: str
    message: str | None = None
    path: str | None = None


@dataclass(frozen=True)
class ValidationDestination:
    platform: str
    account_id: str | None
    can_publish: bool
    reason: str | None = None
    characters_count: int | None = None
    characters_limit: int | None = None


@dataclass(frozen=True)
class PostValidation:
    valid: bool
    issues: tuple[ValidationIssue, ...]
    destinations: tuple[ValidationDestination, ...]


@dataclass(frozen=True)
class CreatedPost:
    id: str
    http_status: int
    status: str
    job_id: str | None
    uncertain: bool = False


@dataclass(frozen=True)
class PlatformPostLeg:
    platform: str
    account_id: str | None
    status: str
    platform_post_id: str | None
    platform_post_url: str | None = field(default=None, repr=False)
    public_unconfirmed: bool = False
    deferral_reason: str | None = None
    hold_reason: str | None = None
    error_code: str | None = None

    @property
    def confirmed_public(self) -> bool:
        return (
            self.status == "published"
            and bool(self.platform_post_id)
            and not self.public_unconfirmed
            and not (self.deferral_reason or self.hold_reason or self.error_code)
        )


@dataclass(frozen=True)
class PostResult:
    id: str
    status: str
    legs: tuple[PlatformPostLeg, ...]

    @property
    def confirmed_public(self) -> bool:
        return (
            self.status == "published"
            and len(self.legs) == 1
            and self.legs[0].platform == PLATFORM
            and self.legs[0].confirmed_public
        )

    @property
    def uncertain(self) -> bool:
        return any(
            leg.public_unconfirmed or leg.deferral_reason or leg.hold_reason for leg in self.legs
        )


@dataclass(frozen=True)
class JobResult:
    id: str
    status: str
    post_id: str | None = None
    error_code: str | None = None


@dataclass(frozen=True)
class ConnectionCheck:
    connection_valid: bool
    send_ready: bool
    profile_id: str
    account_id: str
    privacy_levels: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    checked_at: datetime | None = None
    next_check_at: datetime | None = None


class ZernioCredentialProvider(Protocol):
    """Read-only credential source; Z3.1 wires this to the server vault."""

    def api_key(self) -> str | None: ...


def build_client(secret: str, *, transport: httpx.BaseTransport | None = None) -> Zernio:
    """Build the SDK client with retries disabled; explicit secret only."""
    if not secret or not secret.strip():
        raise ValueError("zernio.credential_missing")
    kwargs: dict[str, Any] = {
        "api_key": secret,
        "v2": {"timeout": TIMEOUT_SECONDS, "max_retries": MAX_RETRIES},
    }
    if transport is not None:
        kwargs["transport"] = transport
    return Zernio(**kwargs)


def _status_code(status: int) -> str:
    if status == 400:
        return "zernio.invalid_request"
    if status == 401:
        return "zernio.unauthorized"
    if status == 402:
        return "zernio.payment_required"
    if status == 403:
        return "zernio.forbidden"
    if status == 404:
        return "zernio.not_found"
    if status == 409:
        return "zernio.conflict"
    if status == 412:
        return "zernio.precondition_failed"
    if status == 413:
        return "zernio.too_large"
    if status == 422:
        return "zernio.unprocessable"
    if status == 429:
        return "zernio.rate_limited"
    if status >= 500:
        return "zernio.unavailable"
    return "zernio.http_error"


def _adapt_error(exc: ZernioV2Error, *, mutating: bool) -> ZernioAdapterError:
    status = int(getattr(exc, "status", 0) or 0)
    provider_code = getattr(exc, "code", None)
    provider_code = provider_code if isinstance(provider_code, str) else None
    if status == 0:
        if provider_code in ("timeout", "deadline_exceeded"):
            code = "zernio.timeout"
        elif provider_code == "cancelled":
            code = "zernio.cancelled"
        else:
            code = "zernio.network_error"
    else:
        code = _status_code(status)
    ambiguous = status == 0 and provider_code in ("timeout", "network_error", "deadline_exceeded")
    ambiguous = ambiguous or status >= 500
    retry_after = None
    try:
        value = exc.retry_after
        if isinstance(value, (int, float)) and value >= 0:
            retry_after = float(value)
    except Exception:
        retry_after = None
    accepted = getattr(exc, "accepted", None)
    accepted_tuple = (
        tuple(item for item in accepted if isinstance(item, str))
        if isinstance(accepted, (list, tuple))
        else None
    )
    param = getattr(exc, "param", None)
    request_id = getattr(exc, "request_id", None)
    return ZernioAdapterError(
        code,
        status=status,
        provider_code=provider_code,
        retryable=bool(getattr(exc, "retryable", False)),
        request_id=request_id if isinstance(request_id, str) else None,
        uncertain=mutating and ambiguous,
        retry_after=retry_after,
        accepted=accepted_tuple,
        param=param if isinstance(param, str) else None,
    )


def _mapping(value: object, *, uncertain: bool = False) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ZernioAdapterError("zernio.invalid_response", uncertain=uncertain)
    return value


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _required_text(body: Mapping[str, Any], key: str, *, uncertain: bool = False) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value:
        raise ZernioAdapterError("zernio.invalid_response", uncertain=uncertain)
    return value


def _optional_bool(body: Mapping[str, Any], key: str, default: bool) -> bool:
    value = body.get(key)
    return value if isinstance(value, bool) else default


def _optional_number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _reason(value: object) -> str | None:
    if isinstance(value, str):
        return value or None
    if isinstance(value, Mapping):
        if not value:
            return None
        for key in ("reason", "code", "type"):
            found = value.get(key)
            if isinstance(found, str) and found:
                return found
        return "present"
    return None


def _require_key(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("zernio.idempotency_key_missing")
    return value


class ZernioAdapter:
    """Small synchronous interface over ``zernio.v2``; close after use."""

    def __init__(
        self,
        secret: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._transport = transport if transport is not None else httpx.HTTPTransport()
        self._client = build_client(secret, transport=self._transport)
        self._closed = False

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._transport.close()

    def __enter__(self) -> ZernioAdapter:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _call(
        self,
        method: Callable[..., Any],
        *,
        mutating: bool = False,
        **kwargs: Any,
    ) -> tuple[object, object | None]:
        responses: list[object] = []

        def capture(info: object) -> None:
            responses.append(info)

        try:
            data = method(on_response=capture, **kwargs)
        except ZernioV2Error as exc:
            raise _adapt_error(exc, mutating=mutating) from None
        except ZernioAdapterError:
            raise
        except Exception:
            raise ZernioAdapterError("zernio.invalid_response", uncertain=mutating) from None
        return data, responses[-1] if responses else None

    def _pages(
        self,
        method: Callable[..., Any],
        *,
        query: Mapping[str, Any],
        mutating: bool = False,
    ) -> list[Any]:
        items: list[Any] = []
        cursor: str | None = None
        seen: set[str] = set()
        while True:
            page_query = dict(query)
            if cursor is not None:
                page_query["cursor"] = cursor
            data, _ = self._call(method, query=page_query or None, mutating=mutating)
            body = _mapping(data, uncertain=mutating)
            page_items = body.get("data")
            if not isinstance(page_items, list):
                raise ZernioAdapterError("zernio.invalid_response", uncertain=mutating)
            items.extend(page_items)
            pagination = _mapping(body.get("pagination"), uncertain=mutating)
            if pagination.get("hasMore") is not True:
                return items
            next_cursor = pagination.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen:
                raise ZernioAdapterError("zernio.invalid_response", uncertain=mutating)
            seen.add(next_cursor)
            cursor = next_cursor

    # --- profiles, connections, accounts ---

    def list_profiles(self) -> list[Profile]:
        items = self._pages(self._client.v2.profiles.list_profiles, query={})
        profiles = []
        for item in items:
            body = _mapping(item)
            profiles.append(
                Profile(
                    id=_required_text(body, "id"),
                    name=_required_text(body, "name"),
                    timezone=_text(body.get("timezone")),
                )
            )
        return profiles

    def create_profile(self, name: str, *, idempotency_key: str) -> Profile:
        key = _require_key(idempotency_key)
        if not name.strip():
            raise ValueError("zernio.profile_name_missing")
        data, _ = self._call(
            self._client.v2.profiles.create_profile,
            body={"name": name},
            idempotency_key=key,
            mutating=True,
        )
        body = _mapping(data, uncertain=True)
        return Profile(
            id=_required_text(body, "id", uncertain=True),
            name=_text(body.get("name")) or name,
            timezone=_text(body.get("timezone")),
        )

    def create_connection(
        self,
        *,
        profile_id: str,
        redirect_url: str,
        scopes: Sequence[str] = ("posting",),
        reconnect_account_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> Connection:
        if not profile_id or not redirect_url.startswith("https://"):
            raise ValueError("zernio.connection_arguments_invalid")
        body: dict[str, Any] = {
            "platform": PLATFORM,
            "profileId": profile_id,
            "scopes": list(scopes),
            "redirectUrl": redirect_url,
        }
        if reconnect_account_id is not None:
            body["reconnectAccountId"] = reconnect_account_id
        options: dict[str, Any] = {}
        if idempotency_key is not None:
            options["idempotency_key"] = _require_key(idempotency_key)
        data, _ = self._call(
            self._client.v2.connections.create_connection,
            body=body,
            mutating=True,
            **options,
        )
        return _connection(_mapping(data, uncertain=True), uncertain=True)

    def get_connection(self, connection_id: str) -> Connection:
        data, _ = self._call(
            self._client.v2.connections.get_connection, connection_id=connection_id
        )
        return _connection(_mapping(data))

    def complete_connection(self, connection_id: str, *, option_ids: Sequence[str]) -> Connection:
        if not option_ids:
            raise ValueError("zernio.option_ids_missing")
        data, _ = self._call(
            self._client.v2.connections.complete_connection,
            connection_id=connection_id,
            body={"optionIds": list(option_ids)},
            mutating=True,
        )
        return _connection(_mapping(data, uncertain=True), uncertain=True)

    def list_accounts(self, *, profile_id: str | None = None) -> list[Account]:
        query: dict[str, Any] = {"platform": PLATFORM}
        if profile_id is not None:
            query["profileId"] = profile_id
        items = self._pages(self._client.v2.accounts.list_accounts, query=query)
        accounts = []
        for item in items:
            body = _mapping(item)
            accounts.append(
                Account(
                    id=_required_text(body, "id"),
                    platform=_required_text(body, "platform"),
                    profile_id=_required_text(body, "profileId"),
                    username=_required_text(body, "username"),
                    display_name=_text(body.get("displayName")),
                    status=_required_text(body, "status"),
                    platform_status=_text(body.get("platformStatus")),
                    is_enabled=_optional_bool(body, "isEnabled", True),
                    is_active=_optional_bool(body, "isActive", True),
                    needs_reconnection=_optional_bool(body, "needsReconnection", False),
                )
            )
        return accounts

    def get_publishing_limits(
        self, account_id: str, *, media_type: str = "video"
    ) -> PublishingLimits:
        data, _ = self._call(
            self._client.v2.accounts.get_publishing_limits,
            account_id=account_id,
            query={"mediaType": media_type},
        )
        body = _mapping(data)
        levels_raw = body.get("privacyLevels")
        if not isinstance(levels_raw, list):
            raise ZernioAdapterError("zernio.invalid_response")
        levels = []
        for item in levels_raw:
            entry = _mapping(item)
            levels.append(
                PrivacyOption(
                    value=_required_text(entry, "value"),
                    label=_text(entry.get("label")),
                )
            )
        posting = body.get("postingLimits")
        max_duration = None
        if isinstance(posting, Mapping):
            max_duration = _optional_number(posting.get("maxVideoDurationSec"))
        interactions = posting.get("interactionSettings") if isinstance(posting, Mapping) else None
        commercial = body.get("commercialContentTypes")
        return PublishingLimits(
            interaction_settings={
                k: v.get("enabled") is True
                for k, v in interactions.items()
                if isinstance(v, Mapping)
            }
            if isinstance(interactions, Mapping)
            else {},
            commercial_content_types=tuple(
                entry["value"]
                for entry in commercial
                if isinstance(entry, Mapping) and isinstance(entry.get("value"), str)
            )
            if isinstance(commercial, list)
            else (),
            platform=_text(body.get("platform")) or PLATFORM,
            can_post_more=body.get("canPostMore") is True,
            privacy_levels=tuple(levels),
            max_video_duration_sec=int(max_duration) if max_duration is not None else None,
        )

    # --- media, validation, posts, jobs ---

    def create_media_upload(
        self,
        *,
        filename: str,
        content_type: str,
        size: int,
        idempotency_key: str,
    ) -> MediaUpload:
        key = _require_key(idempotency_key)
        if content_type != "video/mp4" or not filename or size <= 0:
            raise ValueError("zernio.upload_arguments_invalid")
        data, _ = self._call(
            self._client.v2.media.create_media_upload,
            body={"filename": filename, "contentType": content_type, "size": size},
            idempotency_key=key,
            mutating=True,
        )
        body = _mapping(data, uncertain=True)
        expires = _optional_number(body.get("expiresIn"))
        if expires is None:
            raise ZernioAdapterError("zernio.invalid_response", uncertain=True)
        return MediaUpload(
            id=_required_text(body, "id", uncertain=True),
            upload_url=_required_text(body, "uploadUrl", uncertain=True),
            url=_required_text(body, "url", uncertain=True),
            expires_in=expires,
        )

    def complete_media_upload(self, upload_id: str) -> CompletedMediaUpload:
        data, _ = self._call(
            self._client.v2.media.complete_media_upload,
            upload_id=upload_id,
            mutating=True,
        )
        body = _mapping(data, uncertain=True)
        return CompletedMediaUpload(
            id=_text(body.get("id")),
            url=_required_text(body, "url", uncertain=True),
            status=_required_text(body, "status", uncertain=True),
        )

    def validate_post(self, payload: Mapping[str, Any]) -> PostValidation:
        data, _ = self._call(self._client.v2.posts.validate_post, body=dict(payload))
        body = _mapping(data)
        issues_raw = body.get("issues", [])
        if not isinstance(issues_raw, list):
            raise ZernioAdapterError("zernio.invalid_response")
        issues = []
        for item in issues_raw:
            entry = _mapping(item)
            issues.append(
                ValidationIssue(
                    severity=_text(entry.get("severity")) or "error",
                    code=_text(entry.get("code")) or "unknown",
                    message=_text(entry.get("message")),
                    path=_text(entry.get("path")) or _text(entry.get("param")),
                )
            )
        destinations_raw = body.get("destinations", [])
        if not isinstance(destinations_raw, list):
            raise ZernioAdapterError("zernio.invalid_response")
        destinations = []
        for item in destinations_raw:
            entry = _mapping(item)
            direct = entry.get("tiktokDirectPost")
            direct_map = direct if isinstance(direct, Mapping) else {}
            characters = entry.get("characters")
            chars_map = characters if isinstance(characters, Mapping) else {}
            destinations.append(
                ValidationDestination(
                    platform=_text(entry.get("platform")) or PLATFORM,
                    account_id=_text(entry.get("accountId")),
                    can_publish=direct_map.get("canPublish") is True,
                    reason=_text(direct_map.get("reason")),
                    characters_count=_as_int(chars_map.get("count")),
                    characters_limit=_as_int(chars_map.get("limit")),
                )
            )
        return PostValidation(
            valid=body.get("valid") is True,
            issues=tuple(issues),
            destinations=tuple(destinations),
        )

    def create_post(self, payload: Mapping[str, Any], *, idempotency_key: str) -> CreatedPost:
        key = _require_key(idempotency_key)
        data, info = self._call(
            self._client.v2.posts.create_post,
            body=dict(payload),
            idempotency_key=key,
            mutating=True,
        )
        body = _mapping(data, uncertain=True)
        post_id = _required_text(body, "id", uncertain=True)
        status = _text(body.get("status")) or "unknown"
        http_status = int(getattr(info, "status", 0) or 0)
        job_id = f"job_post_{post_id}" if http_status == 202 else None
        return CreatedPost(
            id=post_id,
            http_status=http_status,
            status=status,
            job_id=job_id,
        )

    def get_job(self, job_id: str) -> JobResult:
        data, _ = self._call(self._client.v2.jobs.get_job, job_id=job_id)
        body = _mapping(data)
        result = body.get("result")
        result_map = result if isinstance(result, Mapping) else {}
        post_id = _text(body.get("postId")) or _text(result_map.get("postId"))
        error_code = _reason(body.get("error"))
        return JobResult(
            id=_required_text(body, "id"),
            status=_text(body.get("status")) or "unknown",
            post_id=post_id,
            error_code=error_code,
        )

    def get_post(self, post_id: str) -> PostResult:
        data, _ = self._call(
            self._client.v2.posts.get_post,
            post_id=post_id,
            query={"include": "platformOptions"},
        )
        body = _mapping(data)
        legs_raw = body.get("platforms", [])
        if not isinstance(legs_raw, list):
            raise ZernioAdapterError("zernio.invalid_response")
        legs = []
        for item in legs_raw:
            entry = _mapping(item)
            error_value = entry.get("error")
            error_code = _reason(error_value)
            hold = entry.get("hold")
            legs.append(
                PlatformPostLeg(
                    platform=_text(entry.get("platform")) or "",
                    account_id=_text(entry.get("accountId")),
                    status=_text(entry.get("status")) or "unknown",
                    platform_post_id=_text(entry.get("platformPostId")),
                    platform_post_url=_text(entry.get("platformPostUrl")),
                    public_unconfirmed=entry.get("publicPostUnconfirmed") is True,
                    deferral_reason=_reason(entry.get("deferral")),
                    hold_reason=_reason(hold),
                    error_code=error_code,
                )
            )
        return PostResult(
            id=_required_text(body, "id"),
            status=_text(body.get("status")) or "unknown",
            legs=tuple(legs),
        )


def _as_int(value: object) -> int | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    return None


def _connection(body: Mapping[str, Any], *, uncertain: bool = False) -> Connection:
    raw_ids = body.get("accountIds", [])
    if not isinstance(raw_ids, list):
        raise ZernioAdapterError("zernio.invalid_response", uncertain=uncertain)
    account_ids = tuple(item for item in raw_ids if isinstance(item, str))
    if len(account_ids) != len(raw_ids):
        raise ZernioAdapterError("zernio.invalid_response", uncertain=uncertain)
    return Connection(
        id=_required_text(body, "id", uncertain=uncertain),
        platform=_text(body.get("platform")) or PLATFORM,
        profile_id=_text(body.get("profileId")) or "",
        status=_text(body.get("status")) or "unknown",
        auth_url=_text(body.get("authUrl")),
        account_ids=account_ids,
    )


def _retry_at(error: ZernioAdapterError, now: datetime) -> datetime:
    delay = CHECK_RETRY_AFTER
    if error.retry_after is not None:
        delay = timedelta(seconds=min(max(error.retry_after, 0.0), MAX_CHECK_RETRY.total_seconds()))
    return now + delay


def check_connection(
    *,
    credentials: ZernioCredentialProvider,
    profile_id: str,
    account_id: str,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
) -> ConnectionCheck:
    """Read-only "Periksa koneksi": verify selected profile/account and send readiness."""
    checked_at = now or datetime.now(UTC)
    if checked_at.tzinfo is None:
        checked_at = checked_at.replace(tzinfo=UTC)
    secret = credentials.api_key()
    if not secret or not secret.strip():
        return ConnectionCheck(
            connection_valid=False,
            send_ready=False,
            profile_id=profile_id,
            account_id=account_id,
            problems=("zernio.credential_missing",),
            checked_at=checked_at,
            next_check_at=checked_at + CHECK_RETRY_AFTER,
        )
    adapter = ZernioAdapter(secret, transport=transport)
    try:
        try:
            profiles = adapter.list_profiles()
        except ZernioAdapterError as exc:
            return ConnectionCheck(
                False,
                False,
                profile_id,
                account_id,
                problems=(exc.code,),
                checked_at=checked_at,
                next_check_at=_retry_at(exc, checked_at),
            )
        if not any(profile.id == profile_id for profile in profiles):
            return ConnectionCheck(
                False,
                False,
                profile_id,
                account_id,
                problems=("zernio.profile_not_found",),
                checked_at=checked_at,
                next_check_at=checked_at + CHECK_RETRY_AFTER,
            )
        try:
            accounts = adapter.list_accounts(profile_id=profile_id)
        except ZernioAdapterError as exc:
            return ConnectionCheck(
                False,
                False,
                profile_id,
                account_id,
                problems=(exc.code,),
                checked_at=checked_at,
                next_check_at=_retry_at(exc, checked_at),
            )
        matches = [account for account in accounts if account.id == account_id]
        if len(matches) != 1:
            return ConnectionCheck(
                False,
                False,
                profile_id,
                account_id,
                problems=("zernio.account_not_found",),
                checked_at=checked_at,
                next_check_at=checked_at + CHECK_RETRY_AFTER,
            )
        account = matches[0]
        connection_problems: list[str] = []
        if account.platform != PLATFORM:
            connection_problems.append("zernio.platform_mismatch")
        if account.profile_id != profile_id:
            connection_problems.append("zernio.account_profile_mismatch")
        if account.status != "connected" or account.needs_reconnection or not account.is_enabled:
            connection_problems.append("zernio.account_disconnected")
        if connection_problems:
            return ConnectionCheck(
                False,
                False,
                profile_id,
                account_id,
                problems=tuple(connection_problems),
                checked_at=checked_at,
                next_check_at=checked_at + CHECK_RETRY_AFTER,
            )
        try:
            limits = adapter.get_publishing_limits(account_id)
        except ZernioAdapterError as exc:
            if exc.code == "zernio.payment_required":
                return ConnectionCheck(
                    True,
                    False,
                    profile_id,
                    account_id,
                    problems=(exc.code,),
                    checked_at=checked_at,
                    next_check_at=_retry_at(exc, checked_at),
                )
            return ConnectionCheck(
                False,
                False,
                profile_id,
                account_id,
                problems=(exc.code,),
                checked_at=checked_at,
                next_check_at=_retry_at(exc, checked_at),
            )
        privacy = tuple(option.value for option in limits.privacy_levels)
        send_problems: list[str] = []
        if account.platform_status == "restricted":
            send_problems.append("zernio.account_restricted")
        if not account.is_active:
            send_problems.append("zernio.account_inactive")
        if not limits.can_post_more:
            send_problems.append("zernio.posting_limit_reached")
        if not limits.supports_public:
            send_problems.append("zernio.public_mode_unavailable")
        send_ready = not send_problems
        return ConnectionCheck(
            connection_valid=True,
            send_ready=send_ready,
            profile_id=profile_id,
            account_id=account_id,
            privacy_levels=privacy,
            problems=tuple(send_problems),
            checked_at=checked_at,
            next_check_at=None if send_ready else checked_at + CHECK_RETRY_AFTER,
        )
    except Exception:
        return ConnectionCheck(
            False,
            False,
            profile_id,
            account_id,
            problems=("zernio.check_failed",),
            checked_at=checked_at,
            next_check_at=checked_at + CHECK_RETRY_AFTER,
        )
    finally:
        adapter.close()
