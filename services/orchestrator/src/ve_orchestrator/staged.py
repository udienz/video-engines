"""Publishing to a platform that prepares an upload before it can become public (Instagram).

Design: docs/architecture/publishing-adapters.md. One ``publication_attempt`` row goes through::

    UPLOADING -> PROCESSING -> PUBLISHED
        |            |
        +-> RETRY_WAIT, FAILED or UNCERTAIN

The rule that prevents a second public post: until ``publish_requested_at`` is set nothing can be
public, so any failure or crash may start over with a new container. That time is committed before
the platform is asked to publish. From then on this module never asks again for the same handoff
unless the platform said the post was not made; it looks for the post on the account instead, and
when it cannot find it the owner decides (``UNCERTAIN``, ``publishing.resolve``).

A pass never sleeps. A container that is not ready is looked at again on a later pass, through
``next_attempt_at``. The time an owner chose is kept here, because the platform has no schedule.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy import Connection, Engine, select, text, update

from ve_artifacts import ArtifactStore
from ve_orchestrator import (
    credentials,
    footage_credits,
    instagram,
    protection,
    publication,
    publish_metadata,
    publishing,
)
from ve_orchestrator.credentials import account_credential_name
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.execution.transitions import utcnow
from ve_orchestrator.instagram import Access, InstagramAdapter, PublishUnknownError, Reel
from ve_orchestrator.publishing import MAX_ATTEMPTS, PASS_LIMIT, Remote, UploadError
from ve_orchestrator.vault import Vault, VaultOpenError, VaultUnavailableError
from ve_persistence.schema import publication_attempt as attempt

log = logging.getLogger(__name__)

POLL = timedelta(seconds=60)  # Meta advises about once per minute
# A container still being prepared after this long is given up for a new one. A broken container
# is caught much sooner through ``video_status``; this only bounds one that truly never finishes.
# Long Reels take several minutes to prepare (123 s took 4 min 16 s), so keep headroom.
PROCESSING_LIMIT = timedelta(minutes=15)
# After the direct upload endpoint fails, the next attempt gives Meta a signed source URL.
_FALLBACK_AFTER = frozenset({instagram.PROCESSING_FAILED, "publish.processing_timeout"})
# While one pass looks at a container, no other does; long enough for every call it makes.
CLAIM = timedelta(minutes=15)
LOST_UPLOAD = timedelta(hours=3)
QUOTA_WAIT = timedelta(hours=1)
# How often a post whose answer was lost is looked for before the owner is asked.
SEARCH_CHECKS = 8
SEARCH_WAIT = timedelta(minutes=2)
CLOCK_SLACK = timedelta(minutes=5)
UNKNOWN = "publish.outcome_unknown"


def _access(conn: Connection, vault: Vault, row: Any) -> Access | None:
    if row.account_id is None or row.account_remote_id is None:
        return None
    try:
        token = credentials.read(conn, vault, account_credential_name(row.account_id))
        app_secret = credentials.read(conn, vault, instagram.APP_SECRET)
    except (VaultOpenError, VaultUnavailableError):
        return None
    if token is None or app_secret is None:
        return None
    return Access(token, app_secret, row.account_remote_id)


def run_pass(
    engine: Engine,
    vault: Vault | None,
    adapter: InstagramAdapter,
    store: ArtifactStore,
    *,
    now: datetime | None = None,
    fallback_url: Callable[[str], str] | None = None,
) -> int:
    """Move every waiting handoff one step on. Returns how many were touched."""
    if not publication.publishing_enabled() or vault is None:
        return 0
    now = now or utcnow()
    _reap(engine, adapter.platform, now)
    touched = 0
    for _ in range(PASS_LIMIT):
        if not _advance_one(engine, vault, adapter, now):
            break
        touched += 1
    for _ in range(PASS_LIMIT):
        if not _upload_one(engine, vault, adapter, store, now, fallback_url):
            break
        touched += 1
    return touched


# --- leaving a state ----------


def _again(conn: Connection, row: Any, error: UploadError, attempts: int, now: datetime) -> None:
    """Start over with a new container later, or fail. Only for what cannot be public."""
    if not error.retry or attempts >= MAX_ATTEMPTS:
        publishing.finish_failed(
            conn, row, error.code, rejected=error.rejects_credential, attempts=attempts, now=now
        )
        return
    conn.execute(
        update(attempt)
        .where(attempt.c.publication_id == row.publication_id)
        .values(
            state="RETRY_WAIT",
            error_code=error.code,
            next_attempt_at=now + (error.wait or publishing.backoff(attempts)),
            publish_requested_at=None,
            updated_at=now,
        )
    )
    publishing.audit_step(conn, "publication.retry_wait", row.publication_id, error_code=error.code)


def _later(
    conn: Connection, row: Any, at: datetime, now: datetime, error: str | None = None
) -> None:
    conn.execute(
        update(attempt)
        .where(attempt.c.publication_id == row.publication_id)
        .values(next_attempt_at=at, error_code=error, updated_at=now)
    )


# --- the first half: a container with the bytes ----------


def _reap(engine: Engine, platform: str, now: datetime) -> None:
    """A lost upload of a container is safe to repeat: nothing of it was public."""
    with engine.begin() as conn:
        for row in publishing.lost_uploads(conn, [platform], now - LOST_UPLOAD):
            _again(conn, row, UploadError("publish.network", retry=True), row.attempts, now)


def _upload_one(
    engine: Engine,
    vault: Vault,
    adapter: InstagramAdapter,
    store: ArtifactStore,
    now: datetime,
    fallback_url: Callable[[str], str] | None,
) -> bool:
    with engine.begin() as conn:
        row = publishing.claim(conn, [adapter.platform], now)
        if row is None:
            return False
        attempts = row.attempts + 1
        access = _access(conn, vault, row)
        refused = None
        if access is None:
            refused = "publish.credential_missing"
        elif row.publish_at is not None and row.publish_at < now - publishing.HOLD_GRACE:
            refused = "publish.schedule_passed"
        elif protection.enabled() and protection.of_deliverable(conn, row.artifact_id) is None:
            refused = "publish.unprotected"
        if access is None or refused is not None:
            publishing.finish_failed(
                conn, row, refused or "publish.credential_missing", attempts=attempts, now=now
            )
            return True
    container: str | None = None
    failure: UploadError | None = None
    via_url = fallback_url is not None and row.previous_error in _FALLBACK_AFTER
    try:
        reel = _reel(engine, store, row, with_path=not via_url)
        if not adapter.room(access):
            raise UploadError("publish.quota_exceeded", retry=True, wait=instagram.LIMIT_WAIT)
        source_url = (
            fallback_url(str(row.artifact_id)) if via_url and fallback_url is not None else None
        )
        container = adapter.create(access, reel, source_url=source_url)
        if not _keep_container(
            engine,
            row,
            access,
            container,
            reel.caption,
            attempts,
            now,
            source="video_url" if via_url else "upload",
        ):
            return True  # another pass took this upload over; its container is the one that counts
        if not via_url:
            adapter.send(access, container, reel.path)
    except (footage_credits.CreditsError, UnprocessableError) as exc:
        failure = UploadError(exc.code)
    except UploadError as exc:
        failure = exc
    except (FileNotFoundError, PermissionError):
        failure = UploadError("publish.artifact_unreadable")
    except Exception:
        log.exception("upload failed", extra={"fields": {"destination": row.destination}})
        failure = UploadError("publish.error")
    with engine.begin() as conn:
        if not _still_ours(conn, row, attempts, "UPLOADING"):
            return True
        if failure is not None:
            _again(conn, row, failure, attempts, now)
        else:
            conn.execute(
                update(attempt)
                .where(attempt.c.publication_id == row.publication_id)
                .values(state="PROCESSING", next_attempt_at=now + POLL, updated_at=now)
            )
            publishing.audit_step(
                conn, "publication.processing", row.publication_id, container_id=container
            )
    return True


def _reel(engine: Engine, store: ArtifactStore, row: Any, *, with_path: bool = True) -> Reel:
    metadata = publish_metadata.resolve(row.overrides, row.package, row.defaults)
    with engine.connect() as conn:
        credits = footage_credits.for_assets(conn, store, row.assets, row.submitter_id)
    offset = metadata.thumb_offset_ms
    if offset is not None and offset >= _length_ms(row.timeline):
        offset = None  # the default of a destination may be longer than this video
    return Reel(
        path=store.readable_path(row.object_key) if with_path else Path(),
        caption=instagram.caption(metadata, credits, row.footer),
        share_to_feed=metadata.share_to_feed is not False,
        thumb_offset_ms=offset,
        ai_generated=metadata.contains_synthetic_media,
    )


def _length_ms(timeline: Any) -> float:
    try:
        return float(timeline[-1]["end_seconds"]) * 1000
    except (IndexError, KeyError, TypeError, ValueError):
        return float("inf")


def _still_ours(conn: Connection, row: Any, attempts: int, state: str) -> bool:
    found = conn.execute(
        select(attempt.c.state, attempt.c.attempts)
        .where(attempt.c.publication_id == row.publication_id)
        .with_for_update()
    ).one()
    return (found.state, found.attempts) == (state, attempts)


def _keep_container(
    engine: Engine,
    row: Any,
    access: Access,
    container: str,
    caption: str,
    attempts: int,
    now: datetime,
    *,
    source: str = "upload",
) -> bool:
    with engine.begin() as conn:
        if not _still_ours(conn, row, attempts, "UPLOADING"):
            return False
        conn.execute(
            update(attempt)
            .where(attempt.c.publication_id == row.publication_id)
            .values(
                container_id=container,
                container_created_at=now,
                account_remote_id=access.user_id,
                sent_caption=caption,
                updated_at=now,
            )
        )
        publishing.audit_step(
            conn,
            "publication.container_created",
            row.publication_id,
            container_id=container,
            account=access.user_id,
            via=source,
        )
    return True


# --- the second half: ready, public, found ----------

_DUE = text(
    """
    SELECT t.publication_id, t.attempts, t.container_id, t.container_created_at,
           t.publish_requested_at, t.checks, t.sent_caption,
           t.account_remote_id AS sent_to, p.destination, d.platform, d.account_id,
           acc.remote_id AS account_remote_id, pl.publish_at,
           cur.provenance ->> 'duration_seconds' AS duration_seconds,
           coalesce(r.package ->> 'title', w.display_name) AS title
    FROM publication_attempt t
    JOIN publication p ON p.id = t.publication_id
    JOIN publishing_destination d ON d.id = p.destination
    LEFT JOIN publishing_account acc ON acc.id = d.account_id
    JOIN approval ap ON ap.id = p.approval_id
    JOIN workflow_instance i ON i.id = ap.workflow_instance_id
    JOIN workflow_definition w ON w.id = i.workflow_id
    LEFT JOIN intake_record r ON r.workflow_instance_id = i.id
    LEFT JOIN publication_plan pl ON pl.publication_id = p.id
    LEFT JOIN artifact cur ON cur.id = p.artifact_id
    WHERE t.state = 'PROCESSING' AND t.next_attempt_at <= :now AND d.platform = :platform
    ORDER BY t.next_attempt_at
    LIMIT 1
    FOR UPDATE OF t SKIP LOCKED
    """
)


@dataclass(frozen=True)
class _Step:
    engine: Engine
    adapter: InstagramAdapter
    row: Any
    access: Access
    now: datetime


def _advance_one(engine: Engine, vault: Vault, adapter: InstagramAdapter, now: datetime) -> bool:
    with engine.begin() as conn:
        row = conn.execute(_DUE, {"now": now, "platform": adapter.platform}).one_or_none()
        if row is None:
            return False
        conn.execute(
            update(attempt)
            .where(attempt.c.publication_id == row.publication_id)
            .values(next_attempt_at=now + CLAIM, checks=attempt.c.checks + 1, updated_at=now)
        )
        access = _access(conn, vault, row)
        moved = access is not None and access.user_id != row.sent_to
        if access is None or moved:
            code = "publish.account_changed" if moved else "publish.credential_missing"
            _stop(conn, row, UploadError(code, retry=moved), now)
            return True
    step = _Step(engine, adapter, row, access, now)
    try:
        if row.publish_requested_at is None:
            _prepare(step)
        else:
            _search(step)
    except UploadError as exc:
        with engine.begin() as conn:
            current = _current(conn, row)
            if current is None:
                return True
            if exc.retry and not _overdue(current, now):
                _later(conn, current, now + (exc.wait or POLL), now, exc.code)
            else:
                _stop(conn, current, exc, now)
    except Exception:
        # Look again later: the row still says how far this got.
        log.exception("container check failed", extra={"fields": {"destination": row.destination}})
        with engine.begin() as conn:
            current = _current(conn, row)
            if current is not None and _overdue(current, now):
                _stop(conn, current, UploadError("publish.error"), now)
    return True


def _current(conn: Connection, row: Any) -> Any | None:
    """The row as it is now. The pass may have asked for publishing since it read it, and a
    failure after that must never start a new container. ``None``: no longer ours to decide."""
    found = conn.execute(
        select(
            attempt.c.state,
            attempt.c.container_id,
            attempt.c.publish_requested_at,
            attempt.c.checks,
        )
        .where(attempt.c.publication_id == row.publication_id)
        .with_for_update()
    ).one()
    if (found.state, found.container_id) != ("PROCESSING", row.container_id):
        return None
    return SimpleNamespace(
        **{
            **row._mapping,
            "publish_requested_at": found.publish_requested_at,
            "checks": max(found.checks - 1, 0),  # this pass is already counted
        }
    )


def _overdue(row: Any, now: datetime) -> bool:
    if row.publish_requested_at is not None:
        return bool(row.checks + 1 >= SEARCH_CHECKS)
    return bool(now - row.container_created_at > PROCESSING_LIMIT)


def _stop(conn: Connection, row: Any, error: UploadError, now: datetime) -> None:
    """Give this container up: for good when a post may exist, else for a new one."""
    if row.publish_requested_at is None:
        _again(conn, row, error, row.attempts, now)
        return
    publishing.finish_failed(
        conn,
        row,
        error.code,
        rejected=error.rejects_credential,
        attempts=row.attempts,
        now=now,
        uncertain=True,
    )


def _expected_seconds(row: Any) -> float | None:
    try:
        value = float(row.duration_seconds)
    except (AttributeError, TypeError, ValueError):
        return None
    return value if value > 0 else None


def _verified_media(step: _Step, media_id: str) -> bool:
    """Whether Meta's published copy lasts as long as the approved artifact.

    Meta can mark a container FINISHED and publish it while it holds only a partial fetch of
    the source (Palu, 29 Dec 2026: 1.067 s published for a 112.9 s artifact). A short public
    post is real and cannot be undone by asking again, so a mismatch ends as UNCERTAIN for the
    owner; an unreadable answer is retried like any other waiting step.
    """
    expected = _expected_seconds(step.row)
    if expected is None:
        return True
    actual = step.adapter.media_seconds(step.access, media_id)
    if actual is None:
        raise UploadError(instagram.MEDIA_UNVERIFIED, retry=True)
    if abs(actual - expected) > max(0.5, expected * 0.005):
        with step.engine.begin() as conn:
            publishing.audit_step(
                conn,
                "publication.media_truncated",
                step.row.publication_id,
                media_id=media_id,
                expected_seconds=expected,
                actual_seconds=round(actual, 3),
            )
            publishing.finish_failed(
                conn,
                step.row,
                instagram.TRUNCATED_MEDIA,
                attempts=step.row.attempts,
                now=step.now,
                uncertain=True,
            )
        return False
    return True


def _prepare(step: _Step) -> None:
    row, now = step.row, step.now
    status = step.adapter.status(step.access, row.container_id)
    if status.code == "PUBLISHED":
        # Public without us having asked: a lost write of our own. Look for the post.
        if _request(step):
            _search(step)
        return
    if status.code in ("EXPIRED", "GONE", "ERROR"):
        if status.code == "ERROR" and status.transient and not _overdue(row, now):
            with step.engine.begin() as conn:
                _later(conn, row, now + POLL, now, status.error)
            return
        code = status.error or instagram.CONTAINER_GONE
        with step.engine.begin() as conn:
            _again(
                conn,
                row,
                UploadError(code, retry=status.retry or status.code != "ERROR"),
                row.attempts,
                now,
            )
        return
    if status.code != "FINISHED":
        if _overdue(row, now):
            raise UploadError("publish.processing_timeout", retry=True)
        with step.engine.begin() as conn:
            _later(conn, row, now + POLL, now)
        return
    if row.publish_at is not None and row.publish_at > now:
        with step.engine.begin() as conn:
            _later(conn, row, row.publish_at, now)
        return
    if not step.adapter.room(step.access):
        with step.engine.begin() as conn:
            _later(conn, row, now + QUOTA_WAIT, now, "publish.quota_exceeded")
        return
    if not _request(step):
        return
    try:
        media_id = step.adapter.publish(step.access, row.container_id)
    except PublishUnknownError:
        with step.engine.begin() as conn:
            _later(conn, row, now + SEARCH_WAIT, now, UNKNOWN)
        return
    except UploadError as exc:
        # The platform said no, so there is no post and asking again later is safe.
        with step.engine.begin() as conn:
            conn.execute(
                update(attempt)
                .where(attempt.c.publication_id == row.publication_id)
                .values(publish_requested_at=None)
            )
            if exc.retry and exc.code != instagram.CONTAINER_GONE and not _overdue(row, now):
                _later(conn, row, now + (exc.wait or POLL), now, exc.code)
            else:
                _again(conn, row, exc, row.attempts, now)
        return
    if not _verified_media(step, media_id):
        return
    try:
        link = step.adapter.permalink(step.access, media_id)
    except UploadError:
        link = None  # the post is public; only its address is missing
    _published(step, Remote(media_id, link or ""))


def _request(step: _Step) -> bool:
    """Commit that publishing is being asked for, before it is. Only one pass can win this:
    ``False`` means another one already asked, or the upload moved on."""
    with step.engine.begin() as conn:
        won = conn.execute(
            update(attempt)
            .where(
                attempt.c.publication_id == step.row.publication_id,
                attempt.c.state == "PROCESSING",
                attempt.c.container_id == step.row.container_id,
                attempt.c.publish_requested_at.is_(None),
            )
            .values(publish_requested_at=step.now, checks=0, updated_at=step.now)
        ).rowcount
        if not won:
            return False
        publishing.audit_step(
            conn,
            "publication.publish_requested",
            step.row.publication_id,
            container_id=step.row.container_id,
        )
    return True


def _same(sent: str | None, found: str | None) -> bool:
    """Whether a post carries our caption. An empty one identifies nothing."""
    words = (sent or "").split()
    return bool(words) and words == (found or "").split()


def _search(step: _Step) -> None:
    """Find the post of a publish request whose answer was lost."""
    row, now = step.row, step.now
    # No post is older than the container it was made from.
    posts = step.adapter.posts_since(step.access, row.container_created_at - CLOCK_SLACK)
    with step.engine.connect() as conn:
        known = set(
            conn.execute(
                select(attempt.c.remote_id).where(attempt.c.remote_id.in_([p.id for p in posts]))
            ).scalars()
        )
    mine = [p for p in posts if p.id not in known and _same(row.sent_caption, p.caption)]
    if len(mine) == 1:
        if _verified_media(step, mine[0].id):
            _published(step, Remote(mine[0].id, mine[0].permalink or ""))
        return
    if not mine and step.adapter.status(step.access, row.container_id).code == "EXPIRED":
        # Meta: the container was not published within a day. A new one cannot repeat a post.
        with step.engine.begin() as conn:
            _again(conn, row, UploadError(instagram.CONTAINER_GONE, retry=True), row.attempts, now)
        return
    with step.engine.begin() as conn:
        if row.publish_requested_at is not None and _overdue(row, now):
            publishing.finish_failed(
                conn, row, UNKNOWN, attempts=row.attempts, now=now, uncertain=True
            )
        else:
            _later(conn, row, now + SEARCH_WAIT, now, UNKNOWN)


def _published(step: _Step, remote: Remote) -> None:
    with step.engine.begin() as conn:
        publishing.record_published(conn, step.row, remote, now=step.now)
