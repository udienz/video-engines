from __future__ import annotations

import json
import logging

import pytest

from ve_shared.logging import (
    REDACTED,
    JsonFormatter,
    bind_correlation,
    current_correlation,
    redact,
)


def format_record(msg: str, **extra: object) -> dict[str, object]:
    record = logging.LogRecord("test", logging.INFO, __file__, 1, msg, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return json.loads(JsonFormatter("api").format(record))  # type: ignore[no-any-return]


def test_json_line_has_service_and_message() -> None:
    line = format_record("hello")
    assert line["service"] == "api"
    assert line["msg"] == "hello"
    assert line["level"] == "INFO"
    assert str(line["ts"]).endswith("+00:00")


def test_correlation_ids_are_attached_and_nested() -> None:
    with bind_correlation(workflow_id="wf-1"), bind_correlation(task_id="t-9", attempt_id="a-2"):
        line = format_record("step")
    assert line["workflow_id"] == "wf-1"
    assert line["task_id"] == "t-9"
    assert line["attempt_id"] == "a-2"
    assert current_correlation() == {}


def test_unknown_correlation_key_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown correlation keys"), bind_correlation(user="x"):  # type: ignore[arg-type]
        pass


def test_secret_like_fields_are_redacted() -> None:
    line = format_record(
        "connect",
        fields={
            "database_url": "postgresql://u:p@h/d",
            "nested": {"Authorization": "Bearer abc", "count": 3},
            "items": [{"api_key": "k"}],
        },
    )
    fields = line["fields"]
    assert isinstance(fields, dict)
    assert fields["database_url"] == REDACTED
    assert fields["nested"] == {"Authorization": REDACTED, "count": 3}
    assert fields["items"] == [{"api_key": REDACTED}]


def test_redact_leaves_plain_values() -> None:
    assert redact({"phase": "render"}) == {"phase": "render"}
