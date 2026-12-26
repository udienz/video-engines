"""The AI pictures Studio already made, kept in the visual library so they can be used again.

Only files that exist are imported: a picture whose file is gone stays gone, and nothing here ever
asks a model for a new one. The coordinator adds one picture per pass, for the Videos of the past
and for every Video that is approved later.

What keeps them from doing harm:

* they carry the kind ``ai_image`` with the model, the prompt and the Video they were made for,
  and they are offered in a list of their own (``visuals.library_illustrations``), never as a photo
  or as evidence;
* a model whose terms we have not read (``RIGHTS``) gives a draft without a licence, which is
  visible and is never offered. So does a picture its Video did not use in the end;
* the keywords are the words of the Video's own subject, so the picture of one legend is not
  offered for another, and a picture stops being offered after ``visuals.ILLUSTRATION_VIDEOS`` uses.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import time
from datetime import UTC, datetime
from typing import Any

from PIL import Image
from sqlalchemy import Connection, text

from ve_api.visual_assets import imports, registry, science, storage
from ve_persistence import audit

log = logging.getLogger(__name__)

SEED = audit.Actor("system", "ai-picture-library")
LOCK_KEY = "visual-asset-generated"
KIND = "ai_image"
CATEGORY = "illustration.ai"

# Models whose terms allow commercial use of what they make: name, licence, and where it is stated.
# A picture of any other model is kept as a draft until its terms have been read and added here.
RIGHTS: dict[str, tuple[str, str, str]] = {
    "cf/@cf/black-forest-labs/flux-1-schnell": (
        "FLUX.1 [schnell]",
        "Apache-2.0",
        "https://huggingface.co/black-forest-labs/FLUX.1-schnell",
    ),
    "sd15-local": (
        "Stable Diffusion 1.5",
        "CreativeML-OpenRAIL-M",
        "https://huggingface.co/spaces/CompVis/stable-diffusion-license",
    ),
    "qwen-image-3.0-pro": (
        "Qwen-Image 3.0 Pro",
        "Alibaba-Cloud-Model-Studio-Terms",
        "https://www.alibabacloud.com/help/en/legal/latest/"
        "alibaba-cloud-international-website-product-terms-of-service-v-3-8-0",
    ),
}

_ROW = re.compile(r"^\|\s*(?P<ref>[^|]+?)\s*\|.*?`(?P<sha>[0-9a-f]{64})`", re.MULTILINE)
# How a title asks its question; it says nothing about the subject.
_QUESTIONS = {"bagaimana jika", "what if"}
_retry: dict[str, float] = {}

# One row per picture file the registry does not hold, the copy in use first.
_PENDING = text(
    "SELECT * FROM (SELECT DISTINCT ON (x.sha256) x.sha256, x.object_key, a.scope_id AS video_id, "
    "a.scene_id, a.path, a.created_at, a.provenance, f.title, v.editorial_status, v.language, "
    "a.superseded_by IS NULL AND a.candidate_of IS NULL AS current "
    "FROM studio_asset a JOIN artifact x ON x.id = a.artifact_id AND x.state = 'PROMOTED' "
    "JOIN studio_video v ON v.video_id = a.scope_id JOIN studio_family f USING (family_id) "
    "WHERE a.scope_type = 'video' AND a.provenance->>'generator' = 'ai' "
    "AND v.editorial_status IN ('approved', 'approved_for_handoff', 'on_hold') "
    "AND NOT EXISTS (SELECT 1 FROM visual_asset_version k WHERE k.sha256 = x.sha256) "
    "ORDER BY x.sha256, (a.superseded_by IS NULL AND a.candidate_of IS NULL) DESC, a.created_at"
    ") p ORDER BY p.created_at, p.sha256"
)


def _document(conn: Connection, video_id: str, name: str) -> str:
    return str(
        conn.execute(
            text(
                "SELECT body FROM studio_document WHERE scope_type = 'video' AND scope_id = :v "
                "AND path = :p ORDER BY version DESC LIMIT 1"
            ),
            {"v": video_id, "p": f"videos/{video_id}/{name}"},
        ).scalar()
        or ""
    )


def keywords(title: str, tags: list[str]) -> list[str]:
    """The tags that name the Video's own subject; the first tag when none is in its title."""
    from ve_api.studio.visuals import normal

    words = set(normal(title).split())
    named = [tag for tag in tags if normal(tag) and normal(tag) not in _QUESTIONS]
    return [tag for tag in named if set(normal(tag).split()) <= words] or named[:1]


def _facts(conn: Connection, row: Any) -> tuple[list[str], bool]:
    """The keywords of a picture, and whether a scene of its Video shows it."""
    try:
        scenes = json.loads(_document(conn, row.video_id, "scenes.json"))
        tags = [str(tag) for tag in (scenes.get("publish") or {}).get("tags") or []]
        shown = {ref for scene in scenes["scenes"] for ref in scene.get("assets") or []}
    except (ValueError, KeyError, TypeError, AttributeError):
        tags, shown = [], set()
    manifest = _document(conn, row.video_id, "assets/ASSET-MANIFEST.md")
    refs = {m["ref"] for m in _ROW.finditer(manifest) if m["sha"] == row.sha256}
    slug = row.video_id.split("_", 1)[0]
    return keywords(f"{slug} {row.title}", tags), row.current and bool(refs & shown)


def adopt_one(deps: imports.Deps) -> str | None:
    """Import the next AI picture the registry does not hold. Returns its digest, or None."""
    now = time.monotonic()
    with deps.engine.connect() as conn:
        row = next((r for r in conn.execute(_PENDING) if _retry.get(r.sha256, 0) <= now), None)
        if (
            row is None
            or not conn.execute(
                text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": LOCK_KEY}
            ).scalar()
        ):
            return None
        try:
            tags, used = _facts(conn, row)
            body = storage.readable_path(deps.store, row.object_key).read_bytes()
            if hashlib.sha256(body).hexdigest() != row.sha256:
                raise ValueError("the stored file no longer matches its checksum")
            _register(deps, row, body, tags, used)
        except (OSError, ValueError) as exc:
            _retry[row.sha256] = now + science.RETRY_SECONDS
            log.warning("AI picture %s was not added: %s", row.sha256[:12], exc)
            return None
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": LOCK_KEY})
            conn.commit()
    return str(row.sha256)


def _register(deps: imports.Deps, row: Any, body: bytes, tags: list[str], used: bool) -> None:
    now = datetime.now(UTC)
    model = str(row.provenance.get("model") or "unknown")
    prompt = str(row.provenance.get("prompt") or "")
    rights = RIGHTS.get(model)
    scene = f" ({row.scene_id})" if row.scene_id else ""
    title = f"{row.title.replace('/', ' ')[:150]}{scene}"
    names = {"id": f"Ilustrasi AI: {title}", "en": f"AI illustration: {title}"}
    with Image.open(io.BytesIO(body)) as image:
        width, height = image.size
        poster = science.jpeg(image, science.POSTER_EDGE, 80)
    outcome = imports.import_bytes(
        deps,
        imports.ImportItem(
            item_key=row.sha256,
            name=names["id"],
            description=prompt[:1000] or None,
            category=CATEGORY,
            tags=tags,
            source=imports.ImportSource(kind="original"),
            creator=f"AI: {rights[0] if rights else model}",
            license_id=rights[1] if rights else None,
            license_url=rights[2] if rights else None,
            attribution="gambar buatan AI",
            commercial_use=True if rights else None,
            redistribution=True if rights else None,
            derivative_allowed=True if rights else None,
        ),
        body,
        actor=SEED,
        now=now,
        manifest_extra={
            "generated": {
                "type": KIND,
                "name": names,
                "model": model,
                "prompt": prompt,
                "made_at": row.created_at.isoformat(),
                "video_id": row.video_id,
                "scene_id": row.scene_id,
                "used": used,
                "rights": "clear" if rights else "unclear",
                "width": width,
                "height": height,
            }
        },
        verified_catalog=rights is not None,
    )
    if not outcome.ok or outcome.version_id is None:
        raise ValueError(f"{outcome.code}: {outcome.detail.get('message', '')}")
    if outcome.reused:
        return
    stored = imports.store_bytes(deps, poster, media_type="image/jpeg", actor=SEED)
    with deps.engine.begin() as conn:
        registry.add_file(
            conn,
            version_id=outcome.version_id,
            role="preview",
            relative_path="preview/poster.jpg",
            artifact_id=stored.artifact_id,
            sha256=stored.sha256,
            bytes=stored.size_bytes,
        )
        if rights is None or not used or row.editorial_status == "on_hold":
            return
        reason = "AI picture of an approved Video, made by a model with known terms"
        registry.change_status(
            conn,
            version_id=outcome.version_id,
            target="approved",
            actor=SEED,
            reason=reason,
            expected_status="draft",
        )
        audit.record(
            conn,
            actor=SEED,
            action="visual_asset.version.approved",
            entity_type="visual_asset_version",
            entity_id=outcome.version_id,
            before={"status": "draft"},
            after={"status": "approved"},
            reason=reason,
        )
