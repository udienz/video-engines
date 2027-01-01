"""The built-in sources an acquisition may name instead of a bare URL.

Each source is a small, deterministic adapter over one public catalogue. It answers two
questions and nothing else: *what does this catalogue offer for this brief* (``browse``) and *what
files does this one entry need* (``resolve``). Both answers are plain data. The adapter never
imports, never validates a licence, never stores anything and never runs a model: it hands the
existing discovery record and the existing import pipeline the same shapes a page or archive gives
them, so licence ruling, bounded fetch, digest check, immutable version, adaptation and approval
all keep working unchanged.

A source is *optional*. Poly Haven, ambientCG, Kenney, KayKit, Quaternius, NASA and the
Smithsonian are extra places a missing asset can come from; none of them is required for the
engine to produce a Video, and an outage makes the next source or the procedural fallback answer
instead of holding a production. That is why ``browse`` never raises: an unreachable catalogue
returns an empty list with the reason recorded.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from ve_api.visual_assets import fetch
from ve_contracts.model import MAX_TRIANGLES

# The agent string every request sends. Poly Haven's terms ask for an identifiable client, and one
# constant keeps that true for every source instead of one adapter remembering it.
USER_AGENT = "VideoEngines/1.0 (+https://github.com/udienz/video-engines)"


class SourceError(RuntimeError):
    """A source could not answer. ``code`` is stable and shown to the owner as-is."""

    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


@dataclass(frozen=True)
class Offering:
    """One catalogue entry, as the planner compares it with a demand."""

    source_id: str
    title: str
    url: str
    formats: tuple[str, ...]
    tags: tuple[str, ...] = ()
    license_id: str | None = None
    bytes: int | None = None
    note: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_view(self) -> dict[str, Any]:
        return {
            "source": self.source_id.split(":", 1)[0],
            "id": self.source_id,
            "title": self.title,
            "url": self.url,
            "formats": list(self.formats),
            "tags": list(self.tags),
            "license_id": self.license_id,
            "bytes": self.bytes,
            "note": self.note,
        }


@dataclass(frozen=True)
class Resolved:
    """The files one entry needs: the main document plus everything it names."""

    main: str
    files: dict[str, str]  # relative path -> absolute URL
    license_id: str | None
    license_url: str | None
    attribution: str | None
    note: str | None
    sha256: dict[str, str] = field(default_factory=dict)
    # What identifies a file whose address is signed again on every request.
    pinned: dict[str, str] | None = None

    def manifest_bytes(self) -> bytes:
        """Stable discovery identity, separate from the downloaded media digests."""
        from dataclasses import asdict

        stated = asdict(self)
        pinned = stated.pop("pinned")
        if pinned is not None:
            stated["files"] = pinned
        return json.dumps(stated, sort_keys=True, separators=(",", ":")).encode()


Getter = Callable[[str], fetch.Document]


def _getter(limits: Any) -> Getter:
    """A bounded fetch bound to the acquisition's own limits, sending the identifying agent."""

    def get(url: str) -> fetch.Document:
        return fetch.download_document(
            url,
            limit=limits.max_download_bytes,
            timeout=limits.timeout,
            max_redirects=limits.max_redirects,
            user_agent=USER_AGENT,
        )

    return get


def _json(document: fetch.Document, code: str) -> Any:
    try:
        return json.loads(document.body.decode("utf-8", "replace"))
    except json.JSONDecodeError as exc:
        raise SourceError(code, "The catalogue answer is not JSON") from exc


@dataclass(frozen=True)
class Source:
    """One built-in catalogue. ``hosts`` decides which URLs it answers for."""

    id: str
    title: str
    hosts: tuple[str, ...]
    license_id: str | None
    license_url: str | None
    attribution: str | None
    browse: Callable[[str, Any, Getter], list[Offering]]
    resolve: Callable[[str, Any, Getter], Resolved]

    def as_view(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "hosts": list(self.hosts),
            "license_id": self.license_id,
            "license_url": self.license_url,
        }


# --- Poly Haven ---------------------------------------------

PH_API = "https://api.polyhaven.com"
PH_CREDIT = "Poly Haven (polyhaven.com), CC0"
# Resolution preference: a 2k set covers a 1080-line frame without scaling a texture up. The 4k set
# fits the contract too, and is what remains when an entry publishes no 2k one.
PH_SIZES = ("2k", "4k", "1k")


def _ph_browse(brief: str, limits: Any, get: Getter) -> list[Offering]:
    catalogue = _json(get(f"{PH_API}/assets?t=models"), "source.catalogue_unreadable")
    if not isinstance(catalogue, dict):
        raise SourceError("source.catalogue_unreadable", "The catalogue is not an object")
    wanted = [word for word in brief.casefold().replace(",", " ").split() if len(word) > 2]
    found: list[Offering] = []
    for identifier, entry in catalogue.items():
        if not isinstance(entry, dict):
            continue
        haystack = " ".join(
            [
                str(entry.get("name") or identifier),
                " ".join(str(tag) for tag in entry.get("tags") or ()),
                " ".join(str(tag) for tag in entry.get("categories") or ()),
                str(entry.get("description") or ""),
            ]
        ).casefold()
        score = sum(1 for word in wanted if word in haystack)
        found.append(
            Offering(
                source_id=f"polyhaven:{identifier}",
                title=str(entry.get("name") or identifier),
                url=f"https://polyhaven.com/a/{identifier}",
                formats=("glb",),
                tags=tuple(str(tag) for tag in entry.get("tags") or ()),
                license_id="CC0-1.0",
                note=f"match {score}",
                extra={"score": score, "polycount": entry.get("polycount")},
            )
        )
    found.sort(key=lambda item: (-int(item.extra.get("score") or 0), item.title))
    return found[: limits.max_documents]


def _ph_files(identifier: str, get: Getter) -> dict[str, Any]:
    document = _json(get(f"{PH_API}/files/{quote(identifier)}"), "source.catalogue_unreadable")
    if not isinstance(document, dict):
        raise SourceError("source.catalogue_unreadable", "The file list is not an object")
    return document


def _ph_resolve(url: str, limits: Any, get: Getter) -> Resolved:
    identifier = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
    if not identifier:
        raise SourceError("source.unknown_entry", "The URL names no Poly Haven asset")
    files = _ph_files(identifier, get)
    gltf = files.get("gltf")
    if not isinstance(gltf, dict):
        raise SourceError(
            "source.no_compatible_file",
            "This asset publishes no glTF, so it cannot become a model",
            {"available": sorted(files)},
        )
    chosen: dict[str, Any] | None = None
    for size in PH_SIZES:
        candidate = gltf.get(size)
        if isinstance(candidate, dict):
            chosen = candidate
            break
    if chosen is None:
        raise SourceError("source.no_compatible_file", "This asset publishes no glTF size")
    # `/files` nests the document under `gltf` and its siblings under `include`.
    nested = chosen.get("gltf")
    document = nested if isinstance(nested, dict) else chosen
    main_url = str(document.get("url") or "")
    if not main_url:
        raise SourceError("source.catalogue_unreadable", "The file list names no glTF document")
    name = urlsplit(main_url).path.rsplit("/", 1)[-1]
    resolved = {name: main_url}
    for path, detail in (document.get("include") or {}).items():
        if not isinstance(detail, dict) or not detail.get("url"):
            continue
        resolved[str(path)] = str(detail["url"])
    if len(resolved) > limits.max_documents:
        raise SourceError(
            "source.too_many_files", "The asset names more files than one import accepts"
        )
    return Resolved(
        main=name,
        files=resolved,
        license_id="CC0-1.0",
        license_url="https://creativecommons.org/publicdomain/zero/1.0/",
        attribution=PH_CREDIT,
        note=f"Poly Haven {identifier} ({'glTF binary' if name.endswith('.glb') else 'glTF'})",
    )


# --- ambientCG ----------------------------------------------

AC_API = "https://ambientcg.com/api/v3"
AC_CREDIT = "ambientCG (ambientcg.com), CC0"
# A model pack is published as a quality/resolution/format triple. The low-polygon mesh fits the
# static triangle limit; its texture is taken at the resolution a 1080-line frame can show.
AC_MODEL_ATTRIBUTES = ("LQ-2K-JPG", "LQ-1K-JPG", "SQ-2K-JPG", "SQ-1K-JPG")


def _ac_asset(entry: dict[str, Any], kind: str) -> Offering | None:
    identifier = str(entry.get("id") or "")
    if not identifier:
        return None
    downloads = entry.get("downloads") or []
    if not isinstance(downloads, list) or not downloads:
        return None
    attributes = {str(item.get("attributes")) for item in downloads if isinstance(item, dict)}
    formats = ("glb",) if kind == "3d-model" else ("png", "jpeg")
    return Offering(
        source_id=f"ambientcg:{identifier}",
        title=str(entry.get("title") or identifier),
        url=str(entry.get("url") or f"https://ambientcg.com/view?id={identifier}"),
        formats=formats,
        tags=tuple(str(tag) for tag in entry.get("tags") or ()),
        license_id="CC0-1.0",
        note=f"{kind}: {len(attributes)} downloads",
        extra={"kind": kind, "downloads": len(attributes)},
    )


def _ac_browse(brief: str, limits: Any, get: Getter) -> list[Offering]:
    found: list[Offering] = []
    for kind in ("3d-model", "material"):
        query = urlencode(
            {
                "type": kind,
                "limit": min(limits.max_documents, 50),
                "include": "downloads,title,url,tags,type",
            }
        )
        document = _json(get(f"{AC_API}/assets?{query}"), "source.catalogue_unreadable")
        rows = document.get("assets") if isinstance(document, dict) else None
        if not isinstance(rows, list):
            continue
        for entry in rows:
            if isinstance(entry, dict):
                offering = _ac_asset(entry, kind)
                if offering is not None:
                    found.append(offering)
    return found[: limits.max_documents]


def _ac_resolve(url: str, limits: Any, get: Getter) -> Resolved:
    identifier = ""
    parts = urlsplit(url)
    if parts.query:
        for pair in parts.query.split("&"):
            key, _, value = pair.partition("=")
            if key == "id":
                identifier = value
    if not identifier:
        identifier = parts.path.rstrip("/").rsplit("/", 1)[-1]
    if not identifier:
        raise SourceError("source.unknown_entry", "The URL names no ambientCG asset")
    query = urlencode({"id": identifier, "limit": 1, "include": "downloads,title,url,tags,type"})
    document = _json(get(f"{AC_API}/assets?{query}"), "source.catalogue_unreadable")
    rows = document.get("assets") if isinstance(document, dict) else None
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        raise SourceError("source.unknown_entry", "The catalogue does not list this asset")
    entry = rows[0]
    if entry.get("id") != identifier:
        raise SourceError("source.unknown_entry", "The catalogue returned another asset")
    downloads = [item for item in entry.get("downloads") or [] if isinstance(item, dict)]
    if not downloads:
        raise SourceError("source.no_compatible_file", "This asset publishes no download")
    preferred = (
        AC_MODEL_ATTRIBUTES
        if str(entry.get("type")) == "3d-model"
        else ("2K-JPG", "2K-PNG", "1K-JPG")
    )
    chosen = None
    for attribute in preferred:
        chosen = next((item for item in downloads if item.get("attributes") == attribute), None)
        if chosen is not None:
            break
    if chosen is None:
        chosen = downloads[0]
    target = str(chosen.get("url") or "")
    if not target:
        raise SourceError("source.catalogue_unreadable", "The download names no file")
    name = urlsplit(target).path.rsplit("/", 1)[-1] or f"{identifier}.zip"
    if not name.lower().endswith(".zip"):
        name = f"{identifier}.zip"
    return Resolved(
        main=name,
        files={name: target},
        license_id="CC0-1.0",
        license_url="https://creativecommons.org/publicdomain/zero/1.0/",
        attribution=AC_CREDIT,
        note=f"ambientCG {identifier} ({chosen.get('attributes')})",
    )


# --- Kenney -------------------------------------------------

KENNEY_CREDIT = "Kenney (kenney.nl), CC0"
KENNEY_HOST = "https://kenney.nl"
KENNEY_LINK = "https://kenney.nl/download-link"


def _kenney_pack(url: str) -> str:
    """The pack slug a Kenney asset page names, e.g. ``space-kit``."""
    return urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]


def _kenney_browse(brief: str, limits: Any, get: Getter) -> list[Offering]:
    """The 3D category listing names the packs that can hold a model, one page at a time."""
    listing = get(f"{KENNEY_HOST}/assets/category:3D")
    from html.parser import HTMLParser

    class _Packs(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.slugs: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if tag != "a":
                return
            target = dict(attrs).get("href") or ""
            marker = f"{KENNEY_HOST}/assets/"
            if not target.startswith(marker):
                return
            slug = target[len(marker) :].strip("/")
            # Facet links (`category:3D`, `tag:...`, `page:2`) are navigation, not a pack.
            if not slug or ":" in slug or "/" in slug or slug == "random":
                return
            if slug not in self.slugs:
                self.slugs.append(slug)

    parser = _Packs()
    parser.feed(listing.body[: 2 * 1024 * 1024].decode("utf-8", "replace"))
    wanted = {word for word in brief.casefold().replace(",", " ").split() if len(word) > 2}
    scored = [(len(wanted & set(slug.replace("-", " ").split())), slug) for slug in parser.slugs]
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [
        Offering(
            source_id=f"kenney:{slug}",
            title=slug.replace("-", " ").title(),
            url=f"{KENNEY_HOST}/assets/{slug}",
            formats=("glb", "png"),
            license_id="CC0-1.0",
            note=f"match {score}",
            extra={"score": score},
        )
        for score, slug in scored[: limits.max_documents]
    ]


def _kenney_resolve(url: str, limits: Any, get: Getter) -> Resolved:
    slug = _kenney_pack(url)
    if not slug:
        raise SourceError("source.unknown_entry", "The URL names no Kenney pack")
    page = get(f"{KENNEY_HOST}/assets/{slug}")
    text = page.body.decode("utf-8", "replace")
    if "creativecommons.org/publicdomain/zero/1.0" not in text.lower():
        raise SourceError("source.license_not_cc0", "Kenney pack lacks a CC0 dedication")
    marker = "data-download-id='"
    index = text.find(marker)
    if index < 0:
        raise SourceError("source.no_compatible_file", "The pack page carries no download link")
    remainder = text[index + len(marker) :]
    encoded = remainder.split("'", 1)[0]
    if not encoded:
        raise SourceError("source.no_compatible_file", "The pack page names no download")
    # The site hands the archive URL from a JSON endpoint that wants the pack's own identifier.
    answer = _json(
        get(f"{KENNEY_LINK}/{encoded}"),
        "source.catalogue_unreadable",
    )
    archive = answer.get("url") if isinstance(answer, dict) else None
    if not isinstance(archive, str) or not archive.startswith("https://kenney.nl/"):
        raise SourceError("source.no_compatible_file", "The pack has no official archive")
    name = f"{slug}.zip"
    return Resolved(
        main=name,
        files={name: str(archive)},
        license_id="CC0-1.0",
        license_url="https://creativecommons.org/publicdomain/zero/1.0/",
        attribution=KENNEY_CREDIT,
        note=f"Kenney {slug} archive",
        pinned={name: f"{KENNEY_LINK}/{encoded}"},
    )


# --- KayKit -------------------------------------------------

KAYKIT_CREDIT = "KayKit / Kay Lousberg (kaylousberg.com), CC0"
KAYKIT_ORG = "https://api.github.com/orgs/KayKit-Game-Assets"


def _kaykit_browse(brief: str, limits: Any, get: Getter) -> list[Offering]:
    repositories = _json(get(f"{KAYKIT_ORG}/repos?per_page=100"), "source.catalogue_unreadable")
    if not isinstance(repositories, list):
        raise SourceError("source.catalogue_unreadable", "The repository list is not a list")
    wanted = {word for word in brief.casefold().replace(",", " ").split() if len(word) > 2}
    offered: list[Offering] = []
    for entry in repositories:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "")
        if not name:
            continue
        words = set(name.replace("-", " ").replace("_", " ").casefold().split())
        score = len(wanted & words)
        offered.append(
            Offering(
                source_id=f"kaykit:{name}",
                title=name.replace("-", " "),
                url=f"https://github.com/KayKit-Game-Assets/{name}",
                formats=("glb",),
                license_id="CC0-1.0",
                note=f"match {score}",
                extra={"score": score},
            )
        )
    offered.sort(key=lambda item: (-int(item.extra.get("score") or 0), item.title))
    return offered[: limits.max_documents]


def _kaykit_resolve(url: str, limits: Any, get: Getter) -> Resolved:
    """A KayKit pack is a repository: one glTF, its buffer and its shared texture."""
    parts = urlsplit(url)
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) < 2:
        raise SourceError("source.unknown_entry", "The URL names no KayKit repository")
    import re

    if len(segments) != 2 or not re.fullmatch(r"[a-zA-Z0-9_-]+", segments[1]):
        raise SourceError("source.unknown_entry", "Select a complete KayKit pack")
    repository = f"{segments[0]}/{segments[1]}"
    meta = _json(get(f"https://api.github.com/repos/{repository}"), "source.catalogue_unreadable")
    branch = str((meta or {}).get("default_branch") or "main") if isinstance(meta, dict) else "main"
    revision = _json(
        get(f"https://api.github.com/repos/{repository}/commits/{branch}"),
        "source.catalogue_unreadable",
    )
    commit = str((revision or {}).get("sha") or branch) if isinstance(revision, dict) else branch
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise SourceError("source.catalogue_unreadable", "Missing immutable KayKit revision")
    tree = _json(
        get(f"https://api.github.com/repos/{repository}/git/trees/{commit}?recursive=1"),
        "source.catalogue_unreadable",
    )
    entries = tree.get("tree") if isinstance(tree, dict) else None
    if not isinstance(entries, list):
        raise SourceError("source.catalogue_unreadable", "The repository tree is not a listing")
    licenses = [
        str(item["path"])
        for item in entries
        if isinstance(item, dict)
        and item.get("type") == "blob"
        and re.fullmatch(r"licen[sc]e(?:\.(?:txt|md))?", str(item.get("path")), re.I)
    ]
    if len(licenses) != 1:
        raise SourceError("source.license_not_cc0", "No unambiguous KayKit pack license")
    evidence = f"https://raw.githubusercontent.com/{repository}/{commit}/{licenses[0]}"
    terms = get(evidence).body.lower()
    if not (b"cc0 1.0" in terms or b"creativecommons.org/publicdomain/zero/1.0" in terms):
        raise SourceError("source.license_not_cc0", "The KayKit pack is not verified CC0")
    models = [
        entry
        for entry in entries
        if isinstance(entry, dict)
        and entry.get("type") == "blob"
        and str(entry.get("path") or "").lower().endswith(".gltf")
    ]
    if not models:
        raise SourceError("source.no_compatible_file", "This pack publishes no glTF")
    # The shortest path is the flat `gltf/` folder the pack documents, not a viewer copy.
    chosen = sorted(models, key=lambda entry: (len(str(entry["path"])), str(entry["path"])))[0]
    path = str(chosen["path"])
    base = f"https://raw.githubusercontent.com/{repository}/{commit}"
    document = _json(get(f"{base}/{quote(path)}"), "source.catalogue_unreadable")
    if not isinstance(document, dict):
        raise SourceError("source.catalogue_unreadable", "The glTF document is not an object")
    parent = path.rsplit("/", 1)[0] if "/" in path else ""
    resolved = {path.rsplit("/", 1)[-1]: f"{base}/{quote(path)}"}
    wanted = [
        str(buffer.get("uri"))
        for buffer in document.get("buffers") or []
        if isinstance(buffer, dict)
    ]
    wanted += [
        str(image.get("uri")) for image in document.get("images") or [] if isinstance(image, dict)
    ]
    for reference in wanted:
        if not reference or reference.startswith("data:") or "://" in reference:
            continue
        target = f"{parent}/{reference}".lstrip("/") if parent else reference
        resolved[reference] = f"{base}/{quote(target)}"
    if len(resolved) > limits.max_documents:
        raise SourceError(
            "source.too_many_files", "The pack names more files than one import takes"
        )
    return Resolved(
        main=path.rsplit("/", 1)[-1],
        files=resolved,
        license_id="CC0-1.0",
        license_url="https://creativecommons.org/publicdomain/zero/1.0/",
        attribution=KAYKIT_CREDIT,
        note=f"KayKit {path}: {evidence}",
    )


# --- Quaternius ---------------------------------------------

QUATERNIUS_CREDIT = "Quaternius (quaternius.com), CC0"
# The archive's License.txt explicitly dedicates this release to CC0, unlike QAL packs.
QUATERNIUS_PACKS = {
    "https://opengameart.org/content/lowpoly-modular-dungeon-pack": (
        "Lowpoly Modular Dungeon",
        "https://opengameart.org/sites/default/files/Updated%20Modular%20Dungeon%20-%20May%202019.zip",
        "bb9959ffd2c80b28bcd4ea574eaf4c9dd62a70fda4d61dbc5d6f5193a3f94630",
    ),
}


def _quaternius_browse(brief: str, limits: Any, get: Getter) -> list[Offering]:
    return [
        Offering(f"quaternius:{digest}", title, url, ("obj",), license_id="CC0-1.0")
        for url, (title, _, digest) in QUATERNIUS_PACKS.items()
        if not brief or set(brief.casefold().split()) & set(title.casefold().split())
    ][: limits.max_documents]


def _quaternius_resolve(url: str, limits: Any, get: Getter) -> Resolved:
    if url not in QUATERNIUS_PACKS:
        raise SourceError("source.license_not_cc0", "No verified CC0 Quaternius release")
    title, archive, digest = QUATERNIUS_PACKS[url]
    page = get(url).body.decode("utf-8", "replace")
    if archive not in page or "creativecommons.org/publicdomain/zero/1.0/" not in page:
        raise SourceError("source.license_not_cc0", "The verified CC0 release is no longer listed")
    name = "dungeon.zip"
    return Resolved(
        name,
        {name: archive},
        "CC0-1.0",
        SOURCES["quaternius"].license_url,
        QUATERNIUS_CREDIT,
        f"{title}: License.txt",
        {name: digest},
    )


# --- NASA 3D Resources --------------------------------------

NASA_CREDIT = "NASA 3D Resources (nasa.gov), NASA media guidelines"
NASA_REPO = "nasa/NASA-3D-Resources"

# The public-domain statement of the release holds for these models only after each was viewed: no
# agency insignia, no third-party mark, and a file the renderer's contract accepts.
NASA_REVIEWED = frozenset(
    f"3D Models/{path}.glb"
    for path in (
        "70-meter Dish/70 meter dish",
        "1999 RQ36 asteroid/1999 RQ36 asteroid",
        "Active Cavity Irradiance Monitor Satellite (AcrimSAT) (A)/"
        "Active Cavity Irradiance Monitor Satellite (AcrimSAT) (A)",
        "Advanced Composition Explorer/Advanced Composition Explorer",
        "Ice, Clouds, and Land Elevation Satellite (ICESat) (A)/"
        "Ice, Clouds, and Land Elevation Satellite (ICESat) (A)",
        "Space Shuttle Parts/External tank",
        "Space Shuttle Parts/Solid Rocket Booster",
    )
)


def _nasa_browse(brief: str, limits: Any, get: Getter) -> list[Offering]:
    tree = _json(
        get(f"https://api.github.com/repos/{NASA_REPO}/git/trees/master?recursive=1"),
        "source.catalogue_unreadable",
    )
    entries = tree.get("tree") if isinstance(tree, dict) else None
    if not isinstance(entries, list):
        return []
    models = [
        str(entry["path"])
        for entry in entries
        if isinstance(entry, dict)
        and entry.get("type") == "blob"
        and str(entry.get("path") or "").lower().endswith(".glb")
    ]
    wanted = {word for word in brief.casefold().replace(",", " ").split() if len(word) > 2}
    scored = [
        (len(wanted & set(path.replace("/", " ").replace(".", " ").casefold().split())), path)
        for path in models
    ]
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [
        Offering(
            source_id=f"nasa:{path}",
            title=path.rsplit("/", 1)[-1].rsplit(".", 1)[0],
            url=f"https://github.com/{NASA_REPO}/blob/master/{quote(path)}",
            formats=("glb",),
            license_id=None,
            note="NASA media guidelines are not a CC0 dedication",
            extra={"score": score, "path": path},
        )
        for score, path in scored[: limits.max_documents]
    ]


def _nasa_resolve(url: str, limits: Any, get: Getter) -> Resolved:
    from urllib.parse import unquote

    prefix = f"https://github.com/{NASA_REPO}/blob/master/3D Models/"
    path = f"3D Models/{unquote(url).removeprefix(prefix)}"
    if not unquote(url).startswith(prefix) or path not in NASA_REVIEWED:
        raise SourceError("source.rights_unverified", "No rights review for this NASA model")
    revision = _json(
        get(f"https://api.github.com/repos/{NASA_REPO}/commits/master"),
        "source.catalogue_unreadable",
    )
    import re

    commit = str(revision.get("sha", ""))
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise SourceError("source.catalogue_unreadable", "Missing NASA revision")
    base = f"https://raw.githubusercontent.com/{NASA_REPO}/{commit}"
    evidence = f"{base}/README.md"
    if b"These assets are free and without copyright." not in get(evidence).body:
        raise SourceError("source.rights_unverified", "NASA release lacks a copyright statement")
    name = path.rsplit("/", 1)[1]
    return Resolved(
        name,
        {name: f"{base}/{quote(path)}"},
        "LicenseRef-NASA-3D-Public-Domain",
        SOURCES["nasa"].license_url,
        NASA_CREDIT,
        f"{evidence}: free and without copyright. No endorsement or insignia use.",
    )


SI_CREDIT = "Smithsonian Open Access (si.edu), CC0 media"
SI_BUCKET = "https://smithsonian-open-access.s3.amazonaws.com"


def _si_browse(brief: str, limits: Any, get: Getter) -> list[Offering]:
    import re

    listing = get(f"{SI_BUCKET}/?list-type=2&prefix=3d/&max-keys=1000")
    files = re.findall(
        rb"<Key>(3d/[a-f0-9-]{36}/[A-Za-z0-9_.-]+[.](?:glb|obj))</Key>", listing.body
    )
    words = set(re.findall(r"[a-z0-9]{3,}", brief.lower()))
    paths = sorted(
        {key.decode() for key in files}, key=lambda path: (not path.endswith(".glb"), path)
    )
    return [
        Offering(
            f"smithsonian:{path}",
            path.rsplit("/", 1)[1],
            f"{SI_BUCKET}/{path}",
            (path.rsplit(".", 1)[1],),
        )
        for path in paths
        if not words or any(word in path.rsplit("/", 1)[1].lower() for word in words)
    ][: limits.max_documents]


def _si_resolve(url: str, limits: Any, get: Getter) -> Resolved:
    import re

    if not re.fullmatch(
        re.escape(SI_BUCKET) + r"/3d/[a-f0-9-]{36}/[A-Za-z0-9_.-]+[.](glb|obj)", url
    ):
        raise SourceError("source.unknown_entry", "Select an official Smithsonian model file")
    parent, name = url.rsplit("/", 1)
    evidence = f"{parent}/scene.svx.json"
    scene = _json(get(evidence), "source.catalogue_unreadable")
    try:
        return _si_media(scene, url, name, evidence, get)
    except (AttributeError, TypeError) as exc:
        raise SourceError(
            "source.catalogue_unreadable", "Invalid Smithsonian media record"
        ) from exc


def _si_media(scene: Any, url: str, name: str, evidence: str, get: Getter) -> Resolved:
    import hashlib
    import re

    # Only an explicit licence on the exact model derivative counts, not the collection record.
    for model in scene.get("models", []):
        for derivative in model.get("derivatives", []):
            for asset in derivative.get("assets", []):
                if asset.get("uri") != name or not asset.get("license"):
                    continue
                if asset["license"] != "CC0-1.0":
                    raise SourceError("source.license_not_cc0", "Restricted model derivative")
                return Resolved(name, {name: url}, "CC0-1.0", evidence, SI_CREDIT, name)
    for meta in scene.get("metas", []):
        record = str(meta.get("collection", {}).get("edanRecordId", ""))
        if not re.fullmatch(r"edanmdm:[a-zA-Z0-9_.-]+", record):
            continue
        endpoint = f"https://api.si.edu/openaccess/api/v1.0/content/{record}"
        response = _json(get(endpoint), "source.catalogue_unreadable").get("response", {})
        content = response.get("content", response).get("descriptiveNonRepeating", {})
        for media in content.get("online_media", {}).get("media", []):
            if media.get("usage", {}).get("access") != "CC0":
                continue
            if media.get("content") == url:
                return Resolved(name, {name: url}, "CC0-1.0", endpoint, SI_CREDIT, name)
            # EDAN grants rights to a Voyager media package, not every file in a
            # similarly named bucket. Pin the actual member served by that package
            # and require the selected Open Access bytes to match at import.
            package = "3d_package:" + url.split("/")[-2]
            if (
                media.get("type") == "3d_voyager"
                and media.get("id") == package
                and media.get("content") == f"https://3d-api.si.edu/voyager/{package}"
            ):
                member = f"https://3d-api.si.edu/content/document/{package}/{name}"
                document = get(member)
                if document.final_url != member:
                    raise SourceError("source.license_not_cc0", "Unverified Voyager redirect")
                digest = hashlib.sha256(document.body).hexdigest()
                return Resolved(
                    name, {name: url}, "CC0-1.0", endpoint, SI_CREDIT, member, {name: digest}
                )
        break
    raise SourceError("source.license_not_cc0", "No explicit CC0 designation for this media file")


# --- Sketchfab -----------------------------------------------

SK_API = "https://api.sketchfab.com/v3"
SK_TOKEN = "visual.sketchfab_api_token"  # noqa: S105  the name of a credential
# No share-alike, non-commercial or no-derivatives terms. "free-st" is the free Standard licence:
# any commercial use and derivative works, but the file itself is not passed on (the paid "st" one
# cannot be downloaded through this API).
SK_LICENSES = {
    "cc0": ("CC0-1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
    "by": ("CC-BY-4.0", "https://creativecommons.org/licenses/by/4.0/"),
    "free-st": ("LicenseRef-Sketchfab-Free-Standard", "https://sketchfab.com/licenses"),
}


def _sk_no_ai(model: dict[str, Any]) -> bool:
    """The author's NoAI tag; the acquisition shows models to an AI, so they are left alone."""
    return any(str(tag.get("name")).lower() == "noai" for tag in model.get("tags") or ())


def _sk_browse(brief: str, limits: Any, get: Getter) -> list[Offering]:
    """Downloadable models within the triangle limit: CC0, CC-BY, then Free Standard."""
    found: list[Offering] = []
    for slug, (license_id, _) in SK_LICENSES.items():
        query = urlencode(
            {
                "type": "models",
                "q": brief,
                "downloadable": "true",
                "license": slug,
                "max_face_count": MAX_TRIANGLES,
                "count": min(limits.max_documents, 24),
            }
        )
        document = _json(get(f"{SK_API}/search?{query}"), "source.catalogue_unreadable")
        rows = document.get("results") if isinstance(document, dict) else None
        for entry in rows or []:
            if not isinstance(entry, dict) or not entry.get("uid"):
                continue
            size = ((entry.get("archives") or {}).get("glb") or {}).get("size")
            # No faces is a point cloud or lines; the renderer draws neither those nor motion.
            drawable = entry.get("faceCount") and not entry.get("animationCount")
            if not size or size > limits.max_download_bytes or not drawable or _sk_no_ai(entry):
                continue
            found.append(
                Offering(
                    source_id=f"sketchfab:{entry['uid']}",
                    title=str(entry.get("name") or entry["uid"]),
                    url=str(entry.get("viewerUrl") or ""),
                    formats=("glb",),
                    tags=tuple(str(tag.get("name")) for tag in entry.get("tags") or ()),
                    license_id=license_id,
                    bytes=size,
                )
            )
    return found[: limits.max_documents]


def _sk_resolve(url: str, limits: Any, get: Getter) -> Resolved:
    """The download answer needs the owner's token; the caller's getter adds it."""
    import re

    match = re.search(r"([0-9a-f]{32})/?$", urlsplit(url).path)
    if match is None:
        raise SourceError("source.unknown_entry", "The URL names no Sketchfab model")
    uid = match.group(1)
    model = _json(get(f"{SK_API}/models/{uid}"), "source.catalogue_unreadable")
    if not isinstance(model, dict) or model.get("uid") != uid:
        raise SourceError("source.unknown_entry", "The catalogue returned another model")
    terms = SK_LICENSES.get(str((model.get("license") or {}).get("slug")))
    if terms is None or _sk_no_ai(model):
        raise SourceError(
            "source.license_not_allowed",
            "Only CC0, CC BY and free Standard models without a NoAI tag are imported",
        )
    if not model.get("isDownloadable"):
        raise SourceError("source.no_compatible_file", "The author does not allow downloads")
    endpoint = f"{SK_API}/models/{uid}/download"
    answer = _json(get(endpoint), "source.catalogue_unreadable")
    target = ((answer or {}).get("glb") or {}).get("url") if isinstance(answer, dict) else None
    if not target:
        raise SourceError("source.no_compatible_file", "This model publishes no GLB")
    user = model.get("user") or {}
    author = user.get("displayName") or user.get("username") or "unknown author"
    title = str(model.get("name") or uid)
    name = f"{uid}.glb"
    return Resolved(
        main=name,
        files={name: str(target)},
        license_id=terms[0],
        license_url=terms[1],
        attribution=f'"{title}" by {author} (sketchfab.com), '
        f"{'Sketchfab Free Standard' if terms[0].startswith('LicenseRef-') else terms[0]}",
        note=f"Sketchfab {uid}",
        # The file address is signed again on every request.
        pinned={name: endpoint},
    )


# --- the registry --------------------------------------------

SOURCES: dict[str, Source] = {
    source.id: source
    for source in (
        Source(
            id="polyhaven",
            title="Poly Haven",
            hosts=("polyhaven.com", "www.polyhaven.com"),
            license_id="CC0-1.0",
            license_url="https://creativecommons.org/publicdomain/zero/1.0/",
            attribution=PH_CREDIT,
            browse=_ph_browse,
            resolve=_ph_resolve,
        ),
        Source(
            id="ambientcg",
            title="ambientCG",
            hosts=("ambientcg.com", "www.ambientcg.com"),
            license_id="CC0-1.0",
            license_url="https://creativecommons.org/publicdomain/zero/1.0/",
            attribution=AC_CREDIT,
            browse=_ac_browse,
            resolve=_ac_resolve,
        ),
        Source(
            id="kenney",
            title="Kenney",
            hosts=("kenney.nl",),
            license_id="CC0-1.0",
            license_url="https://creativecommons.org/publicdomain/zero/1.0/",
            attribution=KENNEY_CREDIT,
            browse=_kenney_browse,
            resolve=_kenney_resolve,
        ),
        Source(
            id="kaykit",
            title="KayKit",
            hosts=("github.com", "raw.githubusercontent.com"),
            license_id="CC0-1.0",
            license_url="https://creativecommons.org/publicdomain/zero/1.0/",
            attribution=KAYKIT_CREDIT,
            browse=_kaykit_browse,
            resolve=_kaykit_resolve,
        ),
        Source(
            id="quaternius",
            title="Quaternius",
            hosts=("quaternius.com",),
            license_id="CC0-1.0",
            license_url="https://creativecommons.org/publicdomain/zero/1.0/",
            attribution=QUATERNIUS_CREDIT,
            browse=_quaternius_browse,
            resolve=_quaternius_resolve,
        ),
        Source(
            id="nasa",
            title="NASA 3D Resources",
            hosts=("nasa.gov", "www.nasa.gov"),
            license_id="NASA-Media-Guidelines",
            license_url="https://www.nasa.gov/nasa-brand-center/images-and-media/",
            attribution=NASA_CREDIT,
            browse=_nasa_browse,
            resolve=_nasa_resolve,
        ),
        Source(
            id="smithsonian",
            title="Smithsonian Open Access",
            hosts=("si.edu", "www.si.edu", "3d.si.edu", "smithsonian-open-access.s3.amazonaws.com"),
            license_id="CC0-1.0",
            license_url="https://creativecommons.org/publicdomain/zero/1.0/",
            attribution=SI_CREDIT,
            browse=_si_browse,
            resolve=_si_resolve,
        ),
        # Last: the CC0 catalogues above need no token and no attribution.
        Source(
            id="sketchfab",
            title="Sketchfab",
            hosts=("sketchfab.com", "www.sketchfab.com"),
            license_id="CC-BY-4.0",
            license_url="https://creativecommons.org/licenses/by/4.0/",
            attribution="Sketchfab, CC0 or CC BY per model",
            browse=_sk_browse,
            resolve=_sk_resolve,
        ),
    )
}


def source_for(url: str) -> Source | None:
    """The built-in source a URL belongs to, by the two labels its adapter answers for."""
    host = (urlsplit(url).hostname or "").lower()
    if not host:
        return None
    if host in {"github.com", "raw.githubusercontent.com"}:
        path = urlsplit(url).path.casefold().strip("/").split("/")
        if path[:2] == NASA_REPO.casefold().split("/"):
            return SOURCES["nasa"]
        if path[0] == "kaykit-game-assets" and len(path) >= 2:
            return SOURCES["kaykit"]
        return None
    if host == "opengameart.org":
        return SOURCES["quaternius"] if url in QUATERNIUS_PACKS else None
    for source in SOURCES.values():
        if host in source.hosts:
            return source
    return None


def browse(url: str, brief: str, limits: Any, get: Getter | None = None) -> list[Offering]:
    """What one catalogue offers for a brief. An unreachable catalogue offers nothing."""
    source = source_for(url)
    if source is None:
        return []
    fetcher = get or _getter(limits)
    try:
        return source.browse(brief, limits, fetcher)
    except (fetch.DownloadError, SourceError, OSError, ValueError):
        return []


def resolve(url: str, limits: Any, get: Getter | None = None) -> Resolved | None:
    """The files one built-in entry needs, or None when the URL is not a built-in entry."""
    source = source_for(url)
    if source is None:
        return None
    return source.resolve(url, limits, get or _getter(limits))
