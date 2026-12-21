"""Five-field cron in Asia/Jakarta (UTC+7, no daylight saving)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ve_api.studio.cron import next_after, parse


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def test_the_next_occurrence_is_after_the_given_time_in_jakarta_time() -> None:
    cron = parse("35 3,9,15,21 * * *")
    assert next_after(cron, utc(2026, 12, 10, 20, 0)) == utc(2026, 12, 10, 20, 35)  # 03:35 WIB
    assert next_after(cron, utc(2026, 12, 10, 20, 35)) == utc(2026, 12, 11, 2, 35)  # strictly after
    assert next_after(cron, utc(2026, 12, 11, 14, 36)) == utc(2026, 12, 11, 20, 35)


def test_steps_ranges_and_weekdays() -> None:
    assert next_after(parse("*/15 * * * *"), utc(2026, 12, 11, 0, 7)) == utc(2026, 12, 11, 0, 15)
    # Monday to Friday at 08:00 WIB; 2026-12-11 is a Friday, so the next one is Monday the 14th
    assert next_after(parse("0 8 * * 1-5"), utc(2026, 12, 11, 2, 0)) == utc(2026, 12, 14, 1, 0)
    assert parse("0 0 * * 7").weekdays == frozenset({0})  # 7 is Sunday too


def test_day_of_month_or_weekday_when_both_are_restricted() -> None:
    cron = parse("0 12 13 * 5")  # the 13th, or any Friday
    first = next_after(cron, utc(2026, 12, 8, 0, 0))
    assert first == utc(2026, 12, 11, 5, 0)  # Friday the 11th comes before the 13th


@pytest.mark.parametrize(
    "bad", ["", "* * * *", "60 * * * *", "* 24 * * *", "*/0 * * * *", "a * * * *"]
)
def test_a_bad_cron_is_refused(bad: str) -> None:
    with pytest.raises(ValueError, match=r"."):
        parse(bad)


def test_a_cron_that_never_fires_is_refused() -> None:
    with pytest.raises(ValueError, match="never fires"):
        next_after(parse("0 0 31 2 *"), utc(2026, 1, 1, 0, 0))


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("0 4 * * *", utc(2026, 12, 20, 21)),
        ("0 10 * * *", utc(2026, 12, 20, 3)),
        ("0 20 * * 6", utc(2026, 12, 26, 13)),
    ],
)
def test_editorial_schedule_examples(expression: str, expected: datetime) -> None:
    assert next_after(parse(expression), utc(2026, 12, 20, 0)) == expected
