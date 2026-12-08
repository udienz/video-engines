"""A footage worker through the Worker Gateway, against a real PostgreSQL and a store on disk.

The control plane searches (providers replaced by a fake transport); the worker only downloads
and sends files. These tests prove the flow, the fencing of a worker that lost its claim, that the
Gateway checks the bytes itself and takes provenance from the saved hit, and that no provider key
reaches the worker. They do not prove a Dell worker or a real provider: the worker code and the
live calls are separate steps (docs/decisions/mvp-footage-worker-on-dell.md).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from test_footage import NOW, PEXELS_KEY, PIXABAY_KEY, VAULT, Service, mp4, png
from test_intake import Api, make_client

from ve_artifacts import FilesystemStore
from ve_orchestrator import footage
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.execution.transitions import utcnow
from ve_shared.config import load_settings
from ve_worker_gateway import enroll
from ve_worker_gateway.app import create_app
from ve_worker_gateway.config import WorkerGatewaySettings

pytestmark = pytest.mark.integration

CAPABLE = [{"capability": "media.footage", "status": "validated"}]


class World:
    def __init__(self, service: Service, gateway: TestClient, engine: Engine) -> None:
        self.service, self.gateway, self.engine = service, gateway, engine

    def search(self, now: Any = NOW) -> int:
        return footage.run_pass(
            self.engine,
            VAULT,
            self.service.providers,
            self.service.store,
            StorageSettings(dir=self.service.store.root),
            now=now,
            remote=True,
        )

    def worker(self, name: str = "footage-1", capabilities: Any = CAPABLE) -> dict[str, str]:
        with self.engine.begin() as conn:
            _, token = enroll.enroll_worker(conn, "dell-node", name)
        headers = {"Authorization": f"Bearer {token}"}
        body = {"max_concurrency": 1, "capabilities": capabilities}
        assert self.gateway.post("/v1/workers/register", json=body, headers=headers).is_success
        return headers

    def claim(self, headers: dict[str, str]) -> Any:
        return self.gateway.get("/v1/footage/next", params={"wait": 0}, headers=headers)

    def put(
        self, headers: dict[str, str], claim: dict[str, Any], item: str, hit: int, data: bytes
    ) -> Any:
        return self.gateway.put(
            f"/v1/footage/{claim['request_id']}/files/{item}/{hit}",
            content=data,
            headers={**headers, "X-VE-Generation": str(claim["generation"])},
        )

    def call(self, headers: dict[str, str], claim: dict[str, Any], path: str, **kw: Any) -> Any:
        return self.gateway.post(
            f"/v1/footage/{claim['request_id']}/{path}",
            headers={**headers, "X-VE-Generation": str(kw.pop("generation", claim["generation"]))},
            **kw,
        )

    def answer(self, request_id: str) -> Any:
        return self.service.get(request_id).json()


@pytest.fixture
def world(
    fresh_database_url: str, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[World]:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    monkeypatch.setenv("VE_STORAGE_DIR", str(store.root))
    with (
        make_client(fresh_database_url, store.root) as intake,
        TestClient(create_app(load_settings(WorkerGatewaySettings))) as gateway,
    ):
        service = Service(Api(intake, engine, store), store)
        service.set_keys(pixabay=True, pexels=True)
        yield World(service, gateway, engine)


def test_a_searched_request_is_downloaded_by_a_worker_and_closed(world: World) -> None:
    request_id = world.service.post(world.service.body()).json()["request_id"]
    assert world.search() == 1
    assert world.answer(request_id)["status"] == "running"  # searched reads as running
    headers = world.worker()
    claimed = world.claim(headers)
    assert claimed.status_code == 200
    claim = claimed.json()
    assert claim["generation"] == 1
    (item,) = claim["items"]
    assert (item["id"], item["max_bytes"]) == ("shot-7", 8 * 1024 * 1024)
    assert claim["download_hosts"]["pixabay"] == ["cdn.pixabay.com", "pixabay.com"]
    # No provider key, and no URL that carries one, reaches the worker.
    assert PIXABAY_KEY not in claimed.text and PEXELS_KEY not in claimed.text
    providers = [h["provider"] for h in item["hits"]]
    assert providers[:3] == ["pixabay", "pexels", "pixabay"]
    assert len(providers) == footage.SEARCH_HITS_PER_ITEM  # the pool keeps reserve hits
    for index in range(3):
        sent = world.put(headers, claim, "shot-7", index, png(index + 3, 3))
        assert sent.status_code == 200, sent.text
        assert sent.json()["rank"] == index + 1
    assert world.call(headers, claim, "items/shot-7", json={}).status_code == 204
    closed = world.call(headers, claim, "complete")
    assert closed.json() == {"state": "done"}
    answer = world.answer(request_id)
    assert answer["status"] == "done"
    candidates = answer["items"][0]["candidates"]
    # Provenance comes from the saved hit, not from anything the worker said.
    assert [(c["provider"], c["author"]) for c in candidates] == [
        ("pixabay", "User1"),
        ("pexels", "Photographer3"),
        ("pixabay", "User2"),
    ]
    served = world.service.api.client.get(
        f"/v1/footage/candidates/{candidates[0]['sha256']}", headers=world.service.api.headers
    )
    assert served.status_code == 200 and served.headers["content-type"] == "image/png"
    assert world.claim(headers).status_code == 204  # nothing is left to take


def test_a_worker_without_the_validated_capability_cannot_claim(world: World) -> None:
    world.service.post(world.service.body())
    world.search()
    advertised = [{"capability": "media.footage", "status": "advertised"}]
    refused = world.claim(world.worker(capabilities=advertised))
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "footage.not_capable"


def test_a_worker_that_lost_its_claim_changes_nothing(world: World) -> None:
    request_id = world.service.post(world.service.body()).json()["request_id"]
    world.search(utcnow())  # the claim is stamped with the real clock
    slow = world.worker("slow")
    first = world.claim(slow).json()
    # The worker goes quiet; the lease runs out and the same hits are offered again.
    world.search(utcnow() + footage.CLAIM_TIMEOUT + timedelta(seconds=1))
    quick = world.worker("quick")
    second = world.claim(quick).json()
    assert (first["generation"], second["generation"]) == (1, 2)
    late = world.put(slow, first, "shot-7", 0, png(3, 3))
    assert late.status_code == 409 and late.json()["error"]["code"] == "footage.stale"
    assert world.call(slow, first, "complete").status_code == 409
    assert world.call(slow, first, "heartbeat").status_code == 409
    assert world.put(quick, second, "shot-7", 0, png(3, 3)).status_code == 200
    assert world.answer(request_id)["status"] == "running"


def test_the_gateway_checks_the_bytes_itself(world: World) -> None:
    world.service.post(world.service.body())
    world.search()
    headers = world.worker()
    claim = world.claim(headers).json()
    not_a_picture = world.put(headers, claim, "shot-7", 0, b"<html>an error page</html>")
    assert not_a_picture.status_code == 422
    assert not_a_picture.json()["error"]["code"] == "footage.file_refused"
    too_big = world.put(headers, claim, "shot-7", 0, b"\x00" * (8 * 1024 * 1024 + 1))
    assert too_big.json()["error"]["code"] == "footage.file_too_large"
    beyond_pool = world.put(headers, claim, "shot-7", footage.SEARCH_HITS_PER_ITEM, png(3, 3))
    assert beyond_pool.json()["error"]["code"] == "footage.hit_not_found"
    assert world.service.api.count("footage_candidate") == 0


def test_the_same_file_is_not_a_second_candidate_and_an_item_holds_three(world: World) -> None:
    world.service.post(world.service.body())
    world.search()
    headers = world.worker()
    claim = world.claim(headers).json()
    assert world.put(headers, claim, "shot-7", 0, png(3, 3)).json()["rank"] == 1
    again = world.put(headers, claim, "shot-7", 1, png(3, 3)).json()
    assert again["duplicate"] is True
    for width in (4, 5):
        assert world.put(headers, claim, "shot-7", 2, png(width, 3)).status_code == 200
    full = world.put(headers, claim, "shot-7", 0, png(6, 3))
    assert full.json()["error"]["code"] == "footage.item_full"


def test_a_clip_outside_the_asked_length_is_refused(world: World) -> None:
    video = world.service.item(media_type="video", providers=["pixabay"], max_seconds=15)
    world.service.post(world.service.body(video))
    world.search()
    headers = world.worker()
    claim = world.claim(headers).json()
    assert claim["items"][0]["max_bytes"] == 40 * 1024 * 1024
    assert world.put(headers, claim, "shot-7", 0, mp4(seconds=30.0)).status_code == 422
    assert world.put(headers, claim, "shot-7", 0, mp4(seconds=10.0)).status_code == 200


def test_an_item_without_hits_fails_at_search_and_the_rest_goes_to_the_worker(world: World) -> None:
    nothing = world.service.item(id="shot-8", licenses=["cc0"])
    request_id = world.service.post(world.service.body(world.service.item(), nothing)).json()[
        "request_id"
    ]
    world.search()
    headers = world.worker()
    claim = world.claim(headers).json()
    assert [i["id"] for i in claim["items"]] == ["shot-7"]
    world.put(headers, claim, "shot-7", 0, png(3, 3))
    world.call(headers, claim, "items/shot-7", json={})
    assert world.call(headers, claim, "complete").json() == {"state": "partial"}
    items = {i["id"]: i for i in world.answer(request_id)["items"]}
    assert items["shot-7"]["state"] == "found"
    assert items["shot-8"]["error"]["code"] == "footage.no_result"


def test_a_request_with_no_hit_at_all_finishes_without_a_worker(world: World) -> None:
    body = world.service.body(world.service.item(licenses=["cc0"]))
    request_id = world.service.post(body).json()["request_id"]
    world.search()
    assert world.answer(request_id)["status"] == "failed"
    assert world.claim(world.worker()).status_code == 204


def test_complete_waits_for_every_item_and_a_download_that_found_nothing_says_why(
    world: World,
) -> None:
    second = world.service.item(id="shot-8", queries=["other"])
    request_id = world.service.post(world.service.body(world.service.item(), second)).json()[
        "request_id"
    ]
    world.search()
    headers = world.worker()
    claim = world.claim(headers).json()
    world.put(headers, claim, "shot-7", 0, png(3, 3))
    world.call(headers, claim, "items/shot-7", json={})
    early = world.call(headers, claim, "complete")
    assert early.status_code == 422 and early.json()["error"]["code"] == "footage.items_missing"
    world.call(headers, claim, "items/shot-8", json={"code": "footage.provider_error"})
    assert world.call(headers, claim, "items/shot-8", json={"code": "oops"}).status_code == 422
    assert world.call(headers, claim, "complete").json() == {"state": "partial"}
    items = {i["id"]: i for i in world.answer(request_id)["items"]}
    assert items["shot-8"]["error"]["code"] == "footage.provider_error"


def test_hits_too_old_are_searched_again(world: World) -> None:
    request_id = world.service.post(world.service.body()).json()["request_id"]
    world.search()
    world.search(NOW + footage.SEARCHED_TTL + timedelta(seconds=1))
    rows = world.service.api.rows(
        "SELECT state, hits FROM footage_request WHERE id = :i", i=request_id
    )
    # The reap sent it back to pending and the same pass searched it again.
    assert rows[0].state == "searched" and rows[0].hits is not None


# --- the real worker against this Gateway ------------------------------------------------------


class Forward(httpx.BaseTransport):
    """Sends a worker's requests to the Gateway under test."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        sent = self.client.request(
            request.method,
            str(request.url),
            headers=dict(request.headers),
            content=request.read(),
        )
        return httpx.Response(sent.status_code, headers=sent.headers, content=sent.content)


def test_the_footage_worker_downloads_through_the_gateway(world: World, tmp_path: Path) -> None:
    from ve_worker_footage.runtime import FootageWorker

    from ve_worker import Gateway, WorkerSettings

    request_id = world.service.post(world.service.body()).json()["request_id"]
    world.search()
    headers = world.worker()
    token = headers["Authorization"].removeprefix("Bearer ")
    cdn = world.service.http  # the providers' fake transport also serves the CDN downloads
    worker = FootageWorker(
        WorkerSettings(
            gateway_url="http://testserver",
            worker_token=token,  # type: ignore[arg-type]
            transport="gateway",
            scratch_dir=tmp_path / "scratch",
        ),
        gateway=Gateway("http://testserver", token, 10, transport=Forward(world.gateway)),
        http=cdn,
    )
    claim = world.gateway.get("/v1/footage/next", params={"wait": 0}, headers=headers).json()
    assert worker.handle(claim) == "done"
    answer = world.answer(request_id)
    assert answer["status"] == "done"
    assert [c["author"] for c in answer["items"][0]["candidates"]] == [
        "User1",
        "Photographer3",
        "User2",
    ]
