"""Values typed into a settings form: what is accepted and what is refused."""

from __future__ import annotations

import pytest

from ve_orchestrator import app_settings
from ve_orchestrator.errors import UnprocessableError

LEASE = app_settings.DEFINITIONS["exec.lease_seconds"]
CATEGORY = app_settings.DEFINITIONS["publish.youtube.category_id"]


@pytest.mark.parametrize("raw", ["inf", "-inf", "nan", "1e999", "Infinity", "abc", ""])
def test_a_number_that_is_not_finite_is_refused_not_a_server_error(raw: str) -> None:
    with pytest.raises(UnprocessableError) as caught:
        app_settings.parse(LEASE, raw)
    assert caught.value.code == "setting.invalid"


def test_a_plain_number_keeps_its_type() -> None:
    assert app_settings.parse(LEASE, "90") == 90 and isinstance(
        app_settings.parse(LEASE, "90"), int
    )
    assert app_settings.parse(LEASE, "1.5") == 1.5


@pytest.mark.parametrize("raw", ["٢٧", "²", "027", "0", "1234", "2 7", "x"])
def test_a_category_must_be_ascii_digits_without_a_leading_zero(raw: str) -> None:
    with pytest.raises(UnprocessableError):
        app_settings.parse(CATEGORY, raw)


def test_a_normal_category_is_accepted() -> None:
    assert app_settings.parse(CATEGORY, "27") == "27"


@pytest.mark.parametrize("raw, expected", [("true", True), ("false", False)])
def test_animation_flag_is_typed_boolean(raw: str, expected: bool) -> None:
    definition = app_settings.DEFINITIONS[app_settings.ANIMATION_2D_KEY]
    assert raw in (definition.allowed_values or ())
    assert app_settings.parse(definition, raw) is expected
    assert app_settings.text_of(expected) == raw


@pytest.mark.parametrize("raw", ["1", "0", "yes", "True", "banana", ""])
def test_animation_flag_rejects_non_boolean_text(raw: str) -> None:
    with pytest.raises(UnprocessableError) as caught:
        app_settings.parse(app_settings.DEFINITIONS[app_settings.ANIMATION_2D_KEY], raw)
    assert caught.value.code == "setting.invalid"
