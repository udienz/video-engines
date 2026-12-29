"""The dedicated 3D/visual vision route: storage, safe API, model list and real-image probe."""

# ruff: noqa: S311 -- deterministic seeded RNG is the point in these tests

from __future__ import annotations

import base64
import io
import json
import logging
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from pydantic import BaseModel, SecretStr
from sqlalchemy import text
from test_visual_acquire import HEADERS, Lab
from test_visual_acquire import lab as _lab_fixture

from ve_api import chat_routes, vision_routes
from ve_api.visual_assets import generation, looks
from ve_api.visual_assets.router_client import SAFE_MODEL, ModelReply, RouterError
from ve_orchestrator import credentials
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.vault import Vault
from ve_persistence import audit
from ve_persistence.schema import credential

pytestmark = pytest.mark.integration

lab = _lab_fixture

ROUTE = "/v1/owner/model3d-vision-route"
CREDENTIAL = vision_routes.NAME
VISION_URL = "https://vision.invalid/v1"
VISION_KEY = "sk-dedicated-vision-key-never-leak"
SHARED_URL = "https://chat.invalid/v1"
SHARED_KEY = "sk-shared-chat-key-never-leak"
FALLBACK_URL = "https://fallback.invalid/v1"
FALLBACK_KEY = "sk-fallback-chat-key-never-leak"
ACTOR = audit.Actor("user", "owner-sub")


@pytest.fixture
def vision_lab(lab: Lab) -> Lab:
    lab.client.app.state.vault = Vault(  # type: ignore[attr-defined]
        SecretStr(base64.urlsafe_b64encode(bytes([7]) * 32).decode())
    )
    return lab


def _save(lab: Lab, **body: Any) -> httpx.Response:
    return lab.client.put(ROUTE, json=body, headers=HEADERS)


def _view(lab: Lab) -> dict[str, Any]:
    response = lab.client.get(ROUTE)
    assert response.status_code == 200, response.text
    return response.json()


def _configure_chat(lab: Lab, routes: list[dict[str, str]] | None = None) -> None:
    rows = routes or [
        {"base_url": SHARED_URL, "model": "chat/model", "api_key": SHARED_KEY},
        {"base_url": FALLBACK_URL, "model": "chat/fallback", "api_key": FALLBACK_KEY},
    ]
    response = lab.client.put("/v1/owner/chat-routes", json=rows, headers=HEADERS)
    assert response.status_code == 204, response.text


def _configure_legacy(lab: Lab, base_url: str, model: str, api_key: str) -> None:
    for key, value in (
        ("visual.acquire.router_base_url", base_url),
        ("visual.acquire.router_model", model),
    ):
        response = lab.client.put(
            f"/v1/owner/managed-settings/{key}", json={"value": value}, headers=HEADERS
        )
        assert response.status_code == 204, response.text
    response = lab.client.put(
        "/v1/owner/credentials/visual.acquire_router_api_key",
        json={"value": api_key},
        headers=HEADERS,
    )
    assert response.status_code == 204, response.text


def _set_setting(lab: Lab, key: str, value: str) -> None:
    response = lab.client.put(
        f"/v1/owner/managed-settings/{key}", json={"value": value}, headers=HEADERS
    )
    assert response.status_code == 204, response.text


def _deps(lab: Lab) -> SimpleNamespace:
    return SimpleNamespace(
        engine=lab.engine,
        vault=lab.client.app.state.vault,  # type: ignore[attr-defined]
        settings=lab.settings,
        look_router=None,
        recipe_router=None,
    )


def _stored(lab: Lab) -> dict[str, str]:
    with lab.engine.connect() as conn:
        raw = credentials.read(conn, lab.client.app.state.vault, CREDENTIAL)  # type: ignore[attr-defined]
    assert raw is not None
    return json.loads(raw)


def _snapshot(lab: Lab) -> tuple[Any, ...]:
    with lab.engine.connect() as conn:
        credentials_rows = conn.execute(
            text("SELECT name, ciphertext, updated_at FROM credential ORDER BY name")
        ).all()
        settings = conn.execute(text("SELECT key, value FROM app_setting ORDER BY key")).all()
        events = conn.execute(text("SELECT count(*) FROM audit_event")).scalar_one()
    return tuple(credentials_rows), tuple(settings), events


def _audit_text(lab: Lab) -> str:
    with lab.engine.connect() as conn:
        return "\n".join(conn.execute(text("SELECT after::text FROM audit_event")).scalars().all())


def test_the_vision_route_inherits_and_switches_atomically(vision_lab: Lab) -> None:
    lab = vision_lab
    fresh = _view(lab)
    assert fresh["mode"] == "inherit"
    assert fresh["dedicated"] is None
    assert fresh["effective"] is None
    assert (fresh["status"], fresh["error_code"]) == ("missing", "vision.unconfigured")
    assert fresh["url_limit"] == chat_routes.URL_LIMIT
    assert fresh["model_pattern"] == SAFE_MODEL.pattern
    assert fresh["key_limit"] == vision_routes.KEY_LIMIT == 3724
    deps = _deps(lab)
    with pytest.raises(RouterError) as missing:
        looks.vision_router(deps).validated()
    assert missing.value.code == "acquire.router_unconfigured"

    _configure_legacy(lab, "http://legacy.invalid/v1", "legacy/vision", "sk-legacy")
    legacy_view = _view(lab)
    assert legacy_view["effective"] == {
        "source": "legacy_acquire",
        "base_url": "http://legacy.invalid/v1",
        "model": "legacy/vision",
        "key_present": True,
        "fallback_count": 0,
    }
    assert legacy_view["status"] == "ready" and legacy_view["error_code"] is None
    target = looks.legacy_router(deps)
    assert (target.base_url, target.model, target.api_key, target.fallbacks) == (
        "http://legacy.invalid/v1",
        "legacy/vision",
        "sk-legacy",
        (),
    )

    _configure_chat(lab)
    shared = _view(lab)
    assert shared["effective"] == {
        "source": "chat_primary",
        "base_url": SHARED_URL,
        "model": "chat/model",
        "key_present": True,
        "fallback_count": 1,
    }
    _set_setting(lab, "visual.model3d.judge_model", "judge/override")
    overridden = _view(lab)
    assert overridden["effective"] == {
        "source": "chat_primary",
        "base_url": SHARED_URL,
        "model": "judge/override",
        "key_present": True,
        "fallback_count": 0,
    }
    assert overridden["status"] == "ready"
    legacy_target = looks.legacy_router(deps)
    assert (
        legacy_target.base_url,
        legacy_target.model,
        legacy_target.api_key,
        legacy_target.fallbacks,
    ) == (SHARED_URL, "judge/override", SHARED_KEY, ())
    inherited_vision = looks.vision_router(deps)
    assert inherited_vision == legacy_target
    _set_setting(lab, "visual.model3d.judge_model", "")
    restored = looks.legacy_router(deps)
    assert restored.model == "chat/model"
    assert [fallback.base_url for fallback in restored.fallbacks] == [FALLBACK_URL]

    saved = _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY)
    assert saved.status_code == 204, saved.text
    assert VISION_KEY not in saved.text and VISION_KEY not in json.dumps(_view(lab))
    dedicated = _view(lab)
    assert dedicated["mode"] == "dedicated"
    assert dedicated["dedicated"] == {
        "base_url": VISION_URL,
        "model": "vision/model",
        "key_present": True,
    }
    assert dedicated["effective"] == {
        "source": "dedicated",
        "base_url": VISION_URL,
        "model": "vision/model",
        "key_present": True,
        "fallback_count": 0,
    }
    assert dedicated["status"] == "ready" and dedicated["error_code"] is None
    dedicated_target = looks.vision_router(deps)
    assert (
        dedicated_target.base_url,
        dedicated_target.model,
        dedicated_target.api_key,
        dedicated_target.fallbacks,
    ) == (VISION_URL, "vision/model", VISION_KEY, ())
    # Recipe authoring keeps the shared target while dedicated vision is active.
    still_legacy = looks.legacy_router(deps)
    assert (still_legacy.base_url, still_legacy.model, still_legacy.api_key) == (
        SHARED_URL,
        "chat/model",
        SHARED_KEY,
    )

    cleared = lab.client.delete(ROUTE, headers=HEADERS)
    assert cleared.status_code == 204, cleared.text
    assert _view(lab)["mode"] == "inherit"
    assert looks.vision_router(deps).base_url == SHARED_URL
    # DELETE is idempotent and leaves shared routes, legacy settings and other keys untouched.
    assert lab.client.delete(ROUTE, headers=HEADERS).status_code == 204
    assert lab.client.get("/v1/owner/chat-routes").json()["routes"][0]["base_url"] == SHARED_URL
    with lab.engine.connect() as conn:
        assert credentials.present(conn).get("visual.acquire_router_api_key")
        assert credentials.present(conn).get(chat_routes.NAME)
        assert app_setting_value(conn, "visual.model3d.judge_model") is None

    # With dedicated saved, a corrupt shared credential does not stop dedicated vision.
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )
    with lab.engine.begin() as conn:
        good = bytes(
            conn.execute(
                text("SELECT ciphertext FROM credential WHERE name = :n"),
                {"n": chat_routes.NAME},
            ).scalar_one()
        )
        conn.execute(
            text("UPDATE credential SET ciphertext = :bad WHERE name = :n"),
            {"bad": bytes([good[0] ^ 0xFF]) + good[1:], "n": chat_routes.NAME},
        )
    assert _view(lab)["status"] == "ready"
    assert looks.vision_router(deps).base_url == VISION_URL
    assert lab.client.delete(ROUTE, headers=HEADERS).status_code == 204
    unreadable = _view(lab)
    assert unreadable["mode"] == "inherit"
    assert unreadable["status"] == "credential_unreadable"
    assert unreadable["error_code"] == "vision.key_unreadable"
    assert unreadable["effective"] is None
    with lab.engine.begin() as conn:
        conn.execute(
            text("UPDATE credential SET ciphertext = :good WHERE name = :n"),
            {"good": good, "n": chat_routes.NAME},
        )
    _configure_chat(lab)
    assert _view(lab)["effective"]["source"] == "chat_primary"


def app_setting_value(conn: Any, key: str) -> Any:
    return conn.execute(
        text("SELECT value FROM app_setting WHERE key = :k"), {"k": key}
    ).scalar_one_or_none()


def test_save_is_write_only_and_reuses_the_key_only_for_the_same_address(
    vision_lab: Lab,
) -> None:
    lab = vision_lab
    _configure_chat(lab)
    assert (
        _save(lab, base_url=VISION_URL, model="vision/one", api_key=VISION_KEY).status_code == 204
    )
    assert _stored(lab) == {
        "version": 1,
        "base_url": VISION_URL,
        "model": "vision/one",
        "api_key": VISION_KEY,
    }
    assert VISION_KEY not in json.dumps(_view(lab))
    assert VISION_KEY not in _audit_text(lab)
    assert SHARED_KEY not in json.dumps(_view(lab))

    # A normalized trailing slash is the same address: the model changes and the key is kept.
    same = _save(lab, base_url=VISION_URL + "/", model="vision/two")
    assert same.status_code == 204, same.text
    stored = _stored(lab)
    assert stored["base_url"] == VISION_URL and stored["model"] == "vision/two"
    assert stored["api_key"] == VISION_KEY
    assert _view(lab)["dedicated"]["base_url"] == VISION_URL

    rotated = _save(lab, base_url=VISION_URL, model="vision/two", api_key="sk-rotated")
    assert rotated.status_code == 204, rotated.text
    assert _stored(lab)["api_key"] == "sk-rotated"

    before = _stored(lab)
    for other in (
        "https://other.invalid/v1",
        "https://vision.invalid/other/v1",
        "http://vision.invalid/v1",
        "https://vision.invalid:444/v1",
    ):
        changed = _save(lab, base_url=other, model="vision/two")
        assert changed.status_code == 422, (other, changed.text)
        assert changed.json()["error"]["code"] == "vision.key_missing", changed.json()
        assert _stored(lab) == before
    # A shared chat key at the same address is never borrowed to the dedicated route.
    assert (
        _save(lab, base_url=SHARED_URL, model="chat/model").json()["error"]["code"]
        == "vision.key_missing"
    )

    for blank in ("", "   "):
        refused = _save(lab, base_url=VISION_URL, model="vision/two", api_key=blank)
        assert refused.status_code == 422
        assert _stored(lab) == before
    secret_in_bad_model = "sk-secret-in-bad-model"
    for body in (
        {"base_url": VISION_URL, "model": "bad model", "api_key": secret_in_bad_model},
        {"base_url": VISION_URL, "model": "a" * 101, "api_key": secret_in_bad_model},
        {"base_url": VISION_URL, "model": "", "api_key": secret_in_bad_model},
        {"base_url": VISION_URL, "model": "vision/two", "api_key": "x" * (3724 + 1)},
        {
            "base_url": "https://user@vision.invalid/v1",
            "model": "vision/two",
            "api_key": secret_in_bad_model,
        },
        {
            "base_url": "https://vision.invalid/v1?key=1",
            "model": "vision/two",
            "api_key": secret_in_bad_model,
        },
        {
            "base_url": "ftp://vision.invalid/v1",
            "model": "vision/two",
            "api_key": secret_in_bad_model,
        },
        {
            "base_url": "https://vision.invalid/not-v1",
            "model": "vision/two",
            "api_key": secret_in_bad_model,
        },
        {
            "base_url": VISION_URL,
            "model": "vision/two",
            "api_key": secret_in_bad_model,
            "extra": "no",
        },
    ):
        refused = _save(lab, **body)
        assert refused.status_code == 422, body
        assert secret_in_bad_model not in refused.text
        assert _stored(lab) == before

    # The exact accepted key boundary is stored; one more character is refused.
    boundary = "k" * vision_routes.KEY_LIMIT
    assert (
        _save(
            lab, base_url="https://other.invalid/v1", model="vision/three", api_key=boundary
        ).status_code
        == 204
    )
    assert _stored(lab)["api_key"] == boundary
    assert (
        _save(
            lab, base_url="https://other.invalid/v1", model="vision/three", api_key=boundary + "k"
        ).status_code
        == 422
    )
    assert _stored(lab)["api_key"] == boundary


def test_unreadable_or_malformed_dedicated_configuration_fails_closed(
    vision_lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = vision_lab
    _configure_chat(lab)
    deps = _deps(lab)
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )
    old = _stored(lab)

    lab.client.app.state.vault = None  # type: ignore[attr-defined]
    deps.vault = None
    broken = _view(lab)
    assert broken["mode"] == "dedicated"
    assert broken["dedicated"] is None and broken["effective"] is None
    assert (broken["status"], broken["error_code"]) == (
        "credential_unreadable",
        "vision.key_unreadable",
    )
    with pytest.raises(RouterError) as unreadable:
        looks.vision_router(deps)
    assert unreadable.value.code == "vision.key_unreadable"
    assert _save(lab, base_url=VISION_URL, model="new", api_key="sk-new").status_code == 503
    deps.vault = Vault(  # type: ignore[attr-defined]
        SecretStr(base64.urlsafe_b64encode(bytes([7]) * 32).decode())
    )
    lab.client.app.state.vault = deps.vault  # type: ignore[attr-defined]
    assert _stored(lab) == old
    assert _view(lab)["status"] == "ready"

    bad_payloads = [
        "not json",
        json.dumps([]),
        json.dumps({"version": 2, "base_url": VISION_URL, "model": "m", "api_key": "k"}),
        json.dumps({"version": 1, "base_url": VISION_URL, "model": "m"}),
        json.dumps({"version": 1, "base_url": VISION_URL, "model": "m", "api_key": "k", "x": 1}),
        json.dumps({"version": 1, "base_url": VISION_URL, "model": "m", "api_key": ""}),
        json.dumps({"version": 1, "base_url": VISION_URL, "model": "bad model", "api_key": "k"}),
        json.dumps({"version": 1, "base_url": "http://x/not-v1", "model": "m", "api_key": "k"}),
    ]
    with lab.engine.begin() as conn:
        credentials.clear(conn, CREDENTIAL, actor=ACTOR)
    for payload in bad_payloads:
        with lab.engine.begin() as conn:
            credentials.store(conn, lab.client.app.state.vault, CREDENTIAL, payload, actor=ACTOR)  # type: ignore[attr-defined]
        view = _view(lab)
        assert view["mode"] == "dedicated"
        assert view["dedicated"] is None and view["effective"] is None
        assert (view["status"], view["error_code"]) == ("invalid", "vision.unconfigured")
        with pytest.raises(RouterError) as invalid:
            looks.vision_router(deps)
        assert invalid.value.code == "vision.unconfigured"
        # The shared route is still reachable by the recipe/legacy resolver, but never as a fallback.
        assert looks.legacy_router(deps).base_url == SHARED_URL


def test_dedicated_credential_has_no_generic_api_bypass(vision_lab: Lab) -> None:
    lab = vision_lab
    listed = lab.client.get("/v1/owner/credentials")
    assert listed.status_code == 200
    assert all(row["name"] != CREDENTIAL for row in listed.json())
    for method, path, body in (
        ("put", f"/v1/owner/credentials/{CREDENTIAL}", {"value": VISION_KEY}),
        ("delete", f"/v1/owner/credentials/{CREDENTIAL}", None),
        ("post", f"/v1/owner/credentials/{CREDENTIAL}/confirm", None),
    ):
        response = getattr(lab.client, method)(
            path, **({"json": body} if body else {}), headers=HEADERS
        )
        assert response.status_code == 404, (method, response.text)
        assert VISION_KEY not in response.text
    unknown_setting = lab.client.put(
        f"/v1/owner/managed-settings/{CREDENTIAL}", json={"value": "x"}, headers=HEADERS
    )
    assert unknown_setting.status_code == 422
    with lab.engine.connect() as conn:
        assert CREDENTIAL not in credentials.present(conn)
    assert _view(lab)["mode"] == "inherit"


def test_roles_and_csrf_protect_every_vision_endpoint(vision_lab: Lab) -> None:
    lab = vision_lab
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200)

    lab.client.app.state.vision_probe_transport = httpx.MockTransport(handler)  # type: ignore[attr-defined]
    requests = (
        ("get", ROUTE, None),
        ("put", ROUTE, {"base_url": VISION_URL, "model": "m", "api_key": "k"}),
        ("delete", ROUTE, None),
        ("post", ROUTE + "/models", {"base_url": VISION_URL}),
        ("post", ROUTE + "/test", None),
    )
    saved_cookies = dict(lab.client.cookies)
    lab.client.cookies.clear()
    for method, path, body in requests:
        response = getattr(lab.client, method)(
            path, **({"json": body} if body is not None else {}), headers=HEADERS
        )
        assert response.status_code in (401, 403), (method, path, response.status_code)
    for name, value in saved_cookies.items():
        lab.client.cookies.set(name, value, domain="lan.internal", path="/")
    for method, path, body in requests[1:]:
        response = getattr(lab.client, method)(path, **({"json": body} if body is not None else {}))
        assert response.status_code in (401, 403), (method, path, response.status_code)
    assert calls == 0

    for role in ("operator", "viewer"):
        with lab.engine.begin() as conn:
            conn.execute(text("UPDATE app_user SET role = :r"), {"r": role})
        for method, path, body in requests:
            response = getattr(lab.client, method)(
                path, **({"json": body} if body is not None else {}), headers=HEADERS
            )
            assert response.status_code == 403, (role, method, path, response.status_code)
            assert response.json()["error"]["code"] == "auth.forbidden"
        assert calls == 0
    with lab.engine.begin() as conn:
        conn.execute(text("UPDATE app_user SET role = 'owner'"))
    assert _view(lab)["mode"] == "dedicated"


def _install_models(lab: Lab, handler: Any) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    lab.client.app.state.http_factory = lambda: httpx.Client(  # type: ignore[attr-defined]
        transport=httpx.MockTransport(wrapped)
    )
    return seen


def test_model_listing_uses_saved_or_draft_without_borrowing_other_keys(vision_lab: Lab) -> None:
    lab = vision_lab
    _configure_chat(lab)
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )

    def listed(request: httpx.Request) -> httpx.Response:
        secret = request.headers["authorization"].removeprefix("Bearer ")
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "vision/zeta"},
                    {"id": "vision/alpha"},
                    {"id": "vision/alpha"},
                    {"id": "bad id"},
                    {"id": 7},
                    {"id": f"vision/{secret}"},
                    {"id": "combo/one", "owned_by": "combo"},
                ]
            },
        )

    seen = _install_models(lab, listed)
    saved = lab.client.post(ROUTE + "/models", headers=HEADERS)
    assert saved.status_code == 200
    assert saved.json() == {
        "outcome": "ok",
        "error_code": None,
        "models": ["combo/one", "vision/alpha", "vision/zeta"],
    }
    assert VISION_KEY not in saved.text
    assert str(seen[-1].url) == VISION_URL + "/models"
    assert seen[-1].headers["authorization"] == f"Bearer {VISION_KEY}"
    assert seen[-1].method == "GET"

    snapshot = _snapshot(lab)
    draft = lab.client.post(
        ROUTE + "/models",
        json={"base_url": "https://draft.invalid/v1", "api_key": "sk-draft"},
        headers=HEADERS,
    )
    assert draft.json()["outcome"] == "ok" and "sk-draft" not in draft.text
    assert str(seen[-1].url) == "https://draft.invalid/v1/models"
    assert seen[-1].headers["authorization"] == "Bearer sk-draft"
    assert _snapshot(lab) == snapshot

    # Reusing the saved dedicated key is allowed only for the same canonical address.
    same = lab.client.post(ROUTE + "/models", json={"base_url": VISION_URL + "/"}, headers=HEADERS)
    assert same.json()["outcome"] == "ok"
    assert seen[-1].headers["authorization"] == f"Bearer {VISION_KEY}"
    before_calls = len(seen)
    for address in ("https://other.invalid/v1", SHARED_URL):
        refused = lab.client.post(ROUTE + "/models", json={"base_url": address}, headers=HEADERS)
        assert refused.json() == {
            "outcome": "failed",
            "error_code": "vision.key_missing",
            "models": [],
        }
        assert len(seen) == before_calls
    missing = lab.client.post(ROUTE + "/models", headers=HEADERS, json={})
    assert missing.status_code == 422
    with_model = lab.client.post(
        ROUTE + "/models",
        json={"base_url": VISION_URL, "model": "vision/model"},
        headers=HEADERS,
    )
    assert with_model.status_code == 422
    assert _snapshot(lab) == snapshot

    # With no dedicated route, a saved listing uses the inherited primary and its key.
    assert lab.client.delete(ROUTE, headers=HEADERS).status_code == 204
    inherited = lab.client.post(ROUTE + "/models", headers=HEADERS)
    assert inherited.json()["outcome"] == "ok"
    assert str(seen[-1].url) == SHARED_URL + "/models"
    assert seen[-1].headers["authorization"] == f"Bearer {SHARED_KEY}"

    for answer, code in (
        (httpx.Response(401, text=f"provider says {SHARED_KEY}"), "vision.key_rejected"),
        (httpx.Response(403, text="no"), "vision.key_rejected"),
        (httpx.Response(404, text="missing"), "vision.http_error"),
        (httpx.Response(500, text="provider body"), "vision.http_error"),
        (httpx.Response(200, text="not json"), "vision.invalid_response"),
        (httpx.Response(200, json={"data": "nope"}), "vision.invalid_response"),
    ):
        calls = _install_models(lab, lambda _request, answer=answer: answer)
        failed = lab.client.post(ROUTE + "/models", headers=HEADERS)
        assert failed.json() == {"outcome": "failed", "error_code": code, "models": []}
        assert SHARED_KEY not in failed.text and "provider" not in failed.text
        assert len(calls) == 1


def _probe_handler(
    seed: int, *, mode: list[str], status: list[int]
) -> tuple[Any, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    expected = vision_routes.build_probe(random.Random(seed)).expected

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status[0] != 200:
            return httpx.Response(status[0], text=f"provider body {VISION_KEY}")
        if mode[0] == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if mode[0] == "unreachable":
            raise httpx.ConnectError("down", request=request)
        if mode[0] == "wrong":
            pairs = list(reversed(expected))
            content = json.dumps({"shapes": [{"shape": s, "color": c} for s, c in pairs]})
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
        if mode[0] == "bad_schema":
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps({"shapes": []})}}]}
            )
        if mode[0] == "too_large":
            return httpx.Response(200, content=b"x" * (256 * 1024 + 1))
        content = json.dumps({"shapes": [{"shape": s, "color": c} for s, c in expected]})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return handler, seen


def test_the_probe_is_one_shot_and_never_marks_a_failure_verified(vision_lab: Lab) -> None:
    lab = vision_lab
    _configure_chat(lab)
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )
    mode, status = ["ok"], [200]
    handler, seen = _probe_handler(17, mode=mode, status=status)
    lab.client.app.state.vision_probe_rng = random.Random(17)  # type: ignore[attr-defined]
    lab.client.app.state.vision_probe_transport = httpx.MockTransport(handler)  # type: ignore[attr-defined]

    # Reading the settings, saving, and listing models never runs the paid probe.
    assert _view(lab)["status"] == "ready"
    assert lab.client.delete(ROUTE, headers=HEADERS).status_code == 204
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )
    _install_models(lab, lambda _r: httpx.Response(200, json={"data": [{"id": "vision/model"}]}))
    assert lab.client.post(ROUTE + "/models", headers=HEADERS).json()["outcome"] == "ok"
    assert seen == []

    snapshot = _snapshot(lab)
    passed = lab.client.post(ROUTE + "/test", headers=HEADERS)
    assert passed.status_code == 200
    result = passed.json()
    assert result["outcome"] == "ok" and result["error_code"] is None
    assert result["model"] == "vision/model" and result["source"] == "dedicated"
    assert result["vision_verified"] is True and result["latency_ms"] >= 0
    assert len(seen) == 1
    assert str(seen[0].url) == VISION_URL + "/chat/completions"
    assert seen[0].headers["authorization"] == f"Bearer {VISION_KEY}"
    assert VISION_KEY not in passed.text
    assert _snapshot(lab) == snapshot

    # A saved key can be tested against the same address as a draft without saving it.
    draft = lab.client.post(
        ROUTE + "/test",
        json={"base_url": VISION_URL, "model": "vision/other"},
        headers=HEADERS,
    )
    # New random probe for each call; a second probe needs the next generated image, not the first.
    assert draft.status_code == 200
    assert len(seen) == 2

    mode[0], status[0] = "ok", 200
    lab.client.app.state.vision_probe_rng = random.Random(17)  # type: ignore[attr-defined]
    seen.clear()
    mode[0] = "wrong"
    wrong = lab.client.post(ROUTE + "/test", headers=HEADERS).json()
    assert wrong["outcome"] == "failed" and wrong["error_code"] == "vision.image_check_failed"
    assert wrong["vision_verified"] is False and len(seen) == 1

    failures = [
        ("bad_schema", 200, "vision.invalid_response"),
        ("too_large", 200, "vision.output_too_large"),
        ("timeout", 200, "vision.timeout"),
        ("unreachable", 200, "vision.unreachable"),
        ("ok", 400, "vision.http_error"),
        ("ok", 401, "vision.key_rejected"),
        ("ok", 403, "vision.key_rejected"),
        ("ok", 404, "vision.model_unavailable"),
        ("ok", 429, "vision.rate_limited"),
        ("ok", 500, "vision.http_error"),
        ("ok", 503, "vision.http_error"),
    ]
    for mode[0], status[0], expected_code in failures:
        lab.client.app.state.vision_probe_rng = random.Random(17)  # type: ignore[attr-defined]
        seen.clear()
        reply = lab.client.post(ROUTE + "/test", headers=HEADERS)
        body = reply.json()
        assert body["outcome"] == "failed" and body["vision_verified"] is False
        assert body["error_code"] == expected_code, (mode[0], status[0], body)
        assert len(seen) == 1, (mode[0], status[0])  # one attempt, never a fallback or retry
        assert VISION_KEY not in reply.text and "provider body" not in reply.text
        assert (
            body["model"] == result["model"] and result["source"] == body["source"] == "dedicated"
        )


def test_probe_draft_leaves_configuration_unchanged_and_checks_inherited_primary(
    vision_lab: Lab,
) -> None:
    lab = vision_lab
    _configure_chat(lab)
    _set_setting(lab, "visual.model3d.judge_model", "judge/override")
    mode, status = ["ok"], [200]
    handler, seen = _probe_handler(23, mode=mode, status=status)
    lab.client.app.state.vision_probe_rng = random.Random(23)  # type: ignore[attr-defined]
    lab.client.app.state.vision_probe_transport = httpx.MockTransport(handler)  # type: ignore[attr-defined]

    snapshot = _snapshot(lab)
    inherited = lab.client.post(ROUTE + "/test", headers=HEADERS).json()
    assert inherited["outcome"] == "ok" and inherited["vision_verified"] is True
    assert inherited["source"] == "chat_primary"
    assert inherited["model"] == "judge/override"
    assert len(seen) == 1
    # The inherited chain has a fallback, but the probe tests only the displayed primary.
    assert str(seen[0].url) == SHARED_URL + "/chat/completions"
    assert seen[0].headers["authorization"] == f"Bearer {SHARED_KEY}"
    assert json.loads(seen[0].content)["model"] == "judge/override"
    assert _snapshot(lab) == snapshot

    status[0] = 503
    seen.clear()
    lab.client.app.state.vision_probe_rng = random.Random(23)  # type: ignore[attr-defined]
    failed = lab.client.post(ROUTE + "/test", headers=HEADERS).json()
    assert failed["outcome"] == "failed" and failed["error_code"] == "vision.http_error"
    assert len(seen) == 1  # no fallback endpoint was tried
    status[0] = 200

    draft_body = {
        "base_url": "https://draft-vision.invalid/v1",
        "model": "draft/vision",
        "api_key": "sk-draft-only",
    }
    seen.clear()
    lab.client.app.state.vision_probe_rng = random.Random(23)  # type: ignore[attr-defined]
    drafted = lab.client.post(ROUTE + "/test", json=draft_body, headers=HEADERS).json()
    assert drafted["outcome"] == "ok" and drafted["source"] == "dedicated"
    assert seen[-1].headers["authorization"] == "Bearer sk-draft-only"
    assert str(seen[-1].url) == "https://draft-vision.invalid/v1/chat/completions"
    assert _snapshot(lab) == snapshot  # an unsaved test writes nothing

    # A draft address different from the inherited route cannot borrow the shared key.
    before = len(seen)
    refused = lab.client.post(
        ROUTE + "/test",
        json={"base_url": SHARED_URL, "model": "chat/model"},
        headers=HEADERS,
    ).json()
    assert refused["outcome"] == "failed" and refused["error_code"] == "vision.key_missing"
    assert refused["vision_verified"] is False and len(seen) == before
    assert _snapshot(lab) == snapshot


def test_vision_key_never_reaches_logs_or_audit(
    vision_lab: Lab, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    lab = vision_lab
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )
    assert lab.client.delete(ROUTE, headers=HEADERS).status_code == 204
    assert VISION_KEY not in _audit_text(lab)
    assert not any(VISION_KEY in record.getMessage() for record in caplog.records)
    with lab.engine.connect() as conn:
        assert CREDENTIAL not in credentials.present(conn) or VISION_KEY.encode() not in b"".join(
            bytes(row.ciphertext) for row in conn.execute(select_credential()).all()
        )


def select_credential() -> Any:
    return credential.select()


def test_vision_ask_routes_pictures_to_dedicated_and_text_to_legacy(
    vision_lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = vision_lab
    _configure_chat(lab)
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )
    deps = _deps(lab)
    calls: list[dict[str, Any]] = []
    from ve_api.visual_assets.demand_search import Names

    def capture(target: Any, **kwargs: Any) -> Any:
        calls.append(
            {
                "base_url": target.base_url,
                "model": target.model,
                "api_key": target.api_key,
                "fallbacks": target.fallbacks,
                "images": kwargs.get("images"),
                "step": kwargs["step"],
            }
        )
        schema = kwargs["schema"]
        if schema is Names:
            data: dict[str, Any] = {"names": ["clock"], "single_object": True, "form": "object"}
        elif schema is looks.Motion:
            data = {"moves": True, "correct": True, "together": True, "problems": []}
        elif schema is looks.DetailLook:
            data = {
                "object_matches": True,
                "whole": True,
                "textured": True,
                "detail": "detailed",
                "problems": [],
                "missing": [],
            }
        else:
            data = {
                "object_matches": True,
                "whole": True,
                "textured": True,
                "detail": "detailed",
                "problems": [],
            }
        return ModelReply(
            data=data,
            usage={"reported": False},
            model=target.model,
            attempts=1,
            wall_seconds=0.0,
        )

    monkeypatch.setattr("ve_api.visual_assets.router_client.complete_json", capture)
    out = io.BytesIO()
    Image.new("RGB", (16, 16), (200, 80, 20)).save(out, format="PNG")
    picture = out.getvalue()
    for step, schema in (
        ("look_at_model", looks.Look),
        ("look_at_model", looks.DetailLook),
        ("look_at_recipe", looks.Look),
        ("look_at_motion", looks.Motion),
    ):
        looks.ask(deps, step, "check", {"wanted_object": "x"}, schema, picture)
        assert calls[-1]["step"] == step
        assert calls[-1]["base_url"] == VISION_URL and calls[-1]["api_key"] == VISION_KEY
        assert calls[-1]["model"] == "vision/model"
        assert calls[-1]["fallbacks"] == ()
        assert calls[-1]["images"] and calls[-1]["images"][0][:2] == b"\xff\xd8"
    looks.ask(deps, "name_object", "name", {"scene": "x"}, Names)
    assert calls[-1]["base_url"] == SHARED_URL and calls[-1]["api_key"] == SHARED_KEY
    assert calls[-1]["images"] == ()
    assert [f.base_url for f in calls[-1]["fallbacks"]] == [FALLBACK_URL]


def test_a_failing_dedicated_route_never_falls_back_to_shared(
    vision_lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = vision_lab
    _configure_chat(lab)
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )
    deps = _deps(lab)
    calls: list[Any] = []

    def failing(target: Any, **kwargs: Any) -> Any:
        calls.append(target)
        raise RouterError("acquire.router_timeout", "slow")

    monkeypatch.setattr("ve_api.visual_assets.router_client.complete_json", failing)
    out = io.BytesIO()
    Image.new("RGB", (16, 16), (200, 80, 20)).save(out, format="PNG")
    picture = out.getvalue()
    with pytest.raises(RouterError) as failed:
        looks.ask(deps, "look_at_model", "check", {"wanted_object": "x"}, looks.Look, picture)
    assert failed.value.code == "acquire.router_timeout"
    assert [target.base_url for target in calls] == [VISION_URL]
    assert calls[0].fallbacks == () and calls[0].api_key == VISION_KEY

    # An unreadable dedicated credential fails closed before any request is sent.
    lab.client.app.state.vault = None  # type: ignore[attr-defined]
    deps.vault = None
    calls.clear()
    with pytest.raises(RouterError) as unreadable:
        looks.ask(deps, "look_at_model", "check", {"wanted_object": "x"}, looks.Look, picture)
    assert unreadable.value.code == "vision.key_unreadable"
    assert calls == []


def test_recipe_authoring_uses_the_legacy_route_and_sends_no_image(
    vision_lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = vision_lab
    _configure_chat(lab)
    _set_setting(lab, "visual.model3d.judge_model", "judge/author")
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )
    deps = _deps(lab)
    calls: list[dict[str, Any]] = []

    class Recipe(BaseModel):
        suitable: bool
        recipe: str
        motion: str = ""
        moments: list[dict[str, Any]] = []

    def capture(target: Any, **kwargs: Any) -> Any:
        calls.append(
            {
                "base_url": target.base_url,
                "model": target.model,
                "api_key": target.api_key,
                "fallbacks": target.fallbacks,
                "step": kwargs["step"],
                "images": kwargs.get("images", ()),
            }
        )
        return ModelReply(
            data={"suitable": True, "recipe": "box 1 1 1", "motion": "", "moments": []},
            usage={"reported": True, "prompt_tokens": 5, "total_tokens": 5},
            model="gpt-5.6-luna",
            attempts=1,
            wall_seconds=0.1,
        )

    monkeypatch.setattr("ve_api.visual_assets.router_client.complete_json", capture)
    monkeypatch.setattr(generation, "_narration", lambda _conn, _id: "narration")
    monkeypatch.setattr(generation, "_beats", lambda _conn, _row: [])
    monkeypatch.setattr(
        generation, "_brief", lambda _row, _engine, _n, _b: ("rules", Recipe, {"need": "x"})
    )
    row = SimpleNamespace(id=uuid4(), search={}, concept="x", actions=[])
    claim = SimpleNamespace(id=uuid4(), generation=1)
    checkpoint = {"history": []}
    step = generation._author(deps, claim, row, checkpoint, "sculta")
    assert step.again is True and step.code is None
    assert checkpoint["recipe"] == "box 1 1 1"
    assert checkpoint["author"] == {"model": "gpt-5.6-luna"}
    assert checkpoint["usage"] == [{"reported": True, "prompt_tokens": 5, "total_tokens": 5}]
    assert calls == [
        {
            "base_url": SHARED_URL,
            "model": "judge/author",
            "api_key": SHARED_KEY,
            "fallbacks": (),
            "step": "write_recipe",
            "images": (),
        }
    ]


def test_a_concurrent_address_change_cannot_reuse_the_old_key(vision_lab: Lab) -> None:
    lab = vision_lab
    vault = lab.client.app.state.vault  # type: ignore[attr-defined]
    assert (
        _save(lab, base_url=VISION_URL, model="vision/model", api_key=VISION_KEY).status_code == 204
    )
    new_url = "https://new-vision.invalid/v1"
    outcome: list[BaseException] = []
    entered = threading.Event()

    def racing_save() -> None:
        entered.set()
        try:
            with lab.engine.begin() as conn:
                vision_routes.save(
                    conn,
                    vault,
                    vision_routes.VisionRouteInput(base_url=VISION_URL, model="vision/old"),
                    ACTOR,
                )
        except Exception as exc:
            outcome.append(exc)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with lab.engine.begin() as conn:
            vision_routes.save(
                conn,
                vault,
                vision_routes.VisionRouteInput(
                    base_url=new_url, model="vision/new", api_key=SecretStr("sk-new")
                ),
                ACTOR,
            )
            future = pool.submit(racing_save)
            assert entered.wait(timeout=5)
            time.sleep(0.3)  # the second writer is waiting on the locked row
            assert not future.done()
        future.result(timeout=5)
    assert len(outcome) == 1 and isinstance(outcome[0], UnprocessableError)
    assert outcome[0].code == "vision.key_missing"
    stored = _stored(lab)
    assert stored["base_url"] == new_url and stored["api_key"] == "sk-new"

    # Same for a keyless model edit that started before the address changed.
    other_url = "https://third-vision.invalid/v1"
    outcome.clear()
    entered.clear()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with lab.engine.begin() as conn:
            vision_routes.save(
                conn,
                vault,
                vision_routes.VisionRouteInput(
                    base_url=other_url, model="vision/third", api_key=SecretStr("sk-third")
                ),
                ACTOR,
            )
            future = pool.submit(racing_save)
            assert entered.wait(timeout=5)
            time.sleep(0.3)
            assert not future.done()
        future.result(timeout=5)
    assert len(outcome) == 1 and isinstance(outcome[0], UnprocessableError)
    stored = _stored(lab)
    assert stored["base_url"] == other_url and stored["api_key"] == "sk-third"
