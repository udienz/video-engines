from __future__ import annotations

from pydantic import Field, SecretStr

from ve_shared.config import Port, RedisSettings, ServiceSettings


class DispatchAgentSettings(ServiceSettings, RedisSettings):
    """One agent per node. ``redis_url`` is the node's own account, limited to its queue."""

    http_port: Port = 8300
    queue: str = Field(min_length=1, description="This node's Dramatiq queue, ve.dispatch.<node>")
    node_token: SecretStr = Field(description="Shared by the agent and this node's workers")
    wake_max_wait_seconds: float = Field(default=25, gt=0, le=120)
    handoff_wait_seconds: float = Field(
        default=10, ge=0, le=120, description="How long a message waits for its worker to ask"
    )
