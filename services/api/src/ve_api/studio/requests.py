"""Create a Studio request: store the input as given and queue a develop task.

Idempotent per (actor, key): the same body replays, a different body is a conflict.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from ve_api.studio import ingest
from ve_api.studio import profiles as studio_profiles
from ve_api.studio.models import RequestOutcome, StudioRequestV1
from ve_api.studio.preflight import inspect_request, preset_defaults
from ve_api.visual_assets.skills import SkillMeta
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
    digest: str | None = None,
    external: dict[str, Any] | None = None,
) -> RequestOutcome:
    """``forced_mode`` is set for agents: they run automatic only.

    ``external`` marks a request that arrives with its documents (``studio.external``): its develop
    task is born ``claimed``, so no runner can ever pick it up, and keeps what the sender said
    about itself. ``digest`` then covers the whole submission instead of the request alone.

    A profile is resolved once, here: its settings are merged under the explicit overrides and
    stored on the request. ``profile_key`` is provenance only, so a later profile edit never
    changes a request that was already made.
    """
    actor_id = f"{actor.type}:{actor.id}"
    digest = digest or _digest(body, profile_key)
    if (made := replayed(conn, actor, key, digest)) is not None:
        return made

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
    language = plan.language
    overrides = body.overrides or {}
    if "target_duration_seconds" not in overrides and plan.seconds != defaults["target_seconds"]:
        # The brief named the length; the session reads it from here.
        overrides = {**overrides, "target_duration_seconds": plan.seconds}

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
            "o": json.dumps(overrides),
            "h": digest,
            "sk": schedule_key,
            "pf": profile_key,
            "sh": shadow,
        },
    ).one_or_none()
    if row is None:  # a concurrent call with the same key won the insert
        made = replayed(conn, actor, key, digest)
        assert made is not None  # noqa: S101 - the row that won the insert is committed
        return made

    from ve_api.studio.visuals import library_illustrations, library_pictures, planning_assets

    shortlist = planning_assets(conn, body.input_text, plan.style)
    # A cartoon has its own look, so only the other styles take pictures of the library.
    real = plan.style in ("auto", "full-3d")
    offers = {
        "library_pictures": library_pictures(conn, body.input_text) if real else [],
        "library_illustrations": library_illustrations(conn, body.input_text) if real else [],
    }
    request_id: UUID = row.request_id
    conn.execute(
        text(
            "INSERT INTO studio_task (request_id, kind, status, input) "
            "VALUES (:r, 'develop', :s, CAST(:i AS jsonb))"
        ),
        {
            "r": request_id,
            "s": "queued" if external is None else "claimed",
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
                        {"target_platforms": defaults["_target_platforms"]}
                        if "_target_platforms" in defaults
                        else {}
                    ),
                    "visual_plan": plan.model_dump(
                        exclude={"blockers", "notes"}, exclude_none=True
                    ),
                    **({} if external is None else {"external": external}),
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
    return RequestOutcome(request_id, "accepted", None, replayed=False, notes=tuple(plan.notes))


def replayed(conn: Connection, actor: audit.Actor, key: str, digest: str) -> RequestOutcome | None:
    """The request this key already made, ``None`` when it is new, a conflict for another body."""
    row = conn.execute(
        text(
            "SELECT request_id, status, video_id, request_sha256 FROM studio_request "
            "WHERE actor = :a AND idempotency_key = :k"
        ),
        {"a": f"{actor.type}:{actor.id}", "k": key},
    ).one_or_none()
    if row is None:
        return None
    if row.request_sha256 != digest:
        raise ConflictError(
            "This idempotency key was used for a different request",
            code="studio.idempotency_conflict",
        )
    return RequestOutcome(row.request_id, row.status, row.video_id, replayed=True)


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
