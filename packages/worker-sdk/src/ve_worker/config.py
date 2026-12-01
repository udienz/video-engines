from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SecretsSettingsSource,
    SettingsConfigDict,
)


class WorkerSettings(BaseSettings):
    """What a worker needs: where the Gateway and its node agent are, and two tokens.

    There is deliberately no database or Redis setting here.
    """

    model_config = SettingsConfigDict(env_prefix="VE_", extra="ignore", frozen=True)

    gateway_url: str
    agent_url: str
    worker_token: SecretStr
    node_token: SecretStr
    max_concurrency: int = Field(default=1, ge=1, le=64)
    wake_wait_seconds: float = Field(default=20, gt=0)
    request_timeout_seconds: float = Field(default=15, gt=0)
    # The shared artifact store (staging and objects), and this worker's own local scratch.
    storage_dir: Path = Path("/var/lib/video-engines/artifacts")
    scratch_dir: Path = Path("/var/lib/video-engines/scratch")
    # A handoff waits while the Gateway copies and verifies the whole output.
    handoff_timeout_seconds: float = Field(default=900, gt=0)
    log_level: str = "INFO"
    probe_interval_seconds: float = Field(default=3600, gt=0)
    health_file: Path | None = None  # touched while the worker is alive, for a container check

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Tokens come from files in VE_SECRETS_DIR (``ve_worker_token``, ``ve_node_token``)."""
        sources = (init_settings, env_settings)
        directories = [d for d in os.environ.get("VE_SECRETS_DIR", "").split(os.pathsep) if d]
        if not directories:
            return sources
        return (*sources, SecretsSettingsSource(settings_cls, secrets_dir=directories))
