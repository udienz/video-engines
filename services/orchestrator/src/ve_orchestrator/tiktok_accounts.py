"""TikTok accounts: token storage, serialized refresh, checks, and permissions.

Design: docs/architecture/publishing-adapters.md. The account token lives in the vault as
``account:<id>`` apart from the app secret, encoded as a small JSON document with the access
token and the refresh token. No function returns it to an API caller or logs it.

Refreshing is serialized per account and compare-and-swapped with ``token_version`` so two
processes cannot overwrite a newer token with an older answer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import Connection, Engine, select, text, update

from ve_orchestrator import app_settings, credentials, notifications, tiktok
from ve_orchestrator.errors import ConflictError, NotFoundError
from ve_orchestrator.publishing import UploadError
from ve_orchestrator.tiktok import Access, AccountInfo, TokenSet, VideoSettings
from ve_orchestrator.vault import Vault, VaultOpenError, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.schema import publishing_account

REFRESH_MARGIN = timedelta(seconds=60)
REFRESH_LOCK = "tiktok-refresh:{}"
NATIVE_DISABLED_CODE = "tiktok.native_disabled"


def reject_native() -> None:
    """Native TikTok is disabled locally; reject before reading secrets or touching the network."""
    raise ConflictError(
        "TikTok is published through Zernio; connect it in Settings", code=NATIVE_DISABLED_CODE
    )


def sending_enabled(conn: Connection) -> bool:
    """Native sending is permanently off; publish.tiktok.enabled cannot turn it back on."""
    return False


def media_origin(conn: Connection) -> str | None:
    value = app_settings.stored(conn).get(tiktok.MEDIA_ORIGIN_KEY)
    return str(value).rstrip("/") if isinstance(value, str) and value.strip() else None


def media_ttl_minutes(conn: Connection) -> int:
    value = app_settings.stored(conn).get(tiktok.MEDIA_TTL_KEY)
    if isinstance(value, int) and not isinstance(value, bool):
        return max(tiktok.MIN_MEDIA_TTL_MINUTES, min(tiktok.MAX_MEDIA_TTL_MINUTES, value))
    return tiktok.DEFAULT_MEDIA_TTL_MINUTES


def allow_mode(permissions: dict[str, Any], mode: str) -> bool:
    """Whether the last account check showed permission for this sending mode."""
    if mode == "draft":
        return bool(permissions.get("draft"))
    if mode == "public":
        return bool(permissions.get("public"))
    return False


def _reject(
    conn: Connection,
    account_id: str,
    label: str,
    *,
    actor: audit.Actor,
    now: datetime,
) -> None:
    """Mark the account credential refused and tell the owner once when it breaks."""
    name = credentials.account_credential_name(account_id)
    was = name in credentials.rejected(conn)
    credentials.mark_rejected(conn, name, actor=actor)
    if not was:
        notifications.enqueue_account_broken(conn, account_id=account_id, label=label, now=now)


@dataclass(frozen=True)
class TokenRecord:
    access_token: str
    refresh_token: str | None


@dataclass(frozen=True)
class Checked:
    account_id: str
    remote_id: str
    handle: str | None
    permissions: dict[str, Any]
    settings: VideoSettings
    info: AccountInfo


def encode_token(token: TokenSet) -> str:
    return json.dumps(
        {"access_token": token.access_token, "refresh_token": token.refresh_token},
        separators=(",", ":"),
    )


def decode_token(raw: str | None) -> TokenRecord | None:
    if not raw:
        return None
    try:
        found = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(found, dict):
        return None
    access = found.get("access_token")
    refresh = found.get("refresh_token")
    if not isinstance(access, str) or not access.strip():
        return None
    return TokenRecord(
        access.strip(),
        refresh.strip() if isinstance(refresh, str) and refresh.strip() else None,
    )


def _read(conn: Connection, vault: Vault | None, account_id: str) -> TokenRecord | None:
    reject_native()
    if vault is None:
        return None
    try:
        return decode_token(
            credentials.read(conn, vault, credentials.account_credential_name(account_id))
        )
    except (VaultOpenError, VaultUnavailableError):
        return None


def _account(conn: Connection, account_id: str) -> Any:
    row = conn.execute(
        select(publishing_account).where(publishing_account.c.id == account_id)
    ).one_or_none()
    if row is None:
        raise NotFoundError("No publishing account with this ID", code="account.not_found")
    if row.platform != tiktok.PLATFORM:
        raise ConflictError(
            "This account is not a TikTok account", code="account.platform_mismatch"
        )
    return row


def _app(conn: Connection, vault: Vault | None) -> tuple[str, str]:
    reject_native()
    if vault is None:
        raise ConflictError("No credential key is configured", code="credential.vault_unavailable")
    app_id = credentials.read(conn, vault, tiktok.APP_ID)
    app_secret = credentials.read(conn, vault, tiktok.APP_SECRET)
    if app_id is None or app_secret is None:
        raise ConflictError(
            "Enter the TikTok app ID and app secret first", code="oauth.client_missing"
        )
    return app_id, app_secret


def store_new_token(
    conn: Connection, vault: Vault | None, account_id: str, token: TokenSet, *, actor: audit.Actor
) -> None:
    """Store the token from a fresh login and bump its version."""
    reject_native()
    if token.refresh_token is None and not token.access_token:
        raise ConflictError("The login returned no usable token", code="account.token_missing")
    credentials.store(
        conn,
        vault,
        credentials.account_credential_name(account_id),
        encode_token(token),
        actor=actor,
    )
    expires = (
        None
        if token.expires_in is None
        else datetime.now(UTC) + timedelta(seconds=token.expires_in)
    )
    conn.execute(
        update(publishing_account)
        .where(publishing_account.c.id == account_id)
        .values(
            token_version=publishing_account.c.token_version + 1,
            token_expires_at=expires,
            updated_at=datetime.now(UTC),
        )
    )


def _store_refreshed(
    engine: Engine,
    vault: Vault,
    account_id: str,
    token: TokenSet,
    previous: TokenRecord,
    version: int,
    *,
    now: datetime,
) -> bool:
    """Compare-and-swap the refreshed token. False: another process already refreshed."""
    expires = now + timedelta(seconds=token.expires_in) if token.expires_in is not None else None
    record = TokenRecord(token.access_token, token.refresh_token or previous.refresh_token)
    with engine.begin() as conn:
        won = conn.execute(
            update(publishing_account)
            .where(
                publishing_account.c.id == account_id,
                publishing_account.c.token_version == version,
            )
            .values(
                token_version=publishing_account.c.token_version + 1,
                token_expires_at=expires,
                updated_at=now,
            )
            .returning(publishing_account.c.token_version)
        ).scalar_one_or_none()
        if won is None:
            return False
        credentials.store(
            conn,
            vault,
            credentials.account_credential_name(account_id),
            json.dumps(
                {
                    "access_token": record.access_token,
                    "refresh_token": record.refresh_token,
                },
                separators=(",", ":"),
            ),
            actor=audit.Actor("system", "tiktok"),
        )
    return True


def ensure_access(
    engine: Engine,
    vault: Vault | None,
    account_id: str,
    http: httpx.Client,
    *,
    now: datetime | None = None,
    force: bool = False,
    app: tuple[str, str] | None = None,
) -> Access | None:
    """Native access is disabled; reject before vault or network access."""
    reject_native()
    if vault is None:
        return None
    now = now or datetime.now(UTC)
    with engine.connect() as conn:
        account = _account(conn, account_id)
        record = _read(conn, vault, account_id)
        if record is None or account.remote_id is None:
            return None
        expired = (
            account.token_expires_at is not None
            and account.token_expires_at <= now + REFRESH_MARGIN
        )
        if not force and not expired:
            return Access(record.access_token)
        if app is None:
            app = _app(conn, vault)
        if record.refresh_token is None:
            return Access(record.access_token)
        version = int(account.token_version)
    app_id, app_secret = app
    lock = REFRESH_LOCK.format(account_id)
    with engine.connect() as lock_conn:
        lock_conn.execute(text("SELECT pg_advisory_lock(hashtextextended(:k, 0))"), {"k": lock})
        lock_conn.commit()
        try:
            with engine.connect() as conn:
                fresh = _account(conn, account_id)
                current = _read(conn, vault, account_id)
                if current is None:
                    return None
                if (
                    not force
                    and int(fresh.token_version) != version
                    and fresh.token_expires_at is not None
                    and fresh.token_expires_at > now + REFRESH_MARGIN
                ):
                    return Access(current.access_token)
                if current.refresh_token is None:
                    return Access(current.access_token)
                try:
                    renewed = tiktok.refresh_access(
                        http,
                        app_id=app_id,
                        app_secret=app_secret,
                        refresh_token=current.refresh_token,
                    )
                except UploadError as exc:
                    if exc.rejects_credential:
                        with engine.begin() as mark:
                            row = _account(mark, account_id)
                            _reject(
                                mark,
                                account_id,
                                row.label,
                                actor=audit.Actor("system", "tiktok"),
                                now=now,
                            )
                    raise
                if _store_refreshed(
                    engine,
                    vault,
                    account_id,
                    renewed,
                    current,
                    int(fresh.token_version),
                    now=now,
                ):
                    return Access(renewed.access_token)
            # Another process won the swap: read its answer.
            with engine.connect() as conn:
                winner = _read(conn, vault, account_id)
            return Access(winner.access_token) if winner is not None else None
        finally:
            lock_conn.execute(
                text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), {"k": lock}
            )
            lock_conn.commit()


def permissions_of(settings: VideoSettings, scopes: tuple[str, ...] = ()) -> dict[str, Any]:
    """The account capabilities the platform reported. Public and draft are independent."""
    return {
        "public": bool(settings.public_allowed),
        "draft": bool(settings.draft_allowed),
        "max_video_post_duration_sec": settings.max_video_post_duration_sec,
        "comment_disabled": bool(settings.comment_disabled),
        "duet_disabled": bool(settings.duet_disabled),
        "stitch_disabled": bool(settings.stitch_disabled),
        "scopes": list(scopes),
    }


def check_account(
    engine: Engine,
    vault: Vault | None,
    account_id: str,
    http: httpx.Client,
    *,
    actor: audit.Actor,
    now: datetime | None = None,
) -> Checked:
    """Native check is disabled; reject before vault or network access."""
    reject_native()
    from ve_orchestrator import publishing_accounts

    now = now or datetime.now(UTC)
    with engine.connect() as conn:
        row = _account(conn, account_id)
        label = row.label
        was_broken = (
            credentials.account_credential_name(account_id) in credentials.rejected(conn)
            or row.remote_id is None
            or (row.token_expires_at is not None and row.token_expires_at <= now)
        )
        app_id, app_secret = _app(conn, vault)
    access = ensure_access(engine, vault, account_id, http, now=now, app=(app_id, app_secret))
    if access is None:
        raise ConflictError("Connect this account first", code="account.not_connected")
    try:
        try:
            info = tiktok.token_info(
                http, app_id=app_id, app_secret=app_secret, access_token=access.token
            )
        except UploadError as first:
            if not first.rejects_credential:
                raise
            refreshed = ensure_access(
                engine,
                vault,
                account_id,
                http,
                now=now,
                force=True,
                app=(app_id, app_secret),
            )
            if refreshed is None:
                raise
            access = refreshed
            info = tiktok.token_info(
                http, app_id=app_id, app_secret=app_secret, access_token=access.token
            )
        with engine.connect() as conn:
            current = _account(conn, account_id)
        open_id = info.open_id or current.remote_id
        if not open_id:
            raise ConflictError(
                "TikTok did not return the account's open_id", code="account.none_found"
            )
        adapter = tiktok.TikTokAdapter(http)
        try:
            settings = adapter.settings(access, open_id)
        except UploadError as first:
            if not first.rejects_credential:
                raise
            refreshed = ensure_access(
                engine,
                vault,
                account_id,
                http,
                now=now,
                force=True,
                app=(app_id, app_secret),
            )
            if refreshed is None:
                raise
            access = refreshed
            settings = adapter.settings(access, open_id)
    except UploadError as exc:
        if exc.rejects_credential:
            with engine.begin() as conn:
                _reject(conn, account_id, label, actor=actor, now=now)
        raise ConflictError("The platform did not accept the check", code=exc.code) from None
    with engine.begin() as conn:
        _account(conn, account_id)
        found = publishing_accounts.select_remote(
            conn,
            account_id,
            [publishing_accounts.Choice(remote_id=open_id, handle=open_id)],
            wanted=open_id,
            actor=actor,
        )
        permissions = permissions_of(settings, info.scope)
        conn.execute(
            update(publishing_account)
            .where(publishing_account.c.id == account_id)
            .values(permissions=permissions, updated_at=now)
        )
        credentials.clear_rejected(
            conn, credentials.account_credential_name(account_id), actor=actor
        )
        if was_broken:
            notifications.enqueue_account_recovered(
                conn, account_id=account_id, label=found.label, now=now
            )
    return Checked(
        account_id=account_id,
        remote_id=open_id,
        handle=found.handle,
        permissions=permissions,
        settings=settings,
        info=info,
    )


def disconnect(
    engine: Engine,
    vault: Vault | None,
    account_id: str,
    http: httpx.Client | None,
    *,
    actor: audit.Actor,
) -> None:
    """Native disconnect is disabled; reject before vault or network access."""
    reject_native()
    token = None
    app: tuple[str, str] | None = None
    with engine.connect() as conn:
        _account(conn, account_id)
        record = _read(conn, vault, account_id) if vault is not None else None
        token = record.access_token if record is not None else None
        try:
            if vault is not None:
                app_id = credentials.read(conn, vault, tiktok.APP_ID)
                app_secret = credentials.read(conn, vault, tiktok.APP_SECRET)
                if app_id and app_secret:
                    app = (app_id, app_secret)
        except (VaultOpenError, VaultUnavailableError):
            app = None
    if http is not None and token is not None and app is not None:
        tiktok.revoke_access(http, app_id=app[0], app_secret=app[1], access_token=token)
    with engine.begin() as conn:
        _account(conn, account_id)
        if token is not None:
            credentials.clear(conn, credentials.account_credential_name(account_id), actor=actor)
        conn.execute(
            update(publishing_account)
            .where(publishing_account.c.id == account_id)
            .values(
                remote_id=None,
                handle=None,
                verified_at=None,
                token_expires_at=None,
                permissions={},
                token_version=publishing_account.c.token_version + 1,
                updated_at=datetime.now(UTC),
            )
        )
        audit.record(
            conn,
            actor=actor,
            action="account.disconnected",
            entity_type="publishing_account",
            entity_id=account_id,
        )
