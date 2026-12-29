from __future__ import annotations

from ve_shared.config import (
    CredentialSettings,
    DatabaseSettings,
    Port,
    RedisSettings,
    ServiceSettings,
)


class OrchestratorSettings(ServiceSettings, DatabaseSettings, RedisSettings, CredentialSettings):
    http_port: Port = 8200
    scheduler_enabled: bool = True
    # The public origin the platform can reach: used only for a short-lived signed media link.
    owner_public_origin: str | None = None
