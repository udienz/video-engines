"""Changing the metadata of a published video: the agreed fields only, with a record of each change."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from test_publishing import (
    REMOTE,
    WRITE,
    FakeAdapter,
    FakeStore,
    api,
    handoff,
    run,
    store,
)

from ve_orchestrator import publishing
from ve_orchestrator.publishing import METADATA_FIELDS, Remote

pytestmark = pytest.mark.integration

REMOTE_ID = "abc123"
# What YouTube holds for the video: more than the agreed fields, so a careless update would erase it.
CURRENT: dict[str, Any] = {
    "id": REMOTE_ID,
    "snippet": {
        "title": "Judul lama",
        "description": "Deskripsi lama",
        "tags": ["fraktal"],
        "categoryId": "27",
        "defaultLanguage": "id",
        "defaultAudioLanguage": "id",
        "channelId": "UC-read-only",
        "publishedAt": "2026-12-08T01:00:00Z",
    },
    "status": {
        "privacyStatus": "public",
        "license": "youtube",
        "embeddable": True,
        "publicStatsViewable": True,
        "containsSyntheticMedia": True,
        "selfDeclaredMadeForKids": False,
        "madeForKids": False,
        "uploadStatus": "processed",
    },
}


class Google:
    """A scripted Google: token endpoint, videos.list, and videos.update."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.current = json.loads(json.dumps(CURRENT))
        self.update_error: httpx.Response | None = None
        self.list_error: httpx.Response | None = None

    def factory(self) -> Callable[[], httpx.Client]:
        def make() -> httpx.Client:
            return httpx.Client(transport=httpx.MockTransport(self.handle))

        return make

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if "oauth2.googleapis.com" in str(request.url):
            return httpx.Response(200, json={"access_token": "access-1"})
        if request.method == "GET":
            return self.list_error or httpx.Response(200, json={"items": [self.current]})
        if self.update_error is not None:
            return self.update_error
        sent = json.loads(request.read())
        self.current = {"id": sent["id"], "snippet": sent["snippet"], "status": sent["status"]}
        return httpx.Response(200, json=self.current)

    def calls(self, method: str) -> list[httpx.Request]:
        return [
            r
            for r in self.requests
            if r.method == method and "googleapis.com/youtube/v3/videos" in str(r.url)
        ]


@pytest.fixture
def google(api: TestClient) -> Google:
    fake = Google()
    api.app.state.http_factory = fake.factory()  # type: ignore[attr-defined]
    return fake


@pytest.fixture
def published(api: TestClient, engine: Engine, store: FakeStore) -> Any:
    """A handoff that is uploaded and published, in the workflow of the signed-in owner."""
    production = handoff(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE workflow_definition SET owner_subject = 'owner-sub'")
    run(
        engine,
        FakeAdapter(Remote(REMOTE_ID, f"https://www.youtube.com/watch?v={REMOTE_ID}")),
        store,
    )
    return production


def url(production: Any) -> str:
    return f"/v1/owner/publications/{production.publication_id}/metadata"


def ask(api: TestClient, production: Any, key: str = "key-0001", **changes: Any) -> httpx.Response:
    return api.post(
        url(production),
        json={"idempotency_key": key, "reason": "owner edit", "changes": changes},
        headers=WRITE,
    )


def audit_actions(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT action FROM audit_event WHERE action LIKE 'publication.metadata%' ORDER BY id"
            )
        ).all()
    return [r.action for r in rows]


# --- a change ----------------------------------------------------------------------------------


def test_a_change_sends_the_whole_video_back_with_only_the_agreed_fields_different(
    api: TestClient,
    google: Google,
    published: Any,
    engine: Engine,
) -> None:
    reply = ask(
        api,
        published,
        description="Deskripsi baru",
        tags=["fraktal", "pola"],
        license="creative_commons",
    )
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["state"] == "APPLIED" and body["replayed"] is False
    assert body["before"]["description"] == "Deskripsi lama"
    assert body["after"]["description"] == "Deskripsi baru"
    assert body["after"]["license"] == "creative_commons"
    assert body["changes"] == {
        "description": "Deskripsi baru",
        "tags": ["fraktal", "pola"],
        "license": "creative_commons",
    }
    (listed,) = google.calls("GET")
    assert dict(listed.url.params) == {"part": "snippet,status", "id": REMOTE_ID}
    (update,) = google.calls("PUT")
    sent = json.loads(update.read())
    assert update.headers["authorization"] == "Bearer access-1"
    assert sent["id"] == REMOTE_ID
    # what the owner did not touch goes back as it was, so nothing is erased
    assert sent["snippet"]["title"] == "Judul lama" and sent["snippet"]["categoryId"] == "27"
    assert sent["snippet"]["defaultLanguage"] == "id"
    assert sent["status"]["privacyStatus"] == "public"
    assert (
        sent["status"]["embeddable"] is True and sent["status"]["selfDeclaredMadeForKids"] is False
    )
    # what is read-only is not sent
    assert "channelId" not in sent["snippet"] and "uploadStatus" not in sent["status"]
    assert "madeForKids" not in sent["status"]
    assert sent["snippet"]["description"] == "Deskripsi baru"
    assert sent["snippet"]["tags"] == ["fraktal", "pola"]
    assert sent["status"]["license"] == "creativeCommon"
    assert audit_actions(engine) == [
        "publication.metadata_requested",
        "publication.metadata_updated",
    ]


def test_a_change_leaves_the_upload_the_artifact_and_the_video_alone(
    api: TestClient,
    google: Google,
    published: Any,
    engine: Engine,
) -> None:
    def snapshot() -> list[Any]:
        with engine.connect() as conn:
            return [
                conn.execute(text(sql)).all()
                for sql in (
                    "SELECT state, remote_id, remote_url, attempts, updated_at FROM publication_attempt",
                    "SELECT id, state FROM artifact",
                    "SELECT video_id, finalized_at FROM video",
                    "SELECT count(*) FROM publication",
                )
            ]

    before = snapshot()
    assert ask(api, published, title="Judul baru", category_id="28").status_code == 200
    assert snapshot() == before


def test_every_field_that_may_change_can_change_and_nothing_else_is_accepted(
    api: TestClient,
    google: Google,
    published: Any,
) -> None:
    assert set(METADATA_FIELDS) == {
        "title",
        "description",
        "tags",
        "category_id",
        "license",
        "embeddable",
        "public_stats_viewable",
        "contains_synthetic_media",
    }
    reply = ask(
        api,
        published,
        title="T",
        description="D",
        tags=["a"],
        category_id="28",
        license="standard",
        embeddable=False,
        public_stats_viewable=False,
        contains_synthetic_media=False,
    )
    assert reply.status_code == 200, reply.text
    after = reply.json()["after"]
    assert after == {
        "title": "T",
        "description": "D",
        "tags": ["a"],
        "category_id": "28",
        "license": "standard",
        "embeddable": False,
        "public_stats_viewable": False,
        "contains_synthetic_media": False,
    }
    for refused in ({"privacy_status": "private"}, {"thumbnail": "x"}, {"language": "en"}):
        assert ask(api, published, key="key-other", **refused).status_code == 422


def test_an_empty_or_oversized_change_is_refused_before_anything_is_sent(
    api: TestClient,
    google: Google,
    published: Any,
) -> None:
    assert ask(api, published).status_code == 422
    assert ask(api, published, tags=["x" * 300, "y" * 300]).status_code == 422
    assert ask(api, published, category_id="abc").status_code == 422
    assert google.requests == []


# --- replay and keys ---------------------------------------------------------------------------


def test_the_same_key_with_the_same_change_is_a_replay_that_calls_nobody(
    api: TestClient,
    google: Google,
    published: Any,
    engine: Engine,
) -> None:
    first = ask(api, published, description="Baru").json()
    again = ask(api, published, description="Baru")
    assert again.status_code == 200
    assert again.json()["id"] == first["id"] and again.json()["replayed"] is True
    assert len(google.calls("PUT")) == 1 and len(google.calls("GET")) == 1
    assert audit_actions(engine).count("publication.metadata_updated") == 1


def test_the_same_key_with_another_change_is_refused(
    api: TestClient,
    google: Google,
    published: Any,
) -> None:
    assert ask(api, published, description="Satu").status_code == 200
    other = ask(api, published, description="Dua")
    assert other.status_code == 409
    assert other.json()["error"]["code"] == "publication.metadata_key_reused"
    assert len(google.calls("PUT")) == 1


def test_a_new_key_is_a_new_change(
    api: TestClient,
    google: Google,
    published: Any,
) -> None:
    assert ask(api, published, key="key-0001", description="Satu").status_code == 200
    second = ask(api, published, key="key-0002", description="Dua")
    assert second.status_code == 200 and second.json()["before"]["description"] == "Satu"


# --- failures ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (
            httpx.Response(
                403, json={"error": {"errors": [{"reason": "insufficientPermissions"}]}}
            ),
            "publish.scope_insufficient",
        ),
        (
            httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}}),
            "publish.quota_exceeded",
        ),
        (httpx.Response(401, json={}), "credential.rejected"),
        (httpx.Response(404, json={}), "publish.video_not_found"),
        (httpx.Response(400, json={}), "publish.invalid_request"),
        (httpx.Response(503, json={}), "publish.platform_unavailable"),
    ],
)
def test_a_refusal_is_recorded_with_its_code_and_a_replay_does_not_try_again(
    api: TestClient,
    google: Google,
    published: Any,
    engine: Engine,
    answer: httpx.Response,
    code: str,
) -> None:
    google.update_error = answer
    failed = ask(api, published, description="Baru")
    assert failed.status_code == 200
    assert (failed.json()["state"], failed.json()["error_code"]) == ("FAILED", code)
    assert failed.json()["after"] is None
    assert audit_actions(engine) == [
        "publication.metadata_requested",
        "publication.metadata_failed",
    ]
    google.update_error = None
    replay = ask(api, published, description="Baru")
    assert replay.json()["state"] == "FAILED" and replay.json()["replayed"] is True
    assert len(google.calls("PUT")) == 1
    retried = ask(api, published, key="key-0002", description="Baru")  # a new key tries again
    assert retried.json()["state"] == "APPLIED"


def test_a_video_that_is_gone_from_the_channel_is_a_recorded_failure(
    api: TestClient,
    google: Google,
    published: Any,
) -> None:
    google.current = {}
    google.list_error = httpx.Response(200, json={"items": []})
    failed = ask(api, published, description="Baru")
    assert failed.json()["error_code"] == "publish.video_not_found"
    assert google.calls("PUT") == []


def test_without_the_credential_nothing_is_called(
    api: TestClient,
    google: Google,
    published: Any,
    engine: Engine,
) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM credential WHERE name = 'youtube.client_id'")
    failed = ask(api, published, description="Baru")
    assert failed.json()["error_code"] == "publish.credential_missing"
    assert google.requests == []


# --- who and what ------------------------------------------------------------------------------


def test_only_a_published_video_of_this_owner_can_be_changed(
    api: TestClient,
    google: Google,
    engine: Engine,
    store: FakeStore,
) -> None:
    production = handoff(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE workflow_definition SET owner_subject = 'owner-sub'")
    early = ask(api, production, description="Baru")  # handed off, not uploaded yet
    assert early.status_code == 409 and early.json()["error"]["code"] == "publication.not_published"
    run(engine, FakeAdapter(Remote(REMOTE_ID, "https://www.youtube.com/watch?v=abc123")), store)
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE workflow_definition SET owner_subject = 'someone-else'")
    other = ask(api, production, description="Baru")
    assert other.status_code == 404 and other.json()["error"]["code"] == "publication.not_found"
    unknown = api.post(
        "/v1/owner/publications/00000000-0000-0000-0000-000000000000/metadata",
        json={"idempotency_key": "key-0001", "reason": "x", "changes": {"title": "T"}},
        headers=WRITE,
    )
    assert unknown.status_code == 404
    assert google.requests == []


def test_a_change_needs_the_owner_session_and_the_csrf_token(
    api: TestClient,
    google: Google,
    published: Any,
) -> None:
    body = {"idempotency_key": "key-0001", "reason": "x", "changes": {"title": "T"}}
    assert api.post(url(published), json=body, headers=REMOTE).status_code in (401, 403)
    assert google.requests == []


# --- reading -----------------------------------------------------------------------------------


def test_the_state_shows_what_the_platform_holds_and_every_change_made_here(
    api: TestClient,
    google: Google,
    published: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with monkeypatch.context() as disabled:
        disabled.setenv("VE_PUBLISHING_ENABLED", "false")
        refused = ask(api, published, title="Do not send")
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "publication.disabled"
        state = api.get(url(published), headers=REMOTE).json()
        assert state["current_error"] == "publication.disabled"
        assert state["history"] == []
        assert not google.requests
    empty = api.get(url(published), headers=REMOTE).json()
    assert empty["history"] == [] and empty["current_error"] is None
    assert empty["current"]["title"] == "Judul lama"
    assert empty["remote_url"] == f"https://www.youtube.com/watch?v={REMOTE_ID}"
    ask(api, published, key="key-0001", title="Satu")
    ask(api, published, key="key-0002", title="Dua")
    state = api.get(url(published), headers=REMOTE).json()
    assert state["current"]["title"] == "Dua"
    assert [h["changes"]["title"] for h in state["history"]] == ["Dua", "Satu"]


def test_the_state_still_lists_the_history_when_the_platform_cannot_be_read(
    api: TestClient,
    google: Google,
    published: Any,
) -> None:
    ask(api, published, title="Satu")
    google.list_error = httpx.Response(
        403, json={"error": {"errors": [{"reason": "insufficientPermissions"}]}}
    )
    state = api.get(url(published), headers=REMOTE).json()
    assert state["current"] is None and state["current_error"] == "publish.scope_insufficient"
    assert len(state["history"]) == 1


# --- the record --------------------------------------------------------------------------------


def test_a_finished_update_never_changes_and_none_is_deleted(
    api: TestClient,
    google: Google,
    published: Any,
    engine: Engine,
) -> None:
    ask(api, published, title="Satu")
    for sql in (
        "UPDATE publication_metadata_update SET state = 'FAILED', error_code = 'x', after = NULL",
        "UPDATE publication_metadata_update SET changes = '{}'::jsonb",
        "DELETE FROM publication_metadata_update",
        "TRUNCATE publication_metadata_update",
    ):
        with (
            engine.begin() as conn,
            pytest.raises(DBAPIError, match=r"ve\.metadata_update_immutable"),
        ):
            conn.exec_driver_sql(sql)


def test_the_adapter_sends_back_every_mutable_field_it_read() -> None:
    sent = publishing._merged_resource(REMOTE_ID, CURRENT, {"title": "x" * 150})
    assert len(sent["snippet"]["title"]) == 100
    assert set(sent["snippet"]) == {
        "title",
        "description",
        "tags",
        "categoryId",
        "defaultLanguage",
        "defaultAudioLanguage",
    }
    assert set(sent["status"]) == {
        "privacyStatus",
        "license",
        "embeddable",
        "publicStatsViewable",
        "selfDeclaredMadeForKids",
        "containsSyntheticMedia",
    }
