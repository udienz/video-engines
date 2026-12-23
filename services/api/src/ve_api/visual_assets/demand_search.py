"""Look for a free catalog model for one open demand, without a person and without a model call.

A Video draws its own objects, so nothing waits here. The search gives later Videos a better object:
it asks the built-in catalogs once per demand, imports the entry whose name the need states, and
puts it in the Demand Inbox. A person still approves it, because only the licence and the bytes can
be checked here, not whether the model looks right.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

from ve_api.studio import visuals
from ve_api.visual_assets import acquisition, sources
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_persistence import audit

log = logging.getLogger(__name__)

ACTOR = audit.Actor("system", "visual-asset-studio")
WAITING = "no_compatible_asset"  # what a new or reopened demand says


def _match(spec: visuals.Spec, limits: Any, get: Any) -> tuple[sources.Offering, list[str]] | None:
    """The first catalog entry whose whole name the need states, with its features covered."""
    concept = f" {visuals.normal(spec.concept)} "
    for source in sources.SOURCES.values():
        for offering in sources.browse(f"https://{source.hosts[0]}/", spec.concept, limits, get):
            name = visuals.normal(offering.title)
            if len(name) < 3 or f" {name} " not in concept or "glb" not in offering.formats:
                continue
            tags = [name, *(tag for tag in offering.tags if visuals.normal(tag) != name)][:16]
            known = {visuals.normal(tag) for tag in tags}
            if all(visuals.contains(known, feature) for feature in spec.features):
                return offering, tags
    return None


def search_one(deps: Any, now: datetime) -> bool:
    """Search the catalogs for the oldest demand nobody searched for yet."""
    with deps.engine.begin() as conn:
        if not visuals.flags()[1] or not acquisition.acquire_enabled(conn, deps.settings):
            return False
        # Claimed first, so a search that breaks is not repeated on every pass.
        row = conn.execute(
            text(
                "UPDATE visual_demand SET waiting_reason = 'catalog_search_failed', "
                "updated_at = :n WHERE id = (SELECT id FROM visual_demand WHERE state = 'open' "
                "AND waiting_reason = :w ORDER BY priority DESC, created_at LIMIT 1 "
                "FOR UPDATE SKIP LOCKED) RETURNING *"
            ),
            {"n": now, "w": WAITING},
        ).one_or_none()
    if row is None:
        return False
    spec = visuals.spec_of(row)
    found = None
    if visuals.model_could_serve(spec):
        limits = acquisition.limits_from_settings(deps.settings)
        bounds = acquisition.discovery_limits(deps, limits)
        fetcher = acquisition.catalog_fetch(deps)

        def get(url: str) -> Any:
            return fetcher(
                url,
                limit=limits.max_download_bytes,
                timeout=bounds.timeout,
                max_redirects=bounds.max_redirects,
                user_agent=sources.USER_AGENT,
            )

        found = _match(spec, bounds, get)
    with deps.engine.begin() as conn:
        if found is not None:
            offering, tags = found
            acquisition.create_acquisition(
                conn,
                body=acquisition.AcquireCreate(
                    url=offering.url, brief=spec.concept, demand_id=str(row.id)
                ),
                client_key=f"demand-{row.id}-{offering.source_id}",
                actor=ACTOR,
                now=now,
                settings=deps.settings,
                chosen={
                    "name": offering.title,
                    "tags": tags,
                    "category": visuals.catalog_category(spec.category),
                },
            )
        conn.execute(
            text("UPDATE visual_demand SET waiting_reason = :w, updated_at = :n WHERE id = :id"),
            {
                "w": "catalog_model_importing" if found else "no_catalog_model",
                "n": now,
                "id": row.id,
            },
        )
        audit.record(
            conn,
            actor=ACTOR,
            action="studio.visual.demand_searched",
            entity_type="visual_demand",
            entity_id=str(row.id),
            after={"match": found[0].url if found else None},
        )
    return True


def propose(
    engine: Engine, demand_id: UUID, version_id: UUID, actor: audit.Actor, now: datetime
) -> str:
    """Put the imported version in the Demand Inbox, or say why the demand refused it."""
    try:
        with engine.begin() as conn:
            visuals.attach_candidate(conn, demand_id, version_id, actor, now, "found in a catalog")
            state = "candidate_waits_for_review"
            conn.execute(
                text("UPDATE visual_demand SET waiting_reason = :w WHERE id = :id"),
                {"w": state, "id": demand_id},
            )
        return state
    except (ConflictError, NotFoundError, UnprocessableError) as exc:
        log.warning("demand %s refused version %s: %s", demand_id, version_id, exc.code)
        return str(exc.code)
