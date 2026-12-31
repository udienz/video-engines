"""Server-authoritative authentication state for this deployment (E-AUTH, RCV-01).

The enabled methods are derived here, never trusted from the dashboard. A missing
``auth.password_enabled`` row means "off": an OIDC deployment keeps its behaviour and an
unconfigured install fails closed until the host-side bootstrap runs.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, delete, func, select
from sqlalchemy.dialects.postgresql import insert

from ve_api.config import ApiSettings
from ve_persistence import audit
from ve_persistence.schema import app_setting, app_user, owner_session

log = logging.getLogger(__name__)

PASSWORD_SETTING_KEY = "auth.password_enabled"  # noqa: S105 - setting key, not a secret
BOOTSTRAP_SETTING_KEY = "auth.bootstrap_completed"
RECENT_AUTH_SECONDS = 300

AUTH_METHODS = ("password", "oidc")
AUTH_MODES = ("password", "oidc", "password_oidc", "unconfigured")


def stored_password_enabled(conn: Connection) -> bool | None:
    value = conn.execute(
        select(app_setting.c.value).where(app_setting.c.key == PASSWORD_SETTING_KEY)
    ).scalar_one_or_none()
    return value if isinstance(value, bool) else None


def password_enabled(conn: Connection, settings: ApiSettings) -> bool:
    """The explicit stored flag; off until set. Never inferred from OIDC absence."""
    del settings
    return bool(stored_password_enabled(conn))


def bootstrap_completed(conn: Connection) -> bool:
    value = conn.execute(
        select(app_setting.c.value).where(app_setting.c.key == BOOTSTRAP_SETTING_KEY)
    ).scalar_one_or_none()
    return value is True


def oidc_enabled(settings: ApiSettings) -> bool:
    return settings.oidc_configured


def auth_mode(conn: Connection, settings: ApiSettings) -> str:
    oidc = oidc_enabled(settings)
    password = password_enabled(conn, settings)
    if oidc and password:
        return "password_oidc"
    if oidc:
        return "oidc"
    if password:
        return "password"
    return "unconfigured"


def enabled_methods(conn: Connection, settings: ApiSettings) -> list[str]:
    methods: list[str] = []
    if password_enabled(conn, settings):
        methods.append("password")
    if oidc_enabled(settings):
        methods.append("oidc")
    return methods


def write_setting(conn: Connection, key: str, value: Any, *, updated_by: str) -> None:
    conn.execute(
        insert(app_setting)
        .values(key=key, value=value, updated_by=updated_by)
        .on_conflict_do_update(
            index_elements=["key"],
            set_={"value": value, "updated_by": updated_by, "updated_at": func.now()},
        )
    )


def set_password_enabled(
    conn: Connection, enabled: bool, *, actor: audit.Actor, audit_event: bool = True
) -> None:
    before = stored_password_enabled(conn)
    write_setting(conn, PASSWORD_SETTING_KEY, enabled, updated_by=actor.id)
    if audit_event and before != enabled:
        audit.record(
            conn,
            actor=actor,
            action="auth.password_method_changed",
            entity_type="auth_config",
            entity_id="password_method",
            before={"password_enabled": bool(before)},
            after={"password_enabled": enabled},
        )


def ensure_configured_owner(engine: Engine, settings: ApiSettings) -> None:
    """Provision the configured OIDC owner if it has no user row yet (existing deployments).

    Idempotent and non-destructive: an existing row (including its role, status and preferences)
    is left untouched. A deployment without OIDC configuration does nothing here.
    """
    subject = settings.owner_subject
    if not oidc_enabled(settings) or not subject or not settings.oidc_issuer:
        return
    with engine.begin() as conn:
        existing = conn.execute(
            select(app_user.c.subject, app_user.c.issuer).where(app_user.c.subject == subject)
        ).one_or_none()
        if existing is not None:
            return
        conn.execute(
            insert(app_user)
            .values(
                subject=subject,
                kind="oidc",
                issuer=settings.oidc_issuer,
                login=None,
                display_name=settings.owner_display_name,
                role="owner",
                status="active",
                created_by="system:oidc-migration",
            )
            .on_conflict_do_nothing(index_elements=["subject"])
        )
        audit.record(
            conn,
            actor=audit.Actor("system", "oidc-migration"),
            action="auth.owner_provisioned",
            entity_type="user",
            entity_id=subject,
            after={"role": "owner", "status": "active", "issuer": settings.oidc_issuer},
        )


def workflow_owner(conn: Connection, settings: Any) -> str | None:
    """Who owns the workflows this deployment publishes: the configured OIDC owner, otherwise the
    first active local owner. None until one of them exists."""
    configured = getattr(settings, "owner_subject", None)
    if configured:
        return str(configured)
    subject: str | None = conn.execute(
        select(app_user.c.subject)
        .where(
            app_user.c.kind == "local", app_user.c.role == "owner", app_user.c.status == "active"
        )
        .order_by(app_user.c.created_at, app_user.c.subject)
        .limit(1)
    ).scalar_one_or_none()
    return subject


def lookup_user(conn: Connection, subject: str) -> Any:
    return conn.execute(select(app_user).where(app_user.c.subject == subject)).mappings().first()


def revoke_sessions(
    conn: Connection, subject: str, *, method: str | None = None, keep_token: str | None = None
) -> int:
    """Delete sessions for a subject, optionally only one method, optionally keeping one token."""
    condition = owner_session.c.subject == subject
    if method is not None:
        condition = condition & (owner_session.c.method == method)
    if keep_token is not None:
        import hashlib

        condition = condition & (
            owner_session.c.token_sha256 != hashlib.sha256(keep_token.encode()).hexdigest()
        )
    result = conn.execute(delete(owner_session).where(condition))
    return int(result.rowcount or 0)


def revoke_sessions_by_method(
    conn: Connection, method: str, *, keep_token: str | None = None
) -> int:
    condition = owner_session.c.method == method
    if keep_token is not None:
        import hashlib

        condition = condition & (
            owner_session.c.token_sha256 != hashlib.sha256(keep_token.encode()).hexdigest()
        )
    result = conn.execute(delete(owner_session).where(condition))
    return int(result.rowcount or 0)


def is_recent_auth(auth_at: datetime | None) -> bool:
    if auth_at is None:
        return False
    return datetime.now(UTC) - auth_at <= timedelta(seconds=RECENT_AUTH_SECONDS)
