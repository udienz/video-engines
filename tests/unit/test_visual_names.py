"""Which model may stand for an object a script names. A wrong object is worse than a picture."""

import pytest

from ve_api.visual_assets.names import same_object


@pytest.mark.parametrize(
    ("wanted", "name", "tags", "same"),
    [
        (["jam dinding"], "Jam Saku Antik", [], False),
        (["wall clock"], "Pocket Watch", ["clock"], False),
        (["wall clock"], "Alarm Clock 01", [], False),
        (["wall clock"], "Vintage Wall Clock", [], True),
        (["jam dinding", "wall clock"], "Wall Clock 02", [], True),
        (["old microscopes on a table"], "Antique Brass Microscope", [], True),
        (["brass pocket watch"], "Watch", [], True),
        (["watering can"], "Can", ["soda can"], False),
        (["soda can with bubbles"], "can-1", ["soda can"], True),
        (["knives"], "Kitchen Knife", [], True),
        (["car"], "Toy Car", [], False),
        (["chair"], "Table", ["chair-like", "wood"], False),
        (["buku-buku"], "Buku", [], True),
    ],
)
def test_only_the_named_object_matches(
    wanted: list[str], name: str, tags: list[str], same: bool
) -> None:
    assert same_object(wanted, name, tags) is same
