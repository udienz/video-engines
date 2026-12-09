from __future__ import annotations

from pydantic import Field, SecretStr

from ve_shared.config import CredentialSettings, DatabaseSettings


class SyncSettings(DatabaseSettings, CredentialSettings):
    """Where the service reads sources and where it registers what it finds."""

    # The inventory API, and the credential of the git_repository producer (secret file
    # ``ve_inventory_token`` or the variable VE_INVENTORY_TOKEN).
    inventory_url: str = "http://api:8000"
    inventory_token: SecretStr
    tick_seconds: float = Field(default=30.0, gt=0, le=3600)
    # One source at a time; a lease longer than the clone timeout plus the registration time.
    lease_seconds: int = Field(default=900, ge=60, le=86400)
    git_timeout_seconds: int = Field(default=120, ge=10, le=3600)
    max_files: int = Field(default=5000, ge=1, le=100000)
    max_file_bytes: int = Field(default=256 * 1024, ge=1024, le=8 * 1024 * 1024)
