"""The owner's pronunciation lexicon of a Family.

The lexicon respells words for the voice only (editorial ``scripts/lexicon.py`` applies it when it
builds ``narration.script``). It is a Studio document of the Family, versioned like any other.
Changing it changes the narration script, so the audio is made again; the pictures are not. An
approved Video gets a new package at once.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text

from ve_api import auth_state
from ve_api.owner_auth import CurrentOwner
from ve_api.studio import voice_preview, workflow
from ve_api.studio.owner import _refuse, _studio_owned
from ve_contracts.narration import SCRIPT_TYPE
from ve_orchestrator import artifacts
from ve_orchestrator.errors import NotFoundError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.instance_inputs import InstanceAsset
from ve_orchestrator.instances import create_instance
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


class PreviewBody(BaseModel):
    text: Annotated[str, Field(min_length=1, max_length=voice_preview.MAX_TEXT)]


class PreviewStarted(BaseModel):
    instance_id: UUID


class PreviewStatus(BaseModel):
    state: str
    task_state: str
    ready: bool
    reason: str | None = None


def _voice_and_lexicon(
    conn: Any, video_id: str
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    row = conn.execute(
        text(
            "SELECT p.defaults->'voice' AS voice, v.language, f.family_slug "
            "FROM studio_video v JOIN studio_preset p USING (preset_key) "
            "JOIN studio_family f USING (family_id) WHERE v.video_id = :v"
        ),
        {"v": video_id},
    ).one_or_none()
    if row is None:
        raise NotFoundError("No such Studio video", code="studio.video_not_found")
    if not row.voice:
        raise _refuse("The preset has no voice profile", "studio.no_voice_profile")
    body = conn.execute(
        text(
            "SELECT body FROM studio_document WHERE scope_type = 'family' AND scope_id = :s "
            "AND path = :p ORDER BY version DESC LIMIT 1"
        ),
        {"s": row.family_slug, "p": _path(row.family_slug)},
    ).scalar_one_or_none()
    entries = (
        [e.model_dump(by_alias=True) for e in LexiconBody.model_validate_json(body).entries]
        if body
        else []
    )
    return row.voice, row.language, entries


@router.post("/videos/{video_id}/voice-preview", status_code=201)
async def start_preview(
    request: Request, video_id: str, body: PreviewBody, who: CurrentOwner
) -> PreviewStarted:
    """Speak a short text in the preset's voice, with the Family's lexicon applied."""
    return await asyncio.to_thread(_start_preview, request, video_id, body, who)


def _start_preview(request: Request, video_id: str, body: PreviewBody, who: Any) -> PreviewStarted:
    engine, store, settings = (
        request.app.state.engine,
        request.app.state.store,
        request.app.state.storage,
    )
    with engine.connect() as conn:
        voice, language, entries = _voice_and_lexicon(conn, video_id)
        owner = auth_state.workflow_owner(conn, request.app.state.settings) or who.subject
        busy = conn.execute(
            text(
                "SELECT 1 FROM workflow_instance WHERE request->>'studio_voice_preview' = :v "
                "AND state NOT IN ('SUCCEEDED', 'FAILED', 'CANCELLED') LIMIT 1"
            ),
            {"v": video_id},
        ).first()
    if busy:
        raise _refuse("A preview of this Video is still running", "studio.preview_running")
    script = voice_preview.script_bytes(language, voice_preview.spoken(body.text.strip(), entries))
    sha = hashlib.sha256(script).hexdigest()
    key = voice_preview.ensure_published(engine, voice, owner)
    upload = store.upload(settings.max_artifact_bytes)
    try:
        upload.write(script)
        stored = artifacts.register_asset(
            engine,
            settings,
            upload,
            upload.seal(),
            artifact_type=SCRIPT_TYPE,
            media_type="application/json",
            actor=who.actor,
        )
    finally:
        upload.abort()
    with engine.begin() as conn:
        instance_id = create_instance(
            conn,
            key,
            actor=who.actor,
            request={
                "studio_voice_preview": video_id,
                "text_sha256": hashlib.sha256(body.text.encode()).hexdigest(),
            },
            assets=[
                InstanceAsset(f"preview-{sha[:12]}", stored.artifact_id, sha, "narration-script")
            ],
            storage_provider=settings.provider,
        )
        audit.record(
            conn,
            actor=who.actor,
            action="studio.voice_preview",
            entity_type="studio_video",
            entity_id=video_id,
            after={"instance_id": str(instance_id), "workflow": key},
        )
    return PreviewStarted(instance_id=instance_id)


@router.get("/voice-previews/{instance_id}")
def preview_status(request: Request, instance_id: UUID, who: CurrentOwner) -> PreviewStatus:
    with request.app.state.engine.connect() as conn:
        found = voice_preview.status(conn, instance_id)
    if found is None:
        raise NotFoundError("No such preview", code="studio.preview_not_found")
    return PreviewStatus(**{k: found[k] for k in ("state", "task_state", "ready", "reason")})


@router.get("/voice-previews/{instance_id}/audio", response_model=None)
def preview_audio(request: Request, instance_id: UUID, who: CurrentOwner) -> Response:
    with request.app.state.engine.connect() as conn:
        found = voice_preview.status(conn, instance_id)
        if found is None or not found["ready"]:
            raise NotFoundError("The preview is not ready", code="studio.preview_not_ready")
        object_key = conn.execute(
            text("SELECT object_key FROM artifact WHERE id = :a"), {"a": found["artifact_id"]}
        ).scalar_one()
    wav = voice_preview.first_wav(request.app.state.store.readable_path(object_key))
    if wav is None:
        raise UnprocessableError("The narration holds no audio", code="studio.preview_empty")
    return Response(
        wav,
        media_type="audio/wav",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"},
    )
