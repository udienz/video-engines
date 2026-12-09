"""What is sent to a platform besides the video: where each value comes from.

The field set was agreed with the owner (issue #136, docs/architecture/publishing-adapters.md).
For each field, the first of these that has a value wins:

1. what the owner edited at handoff (``publication_plan.overrides``), except ``language`` and
   ``audio_language``, which are part of the video's identity and come from the handoff only;
2. what the editorial handoff says (``intake_record.package``);
3. the destination's default (``publishing_destination.defaults``), for the fields that have one.

A field with no value anywhere is not sent, so the platform applies its own default.
``made_for_kids`` is the destination's default only: it is a statement about the audience, and
the owner asked for it to be a setting, not part of the handoff.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ve_orchestrator.errors import UnprocessableError

LICENSES = ("standard", "creative_commons")

# What the handoff may carry.
TEXT_FIELDS = ("description", "language", "audio_language")
LIST_FIELDS = ("tags",)
CHOICE_FIELDS = {"license": LICENSES}
FLAG_FIELDS = ("embeddable", "public_stats_viewable", "contains_synthetic_media")
HANDOFF_FIELDS = (*TEXT_FIELDS, *LIST_FIELDS, *CHOICE_FIELDS, *FLAG_FIELDS)
# What the owner may edit at handoff: the language a video speaks is fixed at intake.
LOCKED_FIELDS = ("language", "audio_language")
EDITABLE_FIELDS = tuple(f for f in HANDOFF_FIELDS if f not in LOCKED_FIELDS)

# What a destination may hold a default for.
DEFAULT_FIELDS = (*CHOICE_FIELDS, *FLAG_FIELDS, "made_for_kids")

MAX_TAGS = 100
MAX_DESCRIPTION_BYTES = 5000  # YouTube counts bytes, not characters
MAX_TEXT = 5000


@dataclass(frozen=True)
class Metadata:
    description: str | None = None
    tags: tuple[str, ...] | None = None
    language: str | None = None
    audio_language: str | None = None
    license: str | None = None
    embeddable: bool | None = None
    public_stats_viewable: bool | None = None
    contains_synthetic_media: bool | None = None
    made_for_kids: bool | None = None


def _invalid(field: str, reason: str) -> UnprocessableError:
    return UnprocessableError(
        f"Not a valid value for {field}: {reason}",
        code="metadata.invalid",
        details={"field": field},
    )


def check(values: Mapping[str, Any], allowed: tuple[str, ...]) -> dict[str, Any]:
    """The values with their types checked. An unknown name or a wrong type is refused."""
    clean: dict[str, Any] = {}
    for field, value in values.items():
        if field not in allowed:
            raise _invalid(field, "unknown field")
        if field in TEXT_FIELDS:
            limit = MAX_DESCRIPTION_BYTES if field == "description" else MAX_TEXT
            if not isinstance(value, str) or len(value.encode()) > limit:
                raise _invalid(field, f"text of at most {limit} bytes")
        elif field in LIST_FIELDS:
            if (
                not isinstance(value, list)
                or len(value) > MAX_TAGS
                or not all(isinstance(v, str) and v.strip() for v in value)
                or len(set(value)) != len(value)
            ):
                raise _invalid(field, "a list of different, non-empty words")
        elif field in CHOICE_FIELDS:
            if value not in CHOICE_FIELDS[field]:
                raise _invalid(field, "one of " + ", ".join(CHOICE_FIELDS[field]))
        elif not isinstance(value, bool):
            raise _invalid(field, "true or false")
        clean[field] = value
    return clean


def check_overrides(values: Mapping[str, Any]) -> dict[str, Any]:
    return check(values, EDITABLE_FIELDS)


def check_defaults(values: Mapping[str, Any]) -> dict[str, Any]:
    return check(values, DEFAULT_FIELDS)


def _usable(values: Mapping[str, Any] | None, allowed: tuple[str, ...]) -> dict[str, Any]:
    """The values of ``allowed`` fields that pass the checks. A bad one is left out, not sent.

    The handoff was validated at intake, so this is defence in depth: one bad value must cost its
    own field and not every upload.
    """
    usable: dict[str, Any] = {}
    for field, value in (values or {}).items():
        if field not in allowed or value is None:
            continue
        try:
            usable.update(check({field: value}, allowed))
        except UnprocessableError:
            continue
    return usable


def resolve(
    overrides: Mapping[str, Any] | None,
    package: Mapping[str, Any] | None,
    defaults: Mapping[str, Any] | None,
) -> Metadata:
    """The value of every field, from the owner's edit, the handoff, or the destination."""
    layers = [
        _usable(overrides, EDITABLE_FIELDS),
        _usable(package, HANDOFF_FIELDS),
        _usable(defaults, DEFAULT_FIELDS),
    ]
    found: dict[str, Any] = {}
    for field in (*HANDOFF_FIELDS, "made_for_kids"):
        for layer in layers:
            if field in layer and layer[field] is not None:
                found[field] = layer[field]
                break
    if "tags" in found:
        found["tags"] = tuple(found["tags"])
    return Metadata(**found)
