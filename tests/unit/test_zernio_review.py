from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from ve_orchestrator import destinations, publication


@pytest.mark.parametrize(
    "when", [None, "invalid", datetime.now(), datetime.now(UTC) + timedelta(days=1)]
)
def test_invalid_approval_time_is_expired(when: object) -> None:
    assert publication.created_expired(SimpleNamespace(created_at=when))


def test_shared_tiktok_does_not_change_other_platforms() -> None:
    for platform in ("tiktok", "instagram", "youtube"):
        assert destinations.serves_brand(platform, "science", "science", bound=True)
        assert destinations.serves_brand(platform, "science", "storytelling", bound=True) == (
            platform == "tiktok"
        )
        assert not destinations.serves_brand(platform, "science", "other", bound=True)
        assert not destinations.serves_brand(platform, "science", "storytelling", bound=False)
