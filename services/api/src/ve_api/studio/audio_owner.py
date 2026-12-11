"""The owner's pronunciation lexicon of a Family.

The lexicon respells words for the voice only (editorial ``scripts/lexicon.py`` applies it when it
builds ``narration.script``). It is a Studio document of the Family, versioned like any other.
Changing it changes the narration script, so the audio is made again; the pictures are not. An
approved Video gets a new package at once.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from ve_api.owner_auth import CurrentOwner
from ve_api.studio import workflow
from ve_api.studio.owner import _refuse
from ve_api.studio.scene_owner import _studio_owned
from ve_orchestrator.errors import NotFoundError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

router = APIRouter(prefix="/v1/owner/studio", tags=["owner-studio-audio"])

MAX_ENTRIES = 500
Word = Annotated[str, Field(min_length=1, max_length=80)]


class Entry(BaseModel):
    from_: Word = Field(alias="from")
    to: Word
    case: bool = False

    model_config = {"populate_by_name": True}


class LexiconBody(BaseModel):
    entries: Annotated[list[Entry], Field(max_length=MAX_ENTRIES)]


class LexiconView(BaseModel):
    version: int
    entries: list[Entry]


class LexiconSaved(BaseModel):
    version: int
    repackage: bool


def _path(slug: str) -> str:
    return f"families/{slug}/lexicon.json"


def _slug(conn: Any, video_id: str) -> str:
    return str(
        conn.execute(
            text(
                "SELECT f.family_slug FROM studio_video v JOIN studio_family f USING (family_id) "
                "WHERE v.video_id = :v"
            ),
            {"v": video_id},
        ).scalar_one()
    )


@router.get("/videos/{video_id}/lexicon")
def read_lexicon(request: Request, video_id: str, who: CurrentOwner) -> LexiconView:
    with request.app.state.engine.connect() as conn:
        found = conn.execute(
            text("SELECT family_id FROM studio_video WHERE video_id = :v"), {"v": video_id}
        ).scalar_one_or_none()
        if found is None:
            raise NotFoundError("No such Studio video", code="studio.video_not_found")
        row = conn.execute(
            text(
                "SELECT version, body FROM studio_document WHERE scope_type = 'family' "
                "AND scope_id = :s AND path = :p ORDER BY version DESC LIMIT 1"
            ),
            {"s": _slug(conn, video_id), "p": _path(_slug(conn, video_id))},
        ).one_or_none()
    if row is None:
        return LexiconView(version=0, entries=[])
    return LexiconView(
        version=row.version, entries=LexiconBody.model_validate_json(row.body).entries
    )


@router.put("/videos/{video_id}/lexicon")
def save_lexicon(
    request: Request, video_id: str, body: LexiconBody, who: CurrentOwner
) -> LexiconSaved:
    now = utcnow()
    seen: set[tuple[str, bool]] = set()
    for entry in body.entries:
        key = (entry.from_ if entry.case else entry.from_.casefold(), entry.case)
        if key in seen:
            raise _refuse(f"{entry.from_!r} appears twice", "studio.lexicon_duplicate")
        seen.add(key)
    document = json.dumps(
        {"entries": [e.model_dump(by_alias=True) for e in body.entries]},
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    )
    with request.app.state.engine.begin() as conn:
        video = _studio_owned(conn, video_id)
        slug = _slug(conn, video_id)
        path = _path(slug)
        last = conn.execute(
            text(
                "SELECT version, body FROM studio_document WHERE scope_type = 'family' "
                "AND scope_id = :s AND path = :p ORDER BY version DESC LIMIT 1"
            ),
            {"s": slug, "p": path},
        ).one_or_none()
        if last is not None and last.body == document:
            return LexiconSaved(version=last.version, repackage=False)
        version = (last.version if last else 0) + 1
        conn.execute(
            text(
                "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, "
                "media_type, body, body_sha256, created_by) VALUES ('family', :s, :p, :n, "
                "'lexicon', 'application/json', :b, :h, :by)"
            ),
            {
                "s": slug,
                "p": path,
                "n": version,
                "b": document,
                "h": hashlib.sha256(document.encode()).hexdigest(),
                "by": f"{who.actor.type}:{who.actor.id}",
            },
        )
        repackage = False
        if video.editorial_status in ("approved", "approved_for_handoff"):
            busy = conn.execute(
                text(
                    "SELECT 1 FROM studio_task WHERE video_id = :v AND kind = 'package' "
                    "AND status IN ('queued', 'claimed')"
                ),
                {"v": video_id},
            ).first()
            if busy is None:
                workflow.enqueue_package(conn, video_id, now)
                repackage = True
        audit.record(
            conn,
            actor=who.actor,
            action="studio.lexicon.saved",
            entity_type="studio_family",
            entity_id=slug,
            after={"version": version, "entries": len(body.entries), "repackage": repackage},
        )
    return LexiconSaved(version=version, repackage=repackage)
