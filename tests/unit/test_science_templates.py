"""Every science family draws a scene the compose contract accepts, the same one every time.

A new file: no other test reads the families, and the compose tests check hand-written scenes.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from ve_contracts import science_templates as st

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "runner" / "scripts"))

import science_scene  # noqa: E402

SCREENS = [("portrait", "id"), ("landscape", "en")]


@pytest.mark.parametrize("name", sorted(st.FAMILIES))
def test_a_family_draws_a_valid_scene_in_every_form(name: str) -> None:
    family = st.FAMILIES[name]
    for projection in family.projections:
        for orientation, language in SCREENS:
            values = {"projection": projection, "orientation": orientation, "language": language}
            # ``expand`` ends in the compose contract's own validation.
            scene = st.expand(name, values)
            assert scene["projection"] == projection
            assert scene == st.expand(name, values)


def test_a_wrong_value_is_refused_with_its_name() -> None:
    with pytest.raises(ValueError, match="planets"):
        st.expand("orbits", {"planets": 99})
    with pytest.raises(ValueError, match="perspective"):
        science_scene.drawn({"template": "volcano"}, {"width": 1080, "height": 1920}, "full-3d")


@pytest.mark.parametrize(
    ("brief", "expected"),
    [
        ("Bagaimana gunung api terbentuk?", "volcano"),
        ("Why does the Moon have phases? fase bulan", "moon_phases"),
        ("Resep rendang", None),
    ],
)
def test_a_brief_finds_its_family_in_either_language(brief: str, expected: str | None) -> None:
    found = st.find(brief)
    assert (found[0]["template"] if found else None) == expected


def test_the_runner_and_the_dashboard_carry_the_same_families() -> None:
    contract = ROOT / "packages/contracts/src/ve_contracts/science_templates.py"
    assert (ROOT / "runner/scripts/science_templates.py").read_bytes() == contract.read_bytes()
    posters = ROOT / "apps/dashboard/public/science-templates"
    assert {path.stem for path in posters.glob("*.webp")} == set(st.FAMILIES)
