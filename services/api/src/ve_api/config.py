from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator

from ve_shared.config import CredentialSettings, DatabaseSettings, Port, ServiceSettings


class ApiSettings(ServiceSettings, DatabaseSettings, CredentialSettings):
    http_port: Port = 8000
    # On by default; a compatible worker online is still required before a 2D package is sent.
    studio_animation_2d_enabled: bool = True
    # The verified production skills the Studio may ask a session to follow. They are read from the
    # runner bundle baked into the image; a deployment can point them at an installed bundle.
    studio_skills_dir: Path = Path("/opt/video-engines/runner/content/.claude/skills")
    studio_skills_provenance: Path = Path("/opt/video-engines/runner/provenance.json")
    # The check a Studio session runs on its files; an external submission passes the same one.
    studio_checker: Path = Path("/opt/video-engines/runner/scripts/studio_check.py")
    chase_preview_dir: Path | None = None
    # The published workflow an accepted package starts. Intake answers 503 while unset.
    intake_workflow_key: str | None = None
    # The workflow for a package whose asset has the role render-bundle (the engine renders it).
    # Unset: such a package starts intake_workflow_key like any other.
    intake_render_workflow_key: str | None = None
    intake_max_body_bytes: int = Field(default=1024**2, gt=0)
    # Add the presets, workflows and Studio credentials a new installation lacks (ve_api.seed).
    seed_defaults: bool = True
    owner_subject: str | None = None
    # What the dashboard calls the owner when authentik gave no name at sign-in.
    owner_display_name: str = Field(default="Pemilik", min_length=1, max_length=64)
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_redirect_uri: str | None = None
    oidc_lan_redirect_uri: str | None = None
    owner_public_origin: str | None = None
    cloudflare_access_issuer: str | None = None
    cloudflare_access_audience: str | None = None
    owner_session_seconds: int = Field(default=28800, gt=0, le=86400)

    @property
    def production(self) -> bool:
        """Whether a real publication may come from this host. ``preprod`` is a rehearsal."""
        return self.environment == "prod"

    @property
    def oidc_configured(self) -> bool:
        """Whether a complete, verified OIDC owner login configuration is present."""
        return bool(
            self.owner_subject
            and self.oidc_issuer
            and self.oidc_client_id
            and self.oidc_client_secret
            and self.oidc_redirect_uri
            and self.oidc_lan_redirect_uri
            and self.owner_public_origin
        )

    @field_validator(
        "owner_subject",
        "oidc_issuer",
        "oidc_client_id",
        "oidc_redirect_uri",
        "oidc_lan_redirect_uri",
        "owner_public_origin",
        "cloudflare_access_issuer",
        "cloudflare_access_audience",
    )
    @classmethod
    def _empty_owner_setting_means_unset(cls, value: str | None) -> str | None:
        return value if value else None

    @field_validator(
        "oidc_issuer",
        "oidc_redirect_uri",
        "oidc_lan_redirect_uri",
        "owner_public_origin",
        "cloudflare_access_issuer",
    )
    @classmethod
    def _owner_urls_require_https(cls, value: str | None) -> str | None:
        if value is not None and urlsplit(value).scheme != "https":
            raise ValueError("owner OIDC and Access URLs must use HTTPS")
        return value

    @model_validator(mode="after")
    def _owner_configuration_is_complete(self) -> ApiSettings:
        fields = (
            self.oidc_issuer,
            self.oidc_client_id,
            self.oidc_redirect_uri,
            self.oidc_lan_redirect_uri,
            self.owner_public_origin,
        )
        secret_complete = bool(
            self.oidc_client_secret and self.oidc_client_secret.get_secret_value()
        )
        owner_any = bool(
            self.owner_subject
            or any(fields)
            or self.oidc_client_secret
            or self.cloudflare_access_issuer
            or self.cloudflare_access_audience
        )
        if owner_any and not (self.owner_subject and all(fields) and secret_complete):
            raise ValueError("owner OIDC configuration must be complete")
        # Optional: without it, requests marked as remote are refused.
        if bool(self.cloudflare_access_issuer) != bool(self.cloudflare_access_audience):
            raise ValueError("Cloudflare Access issuer and audience must be set together")
        return self

    @field_validator("intake_workflow_key", "intake_render_workflow_key")
    @classmethod
    def _empty_means_unset(cls, value: str | None) -> str | None:
        return value or None
