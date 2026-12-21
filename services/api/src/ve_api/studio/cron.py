"""Five-field cron (minute hour day-of-month month day-of-week) in Asia/Jakarta.

Supports ``*``, numbers, ranges, lists, and steps (``*/6``, ``1-5/2``); no names. As in classic
cron, when both day-of-month and day-of-week are restricted a day matches if either does.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Jakarta")
HORIZON_DAYS = 400


@dataclass(frozen=True)
class Cron:
    minutes: tuple[int, ...]
    hours: tuple[int, ...]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 is Sunday
    any_day: bool
    any_weekday: bool

    def matches_day(self, day: datetime) -> bool:
        if day.month not in self.months:
            return False
        in_month, in_week = day.day in self.days, (day.isoweekday() % 7) in self.weekdays
        if self.any_day or self.any_weekday:
            return in_month and in_week
        return in_month or in_week


def _field(text: str, low: int, high: int) -> set[int]:
    values: set[int] = set()
    for part in text.split(","):
        span, _, step_text = part.partition("/")
        step = int(step_text) if step_text else 1
        if step < 1:
            raise ValueError(f"bad step in {text!r}")
        if span == "*":
            start, stop = low, high
        elif "-" in span:
            first, _, last = span.partition("-")
            start, stop = int(first), int(last)
        else:
            start = int(span)
            stop = high if step_text else start
        if not low <= start <= stop <= high:
            raise ValueError(f"{part!r} is outside {low}-{high}")
        values.update(range(start, stop + 1, step))
    return values


def parse(expression: str) -> Cron:
    fields = expression.split()
    if len(fields) != 5:
        raise ValueError("a cron has five fields: minute hour day-of-month month day-of-week")
    minute, hour, day, month, weekday = fields
    weekdays = {0 if v == 7 else v for v in _field(weekday, 0, 7)}
    return Cron(
        tuple(sorted(_field(minute, 0, 59))),
        tuple(sorted(_field(hour, 0, 23))),
        frozenset(_field(day, 1, 31)),
        frozenset(_field(month, 1, 12)),
        frozenset(weekdays),
        any_day=day == "*",
        any_weekday=weekday == "*",
    )


def next_after(cron: Cron, after: datetime, zone: ZoneInfo = ZONE) -> datetime:
    """The first occurrence strictly after ``after``, as an aware UTC time."""
    local = after.astimezone(zone)
    for offset in range(HORIZON_DAYS):
        day = local + timedelta(days=offset)
        if not cron.matches_day(day):
            continue
        for hour in cron.hours:
            for minute in cron.minutes:
                candidate = day.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
                instant = candidate.astimezone(UTC)
                if instant > after and instant.astimezone(zone) == candidate:
                    return instant
    raise ValueError("this cron never fires")
