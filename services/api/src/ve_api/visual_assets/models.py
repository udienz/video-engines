"""What the Visual Asset registry API accepts and returns.

The manifest is the asset's own description (plan section 14); the rest of a version is bookkeeping
the database enforces. Nothing here knows a host path or a storage product name: files are named by
their path inside the asset, and the bytes are an artifact the caller uploaded first.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

ASSET_ROLES = (
    "source",
    "model",
    "image",
    "texture",
    "preview",
    "audio",
    "document",
)
VERSION_STATES = ("draft", "approved", "quarantined", "deprecated")
VALIDATION_KINDS = ("technical", "visual", "semantic")
VALIDATION_RESULTS = ("pass", "warn", "fail")

Slug = Annotated[str, Field(min_length=1, max_length=63, pattern=r"^[a-z][a-z0-9_-]*$")]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Format = Annotated[str, Field(min_length=1, max_length=63, pattern=r"^[a-z][a-z0-9_-]*$")]
Reason = Annotated[str, Field(min_length=1, max_length=2000)]


class ManifestFile(BaseModel):
    """One file the manifest declares; the registry stamp of the same file is `VisualFile`."""

    role: Literal["source", "model", "image", "texture", "preview", "audio", "document"] = "model"
    path: Annotated[str, Field(min_length=1, max_length=512)]
    sha256: Sha256
    bytes: Annotated[int, Field(ge=0)]


class AssetManifest(BaseModel):
    """The asset manifest (plan section 14). Only ``schema_version`` is required."""

    schema_version: Literal[1] = 1
    name: str | None = None
    category: str | None = None
    tags: list[str] = Field(default_factory=list)
    formats: list[str] = Field(default_factory=list)
    style: str | None = None
    capabilities: dict[str, Any] = Field(default_factory=dict)
    geometry: dict[str, Any] = Field(default_factory=dict)
    source: dict[str, Any] = Field(default_factory=dict)
    files: list[ManifestFile] = Field(default_factory=list)


class SourceInput(BaseModel):
    """Where the bytes came from. A licence is recorded as stated; nothing is assumed."""

    source_url: str | None = Field(default=None, max_length=2048)
    creator: str | None = Field(default=None, max_length=512)
    license_id: str | None = Field(default=None, max_length=128)
    license_url: str | None = Field(default=None, max_length=2048)
    attribution: str | None = Field(default=None, max_length=2048)
    retrieved_at: datetime | None = None
    commercial_use: bool | None = None
    redistribution: bool | None = None
    derivative_allowed: bool | None = None
    evidence_artifact_id: UUID | None = None


class SourceView(SourceInput):
    id: UUID
    verification_status: Literal["unverified", "verified", "rejected"]
    checked_by: str | None = None
    checked_at: datetime | None = None


class VersionRegistration(BaseModel):
    """A candidate version: the artifact the bytes are in, and how much of them.

    The SHA-256 must be the artifact's own; the registry recomputes it from storage before it
    accepts the version, so a wrong one is a 422 rather than a silently wrong row.
    """

    artifact_id: UUID
    sha256: Sha256
    format: Format
    manifest: AssetManifest = Field(default_factory=AssetManifest)
    source: SourceInput | None = None


class AssetRegistration(BaseModel):
    """A new asset, with its first version when the bytes are already uploaded."""

    slug: Slug
    name: Annotated[str, Field(min_length=1, max_length=200)]
    description: Annotated[str | None, Field(default=None, max_length=4000)] = None
    category: Annotated[str, Field(min_length=1, max_length=64)]
    tags: list[str] = Field(default_factory=list)
    version: VersionRegistration | None = None


class AssetChange(BaseModel):
    """New catalogue details of an asset. A field left out stays; only the description may be null.

    The slug is not here: Videos, packages and imports address the asset by it.
    """

    model_config = ConfigDict(extra="forbid")

    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
        | None
    ) = None
    description: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None
    ) = None
    category: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] | None
    ) = None
    tags: (
        list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]]
        | None
    ) = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def _only_the_description_is_optional(self) -> AssetChange:
        for field in self.model_fields_set - {"description"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be empty")
        return self

    def values(self) -> dict[str, Any]:
        """The fields the caller sent, with repeated tags dropped and an empty text as null."""
        sent = self.model_dump(exclude_unset=True)
        if "tags" in sent:
            sent["tags"] = list(dict.fromkeys(sent["tags"]))
        if "description" in sent:
            sent["description"] = sent["description"] or None
        return sent


class VersionReview(BaseModel):
    """An owner decision on one version. The reason is stored and shown."""

    reason: Reason
    evidence: dict[str, Any] = Field(default_factory=dict)
    expected_status: Literal["draft", "approved", "quarantined", "deprecated"] | None = None


class SourceVerification(BaseModel):
    """Someone checked where the bytes came from; the reason says what they looked at."""

    reason: Reason


class UploadedObject(BaseModel):
    artifact_id: UUID
    sha256: str
    bytes: int
    created: bool


class VisualFile(BaseModel):
    role: str
    relative_path: str
    artifact_id: UUID
    sha256: str
    bytes: int


class VisualValidation(BaseModel):
    id: UUID
    validator_version: str
    kind: str
    result: str
    detail: dict[str, Any]
    report_artifact_id: UUID | None = None
    reviewer: str | None = None
    created_at: datetime


class VisualVersion(BaseModel):
    id: UUID
    asset_id: UUID
    version: int
    artifact_id: UUID
    sha256: str
    format: str
    status: str
    created_by: str
    created_at: datetime
    approved_by: str | None = None
    approved_at: datetime | None = None
    reason: str | None = None
    manifest: dict[str, Any] = Field(default_factory=dict)
    source: SourceView | None = None


class VisualVersionDetail(VisualVersion):
    files: list[VisualFile] = Field(default_factory=list)
    validations: list[VisualValidation] = Field(default_factory=list)


class BilingualText(BaseModel):
    id: str
    en: str


class AssetSummary(BaseModel):
    id: UUID
    slug: str
    name: str
    category: str
    tags: list[str]
    description: str | None = None
    created_at: datetime
    updated_at: datetime
    versions: int
    latest_version: int | None = None
    status: str | None = Field(default=None, description="The status of the latest version")
    formats: list[str] = Field(default_factory=list)
    thumbnail_artifact_id: UUID | None = Field(
        default=None,
        description="The preview file of the latest version, when it has one",
    )
    dimension: Literal["2d", "3d"] | None = None
    license_id: str | None = Field(default=None, description="The latest version's licence")
    names: BilingualText | None = Field(
        default=None, description="The name in both languages, for a scientific library entry"
    )
    descriptions: BilingualText | None = None
    kind: str | None = Field(default=None, description="photo, map, diagram, globe, terrain, …")


class ScienceTemplate(BaseModel):
    """A parametric scene family a script can be drawn with, from the shipped registry."""

    id: str
    domain: str
    title: BilingualText
    purpose: str
    accuracy: str
    keywords: list[str]
    projections: list[str]
    dimensions: list[str]
    params: dict[str, Any]


class LibraryChoices(BaseModel):
    """What the library can be filtered by, and the templates beside its assets."""

    domains: list[str]
    kinds: list[str]
    templates: list[ScienceTemplate]


class AssetDetail(AssetSummary):
    version_list: list[VisualVersion] = Field(default_factory=list)


class AssetPage(BaseModel):
    items: list[AssetSummary]
    next_cursor: str | None = None


class ChecksumResult(BaseModel):
    version_id: UUID
    ok: bool
    sha256: str
    bytes: int
    validation_id: UUID
