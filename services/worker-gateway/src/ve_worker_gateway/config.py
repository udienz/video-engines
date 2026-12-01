from __future__ import annotations

from ve_shared.config import DatabaseSettings, Port, ServiceSettings


class WorkerGatewaySettings(ServiceSettings, DatabaseSettings):
    http_port: Port = 8100
