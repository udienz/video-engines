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


@pytest.mark.parametrize("status,expected", [(503, 3), (429, 3), (403, 1), (422, 1), (401, 1)])
def test_only_transient_errors_advance_configured_endpoints(status: int, expected: int) -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                request.url.host,
                request.headers["authorization"],
                json.loads(request.content)["model"],
            )
        )
        return httpx.Response(status)

    routes = [RouterTarget(f"https://r{i}/v1", f"model{i}", f"key{i}") for i in (2, 3)]
    with pytest.raises(RouterError):
        router_client.complete_json(
            RouterTarget("https://r1/v1", "model1", "key1", tuple(routes)),
            step="pick_resource",
            system="pick",
            payload={},
            schema=Pick,
            transport=httpx.MockTransport(handler),
            max_attempts=3,
        )
    assert seen == [(f"r{i}", f"Bearer key{i}", f"model{i}") for i in range(1, expected + 1)]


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


def test_an_exhausted_quota_is_a_retryable_rate_limit_with_the_provider_hint() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429, headers={"Retry-After": "900"}, json={})

    with pytest.raises(RouterError) as caught:
        _call(handler)
    assert caught.value.code == "acquire.router_rate_limited"
    assert caught.value.retry_after_seconds == 900
    assert caught.value.detail["retry_after"] == 900
    # The hint is respected: the client does not call again before the provider allows it.
    assert calls["n"] == 1


def test_a_503_is_reported_as_provider_unavailable() -> None:
    with pytest.raises(RouterError) as caught:
        _call(lambda _r: httpx.Response(503, json={}))
    assert caught.value.code == "acquire.router_unavailable"


def test_a_501_is_not_classified_as_transient() -> None:
    with pytest.raises(RouterError) as caught:
        _call(lambda _r: httpx.Response(501, json={}))
    assert caught.value.code == "acquire.router_http"


def test_a_retry_after_http_date_is_parsed_and_malformed_is_ignored() -> None:
    response = httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"})
    assert router_client.retry_after_seconds(response) == 0
    bad = httpx.Response(429, headers={"Retry-After": "soon please"})
    assert router_client.retry_after_seconds(bad) is None
    negative = httpx.Response(429, headers={"Retry-After": "-5"})
    assert router_client.retry_after_seconds(negative) == 0


def test_transient_status_classification() -> None:
    assert router_client.transient_status(429) == "acquire.router_rate_limited"
    assert router_client.transient_status(502) == "acquire.router_unavailable"
    for permanent in (400, 401, 403, 404, 422, 501):
        assert router_client.transient_status(permanent) is None
