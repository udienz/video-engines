from __future__ import annotations

from pydantic import Field, field_validator

from ve_shared.config import DatabaseSettings, Port, ServiceSettings


class ApiSettings(ServiceSettings, DatabaseSettings):
    http_port: Port = 8000
    # The published workflow an accepted package starts. Intake answers 503 while unset.
    intake_workflow_key: str | None = None
    intake_max_body_bytes: int = Field(default=1024**2, gt=0)

    @field_validator("intake_workflow_key")
    @classmethod
    def _empty_means_unset(cls, value: str | None) -> str | None:
        return value or None
