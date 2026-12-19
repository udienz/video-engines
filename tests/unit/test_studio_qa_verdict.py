"""The QA note of a revision: a failing verdict in either form blocks the handoff."""

import pytest

from ve_api.studio.editorial import _check

TAIL = "- **Decision ID:** qa-1\n- **Tanggal:** 2026-12-18\n"
PATH = "handoffs/reviews/v-r1.0.md"


def _problem(body: str, revision: str = "1.0") -> str | None:
    return _check(PATH, body, "v", None, revision, None)


@pytest.mark.parametrize(
    ("body", "ok"),
    [
        (TAIL + "- **QA:** PASS\n", True),
        (TAIL + "| 1 | 1.0 | 3 | PASS |\n", True),
        (TAIL + "- **QA:** PASS\n| 1 | 1.0 | 3 | PASS |\n", True),
        (TAIL + "- **QA:** FAIL\n", False),
        (TAIL + "- **QA:** PASS\n| 1 | 1.0 | 3 | PASS |\n| 2 | 1.0 | 2 | FAIL |\n", False),
        (TAIL + "- **QA:** FAIL\n| 1 | 1.0 | 3 | PASS |\n", False),
        (TAIL + "| 1 | 0.9 | 3 | FAIL |\n- **QA:** PASS\n", True),
        (TAIL + "| 1 | 0.9 | 3 | PASS |\n", False),
        (TAIL, False),
    ],
)
def test_qa_verdict_across_both_forms(body: str, ok: bool) -> None:
    assert (_problem(body) is None) is ok
