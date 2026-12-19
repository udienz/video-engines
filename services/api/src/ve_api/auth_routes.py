"""Authentication method settings for this deployment (E-AUTH, RCV-01).

The server owns the state and the contract: which methods are enabled, the password policy
bounds and the warning a last-method change would create. The dashboard only renders what this
endpoint reports.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import func, select

from ve_api import auth_state
from ve_api.config import ApiSettings
from ve_api.owner_auth import OwnerOnly
from ve_api.passwords import PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_persistence import audit
from ve_persistence.schema import app_user

router = APIRouter(prefix="/v1/owner/auth", tags=["owner-auth"])


class AuthState(BaseModel):
    mode: str
    password_enabled: bool
    oidc_enabled: bool
    oidc_issuer: str | None
    bootstrap_completed: bool
    password_min_length: int
    password_max_length: int
    password_user_count: int
    recent_auth_seconds: int
    options: list[str]
    defaults: dict[str, bool]


class PasswordMethodChange(BaseModel):
    enabled: bool


def _settings(request: Request) -> ApiSettings:
    settings: ApiSettings = request.app.state.settings
    return settings


def _state(request: Request) -> AuthState:
    settings = _settings(request)
    with request.app.state.engine.connect() as conn:
        mode = auth_state.auth_mode(conn, settings)
        enabled = auth_state.password_enabled(conn, settings)
        bootstrap = auth_state.bootstrap_completed(conn)
        password_users = int(
            conn.execute(
                select(func.count())
                .select_from(app_user)
                .where(
                    app_user.c.kind == "local",
                    app_user.c.status == "active",
                    app_user.c.password_hash.is_not(None),
                )
            ).scalar_one()
        )
    return AuthState(
        mode=mode,
        password_enabled=enabled,
        oidc_enabled=settings.oidc_configured,
        oidc_issuer=settings.oidc_issuer,
        bootstrap_completed=bootstrap,
        password_min_length=PASSWORD_MIN_LENGTH,
        password_max_length=PASSWORD_MAX_LENGTH,
        password_user_count=password_users,
        recent_auth_seconds=auth_state.RECENT_AUTH_SECONDS,
        options=["password", "oidc"],
        defaults={"password": False, "oidc": settings.oidc_configured},
    )


@router.get("", response_model=AuthState)
def read_auth(request: Request, who: OwnerOnly) -> AuthState:
    del who
    return _state(request)


@router.post("/password", response_model=AuthState)
def change_password_method(
    request: Request, body: PasswordMethodChange, who: OwnerOnly
) -> AuthState:
    settings = _settings(request)
    with request.app.state.engine.begin() as conn:
        if body.enabled:
            users = int(
                conn.execute(
                    select(func.count())
                    .select_from(app_user)
                    .where(
                        app_user.c.kind == "local",
                        app_user.c.status == "active",
                        app_user.c.password_hash.is_not(None),
                    )
                ).scalar_one()
            )
            if users == 0:
                raise ConflictError(
                    "No local account has a password yet; run the host bootstrap or recovery first",
                    code="auth.no_password_user",
                )
            auth_state.set_password_enabled(conn, True, actor=who.actor)
        else:
            # Turning off the last usable method would lock everyone out.
            if not settings.oidc_configured:
                raise ConflictError(
                    "OIDC is not configured; password is the last usable method",
                    code="auth.last_method",
                )
            # Only a recent, genuine OIDC login may disable the password method.
            who.require_role("owner").require_recent_auth()
            if who.method != "oidc":
                raise UnprocessableError(
                    "Sign in through OIDC again before disabling the password method",
                    code="auth.recent_oidc_required",
                )
            auth_state.set_password_enabled(conn, False, actor=who.actor)
            # Every password session ends at once; a bypassed UI still cannot use the method.
            revoked = auth_state.revoke_sessions_by_method(
                conn, "password", keep_token=request.cookies.get("ve_owner_session")
            )
            audit.record(
                conn,
                actor=who.actor,
                action="auth.password_sessions_revoked",
                entity_type="auth_config",
                entity_id="password_method",
                after={"revoked": revoked},
            )
    return _state(request)


@router.get("/password-policy")
def password_policy() -> dict[str, int]:
    """The visible policy, so the dashboard validates before the server has to."""
    return {"min_length": PASSWORD_MIN_LENGTH, "max_length": PASSWORD_MAX_LENGTH}
