"""The scientific visual library that ships with the release as a reviewed list, not as media.

``assets/science/catalogue.json`` names every entry: where its original is published, the digest
we reviewed, its creator, licence and limits, and how it is described in Indonesian and English.
The coordinator adds one missing entry per pass: it fetches the original, refuses it when the
digest differs, keeps it as the version's ``source`` file and registers the form a renderer reads
as an ordinary approved asset. Globes, molecules, crystals and terrain are computed here from the
measurements the entry holds or names (``solids``, ``terrain``).

An entry the owner withdrew stays withdrawn: it is known by its id, so nothing is written again.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps
from sqlalchemy import text

from ve_api.visual_assets import (
    discovery,
    fetch,
    imports,
    packs,
    previews,
    registry,
    solids,
    sources,
    terrain,
)
from ve_persistence import audit

log = logging.getLogger(__name__)

_IMAGE = Path("/opt/video-engines/assets/science/catalogue.json")
_LOCAL = Path(__file__).resolve().parents[5] / "assets" / "science" / "catalogue.json"
SEED = audit.Actor("system", "science-catalogue")
LOCK_KEY = "visual-asset-science"
# A picture fills a 1920-pixel frame with room for a slow push; the original stays beside it.
PICTURE_EDGE = 2560
POSTER_EDGE = 480
RETRY_SECONDS = 3600.0  # a source that failed is asked again after an hour, not every pass

_retry: dict[str, float] = {}


@dataclass(frozen=True)
class Product:
    """One asset an entry gives: the bytes a renderer reads, and the originals behind them."""

    id: str
    body: bytes
    format: str
    entry: dict[str, Any]
    originals: dict[str, bytes]
    poster: bytes | None = None


@cache
def catalogue() -> tuple[dict[str, Any], ...]:
    path = _IMAGE if _IMAGE.is_file() else _LOCAL
    try:
        return tuple(json.loads(path.read_text(encoding="utf-8"))["entries"])
    except (OSError, ValueError, KeyError):
        log.warning("the science catalogue is missing or unreadable at %s", path)
        return ()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _checked(name: str, body: bytes, expected: str) -> bytes:
    if _sha(body) != expected:
        raise ValueError(f"science.source_changed: {name} is not the reviewed file")
    return body


def _jpeg(image: Image.Image, edge: int, quality: int) -> bytes:
    small = image.convert("RGB")
    small.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    small.save(out, format="JPEG", quality=quality, optimize=True)
    return out.getvalue()


def _picture(entry: dict[str, Any], original: bytes) -> tuple[bytes, str, bytes]:
    """The rendition a scene draws, its format, and a small poster for the library."""
    with Image.open(io.BytesIO(original)) as opened:
        kind = str(opened.format or "").lower()
        turned = opened.getexif().get(0x0112, 1) != 1
        image = ImageOps.exif_transpose(opened)
        poster = _jpeg(image, POSTER_EDGE, 80)
        if max(image.size) <= PICTURE_EDGE and kind in ("jpeg", "png") and not turned:
            return original, kind, poster
        return _jpeg(image, PICTURE_EDGE, 90), "jpeg", poster


def _products(deps: imports.Deps, entry: dict[str, Any]) -> list[Product]:
    source, data = entry["source"], entry.get("data") or {}
    name = entry["name"]["en"]

    def get(url: str) -> bytes:
        return fetch.download_document(
            url,
            limit=deps.settings.max_item_bytes,
            timeout=deps.settings.download_timeout_seconds,
            max_redirects=deps.settings.download_max_redirects,
            user_agent=sources.USER_AGENT,  # Wikimedia answers 429 to a client without a contact
        ).body

    match entry["kind"]:
        case "image":
            original = _checked(source["url"], get(source["url"]), source["sha256"])
            body, fmt, poster = _picture(entry, original)
            suffix = source["url"].rsplit(".", 1)[-1].lower()
            kept = {} if body is original else {f"original.{suffix}": original}
            return [Product(entry["id"], body, fmt, entry, kept, poster)]
        case "model":
            if source.get("adapter"):
                adapter = sources.SOURCES[source["adapter"]]
                limits = discovery.Limits(
                    max_documents=deps.settings.acquire_max_documents,
                    max_download_bytes=deps.settings.max_item_bytes,
                    timeout=deps.settings.download_timeout_seconds,
                    max_redirects=deps.settings.download_max_redirects,
                )
                resolved = adapter.resolve(source["page"], limits, sources._getter(limits))
                urls, main = resolved.files, resolved.main
            else:
                urls, main = source["files"], next(iter(source["files"]))
            files = {
                path: _checked(path, get(urls[path]), digest)
                for path, digest in source["sha256"].items()
            }
            return [Product(entry["id"], packs.build(files, main).body, "glb", entry, files)]
        case "globe":
            original = _checked(source["url"], get(source["url"]), source["sha256"])
            return [
                Product(
                    entry["id"], solids.globe(name, original), "glb", entry,
                    {"map.jpg": original},
                )
            ]  # fmt: skip
        case "molecule":
            body = solids.molecule(name, data["atoms"], data["bonds"])
        case "ribbon":
            body = solids.ribbon(name, data["chains"], data["atoms"])
        case "crystal":
            body = solids.crystal(name, data["cell"], data["basis"], data["repeat"], data["bond"])
        case "terrain":
            area = terrain.Area(tuple(data["bbox"]), data["zoom"], data["exaggeration"])
            body, relief = terrain.build(area, source["sha256"], get)
            with Image.open(io.BytesIO(relief)) as image:
                poster = _jpeg(image, POSTER_EDGE, 80)
            return [
                Product(f"{entry['id']}-map", relief, "png", _as_map(entry), {}, poster),
                Product(entry["id"], body, "glb", entry, {}, poster),
            ]
        case other:
            raise ValueError(f"science.kind_unknown: {other}")
    return [Product(entry["id"], body, "glb", entry, {})]


def _as_map(entry: dict[str, Any]) -> dict[str, Any]:
    """The relief map of a terrain entry, described as the flat picture it is."""
    return {
        **entry,
        "dimension": "2d",
        "type": "map",
        "name": {
            "en": entry["name"]["en"].replace(", terrain model", ", relief map"),
            "id": entry["name"]["id"].replace(", model medan", ", peta relief"),
        },
        "description": {
            "en": "Shaded relief from measured heights, north up.",
            "id": "Relief berbayang dari data ketinggian terukur, utara di atas.",
        },
        "keywords": [*entry["keywords"], "peta", "map", "relief"],
    }


def _manifest(product: Product) -> dict[str, Any]:
    """What the registry keeps about the entry, beside the source row it already has."""
    entry = product.entry
    source = {
        key: value
        for key, value in entry["source"].items()
        if key not in ("adapter", "files") and not isinstance(value, dict)
    }
    kept = {
        key: entry[key]
        for key in ("type", "accuracy", "limitations", "rights_review", "description")
        if key in entry
    }
    geodata = {"geodata": entry["data"]} if entry["kind"] == "terrain" else {}
    return {
        "science": {
            "id": product.id,
            "domain": entry["category"].split(".", 1)[0],
            "subject": entry["category"].split(".", 1)[-1],
            "dimension": entry["dimension"],
            "name": entry["name"],
            **kept,
            "source": source,
            **geodata,
            "originals": [
                {"name": name, "sha256": _sha(body), "bytes": len(body)}
                for name, body in product.originals.items()
            ],
        }
    }


def _known(deps: imports.Deps) -> set[str]:
    with deps.engine.connect() as conn:
        return set(
            conn.execute(
                text(
                    "SELECT manifest->'science'->>'id' FROM visual_asset_version "
                    "WHERE manifest ? 'science'"
                )
            ).scalars()
        )


def _wanted(entry: dict[str, Any]) -> set[str]:
    ids = {entry["id"]}
    return ids | {f"{entry['id']}-map"} if entry["kind"] == "terrain" else ids


def seed_one(deps: imports.Deps) -> str | None:
    """Add the next entry this database does not hold. Returns its id, or None when none is due.

    A source that is down, or that now publishes other bytes, is logged and passed over: the
    library is a convenience, and no production waits for it.
    """
    if not deps.settings.seed_science:
        return None
    known, now = _known(deps), time.monotonic()
    entry = next(
        (
            item
            for item in catalogue()
            if not _wanted(item) <= known and _retry.get(item["id"], 0) <= now
        ),
        None,
    )
    if entry is None:
        return None
    with deps.engine.connect() as lock:
        if not lock.execute(
            text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": LOCK_KEY}
        ).scalar():
            return None
        try:
            for product in _products(deps, entry):
                if product.id not in known:
                    _register(deps, product)
        except (fetch.DownloadError, sources.SourceError, ValueError, OSError) as exc:
            _retry[entry["id"]] = now + RETRY_SECONDS
            log.warning("science entry %s was not added: %s", entry["id"], exc)
            return None
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": LOCK_KEY})
            lock.commit()
    return str(entry["id"])


def _register(deps: imports.Deps, product: Product) -> None:
    entry, now = product.entry, datetime.now(UTC)
    stored = {
        ("source", f"source/{name}"): imports.store_bytes(
            deps, body, media_type=_media_type(name), actor=SEED
        )
        for name, body in product.originals.items()
    }
    if product.poster is not None:
        stored["preview", "preview/poster.jpg"] = imports.store_bytes(
            deps, product.poster, media_type="image/jpeg", actor=SEED
        )
    outcome = imports.import_bytes(
        deps,
        imports.ImportItem(
            item_key=product.id[:64],
            name=entry["name"]["en"],
            description=entry["description"]["en"],
            category=entry["category"],
            tags=entry["keywords"],
            format=product.format,
            source=imports.ImportSource(kind="original", url=entry["source"]["page"]),
            creator=entry["creator"],
            license_id=entry["license_id"],
            license_url=entry["license_url"],
            attribution=entry["attribution"],
            commercial_use=True,
            redistribution=True,
            derivative_allowed=True,
        ),
        product.body,
        actor=SEED,
        now=now,
        manifest_extra=_manifest(product),
        verified_catalog=True,
    )
    if not outcome.ok or outcome.version_id is None:
        raise ValueError(f"{outcome.code}: {outcome.detail.get('message', '')}")
    if outcome.reused:
        # The owner already holds these bytes: their own asset stands, whatever its status is.
        _retry[entry["id"]] = float("inf")
        return
    reason = "Reviewed entry of the scientific visual library"
    with deps.engine.begin() as conn:
        for (role, path), asset in stored.items():
            registry.add_file(
                conn,
                version_id=outcome.version_id,
                role=role,
                relative_path=path,
                artifact_id=asset.artifact_id,
                sha256=asset.sha256,
                bytes=asset.size_bytes,
            )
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
        if product.format == "glb":
            previews.queue(
                conn,
                version_id=outcome.version_id,
                params={},
                actor=SEED,
                now=now,
                settings=deps.settings,
            )


def _media_type(name: str) -> str:
    return {
        "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
        "glb": "model/gltf-binary", "gltf": "model/gltf+json",
    }.get(name.rsplit(".", 1)[-1].lower(), "application/octet-stream")  # fmt: skip
