"""Check and store the files a runner sends when it completes an attempt.

Everything from a session is untrusted: paths must be relative and inside the allowlist, a
document is text of at most 2 MiB whose SHA-256 matches, and an asset must already be uploaded.
A document gets a new version only when its content changed.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from ve_contracts.models import StudioCompleteFile
from ve_orchestrator import artifacts
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import UnprocessableError
from ve_persistence import audit

MAX_DOCUMENT_BYTES = 2 * 1024 * 1024
ASSET_ARTIFACT_TYPE = "studio.asset"
_SLUG = r"[a-z0-9][a-z0-9_-]{0,127}"
_VIDEO = re.compile(rf"^videos/({_SLUG})/(.+)$")
_FAMILY = re.compile(rf"^families/({_SLUG})/(.+)$")
_TOPIC_DIRS = ("topics/", "research/", "concepts/", "story-treatments/")

_KINDS = (
    (re.compile(r"^metadata/original-input\.md$"), "original_input"),
    (re.compile(r"^deliverable\.md$"), "deliverable"),
    (re.compile(r"^storyboard\.md$"), "storyboard"),
    (re.compile(r"^scenes\.json$"), "scenes"),
    (re.compile(r"^handoff\.md$"), "handoff"),
    (re.compile(r"^handoffs/reviews/[^/]+\.md$"), "qa_note"),
    (re.compile(r"^VIDEO\.md$"), "video_manifest"),
    (re.compile(r"^FAMILY\.md$"), "family_manifest"),
    (re.compile(r"^assets/ASSET-MANIFEST\.md$"), "asset_manifest"),
    (re.compile(r"^metadata/localization\.json$"), "localization"),
    (re.compile(r"^metadata/review-notes\.md$"), "review_notes"),
    (re.compile(r"^artifacts\.lock\.json$"), "artifacts_lock"),
    (re.compile(r"^assets/src/.+$"), "asset_source"),
)
_TOPIC_KINDS = {
    "topics/": "topic",
    "research/": "research",
    "concepts/": "concept",
    "story-treatments/": "treatment",
}


@dataclass(frozen=True)
class Placed:
    scope_type: str
    scope_id: str
    rel: str  # the path below the scope folder, or the whole path for topic-level files
    is_asset: bool
    kind: str


def bad_path(path: str, why: str) -> UnprocessableError:
    return UnprocessableError(f"Path {path!r}: {why}", code="studio.path_invalid")


def place(path: str) -> Placed:
    """Where a path belongs, or ``studio.path_invalid``."""
    if "\\" in path or "\x00" in path or path.startswith("/"):
        raise bad_path(path, "must be relative with forward slashes")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise bad_path(path, "has an empty, '.', or '..' segment")
    for pattern, scope_type in ((_VIDEO, "video"), (_FAMILY, "family")):
        match = pattern.match(path)
        if match:
            scope_id, rel = match.groups()
            is_asset = rel.startswith("assets/") and not (
                rel == "assets/ASSET-MANIFEST.md" or rel.startswith("assets/src/")
            )
            kind = "asset" if is_asset else next((k for p, k in _KINDS if p.match(rel)), "other")
            return Placed(scope_type, scope_id, rel, is_asset, kind)
    for prefix, kind in _TOPIC_KINDS.items():
        if path.startswith(prefix) and len(parts) >= 2:
            return Placed("topic", parts[-1].rsplit(".", 1)[0], path, False, kind)
    raise bad_path(path, "is outside the allowed folders")


def ingest_files(
    conn: Connection,
    settings: StorageSettings,
    files: list[StudioCompleteFile],
    *,
    attempt_id: UUID,
    actor: audit.Actor,
) -> dict[str, int]:
    """Store the changed files. Returns how many documents and assets were new."""
    counts = {"documents": 0, "assets": 0, "unchanged": 0}
    seen: set[str] = set()
    for entry in files:
        if entry.path in seen:
            raise bad_path(entry.path, "appears twice")
        seen.add(entry.path)
        placed = place(entry.path)
        if placed.is_asset:
            counts["assets" if _store_asset(conn, settings, entry, placed) else "unchanged"] += 1
        else:
            counts[
                "documents"
                if _store_document(conn, entry, placed, attempt_id, actor)
                else "unchanged"
            ] += 1
    return counts


def _store_document(
    conn: Connection,
    entry: StudioCompleteFile,
    placed: Placed,
    attempt_id: UUID,
    actor: audit.Actor,
) -> bool:
    if entry.body is None:
        raise UnprocessableError(
            f"Document {entry.path!r} needs a body", code="studio.document_body_missing"
        )
    raw = entry.body.encode()
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise UnprocessableError(
            f"Document {entry.path!r} is larger than {MAX_DOCUMENT_BYTES} bytes",
            code="studio.document_too_large",
        )
    if hashlib.sha256(raw).hexdigest() != entry.sha256:
        raise UnprocessableError(
            f"Document {entry.path!r} has another SHA-256", code="studio.document_sha_mismatch"
        )
    latest = conn.execute(
        text(
            "SELECT version, body_sha256 FROM studio_document WHERE scope_type = :t "
            "AND scope_id = :i AND path = :p ORDER BY version DESC LIMIT 1"
        ),
        {"t": placed.scope_type, "i": placed.scope_id, "p": entry.path},
    ).one_or_none()
    if latest is not None and latest.body_sha256 == entry.sha256:
        return False
    version = (latest.version if latest else 0) + 1
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by, attempt_id) VALUES (:t, :i, :p, :v, :k, :m, :b, :h, "
            ":by, :a)"
        ),
        {
            "t": placed.scope_type,
            "i": placed.scope_id,
            "p": entry.path,
            "v": version,
            "k": placed.kind,
            "m": entry.media_type,
            "b": entry.body,
            "h": entry.sha256,
            "by": f"{actor.type}:{actor.id}",
            "a": attempt_id,
        },
    )
    audit.record(
        conn,
        actor=actor,
        action="studio.document.versioned",
        entity_type="studio_document",
        entity_id=f"{placed.scope_type}:{placed.scope_id}:{entry.path}",
        after={"version": version, "kind": placed.kind, "sha256": entry.sha256},
    )
    return True


def _store_asset(
    conn: Connection, settings: StorageSettings, entry: StudioCompleteFile, placed: Placed
) -> bool:
    found = artifacts.find_asset(conn, settings.provider, entry.sha256, ASSET_ARTIFACT_TYPE)
    if found is None:
        raise UnprocessableError(
            f"Asset {entry.path!r} was not uploaded", code="studio.asset_missing"
        )
    current: Any = conn.execute(
        text(
            "SELECT id, artifact_id FROM studio_asset WHERE scope_type = :t AND scope_id = :i "
            "AND path = :p AND superseded_by IS NULL"
        ),
        {"t": placed.scope_type, "i": placed.scope_id, "p": entry.path},
    ).one_or_none()
    if current is not None and current.artifact_id == found.artifact_id:
        return False
    new_id = conn.execute(
        text(
            "INSERT INTO studio_asset (scope_type, scope_id, asset_id, artifact_id, path, role) "
            "VALUES (:t, :i, :aid, :art, :p, 'asset') RETURNING id"
        ),
        {
            "t": placed.scope_type,
            "i": placed.scope_id,
            "aid": f"{entry.path}@{entry.sha256[:12]}",
            "art": found.artifact_id,
            "p": entry.path,
        },
    ).scalar_one()
    if current is not None:
        conn.execute(
            text("UPDATE studio_asset SET superseded_by = :n WHERE id = :o"),
            {"n": new_id, "o": current.id},
        )
    return True
