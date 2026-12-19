"""Owner-managed users and per-deployment membership (E-AUTH).

Only an Owner may read or change this registry. Every route validates roles and the last-owner
guard server-side, inside an advisory lock so two concurrent changes cannot both pass the guard.
Passwords are hashed with Argon2id and never returned.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError

from ve_api import auth_state
from ve_api.config import ApiSettings
from ve_api.owner_auth import OwnerOnly
from ve_api.passwords import hash_password, validate_password
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_persistence import audit
from ve_persistence.schema import AUTH_ROLES, app_invitation, app_user, owner_session

router = APIRouter(prefix="/v1/owner/users", tags=["owner-users"])

Role = Literal["owner", "operator", "viewer", "test"]
Kind = Literal["oidc", "local"]
Status = Literal["active", "disabled", "archived"]

OWNER_GUARD_LOCK = 0x45415554  # "EAUT"
INVITATION_DAYS = 7


class UserOut(BaseModel):
    subject: str
    kind: str
    issuer: str | None
    login: str | None
    display_name: str
    role: str
    status: str
    has_password: bool
    last_login_at: datetime | None
    expires_at: datetime | None
    created_at: datetime


class InvitationOut(BaseModel):
    id: UUID
    issuer: str
    email: str
    role: str
    display_name: str | None
    created_by: str
    created_at: datetime
    expires_at: datetime


class UserCreate(BaseModel):
    kind: Kind
    role: Role = "viewer"
    display_name: str | None = Field(default=None, max_length=64)
    subject: str | None = Field(default=None, max_length=255)
    login: str | None = Field(default=None, max_length=64)
    password: str | None = Field(default=None, max_length=1024)
    expires_at: datetime | None = None


class InvitationCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    role: Role = "viewer"
    display_name: str | None = Field(default=None, max_length=64)


class UserChange(BaseModel):
    role: Role | None = None
    status: Status | None = None
    display_name: str | None = Field(default=None, max_length=64)
    expires_at: datetime | None = None


class PasswordReset(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class TransferOwner(BaseModel):
    subject: str = Field(min_length=1, max_length=255)


def _settings(request: Request) -> ApiSettings:
    settings: ApiSettings = request.app.state.settings
    return settings


def _user_out(row: Any) -> UserOut:
    return UserOut(
        subject=row["subject"],
        kind=row["kind"],
        issuer=row["issuer"],
        login=row["login"],
        display_name=row["display_name"],
        role=row["role"],
        status=row["status"],
        has_password=bool(row["password_hash"]),
        last_login_at=row["last_login_at"],
        expires_at=row["expires_at"],
        created_at=row["created_at"],
    )


def _validate_role(role: str, settings: ApiSettings, expires_at: datetime | None) -> None:
    if role not in AUTH_ROLES:
        raise UnprocessableError("Unknown role", code="user.role_invalid")
    if role == "test":
        if settings.production or settings.environment != "preprod":
            raise UnprocessableError(
                "Test memberships exist only on PREPROD", code="user.test_not_allowed"
            )
        if expires_at is None:
            raise UnprocessableError("A test membership must expire", code="user.test_needs_expiry")


def _advisory_lock(conn: Any) -> None:
    conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": OWNER_GUARD_LOCK})


def _active_owners(conn: Any, excluding: str | None = None) -> int:
    condition = (app_user.c.role == "owner") & (app_user.c.status == "active")
    if excluding is not None:
        condition = condition & (app_user.c.subject != excluding)
    return int(
        conn.execute(select(func.count()).select_from(app_user).where(condition)).scalar_one()
    )


def _get_user(conn: Any, subject: str) -> Any:
    row = conn.execute(select(app_user).where(app_user.c.subject == subject)).mappings().first()
    if row is None:
        raise NotFoundError("User not found", code="user.not_found")
    return row


def _email(value: str | None) -> str:
    email = (value or "").strip().lower()
    if "@" not in email or len(email) > 255:
        raise UnprocessableError("A valid email is required", code="user.email_invalid")
    return email


@router.get("", response_model=list[UserOut])
def list_users(request: Request, who: OwnerOnly) -> list[UserOut]:
    del who
    with request.app.state.engine.connect() as conn:
        rows = conn.execute(select(app_user).order_by(app_user.c.created_at)).mappings().all()
    return [_user_out(row) for row in rows]


@router.get("/invitations", response_model=list[InvitationOut])
def list_invitations(request: Request, who: OwnerOnly) -> list[InvitationOut]:
    del who
    now = datetime.now(UTC)
    with request.app.state.engine.connect() as conn:
        rows = (
            conn.execute(
                select(app_invitation)
                .where(
                    app_invitation.c.redeemed_at.is_(None),
                    app_invitation.c.expires_at > now,
                )
                .order_by(app_invitation.c.created_at)
            )
            .mappings()
            .all()
        )
    return [InvitationOut(**{k: row[k] for k in InvitationOut.model_fields}) for row in rows]


@router.post("/invitations", status_code=201, response_model=InvitationOut)
def create_invitation(request: Request, body: InvitationCreate, who: OwnerOnly) -> InvitationOut:
    settings = _settings(request)
    if not settings.oidc_configured or settings.oidc_issuer is None:
        raise UnprocessableError(
            "OIDC is not configured on this host", code="user.oidc_not_configured"
        )
    now = datetime.now(UTC)
    _validate_role(body.role, settings, now + timedelta(days=INVITATION_DAYS))
    email = _email(body.email)
    expires_at = now + timedelta(days=INVITATION_DAYS)
    with request.app.state.engine.begin() as conn:
        try:
            row = (
                conn.execute(
                    app_invitation.insert()
                    .values(
                        issuer=settings.oidc_issuer,
                        email=email,
                        role=body.role,
                        display_name=body.display_name,
                        created_by=who.subject,
                        expires_at=expires_at,
                    )
                    .returning(app_invitation)
                )
                .mappings()
                .one()
            )
        except IntegrityError:
            raise ConflictError(
                "An invitation for that email is already pending", code="invitation.pending"
            ) from None
        audit.record(
            conn,
            actor=who.actor,
            action="invitation.created",
            entity_type="invitation",
            entity_id=row["id"],
            after={"email": email, "role": body.role, "issuer": settings.oidc_issuer},
        )
    return InvitationOut(**{k: row[k] for k in InvitationOut.model_fields})


@router.post("", status_code=201, response_model=UserOut)
def create_user(request: Request, body: UserCreate, who: OwnerOnly) -> UserOut:
    settings = _settings(request)
    _validate_role(body.role, settings, body.expires_at)
    now = datetime.now(UTC)
    if body.kind == "oidc":
        if not settings.oidc_configured:
            raise UnprocessableError(
                "OIDC is not configured on this host", code="user.oidc_not_configured"
            )
        issuer = settings.oidc_issuer
        if issuer is None:
            raise UnprocessableError(
                "OIDC is not configured on this host", code="user.oidc_not_configured"
            )
        subject = (body.subject or "").strip()
        if not subject:
            raise UnprocessableError(
                "An existing OIDC identity needs its subject; invite new users instead",
                code="user.subject_required",
            )
        display_name = body.display_name or subject[:64]
        with request.app.state.engine.begin() as conn:
            try:
                conn.execute(
                    app_user.insert().values(
                        subject=subject,
                        kind="oidc",
                        issuer=issuer,
                        login=None,
                        display_name=display_name,
                        role=body.role,
                        status="active",
                        expires_at=body.expires_at,
                        created_by=who.subject,
                    )
                )
            except IntegrityError:
                raise ConflictError("That identity already exists", code="user.exists") from None
            audit.record(
                conn,
                actor=who.actor,
                action="user.created",
                entity_type="user",
                entity_id=subject,
                after={"kind": "oidc", "role": body.role, "issuer": issuer},
            )
            row = _get_user(conn, subject)
        return _user_out(row)
    # A local password account is available only while the password method is enabled.
    with request.app.state.engine.connect() as conn:
        if not auth_state.password_enabled(conn, settings):
            raise UnprocessableError(
                "Password sign-in is not enabled on this host",
                code="auth.password_disabled",
            )
    login = (body.login or "").strip().lower()
    if not login.isalnum() and not all(c.isalnum() or c in "._-" for c in login):
        raise UnprocessableError("The login has invalid characters", code="user.login_invalid")
    if not 1 <= len(login) <= 64:
        raise UnprocessableError("The login must be 1-64 characters", code="user.login_invalid")
    if not body.password:
        raise UnprocessableError("A password is required", code="user.password_required")
    display_name = body.display_name or login
    validate_password(body.password, login=login, display_name=display_name)
    subject = f"local:{login}"
    with request.app.state.engine.begin() as conn:
        _advisory_lock(conn)
        try:
            conn.execute(
                app_user.insert().values(
                    subject=subject,
                    kind="local",
                    issuer=None,
                    login=login,
                    display_name=display_name,
                    role=body.role,
                    status="active",
                    password_hash=hash_password(body.password),
                    password_updated_at=now,
                    expires_at=body.expires_at,
                    created_by=who.subject,
                )
            )
        except IntegrityError:
            raise ConflictError("That login already exists", code="user.exists") from None
        audit.record(
            conn,
            actor=who.actor,
            action="user.created",
            entity_type="user",
            entity_id=subject,
            after={"kind": "local", "role": body.role, "login": login},
        )
        row = _get_user(conn, subject)
    return _user_out(row)


@router.patch("/{subject}", response_model=UserOut)
def change_user(request: Request, subject: str, body: UserChange, who: OwnerOnly) -> UserOut:
    settings = _settings(request)
    with request.app.state.engine.begin() as conn:
        _advisory_lock(conn)
        row = _get_user(conn, subject)
        new_role = body.role if body.role is not None else row["role"]
        new_status = body.status if body.status is not None else row["status"]
        new_expires = body.expires_at if body.expires_at is not None else row["expires_at"]
        _validate_role(new_role, settings, new_expires)
        demoting = row["role"] == "owner" and (new_role != "owner" or new_status != "active")
        if demoting and _active_owners(conn, excluding=subject) == 0:
            raise ConflictError("At least one active owner must remain", code="user.last_owner")
        conn.execute(
            update(app_user)
            .where(app_user.c.subject == subject)
            .values(
                role=new_role,
                status=new_status,
                display_name=body.display_name or row["display_name"],
                expires_at=new_expires,
                updated_at=datetime.now(UTC),
            )
        )
        revoke = new_status != "active" or new_role != row["role"]
        if revoke:
            conn.execute(owner_session.delete().where(owner_session.c.subject == subject))
        audit.record(
            conn,
            actor=who.actor,
            action="user.changed",
            entity_type="user",
            entity_id=subject,
            before={"role": row["role"], "status": row["status"]},
            after={"role": new_role, "status": new_status},
        )
        updated = _get_user(conn, subject)
    return _user_out(updated)


@router.post("/{subject}/reset-password", status_code=204)
def reset_password(request: Request, subject: str, body: PasswordReset, who: OwnerOnly) -> None:
    with request.app.state.engine.begin() as conn:
        row = _get_user(conn, subject)
        if row["kind"] != "local":
            raise UnprocessableError("Only a local account has a password", code="user.not_local")
        validate_password(body.password, login=row["login"] or "", display_name=row["display_name"])
        now = datetime.now(UTC)
        conn.execute(
            update(app_user)
            .where(app_user.c.subject == subject)
            .values(
                password_hash=hash_password(body.password),
                password_updated_at=now,
                updated_at=now,
            )
        )
        auth_state.revoke_sessions(conn, subject)
        audit.record(
            conn,
            actor=who.actor,
            action="user.password_reset",
            entity_type="user",
            entity_id=subject,
        )


@router.post("/{subject}/sessions/revoke", status_code=204)
def revoke_user_sessions(request: Request, subject: str, who: OwnerOnly) -> None:
    with request.app.state.engine.begin() as conn:
        _get_user(conn, subject)
        count = auth_state.revoke_sessions(conn, subject)
        audit.record(
            conn,
            actor=who.actor,
            action="user.sessions_revoked",
            entity_type="user",
            entity_id=subject,
            after={"revoked": count},
        )


@router.delete("/invitations/{invitation_id}", status_code=204)
def delete_invitation(request: Request, invitation_id: UUID, who: OwnerOnly) -> None:
    with request.app.state.engine.begin() as conn:
        result = conn.execute(
            app_invitation.delete().where(
                app_invitation.c.id == invitation_id,
                app_invitation.c.redeemed_at.is_(None),
            )
        )
        if not result.rowcount:
            raise NotFoundError("Invitation not found", code="invitation.not_found")
        audit.record(
            conn,
            actor=who.actor,
            action="invitation.revoked",
            entity_type="invitation",
            entity_id=invitation_id,
        )


@router.post("/transfer-owner", status_code=204)
def transfer_owner(request: Request, body: TransferOwner, who: OwnerOnly) -> None:
    who.require_recent_auth()
    if body.subject == who.subject:
        raise UnprocessableError("Choose another account", code="user.transfer_to_self")
    with request.app.state.engine.begin() as conn:
        _advisory_lock(conn)
        target = _get_user(conn, body.subject)
        if target["status"] != "active" or target["last_login_at"] is None:
            raise ConflictError(
                "The new owner must sign in successfully before taking ownership",
                code="user.transfer_target_unproven",
            )
        conn.execute(
            update(app_user)
            .where(app_user.c.subject == body.subject)
            .values(role="owner", updated_at=datetime.now(UTC))
        )
        conn.execute(
            update(app_user)
            .where(app_user.c.subject == who.subject)
            .values(role="operator", updated_at=datetime.now(UTC))
        )
        audit.record(
            conn,
            actor=who.actor,
            action="user.ownership_transferred",
            entity_type="user",
            entity_id=body.subject,
            after={"from": who.subject, "to": body.subject},
        )
