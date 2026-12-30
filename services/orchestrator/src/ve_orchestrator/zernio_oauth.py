"""Zernio TikTok OAuth connection flow for Studio.

The browser never supplies an authorization URL, success claim, platform, or account ID. Start
stores a hashed opaque nonce, calls the Zernio SDK to create a connection, and persists the
connection ID before returning a validated HTTPS authorization URL. Callback re-fetches the
connection with the server vault key, verifies identity and posting permission, and never creates
a destination binding, upload, post, or job. Tests inject a fake HTTPX transport behind the real
Z3 adapter, so no real Zernio or TikTok request is possible.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from sqlalchemy import Connection, Engine, text

from ve_orchestrator import credentials, publication
from ve_orchestrator.vault import Vault
from ve_orchestrator.zernio import (
    Account,
    ZernioAdapter,
    ZernioAdapterError,
)
from ve_orchestrator.zernio import (
    Connection as ZernioConnection,
)
from ve_persistence import audit
from ve_shared.errors import VideoEnginesError

FLOW_TTL = timedelta(minutes=10)
META_PREFIX = "zernio.oauth."
CALLBACK_PATH = "/api/v1/owner/zernio/oauth/callback"
ACTIVE_STATUSES = frozenset(
    {"creating", "pending_authorization", "awaiting_authorization", "uncertain"}
)
TERMINAL_CONNECTION_STATUSES = {
    "expired": "zernio.oauth.expired",
    "failed": "zernio.oauth.failed",
    "oauth_denied": "zernio.oauth.oauth_denied",
    "missing_tiktok_permissions": "zernio.oauth.missing_tiktok_permissions",
    "reconnect_account_mismatch": "zernio.oauth.reconnect_account_mismatch",
}
TRANSIENT_CODES = frozenset(
    {"zernio.rate_limited", "zernio.timeout", "zernio.unavailable", "zernio.network_error"}
)


class ZernioOAuthError(VideoEnginesError):
    """Structured, sanitized OAuth failure without provider URLs or secrets."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        http_status: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, details=details, http_status=http_status)


def _global_required() -> None:
    if not publication.publishing_enabled():
        raise ZernioOAuthError(
            "Publishing is disabled here; OAuth provider calls are blocked",
            code="publication.disabled",
            http_status=409,
            details={"retry": False, "action": "Use an environment with publishing enabled"},
        )


def _raise_adapter(exc: ZernioAdapterError, *, action: str) -> None:
    if exc.code == "zernio.payment_required":
        raise ZernioOAuthError(
            "Zernio requires a plan or billing change before this action can continue",
            code=exc.code,
            http_status=402,
            details={
                "action": "Verify plan, active connection count, and billing in the Zernio dashboard",  # noqa: E501
                "action_name": action,
                "retry": False,
            },
        ) from None
    if exc.code in ("zernio.unauthorized", "zernio.forbidden"):
        raise ZernioOAuthError(
            "The stored Zernio API key cannot perform this connection action",
            code=exc.code,
            http_status=403,
            details={
                "action": "Replace the Zernio API key with one allowed to manage TikTok connections",  # noqa: E501
                "action_name": action,
            },
        ) from None
    if exc.code in TRANSIENT_CODES:
        status = 429 if exc.code == "zernio.rate_limited" else 503
        raise ZernioOAuthError(
            "Zernio is temporarily unavailable; retry only on explicit owner action",
            code=exc.code,
            http_status=status,
            details={
                "retryable": True,
                "retry_after_seconds": exc.retry_after,
                "action_name": action,
            },
        ) from None
    raise ZernioOAuthError(
        "Zernio rejected the connection request",
        code=exc.code,
        http_status=422,
        details={"action_name": action},
    ) from None


def _error_status(code: str) -> int:
    if code == "zernio.payment_required":
        return 402
    if code in ("zernio.unauthorized", "zernio.forbidden"):
        return 403
    if code == "zernio.rate_limited":
        return 429
    if code in TRANSIENT_CODES:
        return 503
    if code == "zernio.credential_missing":
        return 409
    return 422


def _key_and_version(conn: Connection, vault: Vault | None) -> tuple[str, str | None]:
    state = credentials.zernio_key_status(conn)
    if not state["configured"]:
        raise ZernioOAuthError(
            "Save a Zernio API key before connecting TikTok",
            code="zernio.credential_missing",
            http_status=409,
            details={"action": "Save the Zernio API key in Settings"},
        )
    value = credentials.read_zernio_api_key(conn, vault)
    if not isinstance(value, str) or not value.strip():
        raise ZernioOAuthError(
            "The stored Zernio API key is unavailable",
            code="zernio.credential_missing",
            http_status=409,
            details={"action": "Replace the Zernio API key in Settings"},
        )
    updated = state["updated_at"]
    version = (
        updated.isoformat()
        if hasattr(updated, "isoformat")
        else (str(updated) if updated is not None else None)
    )
    return value.strip(), version


def _binding_for(conn: Connection, destination_id: str) -> Mapping[str, Any]:
    row = (
        conn.execute(
            text(
                "SELECT d.id, d.platform, d.brand_id, b.brand_id AS binding_brand_id, "
                "b.profile_id, b.account_id, b.connection_id "
                "FROM publishing_destination d "
                "LEFT JOIN zernio_binding b ON b.destination_id = d.id "
                "WHERE d.id = :d"
            ),
            {"d": destination_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ZernioOAuthError(
            "No publishing destination with this ID",
            code="destination.not_found",
            http_status=404,
        )
    if row["platform"] != "tiktok":
        raise ZernioOAuthError(
            "Zernio OAuth is only available for TikTok destinations",
            code="zernio.destination_not_tiktok",
            http_status=422,
            details={"destination": destination_id, "platform": row["platform"]},
        )
    if not isinstance(row["brand_id"], str) or not row["brand_id"]:
        raise ZernioOAuthError(
            "The destination has no brand",
            code="destination.brand_missing",
            http_status=422,
        )
    if row["binding_brand_id"] and row["binding_brand_id"] != row["brand_id"]:
        raise ZernioOAuthError(
            "The saved Zernio binding does not match the destination brand",
            code="zernio.binding_brand_mismatch",
            http_status=409,
        )
    return dict(row)


def _callback_url(owner_public_origin: str | None) -> str:
    if not owner_public_origin:
        raise ZernioOAuthError(
            "The Studio HTTPS origin is not configured",
            code="zernio.oauth_redirect_unconfigured",
            http_status=409,
            details={"action": "Configure the public Studio HTTPS origin"},
        )
    parsed = urlsplit(owner_public_origin)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ZernioOAuthError(
            "The Studio callback URL must be an HTTPS origin",
            code="zernio.oauth_redirect_invalid",
            http_status=422,
        )
    return urlunsplit(("https", parsed.netloc, CALLBACK_PATH, "", ""))


def _studio_url(redirect_url: str) -> str:
    parsed = urlsplit(redirect_url)
    if parsed.scheme != "https" or not parsed.netloc:
        return "https://studio.invalid/"
    return urlunsplit(("https", parsed.netloc, "/", "", ""))


def _validate_auth_url(auth_url: str | None) -> str:
    if not auth_url or any(ch.isspace() for ch in auth_url):
        raise ZernioOAuthError(
            "Zernio did not return a usable HTTPS authorization URL",
            code="zernio.oauth.invalid_auth_url",
            http_status=502,
        )
    parsed = urlsplit(auth_url)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ZernioOAuthError(
            "Zernio returned a non-HTTPS authorization URL",
            code="zernio.oauth.invalid_auth_url",
            http_status=502,
        )
    return auth_url


def _meta_key(state_hash: str) -> str:
    key = f"{META_PREFIX}{state_hash[:40]}"
    if len(key) > 63 or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789._" for ch in key):
        raise ZernioOAuthError(
            "Invalid OAuth transaction metadata key",
            code="zernio.oauth.state_invalid",
            http_status=400,
        )
    return key


def _read_meta(conn: Connection, state_hash: str) -> dict[str, Any] | None:
    row = conn.execute(
        text("SELECT value FROM app_setting WHERE key = :k"),
        {"k": _meta_key(state_hash)},
    ).one_or_none()
    if row is None or not isinstance(row.value, dict):
        return None
    return dict(row.value)


def _write_meta(
    conn: Connection, state_hash: str, value: Mapping[str, Any], owner_subject: str
) -> None:
    conn.execute(
        text(
            "INSERT INTO app_setting (key, value, updated_by) "
            "VALUES (:k, CAST(:v AS jsonb), :a) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, "
            "updated_at = now(), updated_by = EXCLUDED.updated_by"
        ),
        {
            "k": _meta_key(state_hash),
            "v": json.dumps(dict(value), sort_keys=True),
            "a": owner_subject,
        },
    )


def _audit(
    conn: Connection,
    owner_subject: str,
    action: str,
    destination_id: str | None,
    *,
    reason_code: str | None = None,
    after: Mapping[str, Any] | None = None,
) -> None:
    audit.record(
        conn,
        actor=audit.Actor("user", owner_subject),
        action=action,
        entity_type="zernio_oauth_flow",
        entity_id=destination_id or owner_subject,
        reason_code=reason_code,
        after=dict(after) if after is not None else None,
    )


def _flow_row(conn: Connection, state_hash: str) -> Mapping[str, Any] | None:
    return (
        conn.execute(  # type: ignore[return-value]
            text(
                "SELECT state_sha256, owner_subject, destination_id, profile_id, connection_id, "
                "option_ids, redirect_url, expires_at, consumed_at, created_at "
                "FROM zernio_oauth_flow WHERE state_sha256 = :h"
            ),
            {"h": state_hash},
        )
        .mappings()
        .one_or_none()
    )


def _latest_flow(
    conn: Connection, owner_subject: str, destination_id: str | None
) -> Mapping[str, Any] | None:
    if destination_id is not None:
        return (
            conn.execute(  # type: ignore[return-value]
                text(
                    "SELECT state_sha256, owner_subject, destination_id, profile_id, connection_id, "  # noqa: E501
                    "option_ids, redirect_url, expires_at, consumed_at, created_at "
                    "FROM zernio_oauth_flow WHERE owner_subject = :o AND destination_id = :d "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"o": owner_subject, "d": destination_id},
            )
            .mappings()
            .one_or_none()
        )
    return (
        conn.execute(  # type: ignore[return-value]
            text(
                "SELECT state_sha256, owner_subject, destination_id, profile_id, connection_id, "
                "option_ids, redirect_url, expires_at, consumed_at, created_at "
                "FROM zernio_oauth_flow WHERE owner_subject = :o "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"o": owner_subject},
        )
        .mappings()
        .one_or_none()
    )


def _connection_cost() -> dict[str, Any]:
    return {
        "verified": False,
        "requires_owner_verification": True,
        "action": (
            "Verify active connection count, plan, and billing in the Zernio dashboard "
            "before connecting another TikTok account; this API does not expose team billing totals."  # noqa: E501
        ),
    }


def _result(meta: Mapping[str, Any], *, replayed: bool = False) -> dict[str, Any]:
    return {
        "status": meta.get("status", "unknown"),
        "code": meta.get("code"),
        "message": meta.get("message"),
        "http_status": meta.get("http_status"),
        "destination_id": meta.get("destination_id"),
        "profile_id": meta.get("profile_id"),
        "connection_id": meta.get("connection_id"),
        "action": meta.get("action"),
        "expires_at": meta.get("expires_at"),
        "connection_valid": bool(meta.get("connection_valid", False)),
        "send_ready": bool(meta.get("send_ready", False)),
        "usable": bool(meta.get("usable", False)),
        "problems": list(meta.get("problems", [])),
        "account": meta.get("account"),
        "limits": meta.get("limits"),
        "binding_changed": False,
        "send_enabled": False,
        "replayed": replayed,
        "studio_url": meta.get("studio_url"),
        "connection_cost": _connection_cost(),
    }


def _persist(
    engine: Engine,
    state_hash: str,
    meta: dict[str, Any],
    owner_subject: str,
    *,
    consume: bool,
    audit_action: str,
    reason_code: str | None = None,
    now: datetime | None = None,
) -> None:
    meta["updated_at"] = (now or datetime.now(UTC)).isoformat()
    with engine.begin() as conn:
        if consume:
            conn.execute(
                text(
                    "UPDATE zernio_oauth_flow SET consumed_at = COALESCE(consumed_at, :now) "
                    "WHERE state_sha256 = :h"
                ),
                {"now": now or datetime.now(UTC), "h": state_hash},
            )
        _write_meta(conn, state_hash, meta, owner_subject)
        _audit(
            conn,
            owner_subject,
            audit_action,
            meta.get("destination_id"),
            reason_code=reason_code,
            after={
                "status": meta.get("status"),
                "action": meta.get("action"),
                "connection_id": meta.get("connection_id"),
                "profile_id": meta.get("profile_id"),
                "connection_valid": bool(meta.get("connection_valid", False)),
                "send_ready": bool(meta.get("send_ready", False)),
                "usable": bool(meta.get("usable", False)),
            },
        )


def _block(
    engine: Engine,
    state_hash: str,
    meta: dict[str, Any],
    owner_subject: str,
    *,
    status: str,
    code: str,
    message: str,
    http_status: int | None = None,
    consume: bool = True,
    now: datetime | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    meta.update(
        {
            "status": status,
            "code": code,
            "message": message,
            "http_status": http_status or _error_status(code),
            "usable": False,
            "binding_changed": False,
            "send_enabled": False,
        }
    )
    if extra:
        meta.update(dict(extra))
    _persist(
        engine,
        state_hash,
        meta,
        owner_subject,
        consume=consume,
        audit_action="zernio.oauth.blocked",
        reason_code=code,
        now=now,
    )
    return _result(meta)


def _public_existing(flow: Mapping[str, Any], meta: Mapping[str, Any]) -> dict[str, Any]:
    result = _result(meta, replayed=False)
    result.update(
        {
            "existing": True,
            "connection_id": flow["connection_id"],
            "expires_at": flow["expires_at"].isoformat() if flow["expires_at"] else None,
        }
    )
    return result


def _adapter_error_result(
    engine: Engine,
    state_hash: str,
    meta: dict[str, Any],
    owner_subject: str,
    exc: ZernioAdapterError,
    *,
    action: str,
    raise_error: bool,
    now: datetime,
) -> dict[str, Any]:
    if exc.code in ("zernio.unauthorized", "zernio.forbidden", "zernio.payment_required"):
        status = "blocked"
        consume = True
    elif exc.code in TRANSIENT_CODES:
        status = "uncertain"
        consume = False
    else:
        status = "blocked"
        consume = True
    code = exc.code
    message = {
        "zernio.payment_required": "Zernio requires a plan or billing change before this connection can be used",  # noqa: E501
        "zernio.unauthorized": "The stored Zernio API key cannot read this connection",
        "zernio.forbidden": "The stored Zernio API key lacks permission for this connection",
        "zernio.rate_limited": "Zernio rate-limited the connection check; retry later",
        "zernio.timeout": "The Zernio connection check timed out; retry a read-only recheck later",
        "zernio.network_error": "The Zernio connection check could not reach the provider; recheck later",  # noqa: E501
        "zernio.unavailable": "Zernio is temporarily unavailable; recheck later",
    }.get(code, "Zernio rejected the connection check")
    result = _block(
        engine,
        state_hash,
        meta,
        owner_subject,
        status=status,
        code=code,
        message=message,
        http_status=_error_status(code),
        consume=consume,
        now=now,
        extra={
            "connection_valid": code in ("zernio.payment_required",),
            "send_ready": False,
            "problems": [code],
        },
    )
    if raise_error:
        _raise_adapter(exc, action=action)
    return result


def _verify_connection(
    engine: Engine,
    adapter: ZernioAdapter,
    flow: Mapping[str, Any],
    meta: dict[str, Any],
    *,
    owner_subject: str,
    now: datetime,
    raise_errors: bool,
    action: str = "oauth.callback",
) -> dict[str, Any]:
    state_hash = flow["state_sha256"]
    connection_id = flow["connection_id"]
    meta["connection_id"] = connection_id
    meta["studio_url"] = _studio_url(flow["redirect_url"])
    if not connection_id:
        return _block(
            engine,
            state_hash,
            meta,
            owner_subject,
            status="uncertain",
            code="zernio.oauth.connection_missing",
            message="The OAuth transaction has no connection ID; start a new explicit flow after it expires",  # noqa: E501
            http_status=409,
            consume=False,
            now=now,
        )
    try:
        connection = adapter.get_connection(connection_id)
    except ZernioAdapterError as exc:
        return _adapter_error_result(
            engine,
            state_hash,
            meta,
            owner_subject,
            exc,
            action=action,
            raise_error=raise_errors,
            now=now,
        )
    if (
        connection.id != connection_id
        or connection.platform != "tiktok"
        or connection.profile_id != flow["profile_id"]
    ):
        return _block(
            engine,
            state_hash,
            meta,
            owner_subject,
            status="blocked",
            code="zernio.oauth.connection_mismatch",
            message="Zernio returned a connection for a different profile or platform",
            http_status=422,
            consume=True,
            now=now,
        )
    status = connection.status
    if status != "connected":
        if status == "awaiting_selection":
            return _block(
                engine,
                state_hash,
                meta,
                owner_subject,
                status="awaiting_selection",
                code="zernio.oauth.awaiting_selection",
                message=(
                    "Zernio requires an explicit account selection; automatic selection is "
                    "disabled and no account was chosen"
                ),
                http_status=409,
                consume=True,
                now=now,
            )
        if status in TERMINAL_CONNECTION_STATUSES:
            code = TERMINAL_CONNECTION_STATUSES[status]
            return _block(
                engine,
                state_hash,
                meta,
                owner_subject,
                status="blocked",
                code=code,
                message="Zernio did not complete a valid TikTok connection; permission is not active",  # noqa: E501
                http_status=422,
                consume=True,
                now=now,
            )
        if status == "awaiting_authorization":
            meta.update(
                {
                    "status": "awaiting_authorization",
                    "code": None,
                    "message": "Waiting for the owner to finish TikTok authorization in Zernio",
                    "http_status": None,
                    "usable": False,
                    "binding_changed": False,
                    "send_enabled": False,
                }
            )
            _persist(
                engine,
                state_hash,
                meta,
                owner_subject,
                consume=False,
                audit_action="zernio.oauth.awaiting_authorization",
                now=now,
            )
            return _result(meta)
        return _block(
            engine,
            state_hash,
            meta,
            owner_subject,
            status="blocked",
            code="zernio.oauth.failed",
            message="Zernio did not report a connected TikTok account",
            http_status=422,
            consume=True,
            now=now,
        )
    expected = str(meta.get("expected_account_id") or "")
    reconnect = meta.get("action") == "reconnect"
    returned = tuple(connection.account_ids)
    if not expected and not reconnect:
        if len(returned) != 1:
            return _block(
                engine,
                state_hash,
                meta,
                owner_subject,
                status="blocked",
                code=(
                    "zernio.oauth.account_ambiguous"
                    if len(returned) > 1
                    else "zernio.oauth.account_missing"
                ),
                message="The first connection must authorize exactly one TikTok account",
                http_status=422,
                consume=True,
                now=now,
            )
        expected = returned[0]
        meta["expected_account_id"] = expected
    elif returned != (expected,):
        code = (
            "zernio.oauth.reconnect_account_mismatch"
            if reconnect
            else "zernio.oauth.account_mismatch"
        )
        return _block(
            engine,
            state_hash,
            meta,
            owner_subject,
            status="blocked",
            code=code,
            message=(
                "The authorized TikTok account does not match the bound account"
                if reconnect
                else "Zernio returned a different TikTok account than the destination binding"
            ),
            http_status=422,
            consume=True,
            now=now,
        )
    try:
        accounts = adapter.list_accounts(profile_id=flow["profile_id"])
    except ZernioAdapterError as exc:
        return _adapter_error_result(
            engine,
            state_hash,
            meta,
            owner_subject,
            exc,
            action=action,
            raise_error=raise_errors,
            now=now,
        )
    matches = [
        account for account in accounts if account.id == expected and account.platform == "tiktok"
    ]
    if len(matches) != 1:
        return _block(
            engine,
            state_hash,
            meta,
            owner_subject,
            status="blocked",
            code=(
                "zernio.oauth.account_ambiguous"
                if len(matches) > 1
                else "zernio.oauth.account_not_found"
            ),
            message="The authorized TikTok account is missing or ambiguous in this profile",
            http_status=422,
            consume=True,
            now=now,
        )
    account: Account = matches[0]
    if account.profile_id != flow["profile_id"]:
        return _block(
            engine,
            state_hash,
            meta,
            owner_subject,
            status="blocked",
            code="zernio.oauth.account_profile_mismatch",
            message="The authorized TikTok account belongs to a different Zernio profile",
            http_status=422,
            consume=True,
            now=now,
        )
    if (
        account.status != "connected"
        or account.needs_reconnection
        or not account.is_enabled
        or account.status in TERMINAL_CONNECTION_STATUSES
    ):
        account_code = TERMINAL_CONNECTION_STATUSES.get(
            account.status, "zernio.oauth.account_disconnected"
        )
        return _block(
            engine,
            state_hash,
            meta,
            owner_subject,
            status="blocked",
            code=account_code,
            message="The authorized TikTok account is not connected or needs reconnection",
            http_status=422,
            consume=True,
            now=now,
        )
    try:
        limits = adapter.get_publishing_limits(account.id)
    except ZernioAdapterError as exc:
        return _adapter_error_result(
            engine,
            state_hash,
            meta,
            owner_subject,
            exc,
            action=action,
            raise_error=raise_errors,
            now=now,
        )
    problems: list[str] = []
    if account.platform_status == "restricted":
        problems.append("zernio.account_restricted")
    if not account.is_active:
        problems.append("zernio.account_inactive")
    if not limits.can_post_more:
        problems.append("zernio.posting_limit_reached")
    if not limits.supports_public:
        problems.append("zernio.public_mode_unavailable")
    send_ready = not problems
    meta.update(
        {
            "status": "connected",
            "code": None,
            "message": (
                "TikTok connection verified; review the result and use Z3.1 binding if a "
                "binding change is wanted"
            ),
            "http_status": None,
            "connection_valid": True,
            "send_ready": send_ready,
            "usable": True,
            "problems": problems,
            "account": {
                "id": account.id,
                "profile_id": account.profile_id,
                "platform": account.platform,
                "username": account.username,
                "display_name": account.display_name,
                "status": account.status,
                "platform_status": account.platform_status,
                "is_enabled": account.is_enabled,
                "is_active": account.is_active,
                "needs_reconnection": account.needs_reconnection,
            },
            "limits": {
                "platform": limits.platform,
                "can_post_more": limits.can_post_more,
                "supports_public": limits.supports_public,
                "privacy_levels": [option.value for option in limits.privacy_levels],
                "max_video_duration_sec": limits.max_video_duration_sec,
            },
            "verified_at": now.isoformat(),
            "binding_changed": False,
            "send_enabled": False,
        }
    )
    _persist(
        engine,
        state_hash,
        meta,
        owner_subject,
        consume=True,
        audit_action="zernio.oauth.verified",
        now=now,
    )
    return _result(meta)


def _verify_new_connection(
    engine: Engine,
    adapter: ZernioAdapter,
    flow: Mapping[str, Any],
    meta: dict[str, Any],
    *,
    owner_subject: str,
    now: datetime,
    raise_errors: bool,
) -> dict[str, Any]:
    return _verify_connection(
        engine,
        adapter,
        flow,
        meta,
        owner_subject=owner_subject,
        now=now,
        raise_errors=raise_errors,
        action="oauth.verify",
    )


def start_connect(
    engine: Engine,
    vault: Vault | None,
    destination_id: str,
    *,
    owner_subject: str,
    session_ref: str,
    environment: str,
    owner_public_origin: str | None,
    action: str = "connect",
    profile_id: str | None = None,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Start or reconnect a TikTok connection from an explicit owner action."""
    _global_required()
    if action not in ("connect", "reconnect"):
        raise ZernioOAuthError(
            "OAuth action must be connect or reconnect",
            code="zernio.oauth.action_invalid",
            http_status=422,
        )
    current = now or datetime.now(UTC)
    redirect_url = _callback_url(owner_public_origin)
    with engine.connect() as lock_conn:
        lock_conn.execute(text("SELECT pg_advisory_lock(hashtext('zernio.oauth.start'))"))
        try:
            with engine.connect() as conn:
                binding = _binding_for(conn, destination_id)
                if binding["profile_id"]:
                    if profile_id is not None and profile_id != binding["profile_id"]:
                        raise ZernioOAuthError(
                            "The selected Zernio profile differs from the saved binding",
                            code="zernio.profile_mismatch",
                            http_status=409,
                            details={
                                "destination": destination_id,
                                "action": "Use the bound profile or update the binding first",
                            },
                        )
                    selected_profile = str(binding["profile_id"])
                    expected_account = binding["account_id"]
                    if action == "reconnect" and not expected_account:
                        raise ZernioOAuthError(
                            "Bind a Zernio TikTok account before reconnecting",
                            code="zernio.binding_missing",
                            http_status=409,
                            details={"destination": destination_id},
                        )
                else:
                    if action == "reconnect":
                        raise ZernioOAuthError(
                            "Finish the first connection before reconnecting",
                            code="zernio.binding_missing",
                            http_status=409,
                            details={"destination": destination_id},
                        )
                    if not profile_id or not profile_id.strip():
                        raise ZernioOAuthError(
                            "Choose a Zernio profile before connecting TikTok",
                            code="zernio.profile_selection_required",
                            http_status=409,
                            details={
                                "destination": destination_id,
                                "action": "Run the profile check and select a Zernio profile first",
                            },
                        )
                    selected_profile = profile_id.strip()
                    expected_account = None
                key, credential_version = _key_and_version(conn, vault)
                rows = (
                    conn.execute(
                        text(
                            "SELECT state_sha256, owner_subject, destination_id, profile_id, "
                            "connection_id, option_ids, redirect_url, expires_at, consumed_at, created_at "  # noqa: E501
                            "FROM zernio_oauth_flow "
                            "WHERE owner_subject = :o AND destination_id = :d AND profile_id = :p "
                            "AND consumed_at IS NULL AND expires_at > :now "
                            "ORDER BY created_at DESC"
                        ),
                        {
                            "o": owner_subject,
                            "d": destination_id,
                            "p": selected_profile,
                            "now": current,
                        },
                    )
                    .mappings()
                    .all()
                )
                for row in rows:
                    existing_meta = _read_meta(conn, row["state_sha256"])
                    if (
                        existing_meta is not None
                        and existing_meta.get("environment") == environment
                        and existing_meta.get("status") in ACTIVE_STATUSES
                    ):
                        return _public_existing(dict(row), existing_meta)
            adapter = ZernioAdapter(key, transport=transport)
            try:
                try:
                    profiles = adapter.list_profiles()
                except ZernioAdapterError as exc:
                    _raise_adapter(exc, action="oauth.start")
                    raise AssertionError("unreachable") from None
                if not any(profile.id == selected_profile for profile in profiles):
                    raise ZernioOAuthError(
                        "The bound Zernio profile is not present in this workspace",
                        code="zernio.profile_not_found",
                        http_status=422,
                        details={
                            "destination": destination_id,
                            "profile_id": selected_profile,
                            "action": "Run the profile check and save an explicit binding first",
                        },
                    )
                nonce = secrets.token_urlsafe(32)
                state_hash = hashlib.sha256(nonce.encode()).hexdigest()
                expires_at = current + FLOW_TTL
                meta: dict[str, Any] = {
                    "state_sha256": state_hash,
                    "action": action,
                    "expected_account_id": expected_account,
                    "credential_updated_at": credential_version,
                    "environment": environment,
                    "session_ref": session_ref,
                    "owner_subject": owner_subject,
                    "destination_id": destination_id,
                    "profile_id": selected_profile,
                    "connection_id": None,
                    "status": "creating",
                    "studio_url": _studio_url(redirect_url),
                    "created_at": current.isoformat(),
                    "expires_at": expires_at.isoformat(),
                    "usable": False,
                    "binding_changed": False,
                    "send_enabled": False,
                    "connection_valid": False,
                    "send_ready": False,
                    "problems": [],
                }
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "INSERT INTO zernio_oauth_flow "
                            "(state_sha256, owner_subject, destination_id, profile_id, "
                            "redirect_url, expires_at, option_ids) "
                            "VALUES (:h, :o, :d, :p, :r, :e, '[]'::jsonb)"
                        ),
                        {
                            "h": state_hash,
                            "o": owner_subject,
                            "d": destination_id,
                            "p": selected_profile,
                            "r": redirect_url,
                            "e": expires_at,
                        },
                    )
                    _write_meta(conn, state_hash, meta, owner_subject)
                    _audit(
                        conn,
                        owner_subject,
                        "zernio.oauth.started",
                        destination_id,
                        after={
                            "action": action,
                            "profile_id": selected_profile,
                            "expires_at": expires_at.isoformat(),
                        },
                    )
                provider_redirect_url = f"{redirect_url}?{urlencode({'state': nonce})}"
                try:
                    created: ZernioConnection = adapter.create_connection(
                        profile_id=selected_profile,
                        redirect_url=provider_redirect_url,
                        scopes=("posting",),
                        reconnect_account_id=(expected_account if action == "reconnect" else None),
                        idempotency_key=f"zernio-oauth-{state_hash[:32]}",
                    )
                except ZernioAdapterError as exc:
                    if exc.code in TRANSIENT_CODES or exc.uncertain:
                        meta.update(
                            {
                                "status": "uncertain",
                                "code": exc.code,
                                "message": (
                                    "Zernio did not confirm connection creation; no automatic "
                                    "retry or new connection will be started before expiry"
                                ),
                                "http_status": _error_status(exc.code),
                                "usable": False,
                            }
                        )
                        _persist(
                            engine,
                            state_hash,
                            meta,
                            owner_subject,
                            consume=False,
                            audit_action="zernio.oauth.uncertain",
                            reason_code=exc.code,
                            now=current,
                        )
                    else:
                        _block(
                            engine,
                            state_hash,
                            meta,
                            owner_subject,
                            status="blocked",
                            code=exc.code,
                            message="Zernio did not create the connection",
                            http_status=_error_status(exc.code),
                            consume=True,
                            now=current,
                        )
                    _raise_adapter(exc, action="oauth.start")
                    raise AssertionError("unreachable") from None
                if created.platform != "tiktok" or created.profile_id != selected_profile:
                    _block(
                        engine,
                        state_hash,
                        meta,
                        owner_subject,
                        status="blocked",
                        code="zernio.oauth.connection_mismatch",
                        message="Zernio returned a connection for a different profile or platform",
                        http_status=422,
                        consume=True,
                        now=current,
                        extra={"connection_id": created.id},
                    )
                    return _result(meta)
                # Persist the provider connection ID before any redirect/browser step.
                meta["connection_id"] = created.id
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "UPDATE zernio_oauth_flow SET connection_id = :c "
                            "WHERE state_sha256 = :h"
                        ),
                        {"c": created.id, "h": state_hash},
                    )
                    _write_meta(conn, state_hash, meta, owner_subject)
                flow_row = {
                    "state_sha256": state_hash,
                    "owner_subject": owner_subject,
                    "destination_id": destination_id,
                    "profile_id": selected_profile,
                    "connection_id": created.id,
                    "redirect_url": redirect_url,
                    "expires_at": expires_at,
                    "consumed_at": None,
                }
                if created.status == "awaiting_authorization":
                    try:
                        auth_url = _validate_auth_url(created.auth_url)
                    except ZernioOAuthError:
                        result = _block(
                            engine,
                            state_hash,
                            meta,
                            owner_subject,
                            status="blocked",
                            code="zernio.oauth.invalid_auth_url",
                            message="Zernio did not return a valid HTTPS authorization URL",
                            http_status=502,
                            consume=True,
                            now=current,
                        )
                        result["auth_url"] = None
                        return result
                    meta.update(
                        {
                            "status": "awaiting_authorization",
                            "code": None,
                            "message": "Continue TikTok authorization using the HTTPS URL from Zernio",  # noqa: E501
                            "http_status": None,
                            "usable": False,
                        }
                    )
                    _persist(
                        engine,
                        state_hash,
                        meta,
                        owner_subject,
                        consume=False,
                        audit_action="zernio.oauth.awaiting_authorization",
                        now=current,
                    )
                    result = _result(meta)
                    result.update(
                        {
                            "existing": False,
                            "auth_url": auth_url,
                        }
                    )
                    return result
                if created.status == "connected":
                    with engine.begin() as conn:
                        conn.execute(
                            text(
                                "UPDATE zernio_oauth_flow SET consumed_at = COALESCE(consumed_at, :now) "  # noqa: E501
                                "WHERE state_sha256 = :h"
                            ),
                            {"now": current, "h": state_hash},
                        )
                    result = _verify_new_connection(
                        engine,
                        adapter,
                        flow_row,
                        meta,
                        owner_subject=owner_subject,
                        now=current,
                        raise_errors=True,
                    )
                    result.update({"existing": False, "auth_url": None})
                    return result
                if created.status == "awaiting_selection":
                    result = _block(
                        engine,
                        state_hash,
                        meta,
                        owner_subject,
                        status="awaiting_selection",
                        code="zernio.oauth.awaiting_selection",
                        message=(
                            "Zernio requires an explicit account selection; automatic selection "
                            "is disabled and no account was chosen"
                        ),
                        http_status=409,
                        consume=True,
                        now=current,
                    )
                    return result
                code = TERMINAL_CONNECTION_STATUSES.get(created.status, "zernio.oauth.failed")
                return _block(
                    engine,
                    state_hash,
                    meta,
                    owner_subject,
                    status="blocked",
                    code=code,
                    message="Zernio did not complete a valid TikTok connection; permission is not active",  # noqa: E501
                    http_status=422,
                    consume=True,
                    now=current,
                )
            finally:
                adapter.close()
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(hashtext('zernio.oauth.start'))"))


def _callback_outcome(
    flow: Mapping[str, Any], meta: Mapping[str, Any], *, replayed: bool
) -> dict[str, Any]:
    result = _result(meta, replayed=replayed)
    result["studio_url"] = _studio_url(flow["redirect_url"])
    return result


def handle_callback(
    engine: Engine,
    vault: Vault | None,
    *,
    owner_subject: str,
    session_ref: str,
    state: str | None,
    connection_id: str | None,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Consume a callback nonce once, verify server-side, and return stored outcome."""
    if not state or not state.strip():
        raise ZernioOAuthError(
            "OAuth callback correlation is missing",
            code="zernio.oauth.state_invalid",
            http_status=400,
        )
    state_hash = hashlib.sha256(state.encode()).hexdigest()
    current = now or datetime.now(UTC)
    with engine.connect() as conn:
        flow = _flow_row(conn, state_hash)
        if flow is None:
            raise ZernioOAuthError(
                "OAuth callback correlation is not valid",
                code="zernio.oauth.state_invalid",
                http_status=404,
            )
        if flow["owner_subject"] != owner_subject:
            raise ZernioOAuthError(
                "This OAuth callback belongs to another owner session",
                code="zernio.oauth.owner_mismatch",
                http_status=403,
            )
        meta = _read_meta(conn, state_hash)
        if meta is None:
            raise ZernioOAuthError(
                "OAuth transaction metadata is unavailable",
                code="zernio.oauth.state_invalid",
                http_status=409,
            )
        if meta.get("session_ref") and meta.get("session_ref") != session_ref:
            raise ZernioOAuthError(
                "This OAuth callback belongs to another owner session",
                code="zernio.oauth.session_mismatch",
                http_status=403,
            )
    if not connection_id or connection_id != flow["connection_id"]:
        raise ZernioOAuthError(
            "The OAuth callback connection ID does not match the stored connection",
            code="zernio.oauth.connection_mismatch",
            http_status=422,
        )
    if flow["consumed_at"] is not None:
        return _callback_outcome(flow, meta, replayed=True)
    if flow["expires_at"] <= current:
        with engine.begin() as conn:
            consumed = conn.execute(
                text(
                    "UPDATE zernio_oauth_flow SET consumed_at = COALESCE(consumed_at, :now) "
                    "WHERE state_sha256 = :h AND consumed_at IS NULL RETURNING state_sha256"
                ),
                {"now": current, "h": state_hash},
            ).first()
            latest = _flow_row(conn, state_hash)
            latest_meta = _read_meta(conn, state_hash) or dict(meta)
            if (
                consumed is None
                and latest is not None
                and latest["consumed_at"] is not None
                and latest_meta.get("status") not in (None, "creating", "awaiting_authorization")
            ):
                # Another callback won the single-use race; return what it stored.
                return _callback_outcome(latest, latest_meta, replayed=True)
            latest_meta.update(
                {
                    "status": "blocked",
                    "code": "zernio.oauth.expired",
                    "message": "The OAuth transaction expired before verification",
                    "http_status": 422,
                    "usable": False,
                    "binding_changed": False,
                    "send_enabled": False,
                }
            )
            _write_meta(conn, state_hash, latest_meta, owner_subject)
            _audit(
                conn,
                owner_subject,
                "zernio.oauth.blocked",
                flow["destination_id"],
                reason_code="zernio.oauth.expired",
                after={"status": "blocked", "action": latest_meta.get("action")},
            )
        return _callback_outcome(flow, latest_meta, replayed=False)
    if not publication.publishing_enabled():
        with engine.begin() as conn:
            consumed = conn.execute(
                text(
                    "UPDATE zernio_oauth_flow SET consumed_at = COALESCE(consumed_at, :now) "
                    "WHERE state_sha256 = :h AND consumed_at IS NULL RETURNING state_sha256"
                ),
                {"now": current, "h": state_hash},
            ).first()
            if consumed is None:
                latest = _flow_row(conn, state_hash)
                latest_meta = _read_meta(conn, state_hash) or dict(meta)
                if latest is not None:
                    return _callback_outcome(latest, latest_meta, replayed=True)
            meta.update(
                {
                    "status": "blocked",
                    "code": "publication.disabled",
                    "message": "Publishing is disabled here; the callback cannot verify or activate the account",  # noqa: E501
                    "http_status": 409,
                    "usable": False,
                    "binding_changed": False,
                    "send_enabled": False,
                }
            )
            _write_meta(conn, state_hash, meta, owner_subject)
            _audit(
                conn,
                owner_subject,
                "zernio.oauth.blocked",
                flow["destination_id"],
                reason_code="publication.disabled",
            )
        return _callback_outcome(flow, meta, replayed=False)
    with engine.connect() as conn:
        try:
            key, current_version = _key_and_version(conn, vault)
        except ZernioOAuthError as exc:
            key, current_version = None, None
            key_error: ZernioOAuthError | None = exc
        else:
            key_error = None
    if key_error is not None or current_version != meta.get("credential_updated_at") or not key:
        code = (
            "zernio.credential_missing"
            if key_error is not None
            else "zernio.oauth.credential_changed"
        )
        message = "The Zernio API key changed or is unavailable; permission from the earlier flow is blocked"  # noqa: E501
        with engine.begin() as conn:
            consumed = conn.execute(
                text(
                    "UPDATE zernio_oauth_flow SET consumed_at = COALESCE(consumed_at, :now) "
                    "WHERE state_sha256 = :h AND consumed_at IS NULL RETURNING state_sha256"
                ),
                {"now": current, "h": state_hash},
            ).first()
            latest = _flow_row(conn, state_hash)
            latest_meta = _read_meta(conn, state_hash) or dict(meta)
            if consumed is None and latest is not None:
                return _callback_outcome(latest, latest_meta, replayed=True)
            latest_meta.update(
                {
                    "status": "blocked",
                    "code": code,
                    "message": message,
                    "http_status": 409,
                    "usable": False,
                    "binding_changed": False,
                    "send_enabled": False,
                }
            )
            _write_meta(conn, state_hash, latest_meta, owner_subject)
            _audit(
                conn,
                owner_subject,
                "zernio.oauth.blocked",
                flow["destination_id"],
                reason_code=code,
            )
        return _callback_outcome(flow, latest_meta, replayed=False)
    # Atomic single-use consumption. A concurrent callback that lost the race returns stored result.
    with engine.begin() as conn:
        consumed = conn.execute(
            text(
                "UPDATE zernio_oauth_flow SET consumed_at = :now "
                "WHERE state_sha256 = :h AND owner_subject = :o "
                "AND consumed_at IS NULL AND expires_at > :now RETURNING state_sha256"
            ),
            {"now": current, "h": state_hash, "o": owner_subject},
        ).first()
        if consumed is None:
            latest = _flow_row(conn, state_hash)
            if latest is None:
                raise ZernioOAuthError(
                    "OAuth callback correlation is not valid",
                    code="zernio.oauth.state_invalid",
                    http_status=404,
                )
            latest_meta = _read_meta(conn, state_hash) or dict(meta)
            return _callback_outcome(latest, latest_meta, replayed=True)
    adapter = ZernioAdapter(key, transport=transport)
    try:
        result = _verify_connection(
            engine,
            adapter,
            flow,
            dict(meta),
            owner_subject=owner_subject,
            now=current,
            raise_errors=False,
            action="oauth.callback",
        )
    finally:
        adapter.close()
    result["replayed"] = False
    result["studio_url"] = _studio_url(flow["redirect_url"])
    return result


def recheck(
    engine: Engine,
    vault: Vault | None,
    *,
    owner_subject: str,
    destination_id: str | None = None,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Read stored transaction and, if still valid/uncertain, refresh it read-only."""
    _global_required()
    current = now or datetime.now(UTC)
    with engine.connect() as conn:
        flow = _latest_flow(conn, owner_subject, destination_id)
        if flow is None:
            raise ZernioOAuthError(
                "No stored OAuth transaction exists for this destination",
                code="zernio.oauth.not_found",
                http_status=404,
            )
        meta = _read_meta(conn, flow["state_sha256"])
        if meta is None:
            raise ZernioOAuthError(
                "OAuth transaction metadata is unavailable",
                code="zernio.oauth.state_invalid",
                http_status=409,
            )
        key, current_version = _key_and_version(conn, vault)
    if meta.get("status") in ("connected", "blocked", "expired", "failed"):
        return _callback_outcome(flow, meta, replayed=False)
    if flow["expires_at"] <= current:
        result = _block(
            engine,
            flow["state_sha256"],
            dict(meta),
            owner_subject,
            status="blocked",
            code="zernio.oauth.expired",
            message="The OAuth transaction expired before verification",
            http_status=422,
            consume=True,
            now=current,
        )
        return result
    if current_version != meta.get("credential_updated_at"):
        result = _block(
            engine,
            flow["state_sha256"],
            dict(meta),
            owner_subject,
            status="blocked",
            code="zernio.oauth.credential_changed",
            message="The Zernio API key changed; permission from the earlier flow is blocked",
            http_status=409,
            consume=True,
            now=current,
        )
        return result
    if not flow["connection_id"]:
        return _callback_outcome(flow, meta, replayed=False)
    adapter = ZernioAdapter(key, transport=transport)
    try:
        updated = _verify_connection(
            engine,
            adapter,
            flow,
            dict(meta),
            owner_subject=owner_subject,
            now=current,
            raise_errors=True,
            action="oauth.recheck",
        )
    finally:
        adapter.close()
    updated["studio_url"] = _studio_url(flow["redirect_url"])
    return updated


def status(
    engine: Engine,
    *,
    owner_subject: str,
    destination_id: str | None = None,
    environment: str | None = None,
) -> dict[str, Any]:
    """Local-only status of the latest stored OAuth transaction; zero provider calls."""
    with engine.connect() as conn:
        if destination_id is not None or environment is None:
            flow = _latest_flow(conn, owner_subject, destination_id)
            meta = _read_meta(conn, flow["state_sha256"]) if flow is not None else None
        else:
            rows = (
                conn.execute(
                    text(
                        "SELECT state_sha256, owner_subject, destination_id, profile_id, "
                        "connection_id, option_ids, redirect_url, expires_at, consumed_at, created_at "  # noqa: E501
                        "FROM zernio_oauth_flow WHERE owner_subject = :o "
                        "ORDER BY created_at DESC"
                    ),
                    {"o": owner_subject},
                )
                .mappings()
                .all()
            )
            flow = None
            meta = None
            for row in rows:
                candidate = _read_meta(conn, row["state_sha256"])
                if candidate is not None and candidate.get("environment") == environment:
                    flow, meta = dict(row), candidate
                    break
        if flow is None or meta is None:
            result = _result({})
            result.update({"status": "none", "studio_url": None})
            return result
        result = _callback_outcome(flow, meta, replayed=False)
        result["expires_at"] = flow["expires_at"].isoformat() if flow["expires_at"] else None
        if (
            flow["expires_at"] is not None
            and flow["expires_at"] <= datetime.now(UTC)
            and meta.get("status") in ACTIVE_STATUSES
        ):
            result.update(
                {
                    "status": "blocked",
                    "code": "zernio.oauth.expired",
                    "message": "The OAuth transaction expired before verification",
                    "http_status": 422,
                    "usable": False,
                    "connection_valid": False,
                    "send_ready": False,
                    "binding_changed": False,
                    "send_enabled": False,
                }
            )
        return result
