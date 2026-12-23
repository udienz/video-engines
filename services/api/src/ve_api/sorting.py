"""Sorting a cursor list on the server: the whole list is ordered, not only the page on screen."""

from typing import Literal

SortOrder = Literal["asc", "desc"]


def keyset(listed: str, anchor: str, key: str, *, descending: bool, before: bool) -> str:
    """One page of ``listed`` ordered by ``key`` and then ``id``.

    ``listed`` and ``anchor`` are SELECTs with an ``id`` column and no ORDER BY. ``anchor`` finds
    the row of ``:before`` without the list's filters, so a row that has left a filter (a job that
    changed state) still marks where the next page starts. ``key`` is a fixed expression over the
    alias ``x`` that is never null; callers pick it from their own allow-list, never from input.
    """
    direction, past = ("DESC", "<") if descending else ("ASC", ">")
    after = f"WHERE ({key}, x.id) {past} (SELECT {key}, x.id FROM ({anchor}) x) " if before else ""  # noqa: S608
    return (
        f"SELECT * FROM ({listed}) x {after}"  # noqa: S608  fixed fragments from the caller
        f"ORDER BY {key} {direction}, x.id {direction} LIMIT :limit"
    )
