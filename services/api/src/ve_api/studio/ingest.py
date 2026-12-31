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
PACKAGE_ASSETS = {
    "package/render-bundle.zip": "render-bundle",
    "package/narration-script.json": "narration-script",
    "package/thumbnail.jpg": "thumbnail",
}
PACKAGE_ARTIFACT_TYPES = {
    "package/render-bundle.zip": "render.bundle",
    "package/narration-script.json": "narration.script",
}  # the types the render workflow's inputs expect; every other asset is studio.asset
IGNORED_NAMES = (".gitkeep",)
IGNORED_PATHS = ("topics/README.md",)
SLUG_LIMIT = 1000  # the most names one develop task is told a new Video must not reuse
_SLUG = r"[a-z0-9][a-z0-9_-]{0,127}"
_VIDEO = re.compile(rf"^videos/({_SLUG})/(.+)$")
_FAMILY = re.compile(rf"^families/({_SLUG})/(.+)$")
_TOPIC_DIRS = ("topics/", "research/", "concepts/", "story-treatments/")

_KINDS = (
    (re.compile(r"^metadata/original-input\.md$"), "original_input"),
    (re.compile(r"^deliverable\.md$"), "deliverable"),
    (re.compile(r"^storyboard\.(?:md|json)$"), "storyboard"),
    (re.compile(r"^scenes\.json$"), "scenes"),
    (re.compile(r"^visual-requirements\.json$"), "visual_requirements"),
    (re.compile(r"^visual-bindings\.json$"), "visual_bindings"),
    (re.compile(r"^handoff\.md$"), "handoff"),
    (re.compile(r"^handoffs/reviews/[^/]+\.md$"), "qa_note"),
    (re.compile(r"^VIDEO\.md$"), "video_manifest"),
    (re.compile(r"^FAMILY\.md$"), "family_manifest"),
    (re.compile(r"^assets/ASSET-MANIFEST\.md$"), "asset_manifest"),
    (re.compile(r"^metadata/localization\.json$"), "localization"),
    (re.compile(r"^lexicon\.json$"), "lexicon"),
    (re.compile(r"^music\.json$"), "music"),
    (re.compile(r"^metadata/review-notes\.md$"), "review_notes"),
    (re.compile(r"^artifacts\.lock\.json$"), "artifacts_lock"),
    (re.compile(r"^assets/src/.+$"), "asset_source"),
    (re.compile(r"^package/package\.json$"), "package_manifest"),
    (re.compile(r"^package/decision\.json$"), "decision"),
    (re.compile(r"^package/gates\.json$"), "gate_report"),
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
            is_asset = (
                rel.startswith("assets/")
                and not (rel == "assets/ASSET-MANIFEST.md" or rel.startswith("assets/src/"))
            ) or rel in PACKAGE_ASSETS
            kind = "asset" if is_asset else next((k for p, k in _KINDS if p.match(rel)), "other")
            return Placed(scope_type, scope_id, rel, is_asset, kind)
    for prefix, kind in _TOPIC_KINDS.items():
        if path.startswith(prefix) and len(parts) >= 2:
            return Placed("topic", parts[-1].rsplit(".", 1)[0], path, False, kind)
    raise bad_path(path, "is outside the allowed folders")


def _is_fresh(conn: Connection, placed: Placed) -> bool:
    """True when nothing exists yet in the scope of ``placed``."""
    return (
        conn.execute(
            text(
                "SELECT 1 FROM studio_document WHERE scope_type = :t AND scope_id = :i UNION ALL "
                "SELECT 1 FROM studio_asset WHERE scope_type = :t AND scope_id = :i UNION ALL "
                "SELECT 1 FROM studio_video WHERE :t = 'video' AND video_id = :i UNION ALL "
                "SELECT 1 FROM studio_family WHERE :t = 'family' AND family_slug = :i LIMIT 1"
            ),
            {"t": placed.scope_type, "i": placed.scope_id},
        ).first()
        is None
    )


def _document_exists(conn: Connection, path: str) -> bool:
    return (
        conn.execute(
            text("SELECT 1 FROM studio_document WHERE path = :p LIMIT 1"), {"p": path}
        ).first()
        is not None
    )


def existing_slugs(conn: Connection, *, limit: int = SLUG_LIMIT) -> list[str]:
    """Every Family slug and Video id a new Video must not reuse, bounded and in a stable order."""
    rows = conn.execute(
        text(
            "SELECT family_slug AS name FROM studio_family "
            "UNION SELECT video_id FROM studio_video ORDER BY name LIMIT :n"
        ),
        {"n": limit},
    )
    return list(rows.scalars())


def duplicate_identity(conn: Connection, files: list[StudioCompleteFile]) -> str | None:
    """The Family slug or Video id these files reuse although its record already exists.

    ``check_scope`` refuses the whole attempt when a scope is not fresh, which leaves a develop
    session on hold after a single repeated name. A name that already belongs to a recorded Family
    or Video is a bounded mistake the caller can repair by running the task once more with that
    name excluded, so it is reported here before anything is stored.
    """
    for entry in files:
        if entry.path.rsplit("/", 1)[-1] in IGNORED_NAMES or entry.path in IGNORED_PATHS:
            continue
        placed = place(entry.path)
        if placed.scope_type == "family":
            found = conn.execute(
                text("SELECT 1 FROM studio_family WHERE family_slug = :i LIMIT 1"),
                {"i": placed.scope_id},
            ).first()
        elif placed.scope_type == "video":
            found = conn.execute(
                text("SELECT 1 FROM studio_video WHERE video_id = :i LIMIT 1"),
                {"i": placed.scope_id},
            ).first()
        else:
            continue
        if found is not None:
            return placed.scope_id
    return None


def long_form(conn: Connection, attempt_id: UUID) -> bool:
    """True when the attempt belongs to a long-form request (preset ``*-long``) or a long Video.

    Long-form tasks write their Topic and Family freely: the scope limits below do not apply.
    """
    return (
        conn.execute(
            text(
                "SELECT 1 FROM studio_task_attempt a JOIN studio_task t ON t.task_id = a.task_id "
                "JOIN studio_request r ON r.request_id = t.request_id "
                "LEFT JOIN studio_video v ON v.video_id = t.video_id "
                "WHERE a.attempt_id = :a "
                "AND (r.preset_key LIKE '%-long' OR v.format = 'long') LIMIT 1"
            ),
            {"a": attempt_id},
        ).first()
        is not None
    )


def check_scope(
    conn: Connection,
    video_id: str | None,
    placed: Placed,
    only_video: str | None = None,
    *,
    unrestricted: bool = False,
) -> None:
    """A task writes only to its own Video and Family; a task without a Video only creates new ones.

    Session output is untrusted, so a path must not reach another Video's records. A translation
    (``only_video``) writes only the new Video: the source and the Family stay as they are.
    ``unrestricted`` (long-form tasks) skips these limits.
    """
    if unrestricted:
        return
    if only_video is not None:
        ok = (placed.scope_type, placed.scope_id) == ("video", only_video)
    elif video_id is not None:
        slug = conn.execute(
            text(
                "SELECT f.family_slug FROM studio_video v JOIN studio_family f USING (family_id) "
                "WHERE v.video_id = :v"
            ),
            {"v": video_id},
        ).scalar_one_or_none()
        allowed = {("video", video_id), ("family", slug)}
        ok = (placed.scope_type, placed.scope_id) in allowed
    else:
        ok = _is_fresh(conn, placed)
    if not ok:
        raise UnprocessableError(
            f"This task may not write to {placed.scope_type} {placed.scope_id!r}",
            code="studio.scope_not_allowed",
        )


def ingest_files(
    conn: Connection,
    settings: StorageSettings,
    files: list[StudioCompleteFile],
    *,
    attempt_id: UUID,
    video_id: str | None,
    actor: audit.Actor,
    only_video: str | None = None,
    unrestricted: bool = False,
    join_topic: bool = False,
) -> dict[str, int]:
    """Store the changed files. Returns how many documents and assets were new.

    ``join_topic`` (a revision, or a develop task without a Video whose new Family joins a Topic
    Studio already knows): a topic-level document that exists stays exactly as it is, because other
    Videos were made from it, and only a path that does not exist yet is stored.
    """
    counts = {"documents": 0, "assets": 0, "unchanged": 0}
    seen: set[str] = set()
    placements: list[tuple[StudioCompleteFile, Placed]] = []
    for entry in files:  # check everything before storing anything
        if entry.path in seen:
            raise bad_path(entry.path, "appears twice")
        seen.add(entry.path)
        if entry.path.rsplit("/", 1)[-1] in IGNORED_NAMES or entry.path in IGNORED_PATHS:
            continue  # empty folder markers and the shared topics README are not Studio records
        placed = place(entry.path)
        if join_topic and not unrestricted and placed.scope_type == "topic":
            if _document_exists(conn, entry.path):
                counts["unchanged"] += 1
                continue
        else:
            check_scope(conn, video_id, placed, only_video, unrestricted=unrestricted)
        placements.append((entry, placed))
    if video_id is None and not unrestricted:
        scopes = {(p.scope_type, p.scope_id) for _, p in placements}
        if sum(t == "video" for t, _ in scopes) > 1 or sum(t == "family" for t, _ in scopes) > 1:
            raise UnprocessableError(
                "A task without a Video creates at most one Video and one Family",
                code="studio.scope_not_allowed",
            )
    for entry, placed in placements:
        if placed.is_asset:
            counts["assets" if _store_asset(conn, settings, entry, placed) else "unchanged"] += 1
        else:
            stored = _store_document(conn, entry, placed, attempt_id, actor)
            counts["documents" if stored is not None else "unchanged"] += 1
    return counts


def write_document(
    conn: Connection,
    video_id: str,
    rel_path: str,
    body: str,
    actor: audit.Actor,
    media_type: str = "text/markdown",
) -> int | None:
    """Store one document written by the owner. Returns its new version, or None when unchanged.

    The same rules as a session's file: a relative path inside the Video, text of at most
    ``MAX_DOCUMENT_BYTES``, and a new version only when the content changed.
    """
    path = rel_path if rel_path.startswith("videos/") else f"videos/{video_id}/{rel_path}"
    placed = place(path)
    if placed.scope_type != "video" or placed.scope_id != video_id or placed.is_asset:
        raise bad_path(path, "is not a document of this Video")
    entry = StudioCompleteFile(
        path=path,
        sha256=hashlib.sha256(body.encode()).hexdigest(),
        media_type=media_type,
        body=body,
    )
    return _store_document(conn, entry, placed, None, actor)


def _store_document(
    conn: Connection,
    entry: StudioCompleteFile,
    placed: Placed,
    attempt_id: UUID | None,
    actor: audit.Actor,
) -> int | None:
    """Append a version of a document. Returns the version written, or None when unchanged."""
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
        return None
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
    return version


def artifact_type_for(placed: Placed) -> str:
    return PACKAGE_ARTIFACT_TYPES.get(placed.rel, ASSET_ARTIFACT_TYPE)


def _store_asset(
    conn: Connection, settings: StorageSettings, entry: StudioCompleteFile, placed: Placed
) -> bool:
    found = artifacts.find_asset(conn, settings.provider, entry.sha256, artifact_type_for(placed))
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
            "VALUES (:t, :i, :aid, :art, :p, :role) RETURNING id"
        ),
        {
            "t": placed.scope_type,
            "i": placed.scope_id,
            "aid": f"{entry.path}@{entry.sha256[:12]}",
            "art": found.artifact_id,
            "p": entry.path,
            "role": PACKAGE_ASSETS.get(placed.rel, "asset"),
        },
    ).scalar_one()
    if current is not None:
        conn.execute(
            text("UPDATE studio_asset SET superseded_by = :n WHERE id = :o"),
            {"n": new_id, "o": current.id},
        )
    return True
