"""The footage service: find, download, and store stock photos and video clips for editorial.

Design: docs/decisions/mvp-footage-service.md.
Contract: docs/architecture/footage-service-contract.md.
Editorial sends a request, a loop in the control plane works through it with the provider keys
from the vault (a worker never sees one), and every candidate is stored as an artifact with its
provenance. The engine never judges whether a picture fits its shot and never substitutes
another picture for a failure: it reports a stable code per item.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ve_artifacts import ArtifactStore, StorageError, StorageUnavailableError
from ve_contracts.canonical import sha256_hex
from ve_contracts.models import FootageRequestV1, FootageResultV1
from ve_orchestrator import artifacts, credentials, notifications
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import UnavailableError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.footage_providers import (
    CREDENTIAL_MISSING,
    DEFAULT_MAX_SECONDS,
    DEFAULT_MIN_SECONDS,
    MAX_IMAGE_BYTES,
    MAX_VIDEO_BYTES,
    Hit,
    Provider,
    ProviderError,
    download,
    inspect_image,
    inspect_video,
)
from ve_orchestrator.vault import Vault, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.schema import footage_cache, footage_candidate, footage_request
from ve_shared.errors import VideoEnginesError

log = logging.getLogger(__name__)

SYSTEM = audit.Actor("system", "footage-service")
ARTIFACT_TYPES = {"photo": "footage.photo", "video": "footage.video"}
CANDIDATES_PER_ITEM = 3
SEARCH_HITS_PER_ITEM = 10  # reserve candidates that can replace hits failing byte-level inspection
CACHE_TTL = timedelta(hours=24)  # the Pixabay terms ask for this
CLAIM_TIMEOUT = timedelta(minutes=10)  # a request taken longer ago than this is taken again
SEARCHED_TTL = timedelta(hours=1)  # a search older than this is made again: a URL can expire
REQUESTS_PER_PASS = 5
CREDENTIALS = {"pexels": "footage.pexels_api_key", "pixabay": "footage.pixabay_api_key"}

# What the contract calls the states a footage worker passes through.
PUBLIC_STATUS = {"searched": "running", "downloading": "running"}

NO_RESULT = "footage.no_result"
VIDEO_UNSUPPORTED = "footage.video_unsupported"  # kept in the contract; no longer produced
CONTRACT_INVALID = "footage.contract_invalid"


# --- requests, for the API --------------------------------------------------------------------


def parse(document: Any) -> tuple[FootageRequestV1, str]:
    """The validated request and the hash of its body, or ValueError naming each problem."""
    try:
        request = FootageRequestV1.model_validate(document)
    except ValidationError as exc:
        problems = [
            f"{'.'.join(str(p) for p in e['loc']) or '$'}: {e['msg']}"
            for e in exc.errors(include_input=False, include_url=False)[:20]
        ]
        raise ValueError("; ".join(problems)) from None
    ids = [item.id for item in request.items]
    if len(set(ids)) != len(ids):
        raise ValueError("items: ids must be unique within a request")
    for item in request.items:
        low, high = item.min_seconds, item.max_seconds
        if low is not None and high is not None and low > high:
            raise ValueError(f"items.{item.id}: min_seconds must not be above max_seconds")
    return request, sha256_hex(document)


def create_request(
    conn: Connection,
    request: FootageRequestV1,
    content_sha256: str,
    *,
    credential_id: UUID,
    actor: audit.Actor,
) -> tuple[UUID, bool]:
    """Store the request. The same body from the same submitter is the same request."""
    created = conn.execute(
        pg_insert(footage_request)
        .values(
            submitter_credential_id=credential_id,
            package_id=request.package_id,
            package_revision=request.package_revision,
            round=request.round,
            content_sha256=content_sha256,
            request=request.model_dump(mode="json"),
            items=[{"id": item.id, "state": "pending"} for item in request.items],
        )
        .on_conflict_do_nothing(index_elements=["submitter_credential_id", "content_sha256"])
        .returning(footage_request.c.id)
    ).scalar_one_or_none()
    if created is not None:
        audit.record(
            conn,
            actor=actor,
            action="footage.requested",
            entity_type="footage_request",
            entity_id=created,
            after={
                "package_id": request.package_id,
                "package_revision": request.package_revision,
                "round": request.round,
                "items": len(request.items),
            },
        )
        return created, True
    existing = conn.execute(
        select(footage_request.c.id).where(
            footage_request.c.submitter_credential_id == credential_id,
            footage_request.c.content_sha256 == content_sha256,
        )
    ).scalar_one()
    return existing, False


def result(conn: Connection, request_id: UUID, credential_id: UUID) -> FootageResultV1 | None:
    """The state of one request, or None when it is not this submitter's."""
    row = conn.execute(
        select(footage_request).where(
            footage_request.c.id == request_id,
            footage_request.c.submitter_credential_id == credential_id,
        )
    ).one_or_none()
    if row is None:
        return None
    stored = conn.execute(
        select(footage_candidate)
        .where(footage_candidate.c.request_id == request_id)
        .order_by(footage_candidate.c.item_id, footage_candidate.c.rank)
    ).all()
    by_item: dict[str, list[dict[str, Any]]] = {}
    for c in stored:
        video = c.mime_type == "video/mp4"
        by_item.setdefault(c.item_id, []).append(
            {
                "sha256": c.sha256,
                "provider": c.provider,
                "source_url": c.source_url,
                "author": c.author,
                "license": c.license,
                "media_type": "video" if video else "photo",
                "mime_type": c.mime_type,
                "width": c.width,
                "height": c.height,
                "size_bytes": c.size_bytes,
                **(
                    {"duration_seconds": float(c.duration_seconds)}
                    if video and c.duration_seconds is not None
                    else {}
                ),
            }
        )
    items = []
    for item in row.items:
        shown = dict(item)
        if item["state"] == "found":
            shown["candidates"] = by_item.get(item["id"], [])
        items.append(shown)
    return FootageResultV1.model_validate(
        {
            "schema_version": 1,
            "request_id": str(row.id),
            "package_id": row.package_id,
            "package_revision": row.package_revision,
            "round": row.round,
            "status": PUBLIC_STATUS.get(row.state, row.state),
            "items": items,
        }
    )


@dataclass(frozen=True)
class StoredFile:
    object_key: str
    mime_type: str


def candidate_file(conn: Connection, credential_id: UUID, sha256: str) -> StoredFile | None:
    """The stored file of a candidate, only for the submitter whose request produced it."""
    row = conn.execute(
        text(
            "SELECT a.object_key, c.mime_type FROM footage_candidate c "
            "JOIN footage_request r ON r.id = c.request_id "
            "JOIN artifact a ON a.id = c.artifact_id "
            "WHERE r.submitter_credential_id = :s AND c.sha256 = :h AND a.state = 'PROMOTED' "
            "LIMIT 1"
        ),
        {"s": credential_id, "h": sha256},
    ).one_or_none()
    return None if row is None else StoredFile(row.object_key, row.mime_type)


# --- the loop ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Stored:
    artifact_id: UUID
    hit: Hit
    sha256: str
    size_bytes: int
    mime_type: str
    width: int
    height: int
    duration: float | None = None


@dataclass
class Outcome:
    candidates: list[Stored] = field(default_factory=list)
    error: ProviderError | None = None
    # Providers asked for whose key is missing or was refused; the owner is told once a day.
    unusable: set[str] = field(default_factory=set)
    refused: set[str] = field(default_factory=set)


def _search(
    engine: Engine,
    provider: Provider,
    key: str,
    query: str,
    orientation: str,
    now: datetime,
    media_type: str = "photo",
) -> list[Hit]:
    """Provider hits for one query, from the 24-hour cache when it holds the answer."""
    cache_key = provider.cache_key(query, orientation, media_type)
    with engine.connect() as conn:
        cached = conn.execute(
            select(footage_cache.c.response).where(
                footage_cache.c.cache_key == cache_key, footage_cache.c.expires_at > now
            )
        ).scalar_one_or_none()
    if cached is None:
        cached = provider.fetch(key, query, orientation, media_type)
        with engine.begin() as conn:
            conn.execute(
                pg_insert(footage_cache)
                .values(cache_key=cache_key, response=cached, expires_at=now + CACHE_TTL)
                .on_conflict_do_update(
                    index_elements=["cache_key"],
                    set_={"response": cached, "expires_at": now + CACHE_TTL},
                )
            )
    return provider.hits(cached, media_type)


def _interleave(lists: Sequence[Sequence[Hit]]) -> list[Hit]:
    """Best of each provider first. A tie in rank goes to the provider listed first."""
    longest = max((len(entries) for entries in lists), default=0)
    return [entries[i] for i in range(longest) for entries in lists if i < len(entries)]


def _store(
    engine: Engine,
    store: ArtifactStore,
    settings: StorageSettings,
    data: bytes,
    mime_type: str,
    media_type: str = "photo",
) -> artifacts.Asset:
    upload = store.upload(MAX_VIDEO_BYTES if media_type == "video" else MAX_IMAGE_BYTES)
    try:
        upload.write(data)
        measured = upload.seal()
        return artifacts.register_asset(
            engine,
            settings,
            upload,
            measured,
            artifact_type=ARTIFACT_TYPES[media_type],
            media_type=mime_type,
            actor=SYSTEM,
        )
    finally:
        upload.abort()  # a no-op once registered


def _orientation_matches(width: int, height: int, orientation: str) -> bool:
    """Check actual downloaded dimensions against the requested shape."""
    if orientation == "portrait":
        return height > width
    if orientation == "landscape":
        return width > height
    if orientation == "square":
        return width == height
    return orientation == "any"


def _clip_fits(hit: Hit, orientation: str, low: float, high: float) -> bool:
    """A clip the provider says is within the asked length and shaped as asked."""
    if hit.duration is None or not low <= hit.duration <= high:
        return False
    if hit.width and hit.height and orientation in ("landscape", "portrait"):
        return (hit.width > hit.height) == (orientation == "landscape")
    return True


@dataclass
class Searched:
    """What searching one item found: ranked hits, and why a provider was or was not used."""

    hits: list[Hit]
    usable: list[str]
    outcome: Outcome


def search_item(
    engine: Engine,
    providers: Mapping[str, Provider],
    keys: Mapping[str, str | None],
    item: Mapping[str, Any],
    now: datetime,
) -> Searched:
    outcome = Outcome()
    media_type = item["media_type"]
    low = item.get("min_seconds") or DEFAULT_MIN_SECONDS
    high = item.get("max_seconds") or DEFAULT_MAX_SECONDS
    wanted = [name for name in item["providers"] if name in providers]
    usable = [name for name in wanted if keys.get(name)]
    outcome.unusable = set(wanted) - set(usable)
    if not usable:
        outcome.error = ProviderError(CREDENTIAL_MISSING, "No API key is set for these providers")
        return Searched([], usable, outcome)
    allowed = set(item["licenses"])
    found: dict[str, list[Hit]] = {name: [] for name in usable}
    for query in item["queries"]:
        for name in list(usable):
            try:
                hits = _search(
                    engine,
                    providers[name],
                    keys[name] or "",
                    query,
                    item["orientation"],
                    now,
                    media_type,
                )
            except ProviderError as exc:
                outcome.error = exc
                if exc.code == CREDENTIAL_MISSING:
                    usable.remove(name)
                    outcome.refused.add(name)
                continue
            known = {h.id for h in found[name]}
            found[name] += [
                h
                for h in hits
                if h.license in allowed
                and h.id not in known
                and (media_type == "photo" or _clip_fits(h, item["orientation"], low, high))
            ]
        if sum(len(v) for v in found.values()) >= SEARCH_HITS_PER_ITEM:
            break
    return Searched(_interleave([found[name] for name in usable]), usable, outcome)


def resolve_item(
    engine: Engine,
    providers: Mapping[str, Provider],
    keys: Mapping[str, str | None],
    store: ArtifactStore,
    settings: StorageSettings,
    item: Mapping[str, Any],
    now: datetime,
) -> Outcome:
    searched = search_item(engine, providers, keys, item, now)
    outcome, usable = searched.outcome, searched.usable
    media_type = item["media_type"]
    low = item.get("min_seconds") or DEFAULT_MIN_SECONDS
    high = item.get("max_seconds") or DEFAULT_MAX_SECONDS
    seen: set[str] = set()
    for hit in searched.hits:
        if len(outcome.candidates) >= CANDIDATES_PER_ITEM:
            break
        provider = providers[hit.provider]
        try:
            data = download(
                provider.http,
                provider,
                hit,
                MAX_VIDEO_BYTES if media_type == "video" else MAX_IMAGE_BYTES,
            )
        except ProviderError as exc:
            outcome.error = exc
            continue
        if data is None:
            continue
        if media_type == "video":
            clip = inspect_video(data)
            # The file's own length decides, not the provider's word.
            if clip is None or not low <= clip.duration <= high:
                continue
            if not _orientation_matches(clip.width, clip.height, item["orientation"]):
                continue
            mime_type, width, height, duration = "video/mp4", clip.width, clip.height, clip.duration
        else:
            image = inspect_image(data)
            if image is None or not _orientation_matches(
                image.width, image.height, item["orientation"]
            ):
                continue
            mime_type, width, height, duration = image.mime_type, image.width, image.height, None
        try:
            asset = _store(engine, store, settings, data, mime_type, media_type)
        except (StorageUnavailableError, UnavailableError):
            raise  # the store is down: the request goes back to the queue, not to a failure
        except (StorageError, VideoEnginesError):
            log.warning(
                "footage candidate not stored", extra={"fields": {"provider": hit.provider}}
            )
            continue
        if asset.sha256 in seen:
            continue
        seen.add(asset.sha256)
        outcome.candidates.append(
            Stored(
                asset.artifact_id,
                hit,
                asset.sha256,
                asset.size_bytes,
                mime_type,
                width,
                height,
                duration,
            )
        )
    if (
        not outcome.candidates
        and usable
        and (outcome.error is None or outcome.error.code == CREDENTIAL_MISSING)
    ):
        # Another provider was still usable, so a refused key is not why nothing was found.
        outcome.error = ProviderError(
            NO_RESULT, "No result for the queries after the license filter"
        )
    return outcome


def _claim(engine: Engine, now: datetime) -> Any | None:
    with engine.begin() as conn:
        row = conn.execute(
            select(footage_request)
            .where(footage_request.c.state == "pending")
            # A request that failed goes to the back, so one bad request does not block the rest.
            .order_by(footage_request.c.updated_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).one_or_none()
        if row is None:
            return None
        conn.execute(
            update(footage_request)
            .where(footage_request.c.id == row.id)
            .values(state="running", claimed_at=now, updated_at=now)
        )
        return row


def _reap(engine: Engine, now: datetime) -> None:
    """A request the loop took and never finished (a restart) goes back to the queue."""
    with engine.begin() as conn:
        conn.execute(
            update(footage_request)
            .where(
                footage_request.c.state == "running",
                footage_request.c.claimed_at < now - CLAIM_TIMEOUT,
            )
            .values(state="pending", claimed_at=None, updated_at=now)
        )
        # A worker that went quiet: the same hits are offered again, with a new generation.
        conn.execute(
            update(footage_request)
            .where(
                footage_request.c.state == "downloading",
                footage_request.c.claimed_at < now - CLAIM_TIMEOUT,
            )
            .values(state="searched", claimed_at=None)
        )
        # Hits too old to trust: search again.
        conn.execute(
            update(footage_request)
            .where(
                footage_request.c.state == "searched",
                footage_request.c.updated_at < now - SEARCHED_TTL,
            )
            .values(state="pending", hits=None, updated_at=now)
        )
        conn.execute(delete(footage_cache).where(footage_cache.c.expires_at <= now))


def _read_keys(engine: Engine, vault: Vault | None) -> dict[str, str | None]:
    keys: dict[str, str | None] = {}
    with engine.connect() as conn:
        for provider, name in CREDENTIALS.items():
            try:
                keys[provider] = credentials.read(conn, vault, name)
            except VaultUnavailableError:
                keys[provider] = None
    return keys


def request_state(items: Sequence[Mapping[str, Any]]) -> str:
    """done when every item found something, failed when none did, else partial."""
    states = [i["state"] for i in items]
    if all(s == "found" for s in states):
        return "done"
    return "failed" if all(s == "failed" for s in states) else "partial"


def _credential_sets(outcomes: Mapping[str, Outcome]) -> tuple[set[str], set[str]]:
    unusable: set[str] = set()
    refused: set[str] = set()
    for outcome in outcomes.values():
        unusable |= outcome.unusable | outcome.refused
        refused |= outcome.refused
    return unusable, refused


def _credential_effects(
    conn: Connection, unusable: set[str], refused: set[str], now: datetime
) -> None:
    """A key a provider refused is marked, and the owner is told once a day about a missing one."""
    for provider in sorted(refused):
        credentials.mark_rejected(conn, CREDENTIALS[provider], actor=SYSTEM)
    for provider in sorted(unusable):
        notifications.enqueue_footage_credential_missing(
            conn, provider, CREDENTIALS[provider], now=now
        )


def _finish(
    engine: Engine,
    row: Any,
    items: list[dict[str, Any]],
    outcomes: Mapping[str, Outcome],
    now: datetime,
) -> None:
    states = [i["state"] for i in items]
    state = request_state(items)
    unusable, refused = _credential_sets(outcomes)
    with engine.begin() as conn:
        for item_id, outcome in outcomes.items():
            for rank, c in enumerate(outcome.candidates, start=1):
                conn.execute(
                    pg_insert(footage_candidate)
                    .values(
                        request_id=row.id,
                        item_id=item_id,
                        rank=rank,
                        artifact_id=c.artifact_id,
                        sha256=c.sha256,
                        provider=c.hit.provider,
                        source_url=c.hit.page_url,
                        author=c.hit.author,
                        license=c.hit.license,
                        mime_type=c.mime_type,
                        width=c.width,
                        height=c.height,
                        size_bytes=c.size_bytes,
                        duration_seconds=c.duration,
                    )
                    .on_conflict_do_nothing(index_elements=["request_id", "item_id", "rank"])
                )
        conn.execute(
            update(footage_request)
            .where(footage_request.c.id == row.id)
            .values(state=state, items=items, updated_at=now)
        )
        _credential_effects(conn, unusable, refused, now)
        audit.record(
            conn,
            actor=SYSTEM,
            action="footage.completed",
            entity_type="footage_request",
            entity_id=row.id,
            after={
                "state": state,
                "found": states.count("found"),
                "failed": states.count("failed"),
                "codes": sorted({i["error"]["code"] for i in items if "error" in i}),
            },
        )


def _process(
    engine: Engine,
    vault: Vault | None,
    providers: Mapping[str, Provider],
    store: ArtifactStore,
    settings: StorageSettings,
    row: Any,
    now: datetime,
) -> None:
    keys = _read_keys(engine, vault)
    items: list[dict[str, Any]] = []
    outcomes: dict[str, Outcome] = {}
    for item in row.request["items"]:
        outcome = resolve_item(engine, providers, keys, store, settings, item, now)
        outcomes[item["id"]] = outcome
        if outcome.candidates:
            items.append({"id": item["id"], "state": "found"})
        else:
            error = outcome.error or ProviderError(NO_RESULT, "No result for the queries")
            items.append(
                {
                    "id": item["id"],
                    "state": "failed",
                    "error": {"code": error.code, "message": error.message[:500]},
                }
            )
    _finish(engine, row, items, outcomes, now)


def _hit_document(hit: Hit) -> dict[str, Any]:
    return {
        "provider": hit.provider,
        "id": hit.id,
        "page_url": hit.page_url,
        "author": hit.author,
        "license": hit.license,
        "download_urls": list(hit.download_urls),
        "media_type": hit.media_type,
        "duration": hit.duration,
        "width": hit.width,
        "height": hit.height,
    }


def _failed_item(item_id: str, error: ProviderError | None) -> dict[str, Any]:
    error = error or ProviderError(NO_RESULT, "No result for the queries")
    return {
        "id": item_id,
        "state": "failed",
        "error": {"code": error.code, "message": error.message[:500]},
    }


def _search_only(
    engine: Engine, vault: Vault | None, providers: Mapping[str, Provider], row: Any, now: datetime
) -> None:
    """Search every item and leave the downloads to a footage worker.

    An item with no hit fails here. When no item has a hit the request finishes without a worker;
    otherwise the hits are saved and the request waits as ``searched``.
    """
    keys = _read_keys(engine, vault)
    failed: list[dict[str, Any]] = []
    wanted: dict[str, Any] = {}
    outcomes: dict[str, Outcome] = {}
    for item in row.request["items"]:
        searched = search_item(engine, providers, keys, item, now)
        outcomes[item["id"]] = searched.outcome
        if searched.hits:
            wanted[item["id"]] = {
                "media_type": item["media_type"],
                "orientation": item["orientation"],
                "min_seconds": item.get("min_seconds") or DEFAULT_MIN_SECONDS,
                "max_seconds": item.get("max_seconds") or DEFAULT_MAX_SECONDS,
                "hits": [_hit_document(h) for h in searched.hits],
            }
        else:
            error = searched.outcome.error
            if searched.usable and error is not None and error.code == CREDENTIAL_MISSING:
                error = None  # another provider answered, so a refused key is not the reason
            failed.append(_failed_item(item["id"], error))
    if not wanted:
        _finish(engine, row, failed, outcomes, now)
        return
    unusable, refused = _credential_sets(outcomes)
    with engine.begin() as conn:
        conn.execute(
            update(footage_request)
            .where(footage_request.c.id == row.id)
            .values(
                state="searched",
                claimed_at=None,
                hits={"failed": failed, "items": wanted, "reported": {}},
                updated_at=now,
            )
        )
        _credential_effects(conn, unusable, refused, now)


def run_pass(
    engine: Engine,
    vault: Vault | None,
    providers: Mapping[str, Provider],
    store: ArtifactStore,
    settings: StorageSettings,
    *,
    now: datetime | None = None,
    remote: bool = False,
) -> int:
    """Work through pending requests, a few per pass. Returns how many were finished.

    With ``remote`` the pass only searches: a footage worker downloads (``footage_remote``)."""
    now = now or utcnow()
    _reap(engine, now)
    finished = 0
    for _ in range(REQUESTS_PER_PASS):
        row = _claim(engine, now)
        if row is None:
            break
        try:
            if remote:
                _search_only(engine, vault, providers, row, now)
            else:
                _process(engine, vault, providers, store, settings, row, now)
        except Exception:
            # Back to the queue, behind the others.
            log.exception("footage request failed", extra={"fields": {"request_id": str(row.id)}})
            with engine.begin() as conn:
                conn.execute(
                    update(footage_request)
                    .where(footage_request.c.id == row.id)
                    .values(state="pending", claimed_at=None, updated_at=func.now())
                )
            break  # the next pass takes the other requests first
        finished += 1
    return finished
