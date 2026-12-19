"""Code-defined, typed tool registry for acquisition (Wave F, F02).

The model proposes tool calls; this module decides whether a call exists, at which version, with
which arguments, and under which permissions the deterministic pipeline granted. Nothing here loads
plugins or executes code: every tool is a Pydantic input type beside a server-side function name
that the pipeline implements (plan section 26, F-A1/F-A3).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import UUID4, BaseModel, ConfigDict, Field, ValidationError

TOOL_CONTRACT_VERSION = "1"
FORBIDDEN_CAPABILITIES = frozenset(
    {
        "shell",
        "sql",
        "approval",
        "publication",
        "credentials",
        "install",
        "filesystem",
        "renderer",
        "production",
    }
)


class ToolError(ValueError):
    """A tool call refusal with a stable code."""

    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail or {}


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DiscoverSourceInput(ToolInput):
    url: Annotated[str, Field(min_length=8, max_length=2048, pattern=r"^https://")]
    brief: Annotated[str, Field(min_length=1, max_length=4000)]


class ReadSelectedResourceInput(ToolInput):
    source_id: UUID4
    path: Annotated[str, Field(min_length=1, max_length=512)]


class InspectLicenseInput(ToolInput):
    source_id: UUID4


class ProposeManifestInput(ToolInput):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    category: Annotated[str, Field(min_length=1, max_length=64)]
    files: list[dict[str, Any]] = Field(default_factory=list, max_length=50)


class ImportCandidateInput(ToolInput):
    artifact_id: UUID4
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    format: Annotated[str, Field(min_length=1, max_length=63)]


class ValidateCandidateInput(ToolInput):
    version_id: UUID4


class RequestPreviewInput(ToolInput):
    version_id: UUID4
    params: dict[str, Any] = Field(default_factory=dict)


class ReadPreviewEvidenceInput(ToolInput):
    job_id: UUID4


class AttachCandidateInput(ToolInput):
    version_id: UUID4
    demand_id: UUID4 | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    version: str
    description: str
    permissions: frozenset[str]
    handler: str
    input_model: type[ToolInput]

    def as_view(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "permissions": sorted(self.permissions),
            "input_schema": self.input_model.model_json_schema(),
        }


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec(
            "discover_source",
            TOOL_CONTRACT_VERSION,
            "List bounded public candidates for a source URL and brief",
            frozenset({"source:read"}),
            "acquire.discover",
            DiscoverSourceInput,
        ),
        ToolSpec(
            "read_selected_resource",
            TOOL_CONTRACT_VERSION,
            "Read one selected resource as untrusted data",
            frozenset({"source:read"}),
            "acquire.read_resource",
            ReadSelectedResourceInput,
        ),
        ToolSpec(
            "inspect_license",
            TOOL_CONTRACT_VERSION,
            "Read recorded licence evidence for a source",
            frozenset({"license:read"}),
            "acquire.inspect_license",
            InspectLicenseInput,
        ),
        ToolSpec(
            "propose_manifest",
            TOOL_CONTRACT_VERSION,
            "Propose asset metadata for owner review",
            frozenset({"manifest:write"}),
            "acquire.propose_manifest",
            ProposeManifestInput,
        ),
        ToolSpec(
            "import_candidate",
            TOOL_CONTRACT_VERSION,
            "Queue an import of an already-fetched candidate",
            frozenset({"candidate:write"}),
            "acquire.import_candidate",
            ImportCandidateInput,
        ),
        ToolSpec(
            "validate_candidate",
            TOOL_CONTRACT_VERSION,
            "Queue technical validation of a candidate version",
            frozenset({"candidate:validate"}),
            "acquire.validate_candidate",
            ValidateCandidateInput,
        ),
        ToolSpec(
            "request_preview",
            TOOL_CONTRACT_VERSION,
            "Queue a preview through the existing preview lifecycle",
            frozenset({"preview:request"}),
            "acquire.request_preview",
            RequestPreviewInput,
        ),
        ToolSpec(
            "read_preview_evidence",
            TOOL_CONTRACT_VERSION,
            "Read preview evidence of a finished preview job",
            frozenset({"preview:read"}),
            "acquire.read_preview",
            ReadPreviewEvidenceInput,
        ),
        ToolSpec(
            "attach_candidate",
            TOOL_CONTRACT_VERSION,
            "Link a candidate version to an existing demand",
            frozenset({"candidate:attach"}),
            "acquire.attach_candidate",
            AttachCandidateInput,
        ),
    )
}

DEFAULT_GRANTS: frozenset[str] = frozenset(
    {
        "source:read",
        "license:read",
        "manifest:write",
        "candidate:write",
        "candidate:validate",
        "preview:request",
        "preview:read",
        "candidate:attach",
    }
)


def registry_manifest() -> list[dict[str, Any]]:
    return [spec.as_view() for spec in TOOLS.values()]


def _check_spec(spec: ToolSpec) -> None:
    bad = spec.permissions & FORBIDDEN_CAPABILITIES
    if bad:
        raise ToolError(
            "tool.forbidden_permission",
            f"Tool {spec.name!r} declares forbidden capability {sorted(bad)}",
            {"tool": spec.name, "permissions": sorted(bad)},
        )


def validate_call(
    name: str,
    arguments: dict[str, Any],
    *,
    version: str | None = None,
    granted: frozenset[str] | set[str] = DEFAULT_GRANTS,
) -> tuple[ToolSpec, ToolInput]:
    """Resolve one proposed tool call and validate its typed arguments and permission."""
    spec = TOOLS.get(name)
    if spec is None:
        raise ToolError("tool.unknown", f"Tool {name!r} is not registered", {"tool": name})
    _check_spec(spec)
    if version is not None and version != spec.version:
        raise ToolError(
            "tool.version_mismatch",
            f"Tool {name!r} is version {spec.version}, not {version!r}",
            {"tool": name, "version": spec.version},
        )
    missing = spec.permissions - frozenset(granted)
    if missing:
        raise ToolError(
            "tool.permission_denied",
            f"Tool {name!r} requires {sorted(missing)}",
            {"tool": name, "missing": sorted(missing)},
        )
    try:
        parsed = spec.input_model.model_validate(arguments)
    except ValidationError as exc:
        raise ToolError(
            "tool.invalid_input",
            "The tool arguments do not match the registered schema",
            {"tool": name, "errors": exc.errors(include_url=False)},
        ) from exc
    return spec, parsed
