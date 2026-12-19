"""The bounded router client: one strict schema call, one retry, no key leakage."""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from ve_api.visual_assets import router_client
from ve_api.visual_assets.router_client import RouterError, RouterTarget


class Pick(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    reason: str


TARGET = RouterTarget(
    base_url="http://9router/v1", model="kgw/kilo-auto/free", api_key="secret-key"
)


def _answer(content: str, status: int = 200, usage: dict | None = None) -> httpx.Response:
    body = {
        "model": "actual-model",
        "choices": [{"message": {"content": content}}],
        "usage": usage if usage is not None else {"prompt_tokens": 11, "completion_tokens": 7},
    }
    return httpx.Response(status, json=body)


def _call(handler) -> router_client.ModelReply:
    transport = httpx.MockTransport(handler)
    return router_client.complete_json(
        TARGET,
        step="pick_resource",
        system="pick one",
        payload={"brief": "x"},
        schema=Pick,
        transport=transport,
    )


def test_a_valid_structured_answer_returns_usage_and_model() -> None:
    reply = _call(lambda request: _answer(json.dumps({"source_id": "s1", "reason": "fits"})))
    assert reply.data == {"source_id": "s1", "reason": "fits"}
    assert reply.usage == {"reported": True, "prompt_tokens": 11, "completion_tokens": 7}
    assert reply.attempts == 1


def test_a_malformed_answer_is_retried_once_then_accepted() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return _answer("not json")
        return _answer(json.dumps({"source_id": "s2", "reason": "second"}))

    reply = _call(handler)
    assert reply.attempts == 2
    assert reply.data["source_id"] == "s2"


def test_two_malformed_answers_fail_with_a_schema_code() -> None:
    with pytest.raises(RouterError) as caught:
        _call(lambda request: _answer(json.dumps({"source_id": "s1"})))
    assert caught.value.code == "acquire.output_schema"


def test_a_timeout_is_retried_once_then_reported() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(RouterError) as caught:
        _call(handler)
    assert caught.value.code == "acquire.router_timeout"
    assert calls["n"] == 2


def test_an_auth_refusal_is_not_retried_and_does_not_leak_the_key() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        assert request.headers["authorization"] == "Bearer secret-key"
        return httpx.Response(401, json={"error": "bad secret-key"})

    with pytest.raises(RouterError) as caught:
        _call(handler)
    assert caught.value.code == "acquire.router_http"
    assert calls["n"] == 1
    assert "secret-key" not in str(caught.value)
    assert "secret-key" not in json.dumps(caught.value.detail)


def test_a_missing_router_setting_refuses_before_any_call() -> None:
    with pytest.raises(RouterError) as caught:
        router_client.complete_json(
            RouterTarget(base_url="", model="m", api_key="k"),
            step="x",
            system="x",
            payload={},
            schema=Pick,
        )
    assert caught.value.code == "acquire.router_unconfigured"


def test_omitted_usage_is_reported_as_unreported_not_zero() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = {
            "choices": [{"message": {"content": json.dumps({"source_id": "s", "reason": "r"})}}]
        }
        return httpx.Response(200, json=body)

    reply = _call(handler)
    assert reply.usage == {"reported": False}
