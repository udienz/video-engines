"""Discovery: turn one owner-typed HTTPS URL into a bounded list of candidate resources.

Discovery is deterministic and offline after the fetch: the document is read as data, its links
are listed, an archive is walked entry by entry under the extraction bounds, a repository is
resolved through its published tarball, and the licence evidence beside each candidate is
recorded. Nothing is executed, no script is followed, and no page is crawled beyond one document.

A candidate is a name and a digest, never bytes: the bytes are fetched again when the owner has
chosen one, and the digest recorded here is what that second fetch must reproduce. A source that
changed in between is a refusal, not a silent new version.

The record this module returns is persisted in the acquisition job, so a restart reads the same
candidates and the same evidence.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import tarfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

from ve_api.visual_assets import fetch, sources

DISCOVERY_VERSION = 1
HTML_MAX_PARSE_BYTES = 2 * 1024 * 1024
TEXT_MAX_PARSE_BYTES = 512 * 1024
MAX_REFERENCES = 24

# The asset formats the registry validates; anything else is listed but never imported.
ASSET_SUFFIXES = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".gif": "gif",
    ".svg": "svg",
    ".glb": "glb",
    ".gltf": "gltf",
    ".wav": "wav",
    ".mp3": "mp3",
    ".m4a": "m4a",
}
DOCUMENT_SUFFIXES = {".md", ".json", ".txt", ".yml", ".yaml"}
ARCHIVE_SUFFIXES = (".tar.gz", ".tgz", ".tar", ".zip")
LICENSE_NAMES = re.compile(r"^(licen[cs]e|copying|unlicense|copyright)([.\-].*)?$", re.IGNORECASE)
MANIFEST_NAMES = {"package.json": "npm", "pyproject.toml": "python", "pack.json": "pack"}
REFERENCE = re.compile(r"[\w./-]+\.(?:png|jpe?g|webp|gif|svg|glb|gltf|wav|mp3|m4a|json|md|css|js)")
BUILD_FILES = (".js", ".ts", ".mjs", ".py", ".sh")
GITHUB_REPO = re.compile(
    r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:/(?:tree|blob)/([^/]+).*)?$"
)

# What a licence is, in the few fields the registry records. `reuse` is the device's ruling:
# a licence that forbids commercial use, derivatives or redistribution cannot be reused here,
# and one we do not recognise is refused rather than assumed free.
LICENSES: dict[str, dict[str, Any]] = {
    "LicenseRef-NASA-3D-Public-Domain": {
        # Only the NASA adapter can assign this after checking the official release.
        "ids": (),
        "url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "LicenseRef-Public-Domain": {
        # Only the Wikimedia Commons adapter and the reviewed catalogue assign this: the file's own
        # record says why it is in the public domain. A page that merely says so is not enough.
        "ids": (),
        "url": "https://creativecommons.org/public-domain/pdm/",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "LicenseRef-VideoEngines-Generated": {
        # Only ``generation`` assigns this, to a model built here from a recipe whose author's
        # output terms were read. No exclusive copyright is asserted.
        "ids": (),
        "url": "https://github.com/udienz/video-engines/blob/main/docs/decisions/sculta.md"
        "#rights-of-generated-models",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "CC0-1.0": {
        "ids": ("cc0-1.0", "cc0 1.0", "creative commons zero"),
        "url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "CC-BY-4.0": {
        "ids": ("cc-by-4.0", "cc by 4.0", "creative commons attribution 4.0"),
        "url": "https://creativecommons.org/licenses/by/4.0/",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "CC-BY-2.0": {
        "ids": ("cc-by-2.0", "cc by 2.0"),
        "url": "https://creativecommons.org/licenses/by/2.0/",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "CC-BY-2.5": {
        "ids": ("cc-by-2.5", "cc by 2.5"),
        "url": "https://creativecommons.org/licenses/by/2.5/",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "CC-BY-3.0": {
        "ids": ("cc-by-3.0", "cc by 3.0"),
        "url": "https://creativecommons.org/licenses/by/3.0/",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "CC-BY-SA-3.0": {
        "ids": ("cc-by-sa-3.0", "cc by-sa 3.0"),
        "url": "https://creativecommons.org/licenses/by-sa/3.0/",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "CC-BY-SA-4.0": {
        "ids": ("cc-by-sa-4.0", "cc by-sa 4.0"),
        "url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "MIT": {
        "ids": ("mit license", "spdx:mit"),
        "url": "https://opensource.org/license/mit",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "Apache-2.0": {
        "ids": ("apache license 2.0", "apache-2.0", "spdx:apache-2.0"),
        "url": "https://www.apache.org/licenses/LICENSE-2.0",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "BSD-3-Clause": {
        "ids": ("bsd 3-clause", "bsd-3-clause"),
        "url": "https://opensource.org/license/bsd-3-clause",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "CC-BY-NC-4.0": {
        "ids": ("cc-by-nc-4.0", "cc by-nc 4.0"),
        "url": "https://creativecommons.org/licenses/by-nc/4.0/",
        "commercial_use": False,
        "derivative_allowed": True,
        "redistribution": True,
    },
    "CC-BY-ND-4.0": {
        "ids": ("cc-by-nd-4.0", "cc by-nd 4.0"),
        "url": "https://creativecommons.org/licenses/by-nd/4.0/",
        "commercial_use": True,
        "derivative_allowed": False,
        "redistribution": True,
    },
    "LicenseRef-Sketchfab-Free-Standard": {
        # Only the Sketchfab adapter assigns this. The file may not be passed on as a file, so
        # ``render_only``: it is kept here and only its pictures leave.
        "ids": (),
        "url": "https://sketchfab.com/licenses",
        "commercial_use": True,
        "derivative_allowed": True,
        "redistribution": False,
        "render_only": True,
    },
    "PROPRIETARY": {
        "ids": ("proprietary", "all rights reserved"),
        "url": None,
        "commercial_use": False,
        "derivative_allowed": False,
        "redistribution": False,
    },
}

# Font families and marks whose name alone is a licence problem: they are sold, not licensed.
RESERVED_MARKS = (
    "helvetica neue",
    "gotham",
    "proxima nova",
    "sf pro",
    "gill sans mt",
    "univers lt",
    "futura pt",
    "brand name placeholder",
)


class DiscoveryError(ValueError):
    """Discovery refused the source. ``code`` is stable and safe to show the owner."""

    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


@dataclass(frozen=True)
class Limits:
    max_documents: int
    max_download_bytes: int
    timeout: float
    max_redirects: int
    # The most faces a catalogue model may have when it is picked; a larger one is shrunk later.
    max_source_triangles: int = 50_000
    # The render budget: the most faces a rendered model may have.
    max_render_triangles: int = 50_000


@dataclass
class Candidate:
    source_id: str
    url: str
    path: str | None
    kind: str  # "file" | "archive-entry" | "repo-file" | "page-link" | "document"
    format: str | None
    bytes: int | None = None
    sha256: str | None = None
    license_id: str | None = None
    license_url: str | None = None
    attribution: str | None = None
    note: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "url": self.url,
            "path": self.path,
            "kind": self.kind,
            "format": self.format,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "license_id": self.license_id,
            "license_url": self.license_url,
            "attribution": self.attribution,
            "note": self.note,
        }


@dataclass
class Discovery:
    source: dict[str, Any]
    candidates: list[Candidate] = field(default_factory=list)
    licenses: list[dict[str, Any]] = field(default_factory=list)
    dependencies: list[dict[str, Any]] = field(default_factory=list)
    refusals: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": DISCOVERY_VERSION,
            "source": self.source,
            "candidates": [candidate.as_dict() for candidate in self.candidates],
            "licenses": self.licenses,
            "dependencies": self.dependencies,
            "refusals": self.refusals,
        }


def _stable_id(url: str, path: str | None) -> str:
    digest = hashlib.sha256(f"{url}\n{path or ''}".encode()).hexdigest()
    return f"src-{digest[:12]}"


def _suffix(name: str) -> str:
    lowered = name.lower()
    for archive in ARCHIVE_SUFFIXES:
        if lowered.endswith(archive):
            return archive
    return "." + lowered.rsplit(".", 1)[-1] if "." in lowered else ""


def _format_of(name: str) -> str | None:
    return ASSET_SUFFIXES.get(_suffix(name))


def license_of(text: str) -> dict[str, Any] | None:
    """The licence a short piece of text states, or None. Never guesses from a file name."""
    lowered = text[:TEXT_MAX_PARSE_BYTES].lower()
    for identifier, spec in LICENSES.items():
        if any(marker in lowered for marker in spec["ids"]):
            return {
                "id": identifier,
                "url": spec["url"],
                "commercial_use": spec["commercial_use"],
                "derivative_allowed": spec["derivative_allowed"],
                "redistribution": spec["redistribution"],
            }
    return None


def reuse_verdict(identifier: str | None) -> tuple[bool, str | None]:
    """Whether a licence may be reused here, and the code a refusal carries."""
    if not identifier:
        return False, "visual.license_unknown"
    spec = LICENSES.get(identifier)
    if spec is None:
        return False, "visual.license_unknown"
    if not spec.get("commercial_use", False):
        return False, "visual.license_not_commercial"
    if not spec.get("derivative_allowed", False):
        return False, "visual.license_no_derivative"
    if not (spec.get("redistribution", False) or spec.get("render_only", False)):
        return False, "visual.license_not_redistributable"
    return True, None


def reserved_mark(text: str) -> str | None:
    lowered = text.lower()
    for mark in RESERVED_MARKS:
        if mark in lowered:
            return mark
    return None


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []  # (href, rel)
        self.title: str | None = None
        self._in_title = False
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name.lower(): (value or "") for name, value in attrs}
        rel = values.get("rel", "").lower()
        for key in ("href", "src", "content"):
            target = values.get(key, "")
            if target and not target.startswith("#"):
                self.links.append((target, rel))
                break
        if tag == "a" and "license" in rel:
            self.links.append((values.get("href", ""), "license"))
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title and self.title is None:
            self.title = data.strip()[:200]
        if len(" ".join(self.text)) < TEXT_MAX_PARSE_BYTES:
            self.text.append(data)


def _is_archive(content_type: str, name: str) -> bool:
    return (
        content_type in ("application/zip", "application/x-tar", "application/gzip")
        or "tar" in content_type
        or name.lower().endswith(ARCHIVE_SUFFIXES)
    )


def _zip_candidates(
    body: bytes, url: str, limits: Limits
) -> tuple[list[Candidate], list[dict[str, Any]]]:
    candidates: list[Candidate] = []
    refusals: list[dict[str, Any]] = []
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                name = info.filename
                refusal = _entry_refusal(name, info.external_attr >> 16)
                if refusal:
                    refusals.append({"path": name, "code": refusal})
                    continue
                total += info.file_size
                if info.file_size > limits.max_download_bytes or total > limits.max_download_bytes:
                    refusals.append({"path": name, "code": "visual.archive_too_large"})
                    break
                if len(candidates) >= limits.max_documents:
                    refusals.append({"path": name, "code": "visual.archive_entry_limit"})
                    break
                candidates.append(
                    Candidate(
                        source_id=_stable_id(url, name),
                        url=url,
                        path=name,
                        kind="archive-entry",
                        format=_format_of(name),
                        bytes=info.file_size,
                    )
                )
    except zipfile.BadZipFile as exc:
        raise DiscoveryError("visual.archive_unreadable", "The archive cannot be read") from exc
    return candidates, refusals


def _entry_refusal(name: str, mode: int) -> str | None:
    if name.startswith("/") or name.startswith("\\") or ".." in name.split("/"):
        return "visual.archive_traversal"
    if mode and (mode & 0o170000) == 0o120000:
        return "visual.archive_symlink"
    return None


def _tar_candidates(
    body: bytes, url: str, limits: Limits
) -> tuple[list[Candidate], list[dict[str, Any]]]:
    candidates: list[Candidate] = []
    refusals: list[dict[str, Any]] = []
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(body), mode="r:*") as archive:
            for member in archive:
                if member.isdir():
                    continue
                name = member.name
                if member.issym() or member.islnk():
                    refusals.append({"path": name, "code": "visual.archive_symlink"})
                    continue
                if not member.isfile():
                    refusals.append({"path": name, "code": "visual.archive_special"})
                    continue
                refusal = _entry_refusal(name, 0)
                if refusal:
                    refusals.append({"path": name, "code": refusal})
                    continue
                total += member.size
                if member.size > limits.max_download_bytes or total > limits.max_download_bytes:
                    refusals.append({"path": name, "code": "visual.archive_too_large"})
                    break
                if len(candidates) >= limits.max_documents:
                    refusals.append({"path": name, "code": "visual.archive_entry_limit"})
                    break
                candidates.append(
                    Candidate(
                        source_id=_stable_id(url, name),
                        url=url,
                        path=name,
                        kind="archive-entry",
                        format=_format_of(name),
                        bytes=member.size,
                    )
                )
    except tarfile.TarError as exc:
        raise DiscoveryError("visual.archive_unreadable", "The archive cannot be read") from exc
    return candidates, refusals


def read_entry(body: bytes, name: str, limits: Limits) -> bytes:
    """One entry's bytes from an archive that discovery already walked, under the same bounds."""
    if _is_archive("", name) or body[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            target = _zip_member_name(archive, name)
            info = archive.getinfo(target)
            if info.file_size > limits.max_download_bytes:
                raise DiscoveryError(
                    "visual.archive_too_large", "The entry is larger than the limit"
                )
            return archive.read(target)
    with tarfile.open(fileobj=io.BytesIO(body), mode="r:*") as archive:
        target = _tar_member_name(archive, name)
        member = archive.getmember(target)
        if member.size > limits.max_download_bytes:
            raise DiscoveryError("visual.archive_too_large", "The entry is larger than the limit")
        handle = archive.extractfile(member)
        if handle is None:
            raise DiscoveryError("visual.archive_entry_missing", "The entry cannot be read")
        return handle.read()


def _zip_member_name(archive: zipfile.ZipFile, name: str) -> str:
    names = archive.namelist()
    if name in names:
        return name
    raise DiscoveryError("visual.archive_entry_missing", "The archive no longer holds that entry")


def _tar_member_name(archive: tarfile.TarFile, name: str) -> str:
    if name in archive.getnames():
        return name
    raise DiscoveryError("visual.archive_entry_missing", "The archive no longer holds that entry")


def _github_target(url: str) -> tuple[str, str, str] | None:
    """(api, codeload, owner, repo, ref?) for a github.com repository URL, else None."""
    parts = urlsplit(url)
    if parts.hostname not in ("github.com", "www.github.com"):
        return None
    match = GITHUB_REPO.match(parts.path)
    if match is None:
        return None
    owner, repo, ref = match.group(1), match.group(2), match.group(3)
    return owner, repo, ref or ""


MAX_PACK_MODELS = 400


def _pack_models(archive: bytes) -> list[str]:
    """The models of a pack, shortest name first: the order packs.build would choose in."""
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as opened:
            names = [n for n in opened.namelist() if not _entry_refusal(n, 0)]
    except zipfile.BadZipFile as exc:
        raise DiscoveryError("visual.archive_unreadable", "The archive cannot be read") from exc
    for suffix in (".glb", ".gltf", ".obj"):
        found = [n for n in names if n.lower().endswith(suffix)]
        if found:
            return sorted(found, key=lambda n: (n.count("/"), len(n), n))[:MAX_PACK_MODELS]
    raise DiscoveryError("visual.discover_empty", "The pack carries no model file")


def _require_renderable(
    resolved: sources.Resolved, get: Callable[[str], fetch.Document], max_triangles: int
) -> list[str]:
    """Sketchfab takes any upload, so refuse an undrawable model before a model step is paid for."""
    from ve_api.visual_assets import glb, packs

    body = get(resolved.files[resolved.main]).body
    try:
        packs.build({resolved.main: body}, resolved.main, max_triangles=max_triangles)
    except packs.PackError as exc:
        try:
            objects = glb.members(body)
        except packs.PackError:
            objects = []
        if len(objects) > 1:
            return objects[:MAX_PACK_MODELS]
        next_action = "Choose another model: still, with triangles, at most 8 textures."
        raise DiscoveryError(exc.code, exc.message, {"next_action": next_action}) from exc
    return []


def _discover_catalog(url: str, limits: Limits, get: Callable[[str], fetch.Document]) -> Discovery:
    """One built-in source entry: the files its catalogue names, as a single model candidate.

    The catalogue API is the authoritative listing, so discovery asks it instead of scraping a
    page. What comes back is the same candidate shape a page offers, with the licence the source
    states as its evidence; the file list is resolved again when the owner has chosen, so a source
    that changed in between is a refusal rather than a silent new version.
    """
    source = sources.source_for(url)
    if source is None:  # pragma: no cover - discover only calls this for a known source
        raise DiscoveryError("visual.discover_empty", "The URL belongs to no built-in source")
    try:
        resolved = source.resolve(url, limits, get)
    except sources.SourceError as exc:
        raise DiscoveryError(exc.code, exc.message, exc.detail) from exc
    if resolved is None:  # pragma: no cover - source_for answered above
        raise DiscoveryError("visual.discover_empty", "The URL belongs to no built-in source")
    # A file the renderer cannot draw whole may still be a pack of models it can.
    objects = (
        _require_renderable(resolved, get, limits.max_render_triangles)
        if source.id == "sketchfab"
        else []
    )
    stated = LICENSES.get(str(resolved.license_id or ""))
    candidate = Candidate(
        source_id=_stable_id(url, resolved.main),
        url=url,
        path=resolved.main,
        kind="source-entry",
        format="glb",
        bytes=None,
        sha256=None,
        license_id=resolved.license_id,
        license_url=resolved.license_url,
        attribution=resolved.attribution,
        note=resolved.note,
    )
    # A pack is one archive of many models: list them so the one the brief asks for can be chosen.
    members: list[str | None] = [resolved.main]
    if resolved.main.lower().endswith(".zip"):
        members = list(_pack_models(get(resolved.files[resolved.main]).body))
    elif objects:
        members = list(objects)
    if members != [resolved.main]:
        candidates = [replace(candidate, source_id=_stable_id(url, m), path=m) for m in members]
    else:
        candidates = [candidate]
    discovery = Discovery(
        source={
            "url": url,
            "kind": "catalog",
            "source": source.id,
            "retrieved_at": datetime.now(UTC).isoformat(),
            "content_type": "application/json",
            "etag": None,
            "sha256": hashlib.sha256(resolved.manifest_bytes()).hexdigest(),
            "bytes": len(resolved.manifest_bytes()),
            "digest_scope": "resolved_manifest",
            "ref": resolved.main,
            "files": len(resolved.files),
        },
        candidates=candidates,
    )
    if stated is not None and resolved.license_id:
        discovery.licenses.append(
            {
                "id": resolved.license_id,
                "url": resolved.license_url or stated["url"],
                "commercial_use": stated["commercial_use"],
                "derivative_allowed": stated["derivative_allowed"],
                "redistribution": stated["redistribution"],
                "evidence": url,
                "path": None,
            }
        )
    return discovery


def discover(
    url: str,
    *,
    limits: Limits,
    fetch_document: Callable[..., fetch.Document] | None = None,
) -> Discovery:
    """Read one document or repository and list its candidates. Never executes anything."""
    fetcher = fetch_document or fetch.download_document

    def get(target: str) -> fetch.Document:
        return fetcher(
            target,
            limit=limits.max_download_bytes,
            timeout=limits.timeout,
            max_redirects=limits.max_redirects,
            user_agent=sources.USER_AGENT if sources.source_for(url) else fetch.DEFAULT_USER_AGENT,
        )

    if sources.source_for(url) is not None:
        return _discover_catalog(url, limits, get)
    repo = _github_target(url)
    if repo is not None:
        return _discover_repository(url, repo, limits=limits, get=get)
    document = get(url)
    return _discover_document(url, document, limits=limits)


def _source_record(
    document: fetch.Document, *, kind: str, body_sha: str, ref: str | None = None
) -> dict[str, Any]:
    return {
        "url": document.final_url.split("?", 1)[0],
        "kind": kind,
        "retrieved_at": datetime.now(UTC).isoformat(),
        "content_type": document.content_type,
        "etag": document.etag,
        "sha256": body_sha,
        "bytes": len(document.body),
        "ref": ref,
    }


def _discover_document(url: str, document: fetch.Document, *, limits: Limits) -> Discovery:
    body_sha = hashlib.sha256(document.body).hexdigest()
    final = document.final_url
    name = urlsplit(final).path.rsplit("/", 1)[-1] or "document"
    content_type = document.content_type.split(";", 1)[0].strip().lower()
    if _is_archive(content_type, name):
        source = _source_record(document, kind="archive", body_sha=body_sha)
        if name.lower().endswith(".zip") or document.body[:2] == b"PK":
            candidates, refusals = _zip_candidates(document.body, final, limits)
        else:
            candidates, refusals = _tar_candidates(document.body, final, limits)
        discovery = Discovery(source=source, candidates=candidates, refusals=refusals)
        discovery.licenses = _licenses_from_archive(document.body, name, discovery.candidates)
        discovery.dependencies = _dependencies_from_archive(
            document.body, name, discovery.candidates
        )
        return discovery
    if content_type in ("text/html", "application/xhtml+xml") or name.lower().endswith(
        (".html", ".htm")
    ):
        return _discover_page(final, document, body_sha=body_sha, limits=limits)
    candidate = Candidate(
        source_id=_stable_id(final, None),
        url=final,
        path=None,
        kind="file",
        format=_format_of(name),
        bytes=len(document.body),
        sha256=body_sha,
    )
    discovery = Discovery(
        source=_source_record(document, kind="file", body_sha=body_sha), candidates=[candidate]
    )
    if name.lower().endswith((".json", ".md", ".txt")):
        stated = license_of(document.body[:TEXT_MAX_PARSE_BYTES].decode("utf-8", "replace"))
        if stated:
            candidate.license_id = str(stated["id"])
            candidate.license_url = stated["url"]
            discovery.licenses.append({**stated, "evidence": None, "path": name})
    return discovery


def _discover_page(
    url: str, document: fetch.Document, *, body_sha: str, limits: Limits
) -> Discovery:
    parser = _LinkParser()
    parser.feed(document.body[:HTML_MAX_PARSE_BYTES].decode("utf-8", "replace"))
    discovery = Discovery(
        source=_source_record(document, kind="page", body_sha=body_sha),
        licenses=[],
        refusals=[],
    )
    page_license = license_of(" ".join(parser.text))
    if page_license:
        discovery.licenses.append({**page_license, "evidence": url, "path": None})
    for href, rel in parser.links:
        target = urljoin(url, href)
        parts = urlsplit(target)
        if parts.scheme != "https" or not parts.hostname:
            continue
        name = parts.path.rsplit("/", 1)[-1]
        fmt = _format_of(name)
        suffix = _suffix(name)
        if fmt is None and suffix not in DOCUMENT_SUFFIXES | {".html", ".htm"}:
            continue
        if len(discovery.candidates) >= limits.max_documents:
            discovery.refusals.append({"path": target, "code": "visual.document_limit"})
            break
        discovery.candidates.append(
            Candidate(
                source_id=_stable_id(target, None),
                url=target.split("?", 1)[0],
                path=None,
                kind="page-link",
                format=fmt,
                note="license" if "license" in rel else None,
            )
        )
        if "license" in rel or parts.path.rsplit("/", 1)[-1].lower().startswith(
            ("license", "copying")
        ):
            discovery.dependencies.append(
                {"name": "license", "path": target.split("?", 1)[0], "license_id": None}
            )
    if discovery.licenses:
        for candidate in discovery.candidates:
            candidate.license_id = discovery.licenses[0]["id"]
            candidate.license_url = discovery.licenses[0]["url"]
    return discovery


def _raw_url(owner: str, name: str, commit: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{owner}/{name}/{commit}/{path}"


def _repo_candidates(
    entries: list[Any],
    owner: str,
    name: str,
    commit: str,
    url: str,
    limits: Limits,
) -> tuple[list[Candidate], list[dict[str, Any]]]:
    """Blobs from the repository tree: an owner can select one file without the whole archive."""
    candidates: list[Candidate] = []
    refusals: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("type") != "blob":
            continue
        path = entry.get("path")
        size = entry.get("size")
        if not isinstance(path, str) or not path:
            continue
        base = path.rsplit("/", 1)[-1]
        kind = MANIFEST_NAMES.get(base)
        license_file = bool(LICENSE_NAMES.match(base))
        fmt = _format_of(path)
        if fmt is None and kind is None and not license_file:
            continue
        if ".." in path.split("/") or path.startswith("/"):
            refusals.append({"path": path, "code": "visual.archive_traversal"})
            continue
        if not isinstance(size, int) or size > limits.max_download_bytes:
            refusals.append({"path": path, "code": "visual.repository_blob_too_large"})
            continue
        if len(candidates) >= limits.max_documents:
            refusals.append({"path": path, "code": "visual.repository_entry_limit"})
            break
        candidates.append(
            Candidate(
                source_id=_stable_id(url, path),
                url=_raw_url(owner, name, commit, path),
                # The model picks by reading the candidate list; a repo blob without its path is
                # indistinguishable from a licence file when every other field is the same.
                path=path,
                kind="repo-file",
                format=fmt,
                bytes=size,
            )
        )
    return candidates, refusals


def _discover_repository(
    url: str,
    repo: tuple[str, str, str],
    *,
    limits: Limits,
    get: Callable[[str], fetch.Document],
) -> Discovery:
    owner, name, ref = repo
    api = get(f"https://api.github.com/repos/{owner}/{name}")
    try:
        meta = json.loads(api.body.decode("utf-8", "replace"))
    except json.JSONDecodeError as exc:
        raise DiscoveryError(
            "visual.repo_unreadable", "The repository metadata is not JSON"
        ) from exc
    if not isinstance(meta, dict):
        raise DiscoveryError("visual.repo_unreadable", "The repository metadata is not an object")
    branch = ref or str(meta.get("default_branch") or "main")
    revision = get(f"https://api.github.com/repos/{owner}/{name}/commits/{branch}")
    try:
        revision_meta = json.loads(revision.body.decode("utf-8", "replace"))
        commit = str(revision_meta.get("sha") or "")
    except json.JSONDecodeError as exc:
        raise DiscoveryError("visual.repo_unreadable", "The revision metadata is not JSON") from exc
    pinned = commit or branch
    tree = get(f"https://api.github.com/repos/{owner}/{name}/git/trees/{pinned}?recursive=1")
    try:
        tree_doc = json.loads(tree.body.decode("utf-8", "replace"))
    except json.JSONDecodeError as exc:
        raise DiscoveryError("visual.repo_unreadable", "The repository tree is not JSON") from exc
    entries = tree_doc.get("tree") if isinstance(tree_doc, dict) else None
    if not isinstance(entries, list):
        raise DiscoveryError("visual.repo_unreadable", "The repository tree is not a listing")
    candidates, refusals = _repo_candidates(entries, owner, name, pinned, url, limits)
    if isinstance(tree_doc, dict) and tree_doc.get("truncated"):
        refusals.append({"path": None, "code": "visual.repo_tree_truncated"})
    license_spec = meta.get("license") if isinstance(meta.get("license"), dict) else {}
    license_id = str((license_spec or {}).get("spdx_id") or "") or None
    if license_id in ("NOASSERTION", "NONE"):
        license_id = None
    source = {
        "url": f"https://github.com/{owner}/{name}",
        "kind": "repository",
        "retrieved_at": datetime.now(UTC).isoformat(),
        "content_type": tree.content_type,
        "etag": tree.etag,
        "sha256": hashlib.sha256(tree.body).hexdigest(),
        "bytes": len(tree.body),
        "ref": pinned,
    }
    discovery = Discovery(source=source, candidates=candidates, refusals=refusals)
    if license_id and license_id in LICENSES:
        stated = LICENSES[license_id]
        discovery.licenses.append(
            {
                "id": license_id,
                "url": str((license_spec or {}).get("url") or stated["url"] or ""),
                "commercial_use": stated["commercial_use"],
                "derivative_allowed": stated["derivative_allowed"],
                "redistribution": stated["redistribution"],
                "evidence": f"https://api.github.com/repos/{owner}/{name}",
                "path": None,
            }
        )
    elif not discovery.licenses:
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("type") != "blob":
                continue
            path = entry.get("path")
            if not isinstance(path, str) or not LICENSE_NAMES.match(path.rsplit("/", 1)[-1]):
                continue
            try:
                text = get(_raw_url(owner, name, pinned, path)).body[:TEXT_MAX_PARSE_BYTES]
            except fetch.DownloadError:
                break
            detected = license_of(text.decode("utf-8", "replace"))
            if detected:
                discovery.licenses.append(
                    {**detected, "evidence": _raw_url(owner, name, pinned, path), "path": path}
                )
                break
    for candidate in discovery.candidates:
        if discovery.licenses:
            candidate.license_id = str(discovery.licenses[0]["id"])
            candidate.license_url = discovery.licenses[0].get("url")
    manifests = [
        candidate
        for candidate in discovery.candidates
        if MANIFEST_NAMES.get((candidate.path or candidate.url).rsplit("/", 1)[-1]) is not None
    ][:2]
    for candidate in manifests:
        base = candidate.url.rsplit("/", 1)[-1]
        kind = MANIFEST_NAMES.get(base)
        if kind is None:
            continue
        try:
            text = get(candidate.url).body[:TEXT_MAX_PARSE_BYTES]
        except fetch.DownloadError:
            continue
        discovery.dependencies.extend(_dependency_entries(text, base, kind, candidate.url))
    return discovery


def _licenses_from_archive(
    body: bytes, name: str, candidates: list[Candidate]
) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for candidate in candidates:
        if not candidate.path:
            continue
        if not LICENSE_NAMES.match(candidate.path.rsplit("/", 1)[-1]):
            continue
        try:
            text = read_entry(body, candidate.path, Limits(20, 2 * 1024 * 1024, 30, 3)).decode(
                "utf-8", "replace"
            )
        except DiscoveryError:
            continue
        stated = license_of(text)
        if stated:
            found.append({**stated, "evidence": f"{name}#{candidate.path}", "path": candidate.path})
            break
    return found


def _dependencies_from_archive(
    body: bytes, name: str, candidates: list[Candidate]
) -> list[dict[str, Any]]:
    """Declared dependencies of the manifests an archive carries, as data, not resolved."""
    found: list[dict[str, Any]] = []
    for candidate in candidates:
        if not candidate.path:
            continue
        base = candidate.path.rsplit("/", 1)[-1]
        kind = MANIFEST_NAMES.get(base)
        if kind is None:
            continue
        try:
            text = read_entry(body, candidate.path, Limits(20, 512 * 1024, 30, 3))
        except DiscoveryError:
            continue
        found.extend(_dependency_entries(text, base, kind, candidate.path))
    return found


def _dependency_entries(text: bytes, base: str, kind: str, path: str) -> list[dict[str, Any]]:
    """The declarations one manifest carries, bounded by MAX_REFERENCES."""
    found: list[dict[str, Any]] = []
    if kind == "npm":
        try:
            document = json.loads(text.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            return found
        declared = document.get("dependencies") if isinstance(document, dict) else None
        if isinstance(declared, dict):
            for dep, version in list(declared.items())[:MAX_REFERENCES]:
                found.append(
                    {
                        "name": str(dep)[:120],
                        "version": str(version)[:60],
                        "license_id": None,
                        "path": path,
                    }
                )
    elif kind == "pack":
        try:
            document = json.loads(text.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            return found
        stated = document.get("license") if isinstance(document, dict) else None
        found.append(
            {
                "name": base,
                "version": None,
                "license_id": str(stated)[:128] if stated else None,
                "path": path,
            }
        )
    else:
        found.append({"name": base, "version": None, "license_id": None, "path": path})
    return found


def reference_hashes(body: bytes, entry: str, limits: Limits) -> list[dict[str, Any]]:
    """Hashes of the files an entry names relatively, so a dependency is pinned, not trusted."""
    try:
        text = read_entry(body, entry, limits).decode("utf-8", "replace")
    except DiscoveryError:
        return []
    parent = entry.rsplit("/", 1)[0] if "/" in entry else ""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for reference in REFERENCE.findall(text):
        if reference in seen or reference.endswith(BUILD_FILES):
            continue
        seen.add(reference)
        target = f"{parent}/{reference}".lstrip("/") if parent else reference
        try:
            data = read_entry(body, target, limits)
        except DiscoveryError:
            continue
        found.append(
            {
                "path": target,
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            }
        )
        if len(found) >= MAX_REFERENCES:
            break
    return found
