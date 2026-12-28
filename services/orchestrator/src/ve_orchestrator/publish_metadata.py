"""What is sent to a platform besides the video: where each value comes from.

The field set was agreed with the owner (issue #136, docs/architecture/publishing-adapters.md).
For each field, the first of these that has a value wins:

1. what the owner edited at handoff (``publication_plan.overrides``), except ``language`` and
   ``audio_language``, which are part of the video's identity and come from the handoff only;
2. what the editorial handoff says (``intake_record.package``);
3. the destination's default (``publishing_destination.defaults``), for the fields that have one.

``playlist_id``, ``notify_subscribers`` and ``thumbnail`` are channel choices, not editorial
ones: the destination's default, or the owner's edit.

A field with no value anywhere is not sent, so the platform applies its own default.
``made_for_kids`` is the destination's default only: it is a statement about the audience, and
the owner asked for it to be a setting, not part of the handoff.

``share_to_feed`` and ``thumb_offset_ms`` are for Instagram only (docs/architecture/
publishing-adapters.md). The first is the destination's setting; the second may be edited per video.
Each adapter takes the fields its platform has and ignores the others.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ve_orchestrator.errors import UnprocessableError

LICENSES = ("standard", "creative_commons")

# What the handoff may carry.
TEXT_FIELDS = ("description", "language", "audio_language")
LIST_FIELDS = ("tags",)
CHOICE_FIELDS = {"license": LICENSES}
FLAG_FIELDS = ("embeddable", "public_stats_viewable", "contains_synthetic_media")
ID_FIELDS = {
    "category_id": re.compile(r"[0-9]{1,3}"),
    "playlist_id": re.compile(r"[A-Za-z0-9_-]{10,64}"),
}
CHANNEL_FLAGS = ("notify_subscribers", "thumbnail")
# Whole numbers with their smallest and largest value.
NUMBER_FIELDS = {"thumb_offset_ms": (0, 15 * 60 * 1000)}  # a Reel is at most 15 minutes
HANDOFF_FIELDS = (
    *TEXT_FIELDS,
    *LIST_FIELDS,
    *CHOICE_FIELDS,
    *FLAG_FIELDS,
    "category_id",
    "localizations",
)
# What the owner may edit at handoff: the language a video speaks is fixed at intake.
LOCKED_FIELDS = ("language", "audio_language")
CHANNEL_FIELDS = ("playlist_id", *CHANNEL_FLAGS, *NUMBER_FIELDS)
SETTING_FIELDS = ("made_for_kids", "share_to_feed")  # the destination's default only
EDITABLE_FIELDS = (
    *(f for f in HANDOFF_FIELDS if f not in (*LOCKED_FIELDS, "localizations")),
    *CHANNEL_FIELDS,
)

# What a destination may hold a default for.
DEFAULT_FIELDS = (*CHOICE_FIELDS, *FLAG_FIELDS, *SETTING_FIELDS, "category_id", *CHANNEL_FIELDS)

MAX_TAGS = 100
MAX_TAG_CHARS = 500  # YouTube's limit for all the tags of one video together
MAX_LOCALIZATIONS = 10
LANGUAGE = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})*")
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
    category_id: str | None = None
    playlist_id: str | None = None
    notify_subscribers: bool | None = None
    thumbnail: bool | None = None
    localizations: Mapping[str, Mapping[str, str]] | None = None
    share_to_feed: bool | None = None
    thumb_offset_ms: int | None = None


def tag_length(tags: Sequence[str]) -> int:
    """The length as YouTube counts it: commas between tags, quotes around a tag with a space."""
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(len(tags) - 1, 0)


def fit_tags(tags: Sequence[str]) -> tuple[str, ...]:
    """The first tags that fit. A long list loses its last tags instead of failing the upload."""
    kept = list(tags)
    while kept and tag_length(kept) > MAX_TAG_CHARS:
        kept.pop()
    return tuple(kept)


def _localized(value: Any) -> bool:
    return (
        isinstance(value, Mapping)
        and len(value) <= MAX_LOCALIZATIONS
        and all(
            isinstance(language, str)
            and LANGUAGE.fullmatch(language)
            and isinstance(item, Mapping)
            and set(item) <= {"title", "description"}
            and isinstance(item.get("title"), str)
            and 0 < len(item["title"]) <= 100
            and isinstance(item.get("description", ""), str)
            and len(item.get("description", "").encode()) <= MAX_DESCRIPTION_BYTES
            for language, item in value.items()
        )
    )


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
        elif field in ID_FIELDS:
            if not isinstance(value, str) or not ID_FIELDS[field].fullmatch(value):
                raise _invalid(field, "an ID of the platform")
        elif field in NUMBER_FIELDS:
            low, high = NUMBER_FIELDS[field]
            if type(value) is not int or not low <= value <= high:
                raise _invalid(field, f"a whole number from {low} to {high}")
        elif field == "localizations":
            if not _localized(value):
                raise _invalid(field, "a title and description for each language")
        elif not isinstance(value, bool):
            raise _invalid(field, "true or false")
        clean[field] = value
    return clean


def check_overrides(values: Mapping[str, Any]) -> dict[str, Any]:
    clean = check(values, EDITABLE_FIELDS)
    if tag_length(clean.get("tags", [])) > MAX_TAG_CHARS:
        raise _invalid("tags", f"at most {MAX_TAG_CHARS} characters in all")
    return clean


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
    for field in (*HANDOFF_FIELDS, *SETTING_FIELDS, *CHANNEL_FIELDS):
        for layer in layers:
            if field in layer and layer[field] is not None:
                found[field] = layer[field]
                break
    if "tags" in found:
        found["tags"] = fit_tags(found["tags"])
    return Metadata(**found)
