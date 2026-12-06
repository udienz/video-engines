from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SecretsSettingsSource,
    SettingsConfigDict,
)


class WorkerSettings(BaseSettings):
    """What a worker needs: where the Gateway is, and a token. A worker on the store's host
    also needs its node agent and the node token; a remote worker needs neither.

    ``transport`` says how work and bytes reach the worker (docs/architecture/
    remote-render-worker.md). ``agent``, the default, wakes through the node's dispatch agent and
    reads the store's directory. ``gateway`` pulls assignments from the Gateway and moves bytes
    through it, so the worker needs only outbound HTTPS.

    There is deliberately no database or Redis setting here.
    """

    model_config = SettingsConfigDict(env_prefix="VE_", extra="ignore", frozen=True)

    gateway_url: str
    worker_token: SecretStr
    transport: Literal["agent", "gateway"] = "agent"
    agent_url: str | None = None
    node_token: SecretStr | None = None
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
    # Remote transfers: whole-file retries, and the wait before each (times the attempt number).
    transfer_retries: int = Field(default=3, ge=0, le=10)
    transfer_backoff_seconds: float = Field(default=2, ge=0)
    # After a stop signal the running attempt gets this long, then it is cancelled and reported as
    # a transient failure so the task is retried at once instead of waiting for its lease.
    shutdown_grace_seconds: float = Field(default=120, ge=0)
    # Free scratch space kept beyond the inputs of a claimed task (MiB); below it the task is
    # failed as transient before anything is downloaded.
    scratch_headroom_mb: int = Field(default=512, ge=0)

    @property
    def local_store(self) -> Path | None:
        """The mounted store's directory, or None when bytes move through the Gateway."""
        return self.storage_dir if self.transport == "agent" else None

    @model_validator(mode="after")
    def _agent_transport_needs_its_agent(self) -> Self:
        if self.transport == "agent" and (self.agent_url is None or self.node_token is None):
            raise ValueError("transport 'agent' needs VE_AGENT_URL and VE_NODE_TOKEN")
        return self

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
