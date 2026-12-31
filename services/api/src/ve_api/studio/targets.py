"""The publishing targets of a profile, a schedule, or a request: one or more destinations.

They are stored as ``destination_ids``. Rows and callers from before several targets were possible
have one ``destination_id``, which means a list of one.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field
from sqlalchemy import Connection

from ve_orchestrator import destinations
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.publication import UPLOAD_PLATFORMS

DestinationIds = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=100)]], Field(max_length=10)
]


def chosen(values: Mapping[str, Any]) -> list[str]:
    """The destinations named in ``values``, each once and in order."""
    many, one = values.get("destination_ids"), values.get("destination_id")
    found = many if isinstance(many, list) else [one] if one else []
    return list(dict.fromkeys(str(item) for item in found if item))


def merged(under: Mapping[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    """``over`` wins; its targets replace those of ``under`` whichever way each names them."""
    result = {**under, **over}
    named = "destination_id" in over or "destination_ids" in over
    ids = chosen(over if named else under)
    result.pop("destination_id", None)
    result.pop("destination_ids", None)
    return {**result, **({"destination_ids": ids} if ids else {})}


def platforms(conn: Connection, ids: list[str], brand_id: str) -> list[str]:
    """The platforms of the chosen destinations, or ``studio.destination_unavailable``.

    Every one must belong to the brand and have an uploader. One that is not ready now is kept as
    long as another is: an expired login on one platform must not stop the video, and approval
    checks readiness again.
    """
    every = destinations.list_all(conn)
    known = {d.id: d for d in every}
    found = [known[i] for i in ids if i in known]
    if (
        len(found) != len(ids)
        or any(
            not destinations.serves(every, d, brand_id) or d.platform not in UPLOAD_PLATFORMS
            for d in found
        )
        or (found and all(d.readiness != "ready" for d in found))
    ):
        raise UnprocessableError(
            "Select a ready destination for this preset's brand",
            code="studio.destination_unavailable",
        )
    return [d.platform for d in found]
