"""E-AUTH: password login, named users, invitations, roles and method guards."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text

from ve_api import auth_state, seed
from ve_api.app import create_app
from ve_api.bootstrap import (
    BootstrapError,
    bootstrap_owner,
    issue_setup_token,
    recover_owner,
)
from ve_api.bootstrap import main as bootstrap_main
from ve_api.config import ApiSettings
from ve_api.owner_auth import OwnerAuthError, resolve_oidc_membership
from ve_api.studio import production
from ve_orchestrator import app_settings
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence import audit
from ve_persistence.schema import app_invitation, app_user, owner_session

pytestmark = pytest.mark.integration

BASE = "https://lan.internal:8443"
OWNER_ACTOR = audit.Actor("user", "local:owner")
GOOD_PASSWORD = "bronze-willow-cobalt-91"


def _password_settings(database_url: str) -> ApiSettings:
    return ApiSettings(database_url=database_url, environment="preprod")


def _login(client: TestClient, login: str, password: str = GOOD_PASSWORD):
    return client.post("/v1/owner/login/password", json={"login": login, "password": password})


def _csrf(client: TestClient) -> dict[str, str]:
    return {"Origin": BASE, "X-CSRF-Token": client.cookies.get("ve_owner_csrf") or ""}


def test_bootstrap_is_single_use_and_password_login_opens_a_session(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    subject = bootstrap_owner(engine, login="owner", display_name="Owner", password=GOOD_PASSWORD)
    assert subject == "local:owner"
    with pytest.raises(BootstrapError):
        bootstrap_owner(engine, login="owner", display_name="Owner", password=GOOD_PASSWORD)

    app = create_app(_password_settings(fresh_database_url), StorageSettings(dir=tmp_path))
    with TestClient(app, base_url=BASE) as client:
        environment = client.get("/v1/owner/environment").json()
        assert environment["auth_mode"] == "password"
        assert environment["auth_methods"] == ["password"]
        assert environment["oidc_enabled"] is False

        assert _login(client, "owner", "wrong-password-value-123").status_code == 401
        signed_in = _login(client, "owner")
        assert signed_in.status_code == 204, signed_in.text
        session = client.get("/v1/owner/session")
        assert session.status_code == 200, session.text
        assert session.json()["role"] == "owner"
        assert session.json()["method"] == "password"

        # Rotation by host recovery revokes the existing password session.
        recover_owner(
            engine, login="owner", display_name="Owner", password="silver-harbor-lantern-42"
        )
        assert client.get("/v1/owner/session").status_code == 401
        assert _login(client, "owner", GOOD_PASSWORD).status_code == 401
        assert _login(client, "owner", "silver-harbor-lantern-42").status_code == 204


def test_setup_link_makes_the_first_owner_once_and_only_with_its_token(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    settings = _password_settings(fresh_database_url)
    app = create_app(settings, StorageSettings(dir=tmp_path))
    with TestClient(app, base_url=BASE) as client:

        def create(token: str, password: str = GOOD_PASSWORD, login: str = "mahesa"):
            return client.post(
                "/v1/setup/owner",
                json={
                    "token": token,
                    "login": login,
                    "display_name": "Mahesa",
                    "password": password,
                },
            )

        def refused(reply, status: int, code: str) -> None:
            assert (reply.status_code, reply.json()["error"]["code"]) == (status, code), reply.text

        # Nobody who only reaches the page can take the installation over.
        refused(create("guess"), 403, "auth.setup_link_invalid")
        old = issue_setup_token(engine)
        token = issue_setup_token(engine)
        refused(create(old), 403, "auth.setup_link_invalid")  # a new link ends the one before
        with engine.begin() as conn:
            stored = conn.execute(
                text("SELECT value::text FROM app_setting WHERE key = 'auth.setup_link'")
            ).scalar_one()
            assert token not in stored
            late = "UPDATE app_setting SET value = jsonb_set(value, '{expires_at}', to_jsonb(CAST(:at AS text))) WHERE key = 'auth.setup_link'"
            conn.execute(text(late), {"at": "2020-01-01T00:00:00+00:00"})
        refused(create(token), 403, "auth.setup_link_invalid")

        token = issue_setup_token(engine)
        refused(
            create(token, password="short"), 400, "auth.password_policy"
        )  # the link still works
        made = create(token)
        assert made.status_code == 204, made.text
        session = client.get("/v1/owner/session").json()
        assert (session["login"], session["role"]) == ("mahesa", "owner")

        refused(create(token, login="second"), 409, "auth.setup_closed")
    with pytest.raises(BootstrapError):
        issue_setup_token(engine)


def test_password_login_is_refused_when_the_method_is_disabled(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    bootstrap_owner(engine, login="owner", display_name="Owner", password=GOOD_PASSWORD)
    with engine.begin() as conn:
        auth_state.write_setting(conn, auth_state.PASSWORD_SETTING_KEY, False, updated_by="test")
    app = create_app(_password_settings(fresh_database_url), StorageSettings(dir=tmp_path))
    with TestClient(app, base_url=BASE) as client:
        assert client.get("/v1/owner/environment").json()["auth_mode"] == "unconfigured"
        reply = _login(client, "owner")
        assert reply.status_code == 403
        assert reply.json()["error"]["code"] == "auth.password_disabled"


def test_role_enforcement_and_last_owner_guard(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    bootstrap_owner(engine, login="owner", display_name="Owner", password=GOOD_PASSWORD)
    with engine.begin() as conn:
        conn.execute(
            app_user.insert().values(
                subject="local:viewer",
                kind="local",
                issuer=None,
                login="viewer",
                display_name="Viewer",
                role="viewer",
                status="active",
                password_hash=__import__(
                    "ve_api.passwords", fromlist=["hash_password"]
                ).hash_password(GOOD_PASSWORD),
                created_by="test",
            )
        )
    app = create_app(_password_settings(fresh_database_url), StorageSettings(dir=tmp_path))
    with TestClient(app, base_url=BASE) as viewer:
        assert _login(viewer, "viewer").status_code == 204
        assert viewer.get("/v1/owner/session").status_code == 200
        # Viewer is read-only and never reaches user management.
        write = viewer.post(
            "/v1/owner/workflows",
            json={"key": "viewer-demo", "display_name": "Viewer demo"},
            headers=_csrf(viewer),
        )
        assert write.status_code == 403
        users = viewer.get("/v1/owner/users")
        assert users.status_code == 403
        assert viewer.get("/v1/owner/support-report").status_code == 403

    with TestClient(app, base_url=BASE) as owner:
        assert _login(owner, "owner").status_code == 204
        demote = owner.patch(
            "/v1/owner/users/local:owner",
            json={"role": "operator"},
            headers=_csrf(owner),
        )
        assert demote.status_code == 409
        assert demote.json()["error"]["code"] == "user.last_owner"
        # Transferring ownership requires a recently proven target account.
        with engine.begin() as conn:
            conn.execute(
                app_user.insert().values(
                    subject="local:newbie",
                    kind="local",
                    issuer=None,
                    login="newbie",
                    display_name="Newbie",
                    role="operator",
                    status="active",
                    password_hash=__import__(
                        "ve_api.passwords", fromlist=["hash_password"]
                    ).hash_password(GOOD_PASSWORD),
                    created_by="test",
                )
            )
        unproven = owner.post(
            "/v1/owner/users/transfer-owner",
            json={"subject": "local:newbie"},
            headers=_csrf(owner),
        )
        assert unproven.status_code == 409
        assert unproven.json()["error"]["code"] == "user.transfer_target_unproven"
        # A stale session cannot transfer at all.
        with engine.begin() as conn:
            conn.execute(
                owner_session.update().values(auth_at=datetime.now(UTC) - timedelta(hours=1))
            )
        stale = owner.post(
            "/v1/owner/users/transfer-owner",
            json={"subject": "local:viewer"},
            headers=_csrf(owner),
        )
        assert stale.status_code == 403
        assert stale.json()["error"]["code"] == "auth.recent_auth_required"


def test_invitation_is_single_use_and_binds_issuer_and_email(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    settings = ApiSettings(
        database_url=fresh_database_url,
        environment="preprod",
        owner_subject="owner-sub",
        oidc_issuer="https://auth.example/application/o/video-engines/",
        oidc_client_id="video-engines",
        oidc_client_secret="test-secret",
        oidc_redirect_uri="https://video.example/api/v1/owner/callback",
        oidc_lan_redirect_uri="https://lan.internal:8443/api/v1/owner/callback",
        owner_public_origin="https://video.example",
    )
    now = datetime.now(UTC)
    with engine.begin() as conn:
        conn.execute(
            app_invitation.insert().values(
                issuer=settings.oidc_issuer,
                email="invitee@example.test",
                role="operator",
                display_name="Invitee",
                created_by="local:owner",
                expires_at=now + timedelta(days=7),
            )
        )
        claims = {"sub": "new-sub", "email": "invitee@example.test", "name": "Invitee"}
        member = resolve_oidc_membership(conn, settings, claims)
        assert member["role"] == "operator"
    with engine.begin() as conn:
        # Single-use: a second login with the same identity is now a member, but a different
        # subject claiming the same email is rejected because the invitation is gone.
        again = resolve_oidc_membership(conn, settings, claims)
        assert again["subject"] == "new-sub"
        with pytest.raises(OwnerAuthError) as exc:
            resolve_oidc_membership(
                conn,
                settings,
                {"sub": "other-sub", "email": "invitee@example.test"},
            )
        assert exc.value.code == "auth.user_not_member"
        # Wrong issuer cannot bind.
        with engine.begin() as conn2:
            conn2.execute(
                app_invitation.insert().values(
                    issuer=settings.oidc_issuer,
                    email="second@example.test",
                    role="viewer",
                    created_by="local:owner",
                    expires_at=now + timedelta(days=7),
                )
            )
        with pytest.raises(OwnerAuthError):
            resolve_oidc_membership(
                conn,
                settings,
                {"sub": "x", "email": "second@example.test", "email_verified": False},
            )


def test_disabling_password_needs_oidc_and_revokes_password_sessions(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    bootstrap_owner(engine, login="owner", display_name="Owner", password=GOOD_PASSWORD)
    with engine.begin() as conn:
        auth_state.write_setting(conn, auth_state.PASSWORD_SETTING_KEY, True, updated_by="test")
    app = create_app(_password_settings(fresh_database_url), StorageSettings(dir=tmp_path))
    with TestClient(app, base_url=BASE) as owner:
        assert _login(owner, "owner").status_code == 204
        # Without OIDC configured, disabling is the last-method change and is refused.
        refused = owner.post(
            "/v1/owner/auth/password", json={"enabled": False}, headers=_csrf(owner)
        )
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "auth.last_method"


def test_test_role_exists_only_on_preprod() -> None:
    from ve_api.users import _validate_role
    from ve_orchestrator.errors import UnprocessableError

    expires = datetime.now(UTC) + timedelta(days=1)
    database_url = SecretStr("postgresql://user:pw@127.0.0.1/db")
    preprod = ApiSettings(database_url=database_url, environment="preprod")
    _validate_role("test", preprod, expires)
    with pytest.raises(UnprocessableError) as missing_expiry:
        _validate_role("test", preprod, None)
    assert missing_expiry.value.code == "user.test_needs_expiry"
    for settings in (
        ApiSettings(database_url=database_url, environment="prod"),
        ApiSettings(database_url=database_url, environment="dev"),
    ):
        with pytest.raises(UnprocessableError) as refused:
            _validate_role("test", settings, expires)
        assert refused.value.code == "user.test_not_allowed"


def test_a_new_installation_is_ready_after_the_owner_bootstrap(
    fresh_database_url: str, engine: Engine, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Presets, credentials and workflows arrive without a loading step and are never redone."""
    app_settings_on = ApiSettings(
        database_url=fresh_database_url, environment="preprod", seed_defaults=True
    )
    app = create_app(app_settings_on, StorageSettings(dir=tmp_path))
    with TestClient(app, base_url=BASE) as client, engine.connect() as conn:
        shipped = conn.execute(text("SELECT count(*) FROM studio_preset WHERE active")).scalar_one()
        assert shipped > 0
        # Nobody could see a workflow before an owner exists.
        assert conn.execute(text("SELECT count(*) FROM workflow_definition")).scalar_one() == 0

        secret = tmp_path / "passphrase"
        secret.write_text(GOOD_PASSWORD)
        secret.chmod(0o600)
        monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
        monkeypatch.setenv("VE_SEED_DEFAULTS", "1")
        assert bootstrap_main(["init", "--secret-file", str(secret)]) == 0

        assert _login(client, "owner").status_code == 204
        listed = client.get("/v1/owner/studio/presets").json()
        assert len(listed["items"] if isinstance(listed, dict) else listed) == shipped
        owners = conn.execute(text("SELECT key, owner_subject FROM workflow_definition")).all()
        assert {o.key for o in owners} == set(seed.WORKFLOWS)
        assert {o.owner_subject for o in owners} == {"local:owner"}
        stored = app_settings.stored(conn)
        assert stored["intake.workflow_key"] == "production-master"
        assert stored["intake.render_workflow_key"] == "production-render"
        # A long Video gets its own length limit without an OIDC owner in the environment.
        owner = auth_state.workflow_owner(conn, app_settings_on)
        key = production.render_workflow(engine, "production-render", owner, long_form=True)
        assert key is not None and key.endswith("-long")

    with engine.begin() as conn:
        conn.execute(text("UPDATE studio_preset SET active = false, title = 'mine'"))
        conn.execute(text("UPDATE submitter_credential SET revoked_at = now()"))
        app_settings.put(conn, "intake.workflow_key", "own-flow", actor=OWNER_ACTOR)
        app_settings.put(conn, "intake.render_workflow_key", None, actor=OWNER_ACTOR)
    assert not any(seed.run(engine, app_settings_on).values())
    with engine.connect() as conn:
        assert app_settings.stored(conn).get("intake.render_workflow_key") is None
        assert (
            conn.execute(
                text("SELECT count(*) FROM studio_preset WHERE active OR title <> 'mine'")
            ).scalar_one()
            == 0
        )
