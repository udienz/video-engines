from __future__ import annotations

import json
import logging

import pytest

from ve_shared.logging import (
    REDACTED,
    JsonFormatter,
    bind_correlation,
    configure_logging,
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


def test_a_secret_in_a_request_url_never_reaches_the_log(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The HTTP client logs URLs at INFO; a Telegram bot token is part of the URL."""
    import httpx

    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        configure_logging("orchestrator", "DEBUG", "json")
        client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
        client.post("https://api.telegram.org/bot123456:TOP-SECRET-token/sendMessage")
        logging.getLogger("ve_orchestrator").info("sent")
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
    written = capsys.readouterr().out
    assert '"sent"' in written  # logging works
    assert "TOP-SECRET-token" not in written


def test_the_access_log_keeps_no_login_code(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("api")
    access = logging.getLogger("uvicorn.access")
    line = '%s - "%s %s HTTP/%s" %d'
    access.info(line, "c", "GET", "/v1/owner/oauth/callback?code=abc&state=def", "1.1", 303)
    access.info(line, "c", "GET", "/v1/owner/reviews?limit=1", "1.1", 200)

    out = capsys.readouterr().out
    assert "abc" not in out and "def" not in out
    assert "/v1/owner/oauth/callback?[REDACTED]" in out
    assert "/v1/owner/reviews?limit=1" in out


def test_the_access_log_keeps_no_tiktok_media_grant_token(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    token = "GRANT-TOKEN-0123456789abcdef"
    try:
        configure_logging("api")
        access = logging.getLogger("uvicorn.access")
        line = '%s - "%s %s HTTP/%s" %d'
        access.info(line, "c", "GET", f"/tiktok-media/{token}.mp4", "1.1", 200)
        access.info(line, "c", "HEAD", f"/tiktok-media/{token}.mp4", "1.1", 206)
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
    out = capsys.readouterr().out
    assert token not in out
    assert out.count(f"/tiktok-media/{REDACTED}") == 2


def test_a_tiktok_oauth_url_never_reaches_the_log(capsys: pytest.CaptureFixture[str]) -> None:
    import httpx

    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        configure_logging("orchestrator", "DEBUG", "json")
        client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
        client.get(
            "https://business-api.tiktok.com/open_api/v1.3/tt_user/token_info/get/",
            params={
                "access_token": "TOP-SECRET-access",
                "app_secret": "ALSO-SECRET-app",
                "app_id": "app",
            },
        )
        logging.getLogger("ve_orchestrator").info("checked")
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
    out = capsys.readouterr().out
    assert '"checked"' in out
    assert "TOP-SECRET-access" not in out and "ALSO-SECRET-app" not in out
