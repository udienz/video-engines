"""Chapters and hashtags the publisher adds to a description."""

from __future__ import annotations

from ve_orchestrator import description_extras as extras

TIMELINE = [
    {"id": f"S{i}", "start_seconds": at, "end_seconds": end}
    for i, (at, end) in enumerate([(0, 70), (70, 75), (75, 140), (140, 195)], start=1)
]
TITLES = {"S1": "Awal", "S2": "Sebentar", "S3": "Tengah", "S4": "Akhir"}


def test_a_long_video_gets_chapters_of_ten_seconds_or_more_and_its_first_hashtags() -> None:
    found = extras.extend("Isi.", ["gunung api", "sains", "bumi", "lava"], TIMELINE, TITLES, 5000)
    assert found == "Isi.\n\n0:00 Awal\n1:10 Sebentar\n2:20 Akhir\n\n#gunungapi #sains #bumi"


def test_a_short_a_hand_written_list_and_a_full_description_are_left_alone() -> None:
    short = [{"id": "S1", "start_seconds": 0, "end_seconds": 50}]
    assert extras.extend("Isi.", None, short, TITLES, 5000) == "Isi."
    own = "0:00 Sendiri\n#punyaku"
    assert extras.extend(own, ["sains"], TIMELINE, TITLES, 5000) == own
    assert extras.extend("x" * 20, ["sains"], None, {}, 20) == "x" * 20
    assert extras.extend(None, None, None, {}, 20) is None
