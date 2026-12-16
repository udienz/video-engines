from __future__ import annotations

import pytest

from ve_api.studio import ingest


class NoDatabase:
    """Fails if the scope check reads the database, which the long-form path must not do."""

    def execute(self, *args, **kwargs):  # pragma: no cover - only reached on a regression
        raise AssertionError("the long-form scope check must not query the database")


@pytest.mark.parametrize(
    "path",
    ["topics/TOP-MATAHARI-001-matahari-lenyap.md", "families/matahari-lenyap/assets/a.png"],
)
def test_long_form_tasks_write_any_topic_and_family_without_a_scope_check(path: str) -> None:
    placed = ingest.place(path)
    ingest.check_scope(NoDatabase(), None, placed, unrestricted=True)
    ingest.check_scope(NoDatabase(), "some-video", placed, unrestricted=True)
