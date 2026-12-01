from __future__ import annotations

from ve_shared.config import DatabaseSettings, Port


class WorkerGatewaySettings(DatabaseSettings):
    http_port: Port = 8100
