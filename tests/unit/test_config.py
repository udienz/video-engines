from __future__ import annotations

import os
from pathlib import Path

import pytest

from ve_api.config import ApiSettings
from ve_orchestrator.config import OrchestratorSettings
from ve_orchestrator.notifications import NotificationSettings
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError

DB_URL = "postgresql://ve:s3cret-value@localhost:5432/ve"
REDIS_URL = "redis://localhost:6379/0"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("VE_"):
            monkeypatch.delenv(key)


def problem_variables(exc: ConfigurationError) -> set[str]:
    return {p["variable"] for p in exc.details["problems"]}


def test_missing_required_values_are_named(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigurationError) as caught:
        load_settings(OrchestratorSettings)
    assert caught.value.code == "config.invalid"
    assert problem_variables(caught.value) == {"VE_DATABASE_URL", "VE_REDIS_URL"}


def test_settings_load_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", DB_URL)
    monkeypatch.setenv("VE_LOG_LEVEL", "DEBUG")
    settings = load_settings(ApiSettings)
    assert settings.http_port == 8000
    assert settings.log_level == "DEBUG"
    assert settings.database_url.get_secret_value() == DB_URL


def test_secret_never_appears_in_repr_or_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", "mysql://ve:s3cret-value@localhost/ve")
    with pytest.raises(ConfigurationError) as caught:
        load_settings(ApiSettings)
    rendered = f"{caught.value} {caught.value.details}"
    assert "s3cret-value" not in rendered
    assert "VE_DATABASE_URL" in rendered

    monkeypatch.setenv("VE_DATABASE_URL", DB_URL)
    assert "s3cret-value" not in repr(load_settings(ApiSettings))


def test_invalid_port_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", DB_URL)
    monkeypatch.setenv("VE_HTTP_PORT", "70000")
    with pytest.raises(ConfigurationError) as caught:
        load_settings(ApiSettings)
    assert problem_variables(caught.value) == {"VE_HTTP_PORT"}


def test_placeholder_secret_rejected_in_prod(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_ENVIRONMENT", "prod")
    monkeypatch.setenv("VE_DATABASE_URL", "postgresql://ve:change-me-dev-only@db/ve")
    with pytest.raises(ConfigurationError) as caught:
        load_settings(ApiSettings)
    assert "placeholder" in str(caught.value.details)
    assert "change-me-dev-only" not in str(caught.value.details)


def test_placeholder_secret_allowed_in_dev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", "postgresql://ve:change-me-dev-only@db/ve")
    assert load_settings(ApiSettings).environment == "dev"


# --- secrets from files -------------------------------------------------------------------------


def test_a_secret_is_read_from_a_file_in_the_secrets_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "ve_database_url").write_text("postgresql://u:from-file@db/x\n")
    monkeypatch.setenv("VE_SECRETS_DIR", str(tmp_path))
    monkeypatch.delenv("VE_DATABASE_URL", raising=False)
    settings = load_settings(DatabaseSettings)
    assert settings.database_url.get_secret_value() == "postgresql://u:from-file@db/x"


def test_an_environment_variable_wins_over_a_secret_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "ve_database_url").write_text("postgresql://u:from-file@db/x")
    monkeypatch.setenv("VE_SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("VE_DATABASE_URL", "postgresql://u:from-env@db/x")
    assert "from-env" in load_settings(DatabaseSettings).database_url.get_secret_value()


def test_several_secret_directories_are_searched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    (second / "ve_database_url").write_text("postgresql://u:second@db/x")
    monkeypatch.setenv("VE_SECRETS_DIR", f"{first}{os.pathsep}{second}")
    monkeypatch.delenv("VE_DATABASE_URL", raising=False)
    assert "second" in load_settings(DatabaseSettings).database_url.get_secret_value()


def test_a_missing_secret_still_names_the_variable_not_the_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_SECRETS_DIR", str(tmp_path))
    monkeypatch.delenv("VE_DATABASE_URL", raising=False)
    with pytest.raises(ConfigurationError) as caught:
        load_settings(DatabaseSettings)
    assert "VE_DATABASE_URL" in str(caught.value.details)


def test_owner_oidc_secret_loads_from_the_compose_secret_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "ve_oidc_client_secret").write_text("ci-oidc-secret\n")
    monkeypatch.setenv("VE_SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("VE_DATABASE_URL", DB_URL)
    monkeypatch.setenv("VE_OWNER_SUBJECT", "owner-sub")
    monkeypatch.setenv("VE_OIDC_ISSUER", "https://auth.example/")
    monkeypatch.setenv("VE_OIDC_CLIENT_ID", "video-engines")
    monkeypatch.setenv("VE_OIDC_REDIRECT_URI", "https://video.example/api/v1/owner/callback")
    monkeypatch.setenv(
        "VE_OIDC_LAN_REDIRECT_URI", "https://lan.internal:8443/api/v1/owner/callback"
    )
    monkeypatch.setenv("VE_OWNER_PUBLIC_ORIGIN", "https://video.example")
    monkeypatch.setenv("VE_CLOUDFLARE_ACCESS_ISSUER", "https://team.cloudflareaccess.com")
    monkeypatch.setenv("VE_CLOUDFLARE_ACCESS_AUDIENCE", "access-app")

    settings = load_settings(ApiSettings)

    assert settings.oidc_client_secret.get_secret_value() == "ci-oidc-secret"


def _set_owner_login(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", DB_URL)
    monkeypatch.setenv("VE_OWNER_SUBJECT", "owner-sub")
    monkeypatch.setenv("VE_OIDC_ISSUER", "https://auth.example/")
    monkeypatch.setenv("VE_OIDC_CLIENT_ID", "video-engines")
    monkeypatch.setenv("VE_OIDC_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("VE_OIDC_REDIRECT_URI", "https://video.example/api/v1/owner/callback")
    monkeypatch.setenv("VE_OIDC_LAN_REDIRECT_URI", "https://video.example/api/v1/owner/callback")
    monkeypatch.setenv("VE_OWNER_PUBLIC_ORIGIN", "https://video.example")


def test_owner_login_does_not_require_cloudflare_access(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_owner_login(monkeypatch)
    monkeypatch.setenv("VE_CLOUDFLARE_ACCESS_ISSUER", "")  # what the Compose overlay passes
    monkeypatch.setenv("VE_CLOUDFLARE_ACCESS_AUDIENCE", "")

    settings = load_settings(ApiSettings)

    assert settings.cloudflare_access_issuer is None
    assert settings.cloudflare_access_audience is None


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("VE_CLOUDFLARE_ACCESS_ISSUER", "https://team.cloudflareaccess.com"),
        ("VE_CLOUDFLARE_ACCESS_AUDIENCE", "access-app"),
    ],
)
def test_half_a_cloudflare_access_configuration_is_rejected(
    monkeypatch: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    _set_owner_login(monkeypatch)
    monkeypatch.setenv(variable, value)

    with pytest.raises(ConfigurationError) as caught:
        load_settings(ApiSettings)

    assert "must be set together" in str(caught.value.details)


def test_notification_environment_is_the_deployment_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VE_ENVIRONMENT", "prod")
    assert NotificationSettings().environment == "prod"
