"""Owner-managed editorial profiles: named editorial and production settings over a preset.

A profile is not a second preset. It is a bundle of choices the owner reuses (category, editorial
instructions, duration, visual style, production skill, destination, language, mode) validated
against the format of one active preset from video-editorial. Nothing here is seeded from Git and
the preset sync never reads this table.

One resolver serves both entry points: ``apply_to_request`` for Create Video and the scheduled
path, and ``schedule_configuration`` for a schedule's stored snapshot. The effective values are
written into ``studio_request.overrides`` / ``studio_schedule.configuration`` when the profile is
used, so editing a profile never rewrites work already created from it.

The keys a profile may carry are only those with a downstream consumer: the request overrides
``inspect_request`` reads (target_duration_seconds, editorial_direction, content_category,
visual_style, production_skill, destination_id), plus the request columns ``language`` and
``mode``. Anything else is rejected instead of stored and ignored.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from ve_api.studio.models import StudioRequestV1
from ve_api.studio.preflight import LONG_LIMIT_HELP, duration_bounds
from ve_api.studio.skills import selectable as skill_selectable
from ve_api.studio.skills import selected as selected_skill
from ve_api.studio.skills import style_conflict
from ve_api.visual_assets.skills import SkillMeta
from ve_contracts.models import StudioLanguage, StudioMode
from ve_contracts.narration import LIBRA_LANGUAGES
from ve_orchestrator import destinations
from ve_orchestrator.errors import NotFoundError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.publication import UPLOAD_PLATFORMS
from ve_persistence import audit

# The values ``preflight.STYLES`` accepts; a test keeps the two in step.
Style = Literal["auto", "cartoon-2d", "cartoon-2.5d", "full-3d"]


class StudioProfileConfig(BaseModel, extra="forbid"):
    """The settings a profile may carry. Unknown keys are refused, never stored and ignored."""

    category: Annotated[str, Field(min_length=1, max_length=150)] | None = None
    editorial_instructions: Annotated[str, Field(min_length=1, max_length=5000)] | None = None
    target_duration_seconds: Annotated[int, Field(strict=True)] | None = None
    visual_style: Style | None = None
    production_skill: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    destination_id: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    language: StudioLanguage | None = None
    mode: StudioMode | None = None


def new_key() -> str:
    """A stable id independent of the title, so renaming a profile never breaks a reference."""
    return f"p_{uuid4().hex[:12]}"


def load(conn: Connection, profile_key: str, *, active_only: bool = True) -> dict[str, Any]:
    """The profile with its base preset. Raises when it cannot be used for new work."""
    row = (
        conn.execute(
            text(
                "SELECT p.profile_key, p.title, p.preset_key, p.configuration, p.archived_at, "
                "p.created_at, p.updated_at, pr.title AS preset_title, pr.format, pr.brand_id, "
                "pr.defaults AS preset_defaults, pr.active AS preset_active "
                "FROM studio_profile p JOIN studio_preset pr USING (preset_key) "
                "WHERE p.profile_key = :k"
            ),
            {"k": profile_key},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise NotFoundError("No such profile", code="studio.profile_not_found")
    found = dict(row)
    if active_only:
        if found["archived_at"] is not None:
            raise UnprocessableError(
                "This profile is archived. Restore it before using it.",
                code="studio.profile_archived",
            )
        if not found["preset_active"]:
            raise UnprocessableError(
                f"The preset {found['preset_key']} of this profile is no longer active. "
                "Pick another preset for the profile, or wait for the editorial sync.",
                code="studio.profile_preset_inactive",
            )
    return found


def list_all(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        text(
            "SELECT p.profile_key, p.title, p.preset_key, p.configuration, p.archived_at, "
            "p.created_at, p.updated_at, pr.title AS preset_title, pr.format, pr.brand_id, "
            "pr.defaults AS preset_defaults, pr.active AS preset_active "
            "FROM studio_profile p JOIN studio_preset pr USING (preset_key) "
            "ORDER BY p.archived_at NULLS FIRST, p.title, p.profile_key"
        )
    ).mappings()
    return [dict(row) for row in rows]


def request_overrides(configuration: dict[str, Any]) -> dict[str, Any]:
    """The effective request overrides a profile carries, in the vocabulary Studio already reads."""
    values = {
        "production_skill": configuration.get("production_skill"),
        "content_category": configuration.get("category"),
        "visual_style": configuration.get("visual_style"),
        "destination_id": configuration.get("destination_id"),
        "editorial_direction": configuration.get("editorial_instructions"),
        "target_duration_seconds": configuration.get("target_duration_seconds"),
    }
    return {key: value for key, value in values.items() if value is not None}


SCHEDULE_KEYS = (
    "category",
    "editorial_instructions",
    "target_duration_seconds",
    "visual_style",
    "destination_id",
    "language",
)


def schedule_configuration(configuration: dict[str, Any]) -> dict[str, Any]:
    """The schedule configuration a profile carries. Skill and mode are schedule columns."""
    return {key: configuration[key] for key in SCHEDULE_KEYS if configuration.get(key) is not None}


def apply_to_request(
    conn: Connection, body: StudioRequestV1, profile_key: str
) -> tuple[StudioRequestV1, dict[str, Any]]:
    """Preset defaults → profile → explicit overrides: the profile supplies, the body decides.

    The request keeps naming its own preset; a profile for another preset is a mistake, not
    something to silently override, because the profile's duration and destination belong to a
    brand and a format.
    """
    profile = load(conn, profile_key)
    if profile["preset_key"] != body.preset_key:
        raise UnprocessableError(
            f"Profile {profile['title']} belongs to preset {profile['preset_key']}, "
            f"not {body.preset_key}. Choose the profile's preset or another profile.",
            code="studio.profile_preset_mismatch",
        )
    configuration = dict(profile["configuration"] or {})
    overrides = {**request_overrides(configuration), **(body.overrides or {})}
    fields: dict[str, Any] = {"overrides": overrides}
    if body.language is None and configuration.get("language"):
        fields["language"] = configuration["language"]
    if body.mode is None and configuration.get("mode"):
        fields["mode"] = configuration["mode"]
    return body.model_copy(update=fields), profile


def validate(
    conn: Connection,
    *,
    preset: dict[str, Any],
    config: StudioProfileConfig,
    skills: list[SkillMeta] | None,
) -> dict[str, Any]:
    """Check a profile against its preset before it is stored.

    A wrong type, an unknown key, an out-of-range duration, a destination of another brand and an
    unsupported language are configuration errors. A skill missing from the installed bundle is a
    temporary state of this host and is reported with its own code, the same one the schedule
    selector uses.
    """
    values = config.model_dump(exclude_none=True)
    if values.get("target_duration_seconds") is not None:
        low, high = duration_bounds(conn, str(preset["format"]))
        seconds = values["target_duration_seconds"]
        if not low <= seconds <= high:
            raise UnprocessableError(
                f"Durasi harus {low} sampai {high} detik untuk format {preset['format']}."
                + (f" {LONG_LIMIT_HELP[0]}" if preset["format"] == "long" else ""),
                code="studio.duration_out_of_bounds",
            )
    if values.get("language") is not None:
        code = str(values["language"]).split("-")[0].lower()
        if code not in LIBRA_LANGUAGES:
            raise UnprocessableError(
                f"Bahasa {values['language']} belum didukung mesin suara.",
                code="studio.language_unsupported",
            )
    destination_id = values.get("destination_id")
    if destination_id is not None and not _ready_destination(conn, destination_id, preset):
        raise UnprocessableError(
            "Select a ready destination for this preset's brand",
            code="studio.destination_unavailable",
        )
    skill = selected_skill(values.get("production_skill"))
    if skill is not None:
        meta = next((item for item in skills or () if item.name == skill), None)
        if meta is None or not meta.user_invocable:
            raise UnprocessableError(
                f"{skill} is not an installed production skill",
                code="studio.production_skill_unknown",
            )
        if not skill_selectable(meta):
            raise UnprocessableError(
                f"{skill} is not verified in the runner bundle",
                code="studio.production_skill_unverified",
            )
        if conflict := style_conflict(meta, values.get("visual_style")):
            raise UnprocessableError(conflict, code="studio.visual_conflict")
        values["production_skill"] = skill
    else:
        values.pop("production_skill", None)
    if values.get("visual_style") == "auto":
        values.pop("visual_style")  # Automatic is the absence of a choice
    return values


def _ready_destination(conn: Connection, destination_id: str, preset: dict[str, Any]) -> bool:
    return any(
        item.id == destination_id
        and item.brand_id == preset["brand_id"]
        and item.platform in UPLOAD_PLATFORMS
        and item.readiness == "ready"
        for item in destinations.list_all(conn)
    )


def create(
    conn: Connection,
    *,
    actor: audit.Actor,
    title: str,
    preset_key: str,
    values: dict[str, Any],
    profile_key: str | None = None,
) -> dict[str, Any]:
    key = profile_key or new_key()
    conn.execute(
        text(
            "INSERT INTO studio_profile (profile_key, title, preset_key, configuration) "
            "VALUES (:k, :t, :p, CAST(:c AS jsonb))"
        ),
        {"k": key, "t": title, "p": preset_key, "c": _json(values)},
    )
    audit.record(
        conn,
        actor=actor,
        action="studio.profile.created",
        entity_type="studio_profile",
        entity_id=key,
        after={"title": title, "preset_key": preset_key, "configuration": values},
    )
    return load(conn, key, active_only=False)


def update(
    conn: Connection,
    *,
    actor: audit.Actor,
    profile_key: str,
    title: str,
    preset_key: str,
    values: dict[str, Any],
) -> dict[str, Any]:
    before = load(conn, profile_key, active_only=False)
    if before["archived_at"] is not None:
        raise UnprocessableError(
            "A profile is archived, not edited. Restore it first.",
            code="studio.profile_archived",
        )
    conn.execute(
        text(
            "UPDATE studio_profile SET title = :t, preset_key = :p, configuration = CAST(:c AS "
            "jsonb), updated_at = :now WHERE profile_key = :k"
        ),
        {"k": profile_key, "t": title, "p": preset_key, "c": _json(values), "now": utcnow()},
    )
    audit.record(
        conn,
        actor=actor,
        action="studio.profile.updated",
        entity_type="studio_profile",
        entity_id=profile_key,
        before={
            "title": before["title"],
            "preset_key": before["preset_key"],
            "configuration": before["configuration"],
        },
        after={"title": title, "preset_key": preset_key, "configuration": values},
    )
    return load(conn, profile_key, active_only=False)


def duplicate(
    conn: Connection, *, actor: audit.Actor, profile_key: str, title: str | None = None
) -> dict[str, Any]:
    source = load(conn, profile_key, active_only=False)
    copy_title = title or f"{source['title']} (salinan)"
    return create(
        conn,
        actor=actor,
        title=copy_title[:200],
        preset_key=source["preset_key"],
        values=dict(source["configuration"] or {}),
    )


def archive(conn: Connection, *, actor: audit.Actor, profile_key: str) -> dict[str, Any]:
    """Archive, never delete: Videos and schedules made from it keep their snapshot."""
    row = conn.execute(
        text(
            "UPDATE studio_profile SET archived_at = coalesce(archived_at, :now), "
            "updated_at = :now WHERE profile_key = :k RETURNING archived_at"
        ),
        {"k": profile_key, "now": utcnow()},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such profile", code="studio.profile_not_found")
    audit.record(
        conn,
        actor=actor,
        action="studio.profile.archived",
        entity_type="studio_profile",
        entity_id=profile_key,
    )
    return load(conn, profile_key, active_only=False)


def restore(conn: Connection, *, actor: audit.Actor, profile_key: str) -> dict[str, Any]:
    row = conn.execute(
        text(
            "UPDATE studio_profile SET archived_at = NULL, updated_at = :now "
            "WHERE profile_key = :k RETURNING profile_key"
        ),
        {"k": profile_key, "now": utcnow()},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such profile", code="studio.profile_not_found")
    audit.record(
        conn,
        actor=actor,
        action="studio.profile.restored",
        entity_type="studio_profile",
        entity_id=profile_key,
    )
    return load(conn, profile_key, active_only=False)


def _json(values: dict[str, Any]) -> str:
    return json.dumps(values)
