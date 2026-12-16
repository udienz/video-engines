"""Service configuration loaded from ``VE_*`` environment variables.

Settings are validated once at startup. Invalid or missing values stop the
process with a :class:`ConfigurationError` that names the variables but never
echoes their values.
"""

from __future__ import annotations

import os
from typing import Annotated, Any, Literal, Self

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SecretsSettingsSource,
    SettingsConfigDict,
)

from ve_shared.errors import ConfigurationError

ENV_PREFIX = "VE_"
SECRETS_DIR_VARIABLE = "VE_SECRETS_DIR"
PLACEHOLDER_MARKER = "change-me"

# preprod is the isolated acceptance copy of the platform: it shares production's strictness
# (no placeholder secrets) but is never the environment a real publication comes from.
Environment = Literal["dev", "test", "prod", "preprod"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]
LogFormat = Literal["json", "console"]
# Use this type when a service overrides the default port, so the bounds stay enforced.
Port = Annotated[int, Field(ge=1, le=65535)]


class CommonSettings(BaseSettings):
    """Settings shared by every Video Engines process (services and CLI tools)."""

    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore", frozen=True)

    environment: Environment = "dev"
    log_level: LogLevel = "INFO"
    log_format: LogFormat = "json"
    dependency_timeout_seconds: float = Field(default=2.0, gt=0, le=30)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Secrets come from files in VE_SECRETS_DIR; an environment variable still wins."""
        sources = (init_settings, env_settings, dotenv_settings)
        directories = [d for d in os.environ.get(SECRETS_DIR_VARIABLE, "").split(os.pathsep) if d]
        if not directories:
            return sources
        return (*sources, SecretsSettingsSource(settings_cls, secrets_dir=directories))

    @model_validator(mode="after")
    def _reject_placeholders_in_prod(self) -> Self:
        if self.environment not in ("prod", "preprod"):
            return self
        for name, value in self:
            if isinstance(value, SecretStr) and PLACEHOLDER_MARKER in value.get_secret_value():
                raise ValueError(f"{env_name(name)} still holds a placeholder value")
        return self


class ServiceSettings(CommonSettings):
    """Adds the HTTP listener for long-running services."""

    http_host: str = "127.0.0.1"
    http_port: Port


def env_name(field_name: str) -> str:
    return f"{ENV_PREFIX}{field_name.upper()}"


def require_scheme(value: SecretStr, schemes: tuple[str, ...], field_name: str) -> SecretStr:
    """Check a connection URL scheme without exposing the URL in the error."""
    if not value.get_secret_value().startswith(tuple(f"{s}://" for s in schemes)):
        allowed = ", ".join(f"{s}://" for s in schemes)
        raise ValueError(f"{env_name(field_name)} must start with one of: {allowed}")
    return value


class DatabaseSettings(CommonSettings):
    """Adds the PostgreSQL connection (control-plane services only)."""

    database_url: SecretStr

    @field_validator("database_url")
    @classmethod
    def _postgres_scheme(cls, value: SecretStr) -> SecretStr:
        return require_scheme(value, ("postgresql", "postgres"), "database_url")


class RedisSettings(CommonSettings):
    """Adds the Redis broker connection (dispatching services only)."""

    redis_url: SecretStr

    @field_validator("redis_url")
    @classmethod
    def _redis_scheme(cls, value: SecretStr) -> SecretStr:
        return require_scheme(value, ("redis", "rediss"), "redis_url")


class CredentialSettings(CommonSettings):
    """Adds the key that seals stored credentials (the secret file ``ve_credential_key``)."""

    credential_key: SecretStr | None = None


def load_settings[T: CommonSettings](settings_cls: type[T], **overrides: Any) -> T:
    """Build settings from the environment or raise ConfigurationError."""
    try:
        return settings_cls(**overrides)
    except ValidationError as exc:
        problems = []
        for err in exc.errors(include_input=False, include_url=False):
            loc = [str(part) for part in err["loc"]]
            problems.append(
                {
                    "variable": env_name(loc[0]) if loc else None,
                    "type": err["type"],
                    "message": err["msg"],
                }
            )
        names = ", ".join(p["variable"] or "(settings)" for p in problems)
        raise ConfigurationError(
            f"Invalid configuration for {settings_cls.__name__}: {names}",
            details={"problems": problems},
        ) from None
