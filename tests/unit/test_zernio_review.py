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


def test_limits_problem_ignores_renamed_tiktok_username() -> None:
    """A TikTok username change keeps the same Zernio account ID and must not block sending."""
    from types import SimpleNamespace

    from ve_orchestrator.zernio import Account, PrivacyOption, PublishingLimits
    from ve_orchestrator.zernio_publishing import _limits_problem

    class Adapter:
        def list_accounts(self, *, profile_id: str) -> list[Account]:
            return [Account("acc", "tiktok", profile_id, "armunara", "armunara", "connected")]

        def get_publishing_limits(self, account_id: str) -> PublishingLimits:
            return PublishingLimits(
                "tiktok",
                True,
                (PrivacyOption("PUBLIC_TO_EVERYONE"),),
                600,
                {"allow_comment": True, "allow_duet": True, "allow_stitch": True},
            )

    claimed = SimpleNamespace(
        account_remote_id="acc",
        target_plan={
            "identity": {"profile_id": "p", "username": "broden_1908_"},
            "media": {"duration_ms": 30000},
        },
    )
    snapshot = {
        "mode": "public",
        "disable_comment": False,
        "disable_duet": False,
        "disable_stitch": False,
        "brand_organic": False,
        "branded_content": False,
    }
    assert _limits_problem(Adapter(), snapshot, claimed) is None  # type: ignore[arg-type]
