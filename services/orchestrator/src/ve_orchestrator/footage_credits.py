"""Credits for the stock pictures and clips in a render bundle.

The engine never trusts credit text from the sender. It hashes the pictures inside the bundle
that editorial sent and looks the hashes up in ``footage_candidate``, the provenance the engine
stored itself when it downloaded them. A picture the engine did not fetch for that submitter
has no credit. See ``docs/decisions/mvp-footage-service.md`` (credits).
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, select

from ve_artifacts import ArtifactStore
from ve_persistence.schema import artifact, footage_candidate, footage_request

BUNDLE_ROLE = "render-bundle"
MANIFEST = "bundle.json"
MAX_ENTRIES = 500
MAX_FILE_BYTES = 40 * 1024 * 1024  # a clip; the bundle reader holds a picture to 8 MiB
MAX_TOTAL_BYTES = 256 * 1024 * 1024
SEPARATOR = "\n\n"
PROVIDERS = {
    "pexels": ("Pexels", "https://www.pexels.com"),
    "pixabay": ("Pixabay", "https://pixabay.com"),
}


class CreditsError(Exception):
    """Credits could not be built. ``code`` is stable."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Credit:
    provider: str
    author: str
    license: str
    source_url: str
    video: bool = False


@lru_cache(maxsize=64)
def _picture_hashes(path: str, bundle_sha256: str) -> frozenset[str]:
    """SHA-256 of every file in the bundle except the manifest. Cached by the bundle's hash."""
    found: set[str] = set()
    total = 0
    try:
        with zipfile.ZipFile(path) as archive:
            infos = [i for i in archive.infolist() if not i.is_dir() and i.filename != MANIFEST]
            if len(infos) > MAX_ENTRIES:
                raise CreditsError("credits.bundle_too_large")
            for info in infos:
                total += info.file_size
                if info.file_size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                    raise CreditsError("credits.bundle_too_large")
                digest = hashlib.sha256()
                with archive.open(info) as handle:
                    while chunk := handle.read(1 << 20):
                        digest.update(chunk)
                found.add(digest.hexdigest())
    except (zipfile.BadZipFile, OSError):
        raise CreditsError("credits.bundle_unreadable") from None
    return frozenset(found)


def for_assets(
    conn: Connection, store: ArtifactStore, assets: Iterable[Any] | None, submitter_id: UUID | None
) -> list[Credit]:
    """Credits of the pictures in the package's render bundle; empty when it has none."""
    bundle = next(
        (a for a in assets or [] if isinstance(a, dict) and a.get("role") == BUNDLE_ROLE), None
    )
    if bundle is None or submitter_id is None:
        return []
    stored = conn.execute(
        select(artifact.c.object_key).where(artifact.c.id == UUID(bundle["artifact_id"]))
    ).first()
    if stored is None:
        raise CreditsError("credits.bundle_unreadable")
    try:
        path = str(store.readable_path(stored.object_key))
    except (FileNotFoundError, PermissionError):
        raise CreditsError("credits.bundle_unreadable") from None
    hashes = _picture_hashes(path, bundle["sha256"])
    if not hashes:
        return []
    rows = conn.execute(
        select(
            footage_candidate.c.provider,
            footage_candidate.c.author,
            footage_candidate.c.license,
            footage_candidate.c.source_url,
            footage_candidate.c.mime_type,
        )
        .join(footage_request, footage_request.c.id == footage_candidate.c.request_id)
        .where(
            footage_candidate.c.sha256.in_(hashes),
            footage_request.c.submitter_credential_id == submitter_id,
        )
        .order_by(footage_candidate.c.created_at, footage_candidate.c.id)
    )
    seen: set[tuple[str, str]] = set()
    credits: list[Credit] = []
    for row in rows:
        key = (row.provider, row.source_url)
        if key not in seen:
            seen.add(key)
            credits.append(
                Credit(
                    row.provider,
                    row.author,
                    row.license,
                    row.source_url,
                    row.mime_type == "video/mp4",
                )
            )
    return credits


def _clean(text: str, limit: int, fallback: str) -> str:
    return re.sub(r"[<>\x00-\x1f\x7f]", "", text).strip()[:limit] or fallback


def _line(credit: Credit) -> str:
    name, home = PROVIDERS[credit.provider]
    url = credit.source_url
    if not re.fullmatch(r"https://[^\s<>]+", url):
        url = home
    author = _clean(credit.author, 100, "unknown author")
    licence = _clean(credit.license, 60, "see provider")
    kind = "Video" if credit.video else "Photo"
    return f"- {kind} by {author} on {name} ({licence}): {url}"


def text(credits: list[Credit]) -> str:
    """The credit block at full length, for the approval page."""
    if not credits:
        return ""
    return "\n".join([*_head(credits), *(_line(c) for c in credits)])


def _head(credits: list[Credit]) -> list[str]:
    names = sorted({c.provider for c in credits})
    links = " and ".join(f"{PROVIDERS[n][0]} ({PROVIDERS[n][1]})" for n in names)
    what = (
        "Photos and videos"
        if any(c.video for c in credits) and not all(c.video for c in credits)
        else "Videos"
        if all(c.video for c in credits)
        else "Photos"
    )
    return ["Footage credits", f"{what} from {links}."]


def append_to(description: str | None, credits: list[Credit], limit: int) -> str | None:
    """The description with a credit block that fits in ``limit`` bytes.

    The owner's text is never cut. The heading and the provider links are always kept, because
    the providers require them; per-picture lines are dropped from the end, and one line says
    how many. When even the kept part does not fit, nothing is published
    (``publish.credits_too_long``) and the owner shortens the description.
    """
    if not credits:
        return description
    base = description or ""
    sep = SEPARATOR if base else ""
    room = limit - len(base.encode()) - len(sep.encode())
    head = _head(credits)
    lines = [_line(c) for c in credits]
    for kept in range(len(lines), -1, -1):
        block = [*head, *lines[:kept]]
        if kept < len(lines):
            block.append(f"- and {len(lines) - kept} more at the providers named above")
        candidate = "\n".join(block)
        if len(candidate.encode()) <= room:
            return base + sep + candidate
    raise CreditsError("publish.credits_too_long")
