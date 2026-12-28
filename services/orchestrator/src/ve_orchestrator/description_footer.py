"""The block appended to every new upload's description: official channels and the owner's lines.

The owner edits it in the dashboard. Channel addresses live on the destinations, the free text and
extra links in ``publishing_footer``; nothing about them is written in the code. A handoff pins the
block it was approved with in ``publication_plan.footer``, so a retry sends the same text.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID

from sqlalchemy import Connection, insert, select, update
from sqlalchemy.dialects.postgresql import insert as upsert

from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.protection_rules import enabled
from ve_persistence import audit
from ve_persistence.schema import publication_plan, publishing_destination, publishing_footer

MAX_TEXT_CHARS = 1000
MAX_LINKS = 12
MAX_LABEL_CHARS = 80
MAX_URL_CHARS = 300
CHANNEL_PLATFORM = "youtube"  # these destinations must name their public channel
# A query parameter with one of these words in its name may carry a credential.
_SECRET_WORDS = {"token", "key", "apikey", "secret", "password", "signature", "sig", "auth", "amz"}


def _invalid(field: str, message: str) -> UnprocessableError:
    return UnprocessableError(
        message, code="footer.invalid", details={"field": field, "reason": message}
    )


def check_url(value: str, field: str = "url") -> str:
    url = value.strip()
    if not url or len(url) > MAX_URL_CHARS or any(c.isspace() or c in "<>" for c in url):
        raise _invalid(field, f"Give one web address of at most {MAX_URL_CHARS} characters")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        parts.port  # noqa: B018 - raises on a port that is not a number
    except ValueError:
        raise _invalid(field, "This is not a web address") from None
    if parts.scheme not in ("http", "https") or "." not in host:
        raise _invalid(field, "Give a public address that starts with https:// or http://")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise _invalid(field, "This address is not public")
    if parts.username is not None or parts.password is not None:
        raise _invalid(field, "An address with a user name or password cannot be published")
    for name, _ in parse_qsl(parts.query, keep_blank_values=True):
        if _SECRET_WORDS & set(re.split(r"[^a-z]+", name.lower())):
            raise _invalid(field, f"The address carries a secret-looking value ({name})")
    return url


def check_label(value: str, field: str = "label") -> str:
    label = " ".join(value.split())
    if not label or len(label) > MAX_LABEL_CHARS or any(c in "<>" for c in label):
        raise _invalid(field, f"Give a name of 1 to {MAX_LABEL_CHARS} characters without < or >")
    return label


def check_text(value: str) -> str:
    text = value.replace("\r\n", "\n").strip()
    if len(text) > MAX_TEXT_CHARS or any(c in "<>" for c in text):
        raise _invalid("text", f"At most {MAX_TEXT_CHARS} characters, without < or >")
    return text


def stored(conn: Connection) -> tuple[int | None, str, list[dict[str, str]]]:
    """The owner's current text and extra links, with their version."""
    row = conn.execute(
        select(publishing_footer.c.version, publishing_footer.c.document)
        .order_by(publishing_footer.c.version.desc())
        .limit(1)
    ).one_or_none()
    if row is None:
        return None, "", []
    return row.version, row.document.get("text", ""), list(row.document.get("links", []))


def channels(conn: Connection) -> list[dict[str, Any]]:
    """Every destination that can name a public channel, and whether it has to."""
    rows = conn.execute(
        select(publishing_destination).order_by(
            publishing_destination.c.platform, publishing_destination.c.id
        )
    ).all()
    return [
        {
            "destination_id": r.id,
            "platform": r.platform,
            "brand_id": r.brand_id,
            "label": r.profile_label or "",
            "url": r.profile_url or "",
            "destination_label": r.label,
            "required": r.platform == CHANNEL_PLATFORM and r.enabled,
        }
        for r in rows
    ]


def snapshot(conn: Connection) -> tuple[dict[str, Any], list[str]]:
    """The block as an upload would get it now, and the channels that still lack an address."""
    version, text, extra = stored(conn)
    links, missing = [], []
    for channel in channels(conn):
        if channel["url"]:
            links.append(
                {"label": channel["label"] or channel["destination_label"], "url": channel["url"]}
            )
        elif channel["required"]:
            missing.append(channel["destination_id"])
    seen = {link["url"] for link in links}
    links += [link for link in extra if link["url"] not in seen]
    return {"version": version, "text": text, "links": links}, missing


def require(conn: Connection) -> dict[str, Any]:
    """The block for a new handoff; refused while an official channel has no address."""
    found, missing = snapshot(conn)
    if missing and enabled():
        raise ConflictError(
            "Add the public address of every official YouTube channel in Settings, under "
            "Publishing, Description footer",
            code="footer.channel_missing",
            details={"destinations": missing},
        )
    return found


def save(
    conn: Connection,
    *,
    text: str,
    links: Sequence[tuple[str, str]],
    profiles: Sequence[tuple[str, str, str]],
    actor: audit.Actor,
) -> None:
    """Replace the whole footer at once: the free text, the extra links and the channels."""
    if len(links) > MAX_LINKS:
        raise _invalid("links", f"At most {MAX_LINKS} extra links")
    document = {
        "text": check_text(text),
        "links": [
            {
                "label": check_label(label, f"links.{i}.label"),
                "url": check_url(url, f"links.{i}.url"),
            }
            for i, (label, url) in enumerate(links)
        ],
    }
    before, _ = snapshot(conn)
    for destination_id, label, url in profiles:
        changed = conn.execute(
            update(publishing_destination)
            .where(publishing_destination.c.id == destination_id)
            .values(
                profile_label=check_label(label, f"channels.{destination_id}.label")
                if label.strip()
                else None,
                profile_url=check_url(url, f"channels.{destination_id}.url")
                if url.strip()
                else None,
            )
        ).rowcount
        if not changed:
            raise _invalid("channels", f"No destination {destination_id}")
    conn.execute(insert(publishing_footer).values(document=document, created_by=actor.id))
    after, _ = snapshot(conn)
    audit.record(
        conn,
        actor=actor,
        action="publishing.footer_saved",
        entity_type="publishing_footer",
        entity_id="current",
        before=before,
        after=after,
    )


def pin(conn: Connection, publication_id: UUID, footer: dict[str, Any], actor: audit.Actor) -> None:
    """Keep the block with the handoff, in the transaction of the handoff."""
    if not footer.get("links") and not footer.get("text"):
        return
    conn.execute(
        upsert(publication_plan)
        .values(publication_id=publication_id, footer=footer, created_by=actor.id)
        .on_conflict_do_update(
            index_elements=[publication_plan.c.publication_id], set_={"footer": footer}
        )
    )


def utf8_length(value: str) -> int:
    return len(value.encode())


def compose(
    description: str | None,
    footer: dict[str, Any] | None,
    limit: int,
    length: Callable[[str], int] = utf8_length,
) -> str | None:
    """The description with the footer under it, without repeating what it already says.

    Nothing is cut: when the whole does not fit in ``limit`` the upload is refused. ``length`` is
    how the platform counts; YouTube counts bytes.
    """
    if not footer:
        return description
    base = description or ""
    words = set(base.split())
    lines = [f"{k['label']}: {k['url']}" for k in footer.get("links", []) if k["url"] not in words]
    text = footer.get("text", "")
    blocks = [b for b in (text if text not in base else "", "\n".join(lines)) if b]
    if not blocks:
        return description
    result = "\n\n".join([base, *blocks] if base else blocks)
    if length(result) > limit:
        raise UnprocessableError(
            "The description and the footer are longer than the platform allows; shorten one",
            code="publish.footer_too_long",
            details={"bytes": length(result), "limit": limit},
        )
    return result
