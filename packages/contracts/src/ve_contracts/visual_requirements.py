"""The visual requirements a session names for its own scenes (``visual-requirements.v1``).

A session writes ``videos/<video_id>/visual-requirements.json`` beside ``scenes.json``. The
document says what the script needs to show, never which asset to use: resolving a need is the
engine's job, and a need with no compatible asset becomes an Asset Demand instead of a failure.

What moves, and when, is the scene's own ``visual.choreography`` (``ve_contracts.choreography``).
The ``actions`` here only choose an asset that has those moving parts.

The model below mirrors ``schemas/visual-requirements.v1.schema.json``; the contract test keeps
both verdicts equal. Nothing here calls a model, and nothing here refuses a Video Idea: the fields
are free text apart from the identifiers the engine has to store.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SIDECAR_PATH = "visual-requirements.json"
Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]


class Contract(BaseModel):
    """Same strictness as the other contracts; defined here so importing this module never
    pulls in ``ve_contracts.models`` while that module is still being defined."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, populate_by_name=True)

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null(cls, data: Any) -> Any:
        if isinstance(data, dict):
            nulls = sorted(str(key) for key, value in data.items() if value is None)
            if nulls:
                raise ValueError(f"null is not allowed for: {', '.join(nulls)}")
        return data


MaxText = Annotated[str, Field(min_length=1, max_length=300)]
ShortText = Annotated[str, Field(min_length=1, max_length=120)]


class VisualRequirement(Contract):
    requirement_key: Identifier
    concept: MaxText
    category: Annotated[
        str, Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9 ._-]{0,63}$")
    ]
    scene_ids: Annotated[
        list[Annotated[str, Field(pattern=r"^S[1-9][0-9]{0,3}$")]],
        Field(min_length=1, max_length=64),
    ]
    shot_ids: Annotated[
        list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]], Field(max_length=128)
    ] = []
    required: bool = True
    projection: Literal["flat", "layered", "perspective", "any"] = "any"
    style: Annotated[str, Field(max_length=200)] | None = None
    features: Annotated[list[ShortText], Field(max_length=32)] = []
    actions: Annotated[list[ShortText], Field(max_length=32)] = []
    factuality: Literal["expressive", "documentary", "illustrative", "any"] = "any"
    preferred_formats: Annotated[
        list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9.]{0,15}$")]], Field(max_length=8)
    ] = []
    continuity_key: Identifier | None = None

    @field_validator("features", "actions")
    @classmethod
    def _no_repeats(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("repeats are not allowed")
        return value

    @field_validator("scene_ids", "shot_ids")
    @classmethod
    def _no_repeated_scopes(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("repeats are not allowed")
        return value


class VisualRequirementsV1(Contract):
    schema_version: Annotated[int, Field(ge=1)]
    requirements: Annotated[list[VisualRequirement], Field(min_length=1, max_length=256)]

    @field_validator("schema_version")
    @classmethod
    def _version_one(cls, value: int) -> int:
        if value != 1:
            raise ValueError("only schema_version 1 is known")
        return value
