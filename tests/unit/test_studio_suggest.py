"""A held task always gets a suggestion: from the router when it answers, else the default."""

from __future__ import annotations

import json

import httpx
import pytest

from ve_api.studio import suggest
from ve_api.visual_assets import acquisition, router_client

TARGET = router_client.RouterTarget(base_url="http://router/v1", model="cheap", api_key="k")


def _reply(content: str) -> httpx.MockTransport:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"model": "cheap", "choices": [{"message": {"content": content}}]}
        )

    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def _router(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(acquisition, "default_router", lambda *_a, **_k: TARGET)


def _ask(transport: httpx.MockTransport, kind: str = "revise") -> suggest.Suggestion:
    return suggest.suggest(
        None,  # type: ignore[arg-type]
        vault=None,
        settings=None,
        kind=kind,
        hold_reason='Owner note only says "Ubah resolusi"',
        transport=transport,
    )


def test_the_router_answer_is_the_suggestion() -> None:
    answer = json.dumps({"summary": "No target size", "note": "Keep 1080x1920."})
    result = _ask(_reply(answer))
    assert (result.source, result.note, result.model) == ("ai", "Keep 1080x1920.", "cheap")
    assert result.fallback_code is None


@pytest.mark.parametrize(
    ("transport", "code"),
    [
        (_reply("not json"), "acquire.output_schema"),
        (_reply(json.dumps({"summary": "", "note": "x"})), "acquire.output_schema"),
        (httpx.MockTransport(lambda _r: httpx.Response(401)), "acquire.router_http"),
        (httpx.MockTransport(lambda _r: httpx.Response(503)), "acquire.router_unavailable"),
    ],
)
def test_a_router_failure_falls_back_to_the_default(
    transport: httpx.MockTransport, code: str
) -> None:
    result = _ask(transport, kind="scene_visual")
    assert result.source == "default"
    assert result.fallback_code == code
    assert (result.summary, result.note) == suggest.default("scene_visual")


def test_an_unconfigured_router_falls_back_to_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    def unconfigured(*_a: object, **_k: object) -> router_client.RouterTarget:
        return router_client.RouterTarget(base_url="", model="", api_key="")

    monkeypatch.setattr(acquisition, "default_router", unconfigured)
    result = _ask(_reply("{}"), kind="unknown-kind")
    assert result.source == "default"
    assert result.fallback_code == "acquire.router_unconfigured"
    assert (result.summary, result.note) == suggest.GENERIC_DEFAULT
