"""Pydantic models for the contracts in ``ve_contracts/schemas``.

Each model mirrors one JSON Schema file and must accept and reject the same
documents; tests/contract enforces that. Models are strict (no type coercion),
forbid unknown fields, and are immutable.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

from ve_contracts.narration import LIBRA_VOICES, NFE_MAX, NFE_MIN
from ve_contracts.visual_requirements import VisualRequirementsV1

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]
DottedName = Annotated[
    str, Field(max_length=128, pattern=r"^[a-z][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)+$")
]
UuidText = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]
Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
# A Family's id: ``fam_`` and a Crockford base32 ULID (no I, L, O or U).
FAMILY_ID = re.compile(r"^fam_[0-9A-HJKMNP-TV-Z]{26}$")


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, populate_by_name=True)

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null(cls, data: Any) -> Any:
        # The JSON Schemas never allow null; optional fields are simply omitted.
        if isinstance(data, dict):
            nulls = sorted(str(key) for key, value in data.items() if value is None)
            if nulls:
                raise ValueError(f"null is not allowed for: {', '.join(nulls)}")
        return data


class ArtifactSlot(Contract):
    name: Identifier
    artifact_type: DottedName
    contract_version: Annotated[int, Field(ge=1)]


class Requirements(Contract):
    capabilities: list[DottedName]
    allow_cpu_fallback: bool = False


class Preferences(Contract):
    capabilities: list[DottedName] = []


class Resources(Contract):
    cpu_cores: Annotated[float, Field(gt=0)] | None = None
    memory_mb: Annotated[int, Field(ge=1)] | None = None
    scratch_mb: Annotated[int, Field(ge=0)] | None = None
    devices: list[Identifier] = []


class TaskNode(Contract):
    id: Identifier
    task_type: DottedName
    task_class: Identifier
    requires: Requirements
    prefers: Preferences = Preferences()
    resources: Resources = Resources()
    parameters: dict[str, Any] = {}
    inputs: list[ArtifactSlot] = []
    outputs: list[ArtifactSlot] = []


class Edge(Contract):
    id: Identifier
    source: Identifier = Field(alias="from")
    target: Identifier = Field(alias="to")
    artifacts: list[ArtifactSlot] = []


class WorkflowDefinitionV1(Contract):
    """Structural contract only; graph rules belong to the strict publish validator."""

    schema_version: Literal[1]
    name: Identifier
    description: Annotated[str, Field(max_length=2000)] | None = None
    tasks: Annotated[list[TaskNode], Field(min_length=1)]
    edges: list[Edge] = []


class InputSlot(ArtifactSlot):
    instance_input: Identifier | None = None  # filled from the instance, not by an edge


class AssetSelector(Contract):
    asset_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    role: Identifier | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if (self.asset_id is None) == (self.role is None):
            raise ValueError("name exactly one of asset_id or role")
        return self


class InstanceInput(Contract):
    id: Identifier
    artifact_type: DottedName
    contract_version: Annotated[int, Field(ge=1)]
    asset: AssetSelector


class TaskNodeV2(TaskNode):
    inputs: list[InputSlot] = []  # type: ignore[assignment]


class WorkflowDefinitionV2(Contract):
    """Version 1 plus inputs that are filled from the assets of the instance."""

    schema_version: Literal[2]
    name: Identifier
    description: Annotated[str, Field(max_length=2000)] | None = None
    tasks: Annotated[list[TaskNodeV2], Field(min_length=1)]
    edges: list[Edge] = []
    instance_inputs: Annotated[list[InstanceInput], Field(max_length=100)] = []


class DispatchMessageV1(Contract):
    schema_version: Literal[1]
    task_id: UuidText
    attempt_id: UuidText
    worker_id: UuidText | None = None  # routing hint for the node agent, never authority


class ArtifactRefV1(Contract):
    schema_version: Literal[1]
    artifact_id: UuidText
    artifact_type: DottedName
    sha256: Sha256Hex


class EditorialDocument(BaseModel):
    """Mirrors the pinned editorial schema, which allows fields the engine does not read."""

    model_config = ConfigDict(strict=True, extra="allow", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _reject_null_in_declared_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            nulls = sorted(k for k in cls.model_fields if k in data and data[k] is None)
            if nulls:
                raise ValueError(f"null is not allowed for: {', '.join(nulls)}")
        return data


class EditorialAsset(EditorialDocument):
    asset_id: str
    required: bool
    artifact_ref: str | None = None
    role: Identifier | None = None  # engine extension: what the asset is for
    provenance: str | None = None
    rights: str | None = None


Outcome = Literal["AUTO_ACCEPT", "HOLD", "REJECT", "AUTHORIZED_OVERRIDE"]


class EditorialDecision(EditorialDocument):
    outcome: Outcome
    policy_version: str | None = None
    decision_id: str | None = None
    approver: str | None = None
    rationale: str | None = None


TargetPlatform = Literal["youtube", "instagram", "tiktok"]


def _unique[T](values: list[T]) -> list[T]:
    if len(set(values)) != len(values):
        raise ValueError("a list in the handoff must not repeat an entry")
    return values


class VideoText(BaseModel):
    """The title and description of a video in one other language."""

    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, Field(min_length=1, max_length=100)]
    description: Annotated[str, Field(max_length=5000)] = ""


class EditorialHandoff(EditorialDocument):
    """The package, with the bounds the intake contract adds to the editorial schema."""

    id: Annotated[str, Field(max_length=128, pattern=r"^PH-[A-Z0-9]+(-[A-Z0-9]+)*-[0-9]{3,}$")]
    revision: str
    status: str
    title: str
    package_revision: Annotated[str, Field(max_length=64, pattern=r"^[0-9]+\.[0-9]+(\.[0-9]+)?$")]
    deliverable_id: Annotated[str, Field(pattern=r"^DEL-")]
    topic_id: Annotated[str, Field(pattern=r"^TOP-")] | None = None
    concept_id: Annotated[str, Field(pattern=r"^CON-")] | None = None
    treatment_id: Annotated[str, Field(pattern=r"^TRT-")] | None = None
    brand_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")] | None = None
    target_platforms: Annotated[list[TargetPlatform], AfterValidator(_unique)] | None = None
    description: str | None = None
    tags: Annotated[list[Annotated[str, Field(min_length=1)]], AfterValidator(_unique)] | None = (
        None
    )
    language: str | None = None
    audio_language: str | None = None
    license: Literal["standard", "creative_commons"] | None = None
    embeddable: bool | None = None
    public_stats_viewable: bool | None = None
    contains_synthetic_media: bool | None = None
    category_id: Annotated[str, Field(pattern=r"^[0-9]{1,3}$")] | None = None
    localizations: Annotated[dict[str, VideoText], Field(max_length=10)] | None = None
    assets: Annotated[list[EditorialAsset], Field(max_length=200)]
    decision: EditorialDecision


VideoFormat = Literal["short", "long"]


class EditorialHandoffV2(EditorialDocument):
    """A package that names its video: ``id`` is the ``video_id``.

    ``video_id = <family_slug>_<lang>_<format>_<edition>``, where ``lang`` is the primary subtag
    of ``language``. The rules that tie fields together are checked here, not in the JSON Schema.
    """

    id: Annotated[
        str,
        Field(
            max_length=64, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*_[a-z]{2,3}_(short|long)_[a-z0-9]{1,8}$"
        ),
    ]
    revision: str
    status: str
    title: str
    package_revision: Annotated[str, Field(max_length=64, pattern=r"^[0-9]+\.[0-9]+$")]
    video_revision: Annotated[int, Field(ge=1)]
    family_id: Annotated[str, Field(pattern=FAMILY_ID.pattern)]
    family_slug: Annotated[str, Field(max_length=40, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
    topic_id: Annotated[str, Field(pattern=r"^TOP-")]
    series_id: Annotated[str, Field(pattern=r"^SER-")] | None = None
    episode_number: Annotated[int, Field(ge=1)] | None = None
    language: Annotated[str, Field(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")]
    audio_language: Annotated[str, Field(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")] | None = None
    format: VideoFormat
    edition: Annotated[str, Field(pattern=r"^[a-z0-9]{1,8}$")]
    concept_id: Annotated[str, Field(pattern=r"^CON-")] | None = None
    treatment_id: Annotated[str, Field(pattern=r"^TRT-")] | None = None
    brand_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")] | None = None
    target_platforms: Annotated[list[TargetPlatform], AfterValidator(_unique)] | None = None
    description: str | None = None
    tags: Annotated[list[Annotated[str, Field(min_length=1)]], AfterValidator(_unique)] | None = (
        None
    )
    license: Literal["standard", "creative_commons"] | None = None
    embeddable: bool | None = None
    public_stats_viewable: bool | None = None
    contains_synthetic_media: bool | None = None
    category_id: Annotated[str, Field(pattern=r"^[0-9]{1,3}$")] | None = None
    localizations: Annotated[dict[str, VideoText], Field(max_length=10)] | None = None
    assets: Annotated[list[EditorialAsset], Field(max_length=200)]
    decision: EditorialDecision

    @property
    def lang(self) -> str:
        return self.language.split("-")[0]

    @model_validator(mode="after")
    def _identity_holds_together(self) -> Self:
        expected = f"{self.family_slug}_{self.lang}_{self.format}_{self.edition}"
        if self.id != expected:
            raise ValueError(f"id must be {expected}: family_slug, language, format, edition")
        if int(self.package_revision.split(".")[0]) != self.video_revision:
            raise ValueError("package_revision must start with video_revision")
        if (self.series_id is None) != (self.episode_number is None):
            raise ValueError("series_id and episode_number come together")
        if self.audio_language is not None and self.audio_language.split("-")[0] != self.lang:
            raise ValueError("audio_language must be the video's language")
        return self


CorrelationId = Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")]


class DecisionRecord(Contract):
    """The editorial decision and what it is bound to."""

    decision_id: Annotated[str, Field(min_length=1, max_length=128)]
    package_id: Annotated[str, Field(min_length=1, max_length=128)]
    package_revision: Annotated[str, Field(min_length=1, max_length=64)]
    contract_version: Annotated[str, Field(min_length=1, max_length=64)]
    policy_version: Annotated[str, Field(min_length=1, max_length=64)]
    rubric_version: Annotated[str, Field(min_length=1, max_length=64)]
    outcome: Outcome
    decided_at: Annotated[
        str,
        Field(
            pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?"
            r"(Z|[+-][0-9]{2}:[0-9]{2})$"
        ),
    ]
    decided_by: Annotated[str, Field(min_length=1, max_length=256)]
    rationale: Annotated[str, Field(min_length=1, max_length=4000)] | None = None


class IntakeRequestV1(Contract):
    schema_version: Literal[1]
    package: EditorialHandoff
    decision_record: DecisionRecord
    correlation_id: CorrelationId | None = None


class IntakeRequestV2(Contract):
    schema_version: Literal[2]
    package: EditorialHandoffV2
    decision_record: DecisionRecord
    correlation_id: CorrelationId | None = None


class IntakeIssue(Contract):
    code: DottedName
    path: str
    message: str


class IntakeResultV1(Contract):
    schema_version: Literal[1]
    status: Literal["ACCEPTED", "REJECTED"]
    replayed: bool
    package_id: str | None = None
    package_revision: str | None = None
    decision_id: str | None = None
    intake_id: UuidText | None = None
    workflow_instance_id: UuidText | None = None
    correlation_id: CorrelationId | None = None
    errors: list[IntakeIssue]
    warnings: list[IntakeIssue]

    @model_validator(mode="after")
    def _status_matches_content(self) -> Self:
        if self.status == "REJECTED":
            if not self.errors:
                raise ValueError("a rejection names at least one error")
            return self
        needed = (
            "package_id",
            "package_revision",
            "decision_id",
            "intake_id",
            "workflow_instance_id",
        )
        missing = [name for name in needed if getattr(self, name) is None]
        if missing or self.errors:
            raise ValueError("an acceptance carries its identifiers and no errors")
        return self


#: The finding severities whose failure makes a report FAIL (decision D30).
BLOCKING = ("failure", "critical")


class QcSubject(Contract):
    artifact_id: UuidText
    sha256: Sha256Hex


class QcFinding(Contract):
    """One check. ``severity`` decides what a failure of it means (decision D30).

    ``info`` and ``warning`` are reported and never block; ``failure`` is a repairable defect;
    ``critical`` means the artifact cannot be used at all. The default is ``failure``, so a report
    written before severities existed keeps its meaning.
    """

    rule: DottedName
    passed: bool
    severity: Literal["info", "warning", "failure", "critical"] = "failure"
    expected: Annotated[str, Field(max_length=256)] | None = None
    actual: Annotated[str, Field(max_length=256)] | None = None


class QcReportV1(Contract):
    schema_version: Literal[1]
    checker: DottedName
    checker_version: Annotated[str, Field(min_length=1, max_length=64)]
    subject: QcSubject
    verdict: Literal["PASS", "FAIL"]
    findings: Annotated[list[QcFinding], Field(min_length=1, max_length=200)]

    @model_validator(mode="after")
    def _verdict_matches_findings(self) -> Self:
        blocking = [f for f in self.findings if not f.passed and f.severity in BLOCKING]
        if (self.verdict == "FAIL") != bool(blocking):
            raise ValueError(
                "the verdict is FAIL only when a failure or critical finding did not pass"
            )
        return self


FootageKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,64}$")]
FootageLicense = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")]
FootageText = Annotated[str, Field(min_length=1, max_length=128)]
FootageProvider = Literal["pexels", "pixabay"]


class FootageRequestItem(Contract):
    id: FootageKey
    media_type: Literal["photo", "video"]
    queries: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=200)]], Field(min_length=1, max_length=5)
    ]
    licenses: Annotated[list[FootageLicense], Field(min_length=1, max_length=8)]
    orientation: Literal["portrait", "landscape", "square", "any"]
    providers: Annotated[list[FootageProvider], Field(min_length=1, max_length=2)]
    min_seconds: Annotated[int, Field(ge=1, le=120)] | None = None
    max_seconds: Annotated[int, Field(ge=1, le=120)] | None = None

    @model_validator(mode="after")
    def _no_duplicates(self) -> Self:
        if self.media_type == "photo" and (
            self.min_seconds is not None or self.max_seconds is not None
        ):
            raise ValueError("min_seconds and max_seconds are for a video item")
        if len(set(self.licenses)) != len(self.licenses):
            raise ValueError("licenses must be unique")
        if len(set(self.providers)) != len(self.providers):
            raise ValueError("providers must be unique")
        return self


class FootageRequestV1(Contract):
    schema_version: Literal[1]
    package_id: FootageText
    package_revision: FootageText
    round: Annotated[int, Field(ge=0, le=2)]
    items: Annotated[list[FootageRequestItem], Field(min_length=1, max_length=50)]


class FootageCandidate(Contract):
    sha256: Sha256Hex
    provider: FootageProvider
    source_url: Annotated[str, Field(max_length=2048, pattern=r"^https://[^\s?#]+$")]
    author: Annotated[str, Field(min_length=1, max_length=200)]
    license: FootageLicense
    media_type: Literal["photo", "video"]
    mime_type: Literal["image/jpeg", "image/png", "video/mp4"]
    width: Annotated[int, Field(ge=1)]
    height: Annotated[int, Field(ge=1)]
    size_bytes: Annotated[int, Field(ge=1, le=41943040)]
    duration_seconds: Annotated[float, Field(gt=0, le=3600)] | None = None

    @model_validator(mode="after")
    def _media_matches_type(self) -> Self:
        if self.media_type == "photo":
            if self.mime_type == "video/mp4" or self.duration_seconds is not None:
                raise ValueError("a photo is an image without a duration")
            if self.size_bytes > 8388608:
                raise ValueError("a photo is at most 8 MiB")
        elif self.mime_type != "video/mp4" or self.duration_seconds is None:
            raise ValueError("a video is video/mp4 and has a duration")
        return self


class FootageError(Contract):
    code: Literal[
        "footage.credential_missing",
        "footage.rate_limited",
        "footage.no_result",
        "footage.provider_error",
        "footage.video_unsupported",
    ]
    message: Annotated[str, Field(max_length=500)]


class FootageResultItem(Contract):
    id: FootageKey
    state: Literal["pending", "found", "failed"]
    candidates: Annotated[list[FootageCandidate], Field(min_length=1, max_length=3)] | None = None
    error: FootageError | None = None

    @model_validator(mode="after")
    def _state_matches_content(self) -> Self:
        has = (self.candidates is not None, self.error is not None)
        expected = {"pending": (False, False), "found": (True, False), "failed": (False, True)}
        if has != expected[self.state]:
            raise ValueError(f"an item in state {self.state} carries the matching content only")
        return self


class FootageResultV1(Contract):
    schema_version: Literal[1]
    request_id: UuidText
    package_id: FootageText
    package_revision: FootageText
    round: Annotated[int, Field(ge=0, le=2)]
    status: Literal["pending", "running", "done", "partial", "failed"]
    items: Annotated[list[FootageResultItem], Field(min_length=1, max_length=50)]


StudioMode = Literal["automatic", "assisted", "manual"]
StudioLanguage = Annotated[str, Field(max_length=35, pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")]


class StudioRequestV1(Contract):
    input_type: Literal["brief", "raw_script"]
    input_text: Annotated[str, Field(min_length=1, max_length=50000)]
    preset_key: Identifier
    mode: StudioMode | None = None
    language: StudioLanguage | None = None
    overrides: dict[str, Any] | None = None


class StudioVoiceProfile(Contract):
    """The voice recorded by a preset, including legacy profiles retained for older records.

    Only Libra is available for new synthesis; task execution rejects legacy F5 and Piper profiles.
    """

    engine: Literal["f5", "libra", "piper"]
    model: Annotated[str, Field(min_length=1, max_length=100)]
    voice: str | None = None
    nfe: Annotated[int, Field(ge=NFE_MIN, le=NFE_MAX)] | None = None

    @model_validator(mode="after")
    def _fits_engine(self) -> Self:
        if self.engine == "libra":
            ok = self.voice in LIBRA_VOICES and self.nfe is None
        else:
            ok = self.nfe is not None and self.voice is None
        if not ok:
            raise ValueError("the voice profile does not fit the engine")
        return self


class StudioPresetVoice(Contract):
    """The voice a preset may ask for: Libra only (decision D31).

    ``StudioVoiceProfile`` stays permissive so a record written before the change still reads; a
    preset is authored now, so it may not name an engine no worker offers any more.
    """

    engine: Literal["libra"]
    model: Annotated[str, Field(min_length=1, max_length=100)]
    voice: Annotated[str, Field(min_length=1, max_length=40)]

    @field_validator("voice")
    @classmethod
    def _offered_voice(cls, value: str) -> str:
        if value not in LIBRA_VOICES:
            raise ValueError("the voice is not offered")
        return value


class StudioPresetDefaults(Contract):
    model_config = ConfigDict(strict=True, extra="allow", frozen=True)

    gate_policy: StudioMode
    fps: Annotated[int, Field(ge=1, le=120)]
    width: Annotated[int, Field(ge=16)]
    height: Annotated[int, Field(ge=16)]
    target_seconds: Annotated[int, Field(ge=1)]
    language: StudioLanguage
    visual_profile: Annotated[str, Field(min_length=1)] | None = None
    voice: StudioPresetVoice | None = None


class StudioPresetV1(Contract):
    preset_key: Identifier
    title: Annotated[str, Field(min_length=1, max_length=200)]
    brand_id: Annotated[str, Field(min_length=1, max_length=100)]
    format: Literal["short", "long"]
    defaults: StudioPresetDefaults


StudioTaskKind = Literal["discover", "develop", "revise", "package", "translate", "scene_visual"]


class StudioMaterialFile(Contract):
    path: Annotated[str, Field(min_length=1, max_length=300)]
    sha256: Sha256Hex
    size: Annotated[int, Field(ge=0)]
    kind: Annotated[str, Field(min_length=1, max_length=64)]


class StudioClaimImageFallback(Contract):
    """The optional second image provider a runner may call when the first one fails."""

    base_url: Annotated[str, Field(min_length=1, max_length=200)]
    model: Annotated[str, Field(min_length=1, max_length=100)]
    api_key: Annotated[str, Field(min_length=1, max_length=8000)]


class StudioClaimImage(Contract):
    """The image router a picture task may call; the key travels only in the claim."""

    base_url: Annotated[str, Field(min_length=1, max_length=200)]
    model: Annotated[str, Field(min_length=1, max_length=100)]
    api_key: Annotated[str, Field(min_length=1, max_length=8000)]
    strategy: Literal["ai_first", "stock_first"]
    price_usd: Annotated[float, Field(ge=0, le=100)] | None = None
    fallback: StudioClaimImageFallback | None = None


class StudioClaimProduction(Contract):
    """The dashboard's production settings that apply to the claimed task (optional)."""

    image: StudioClaimImage | None = None
    renderer: Literal["hyperframes", "remotion"] | None = None


class StudioClaimV1(Contract):
    attempt_id: UuidText
    task_id: UuidText
    kind: StudioTaskKind
    generation: Annotated[int, Field(ge=1)]
    lease_expires_at: Annotated[str, Field(min_length=1)]
    timeout_seconds: Annotated[int, Field(ge=1)]
    video_id: Annotated[str, Field(min_length=1)] | None = None
    input: dict[str, Any]
    materialize: Annotated[list[StudioMaterialFile], Field(max_length=2000)]
    production: StudioClaimProduction | None = None


class StudioCompleteFile(Contract):
    path: Annotated[str, Field(min_length=1, max_length=300)]
    sha256: Sha256Hex
    media_type: Annotated[str, Field(min_length=1, max_length=128)]
    body: str | None = None


class StudioCompleteV1(Contract):
    generation: Annotated[int, Field(ge=1)]
    files: Annotated[list[StudioCompleteFile], Field(max_length=2000)]
    usage: dict[str, Any] | None = None
    reports: dict[str, Any] | None = None


class EditorialSubmissionFile(StudioCompleteFile):
    """One document of a submission. It is always text sent inline, never an uploaded asset."""

    body: Annotated[str, Field(min_length=1)]


SourceText = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]+$")]


class EditorialSource(Contract):
    """What the sender says about itself. Untrusted: kept for the audit trail, never acted on."""

    agent: SourceText
    agent_version: SourceText | None = None
    model: SourceText | None = None
    reference: SourceText | None = None


class EditorialSubmissionPicture(Contract):
    """One picture of a scene. Its bytes were uploaded before; the hash names them."""

    scene_id: Annotated[str, Field(pattern=r"^S[1-9][0-9]{0,3}$")]
    sha256: Sha256Hex
    type: Literal["photo", "ai_image"]
    credit: SourceText | None = None
    license: SourceText | None = None
    source_url: Annotated[str, Field(max_length=500, pattern=r"^https?://[!-~]+$")] | None = None


class EditorialSubmissionV1(Contract):
    schema_version: Literal[1]
    request: StudioRequestV1
    profile_key: Identifier | None = None
    files: Annotated[list[EditorialSubmissionFile], Field(min_length=1, max_length=64)]
    pictures: (
        Annotated[list[EditorialSubmissionPicture], Field(min_length=1, max_length=40)] | None
    ) = None
    source: EditorialSource | None = None


# ``visual-requirements`` carries its own base class so importing it never pulls in this module;
# every entry is still a strict pydantic model validated the same way.
MODELS: dict[tuple[str, int], type[BaseModel]] = {
    ("workflow-definition", 1): WorkflowDefinitionV1,
    ("workflow-definition", 2): WorkflowDefinitionV2,
    ("dispatch-message", 1): DispatchMessageV1,
    ("artifact-ref", 1): ArtifactRefV1,
    ("intake-request", 1): IntakeRequestV1,
    ("intake-request", 2): IntakeRequestV2,
    ("intake-result", 1): IntakeResultV1,
    ("qc-report", 1): QcReportV1,
    ("footage-request", 1): FootageRequestV1,
    ("footage-result", 1): FootageResultV1,
    ("studio-request", 1): StudioRequestV1,
    ("studio-preset", 1): StudioPresetV1,
    ("studio-claim", 1): StudioClaimV1,
    ("studio-complete", 1): StudioCompleteV1,
    ("editorial-submission", 1): EditorialSubmissionV1,
    ("visual-requirements", 1): VisualRequirementsV1,
}
