"""Host-side bootstrap and offline recovery for local owner access (E-AUTH-02).

Run this from the host that owns the deployment, never from a public endpoint:

    python -m ve_api.bootstrap init              # one-time owner bootstrap
    python -m ve_api.bootstrap recover           # reset local access after a lockout

The passphrase is read from an interactive prompt or a protected secret file (``--secret-file``),
never from command-line arguments, logs or Git. Both commands are atomic and serialised by an
advisory lock; ``init`` refuses to run once any local account exists.
"""

from __future__ import annotations

import argparse
import getpass
import os
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Connection, Engine, func, select, text, update

from ve_api import auth_state, seed
from ve_api.config import ApiSettings
from ve_api.passwords import hash_password, validate_password
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_persistence.schema import app_user, owner_session
from ve_shared.config import DatabaseSettings, load_settings

BOOTSTRAP_LOCK = 0x45415550


class BootstrapError(RuntimeError):
    pass


def _lock(conn: Connection) -> None:
    conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": BOOTSTRAP_LOCK})


def _local_users(conn: Connection) -> int:
    return int(
        conn.execute(
            select(func.count()).select_from(app_user).where(app_user.c.kind == "local")
        ).scalar_one()
    )


def bootstrap_owner(engine: Engine, *, login: str, display_name: str, password: str) -> str:
    login = login.strip().lower()
    if not 1 <= len(login) <= 64:
        raise BootstrapError("The login must be 1-64 characters")
    validate_password(password, login=login, display_name=display_name)
    subject = f"local:{login}"
    now = datetime.now(UTC)
    with engine.begin() as conn:
        _lock(conn)
        if auth_state.bootstrap_completed(conn) or _local_users(conn) > 0:
            raise BootstrapError(
                "Local access is already initialised; use 'recover' to reset a locked-out owner"
            )
        conn.execute(
            app_user.insert().values(
                subject=subject,
                kind="local",
                issuer=None,
                login=login,
                display_name=display_name,
                role="owner",
                status="active",
                password_hash=hash_password(password),
                password_updated_at=now,
                created_by="system:bootstrap",
            )
        )
        auth_state.write_setting(
            conn, auth_state.PASSWORD_SETTING_KEY, True, updated_by="system:bootstrap"
        )
        auth_state.write_setting(
            conn, auth_state.BOOTSTRAP_SETTING_KEY, True, updated_by="system:bootstrap"
        )
        audit.record(
            conn,
            actor=audit.Actor("system", "bootstrap"),
            action="auth.bootstrap_completed",
            entity_type="user",
            entity_id=subject,
            after={"role": "owner", "login": login},
        )
    return subject


def recover_owner(engine: Engine, *, login: str, display_name: str | None, password: str) -> str:
    login = login.strip().lower()
    if not 1 <= len(login) <= 64:
        raise BootstrapError("The login must be 1-64 characters")
    validate_password(password, login=login, display_name=display_name or login)
    subject = f"local:{login}"
    now = datetime.now(UTC)
    with engine.begin() as conn:
        _lock(conn)
        row = (
            conn.execute(
                select(app_user).where(app_user.c.login == login, app_user.c.kind == "local")
            )
            .mappings()
            .first()
        )
        if row is None:
            conn.execute(
                app_user.insert().values(
                    subject=subject,
                    kind="local",
                    issuer=None,
                    login=login,
                    display_name=display_name or login,
                    role="owner",
                    status="active",
                    password_hash=hash_password(password),
                    password_updated_at=now,
                    created_by="system:recovery",
                )
            )
        else:
            conn.execute(
                update(app_user)
                .where(app_user.c.subject == subject)
                .values(
                    role="owner",
                    status="active",
                    password_hash=hash_password(password),
                    password_updated_at=now,
                    updated_at=now,
                )
            )
        auth_state.write_setting(
            conn, auth_state.PASSWORD_SETTING_KEY, True, updated_by="system:recovery"
        )
        auth_state.write_setting(
            conn, auth_state.BOOTSTRAP_SETTING_KEY, True, updated_by="system:recovery"
        )
        conn.execute(owner_session.delete().where(owner_session.c.method == "password"))
        audit.record(
            conn,
            actor=audit.Actor("system", "recovery"),
            action="auth.owner_recovered",
            entity_type="user",
            entity_id=subject,
            after={"role": "owner", "login": login},
        )
    return subject


def _read_secret(secret_file: str | None) -> str:
    if secret_file:
        path = Path(secret_file)
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise BootstrapError("The secret file must not be readable by group or others (0600)")
        return path.read_text(encoding="utf-8").rstrip("\r\n")
    first = getpass.getpass("Passphrase: ")
    second = getpass.getpass("Repeat passphrase: ")
    if first != second:
        raise BootstrapError("The passphrases do not match")
    return first


def _seed(engine: Engine) -> None:
    """Publish the workflows this owner now owns; the next API start does it if this fails."""
    try:
        settings = load_settings(ApiSettings)
        if settings.seed_defaults:
            seed.run(engine, settings)
    except Exception as exc:
        print(f"defaults not added yet, restart the API to add them: {exc}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_api.bootstrap")
    parser.add_argument("command", choices=("init", "recover"))
    parser.add_argument("--login", default="owner")
    parser.add_argument("--display-name", default=None)
    parser.add_argument("--secret-file", default=None)
    args = parser.parse_args(argv)
    try:
        settings = load_settings(DatabaseSettings)
    except Exception as exc:  # configuration error is already descriptive
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    engine = make_engine(settings.database_url.get_secret_value())
    password = _read_secret(args.secret_file)
    display_name = args.display_name or ("Owner" if args.login == "owner" else args.login)
    try:
        if args.command == "init":
            subject = bootstrap_owner(
                engine, login=args.login, display_name=display_name, password=password
            )
            print(f"Bootstrap complete for {subject}")
        else:
            subject = recover_owner(
                engine, login=args.login, display_name=display_name, password=password
            )
            print(f"Local owner access recovered for {subject}")
        _seed(engine)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        os.environ.pop("VE_DATABASE_URL", None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
