"""Where each published field comes from, and what is refused."""

from __future__ import annotations

from typing import Any

import pytest

from ve_orchestrator import publish_metadata as pm
from ve_orchestrator.errors import UnprocessableError

PACKAGE = {
    "title": "ignored here",
    "description": "from editorial",
    "tags": ["a", "b"],
    "language": "id",
    "license": "standard",
    "embeddable": True,
}
DEFAULTS = {"license": "creative_commons", "embeddable": False, "made_for_kids": False}


def test_the_owners_edit_beats_the_handoff_which_beats_the_destination() -> None:
    found = pm.resolve({"description": "edited", "embeddable": False}, PACKAGE, DEFAULTS)
    assert found.description == "edited"  # the owner
    assert found.embeddable is False  # the owner, although the handoff says True
    assert found.license == "standard"  # the handoff, although the destination says otherwise
    assert found.tags == ("a", "b") and found.language == "id"


def test_a_field_the_handoff_leaves_empty_takes_the_destinations_default() -> None:
    found = pm.resolve({}, {"description": "d"}, DEFAULTS)
    assert (found.license, found.embeddable, found.made_for_kids) == (
        "creative_commons",
        False,
        False,
    )


def test_a_field_with_no_value_anywhere_is_not_sent() -> None:
    found = pm.resolve(None, None, None)
    assert found == pm.Metadata()
    assert all(getattr(found, name) is None for name in found.__dataclass_fields__)


def test_a_false_value_is_a_value_not_a_gap() -> None:
    found = pm.resolve({}, {"embeddable": False}, {"embeddable": True})
    assert found.embeddable is False


def test_the_language_comes_only_from_the_handoff() -> None:
    # DM12: the language a video speaks is part of its identity, fixed at intake.
    found = pm.resolve({"language": "en", "audio_language": "en"}, PACKAGE, {})
    assert (found.language, found.audio_language) == ("id", None)
    for name in pm.LOCKED_FIELDS:
        with pytest.raises(UnprocessableError) as caught:
            pm.check_overrides({name: "en"})
        assert caught.value.details["field"] == name


def test_made_for_kids_comes_only_from_the_destination() -> None:
    found = pm.resolve({}, {"made_for_kids": True}, {})
    assert found.made_for_kids is None
    with pytest.raises(UnprocessableError):
        pm.check_overrides({"made_for_kids": True})


@pytest.mark.parametrize(
    "values",
    [
        {"unknown": 1},
        {"description": 5},
        {"description": "x" * (pm.MAX_TEXT + 1)},
        {"tags": "a,b"},
        {"tags": ["a", "a"]},
        {"tags": [""]},
        {"tags": ["x"] * 2},
        {"license": "mit"},
        {"embeddable": "yes"},
        {"public_stats_viewable": 1},
        {"tags": ["x" * 250, "y" * 250]},  # 501 characters with the comma
        {"category_id": "science"},
        {"playlist_id": "https://youtube.com"},
        {"thumbnail": "no"},
        {"localizations": {}},  # from the handoff only
    ],
)
def test_wrong_values_are_refused_with_the_field_named(values: dict[str, Any]) -> None:
    with pytest.raises(UnprocessableError) as caught:
        pm.check_overrides(values)
    assert caught.value.code == "metadata.invalid"
    assert caught.value.details["field"] in values


def test_defaults_accept_only_the_fields_that_have_one() -> None:
    assert pm.check_defaults({"license": "standard", "made_for_kids": True}) == {
        "license": "standard",
        "made_for_kids": True,
    }
    for name in ("description", "tags", "language"):
        with pytest.raises(UnprocessableError):
            pm.check_defaults({name: "x"})


# --- from the code review of 2026-12-02 -------------------------------------------------------


def test_a_bad_value_in_the_handoff_is_left_out_not_sent_and_does_not_stop_the_rest() -> None:
    package = {
        "license": "cc-by",
        "tags": "abc",
        "description": 5,
        "language": "id",
        "embeddable": True,
    }
    found = pm.resolve({}, package, {"license": "creative_commons"})
    assert found.license == "creative_commons"  # the bad handoff value fell through to the default
    assert found.tags is None and found.description is None
    assert (found.language, found.embeddable) == ("id", True)


def test_the_description_limit_counts_bytes_not_characters() -> None:
    pm.check_overrides({"description": "x" * pm.MAX_DESCRIPTION_BYTES})
    with pytest.raises(UnprocessableError):
        pm.check_overrides({"description": "x" * (pm.MAX_DESCRIPTION_BYTES + 1)})
    with pytest.raises(UnprocessableError):
        pm.check_overrides({"description": "é" * 2600})  # 2600 characters, 5200 bytes


def test_a_handoff_with_too_many_tags_loses_the_last_ones_instead_of_failing() -> None:
    tags = ["a b" * 40, "c" * 250, "d" * 200]  # 122, then 250, then 200
    assert pm.resolve({}, {"tags": tags}, {}).tags == tuple(tags[:2])


def test_the_category_comes_from_the_handoff_and_channel_choices_from_the_destination() -> None:
    texts = {"en": {"title": "T"}}
    package = {"category_id": "28", "localizations": texts, "playlist_id": "PL0123456789"}
    defaults = {"category_id": "24", "playlist_id": "PLabcdefghij", "thumbnail": False}
    found = pm.resolve({}, package, defaults)
    assert (found.category_id, found.localizations) == ("28", texts)
    assert (found.playlist_id, found.thumbnail) == ("PLabcdefghij", False)
