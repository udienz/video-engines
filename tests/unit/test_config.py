from __future__ import annotations

import pytest

from ve_api.config import ApiSettings
from ve_orchestrator.config import OrchestratorSettings
from ve_shared.config import load_settings
from ve_shared.errors import ConfigurationError

DB_URL = "postgresql://ve:s3cret-value@localhost:5432/ve"
REDIS_URL = "redis://localhost:6379/0"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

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
