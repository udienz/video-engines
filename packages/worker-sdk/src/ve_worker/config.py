from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    storage_dir: Path = Path("/var/lib/video-engines/artifacts")
    storage_provider: str = "dev-local"
    log_level: str = "INFO"
    health_file: Path | None = None  # touched while the worker is alive, for a container check
