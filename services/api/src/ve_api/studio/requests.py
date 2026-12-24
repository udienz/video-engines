"""Create a Studio request: store the input as given and queue a develop task.

Idempotent per (actor, key): the same body replays, a different body is a conflict.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Connection, text

from ve_api.studio import ingest
from ve_api.studio import profiles as studio_profiles
from ve_api.studio.models import RequestOutcome, StudioRequestV1
from ve_api.studio.preflight import inspect_request, preset_defaults
from ve_api.visual_assets.skills import SkillMeta
from ve_contracts import science_templates
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_persistence import audit
from ve_shared.tokens import hash_token

AGENT_MODE = "automatic"


def _digest(body: StudioRequestV1, profile_key: str | None = None) -> str:
    payload = body.model_dump(exclude_none=True)
    if profile_key:  # the same key with another profile is another request, not a replay
        payload = {**payload, "profile_key": profile_key}
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hash_token(canonical)  # SHA-256 of the canonical text


def create_request(
    conn: Connection,
    *,
    actor: audit.Actor,
    key: str,
    body: StudioRequestV1,
    forced_mode: str | None = None,
    schedule_key: str | None = None,
    shadow: bool = False,
    profile_key: str | None = None,
    animation_2d_available: bool = False,
    animation_2_5d_available: bool = False,
    three_d_available: bool = False,
    skills: Sequence[SkillMeta] | None = None,
    locale: str = "id",
) -> RequestOutcome:
    """``forced_mode`` is set for agents: they run automatic only.

    A profile is resolved once, here: its settings are merged under the explicit overrides and
    stored on the request. ``profile_key`` is provenance only, so a later profile edit never
    changes a request that was already made.
    """
    actor_id = f"{actor.type}:{actor.id}"
    digest = _digest(body, profile_key)
    existing = conn.execute(
        text(
            "SELECT request_id, status, video_id, request_sha256 FROM studio_request "
            "WHERE actor = :a AND idempotency_key = :k"
        ),
        {"a": actor_id, "k": key},
    ).one_or_none()
    if existing is not None:
        return _replay(existing, digest)

    if profile_key:
        body, _profile = studio_profiles.apply_to_request(conn, body, profile_key)

    defaults = preset_defaults(conn, body)
    plan = inspect_request(
        defaults,
        body,
        forced_mode,
        animation_2d_available=animation_2d_available,
        animation_2_5d_available=animation_2_5d_available,
        three_d_available=three_d_available,
        skills=skills,
        locale=locale,
    )
    if plan.blockers:
        raise UnprocessableError(" ".join(plan.blockers), code="studio.visual_conflict")
    mode = forced_mode or body.mode or defaults["gate_policy"]
    language = body.language or defaults["language"]

    row = conn.execute(
        text(
            "INSERT INTO studio_request (actor_type, actor, idempotency_key, input_type, "
            "input_text, preset_key, mode, language, overrides, request_sha256, schedule_key, "
            "profile_key, shadow) VALUES (:t, :a, :k, :it, :text, :p, :m, :l, CAST(:o AS jsonb), "
            ":h, :sk, :pf, :sh) ON CONFLICT (actor, idempotency_key) DO NOTHING "
            "RETURNING request_id"
        ),
        {
            "t": actor.type,
            "a": actor_id,
            "k": key,
            "it": body.input_type,
            "text": body.input_text,
            "p": body.preset_key,
            "m": mode,
            "l": language,
            "o": json.dumps(body.overrides or {}),
            "h": digest,
            "sk": schedule_key,
            "pf": profile_key,
            "sh": shadow,
        },
    ).one_or_none()
    if row is None:  # a concurrent call with the same key won the insert
        existing = conn.execute(
            text(
                "SELECT request_id, status, video_id, request_sha256 FROM studio_request "
                "WHERE actor = :a AND idempotency_key = :k"
            ),
            {"a": actor_id, "k": key},
        ).one()
        return _replay(existing, digest)

    from ve_api.studio.visuals import library_illustrations, library_pictures, planning_assets

    shortlist = planning_assets(conn, body.input_text, plan.style)
    projection = {
        "full-3d": "perspective", "cartoon-2d": "flat", "cartoon-2.5d": "layered",
    }.get(plan.style)  # fmt: skip
    offers = {
        # Pictures only where a scene may show one; drawings wherever a scene is drawn by code.
        "library_pictures": library_pictures(conn, body.input_text) if projection is None else [],
        "library_illustrations": library_illustrations(conn, body.input_text)
        if projection is None
        else [],
        "science_templates": science_templates.find(body.input_text, projection),
    }
    request_id: UUID = row.request_id
    conn.execute(
        text(
            "INSERT INTO studio_task (request_id, kind, input) "
            "VALUES (:r, 'develop', CAST(:i AS jsonb))"
        ),
        {
            "r": request_id,
            "i": json.dumps(
                {
                    "request_id": str(request_id),
                    "input_type": body.input_type,
                    "local_visuals": shortlist,
                    **{key: offered for key, offered in offers.items() if offered},
                    # The names a new Video must not reuse. The server owns this list: a session
                    # cannot discover it from its own folder, and a repeated slug is refused.
                    "existing_slugs": ingest.existing_slugs(conn),
                    **(
                        {"target_platform": defaults["_target_platform"]}
                        if "_target_platform" in defaults
                        else {}
                    ),
                    "visual_plan": plan.model_dump(exclude={"blockers"}, exclude_none=True),
                }
            ),
        },
    )
    audit.record(
        conn,
        actor=actor,
        action="studio.request.created",
        entity_type="studio_request",
        entity_id=request_id,
        after={
            "preset_key": body.preset_key,
            "profile_key": profile_key,
            "mode": mode,
            "input_type": body.input_type,
            "visual_style": plan.style,
            "production_skill": plan.skill if plan.skill_digest else None,
        },
    )
    return RequestOutcome(request_id, "accepted", None, replayed=False)


def _replay(row: object, digest: str) -> RequestOutcome:
    if row.request_sha256 != digest:  # type: ignore[attr-defined]
        raise ConflictError(
            "This idempotency key was used for a different request",
            code="studio.idempotency_conflict",
        )
    return RequestOutcome(row.request_id, row.status, row.video_id, replayed=True)  # type: ignore[attr-defined]


def read_request(
    conn: Connection, request_id: UUID, actor: audit.Actor | None = None
) -> RequestOutcome:
    """An agent reads only its own requests (``actor``); the owner reads any."""
    row = conn.execute(
        text(
            "SELECT request_id, status, video_id FROM studio_request "
            "WHERE request_id = :r AND (CAST(:a AS text) IS NULL OR actor = :a)"
        ),
        {"r": request_id, "a": f"{actor.type}:{actor.id}" if actor else None},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such request", code="studio.request_not_found")
    return RequestOutcome(row.request_id, row.status, row.video_id, replayed=False)
