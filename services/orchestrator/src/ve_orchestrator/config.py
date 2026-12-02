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
