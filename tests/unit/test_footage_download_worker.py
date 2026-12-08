"""The footage worker without a network: a mock Gateway and a mock provider CDN.

These decide only what the worker does: which URLs it fetches, what it sends, and what it reports.
The control plane's own checks are tested in tests/integration/test_footage_worker.py.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from ve_worker_footage.download import DownloadError, fetch
from ve_worker_footage.runtime import FootageWorker

from ve_worker import Gateway, WorkerSettings

REQUEST = "11111111-1111-4111-8111-111111111111"
HOSTS = {"pixabay": ["cdn.pixabay.com", "pixabay.com"], "pexels": ["images.pexels.com"]}


def hit(provider: str, n: int, host: str = "cdn.pixabay.com") -> dict[str, Any]:
    return {
        "provider": provider,
        "id": str(n),
        "page_url": f"https://{host}/page/{n}",
        "author": f"User{n}",
        "license": "x",
        "download_urls": [f"https://{host}/big/{n}.jpg", f"https://{host}/small/{n}.jpg"],
    }


def claim(*items: dict[str, Any]) -> dict[str, Any]:
    return {
        "request_id": REQUEST,
        "generation": 1,
        "download_hosts": HOSTS,
        "items": list(items),
    }


def item(item_id: str, *hits: dict[str, Any], max_bytes: int = 1000) -> dict[str, Any]:
    return {"id": item_id, "media_type": "photo", "max_bytes": max_bytes, "hits": list(hits)}


class Control:
    """The Gateway's footage routes, recording what the worker sent."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.reports: dict[str, dict[str, Any]] = {}
        self.refuse: dict[int, tuple[int, str]] = {}  # hit index -> (status, code)
        self.held: set[bytes] = set()
        self.stale_on: str | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1/footage/")
        self.calls.append((request.method, path))
        if request.headers.get("X-VE-Generation") not in (None, "1"):
            raise AssertionError("a call carried another generation")
        if self.stale_on and path.endswith(self.stale_on):
            return httpx.Response(409, json={"error": {"code": "footage.stale", "message": "x"}})
        if "/files/" in path:
            index = int(path.rsplit("/", 1)[1])
            if index in self.refuse:
                status, code = self.refuse[index]
                return httpx.Response(status, json={"error": {"code": code, "message": "no"}})
            duplicate = request.content in self.held
            self.held.add(request.content)
            body = {"sha256": "0" * 64, "rank": len(self.held), "size_bytes": 1}
            return httpx.Response(200, json={**body, "duplicate": duplicate})
        if "/items/" in path:
            self.reports[path.rsplit("/", 1)[1]] = json.loads(request.content)
            return httpx.Response(204)
        if path.endswith("/complete"):
            return httpx.Response(200, json={"state": "done"})
        return httpx.Response(204)


class Cdn:
    def __init__(self) -> None:
        self.fetched: list[str] = []
        self.status: dict[str, int] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.fetched.append(url)
        status = self.status.get(url, 200)
        if status != 200:
            return httpx.Response(status)
        return httpx.Response(200, content=url.encode())


def make(tmp_path: Path) -> tuple[FootageWorker, Control, Cdn]:
    control, cdn = Control(), Cdn()
    settings = WorkerSettings(
        gateway_url="http://gateway",
        worker_token="token",  # type: ignore[arg-type]
        transport="gateway",
        scratch_dir=tmp_path,
    )
    worker = FootageWorker(
        settings,
        gateway=Gateway("http://gateway", "token", 5, transport=httpx.MockTransport(control)),
        http=httpx.Client(transport=httpx.MockTransport(cdn)),
    )
    return worker, control, cdn


def test_the_worker_sends_up_to_three_files_and_closes_the_request(tmp_path: Path) -> None:
    worker, control, cdn = make(tmp_path)
    hits = [hit("pixabay", n) for n in range(1, 6)]
    assert worker.handle(claim(item("shot-7", *hits))) == "done"
    uploads = [c for c in control.calls if "/files/" in c[1]]
    assert [u[1].rsplit("/", 1)[1] for u in uploads] == ["0", "1", "2"]
    assert control.reports["shot-7"] == {"code": None, "message": None}
    assert control.calls[-1] == ("POST", f"{REQUEST}/complete")
    assert len(cdn.fetched) == 3  # the first rendition of each hit; no more once three are held


def test_a_url_off_the_claimed_hosts_or_without_https_is_never_fetched(tmp_path: Path) -> None:
    worker, control, cdn = make(tmp_path)
    off = hit("pixabay", 1, host="evil.example")
    plain = {**hit("pixabay", 2), "download_urls": ["http://cdn.pixabay.com/x.jpg"]}
    worker.handle(claim(item("shot-7", off, plain)))
    assert cdn.fetched == []
    assert control.reports["shot-7"]["code"] == "footage.no_result"
    assert not [c for c in control.calls if "/files/" in c[1]]


def test_a_refused_file_moves_on_to_the_next_hit(tmp_path: Path) -> None:
    worker, control, _ = make(tmp_path)
    control.refuse[0] = (422, "footage.file_refused")
    worker.handle(claim(item("shot-7", hit("pixabay", 1), hit("pixabay", 2))))
    assert control.reports["shot-7"]["code"] is None  # the second hit was kept


def test_a_full_item_stops_the_downloads(tmp_path: Path) -> None:
    worker, control, cdn = make(tmp_path)
    control.refuse[1] = (422, "footage.item_full")
    worker.handle(claim(item("shot-7", *[hit("pixabay", n) for n in range(1, 5)])))
    assert len(cdn.fetched) == 2


def test_a_second_rendition_is_tried_when_the_first_is_missing(tmp_path: Path) -> None:
    worker, control, cdn = make(tmp_path)
    cdn.status["https://cdn.pixabay.com/big/1.jpg"] = 404
    worker.handle(claim(item("shot-7", hit("pixabay", 1))))
    assert cdn.fetched == [
        "https://cdn.pixabay.com/big/1.jpg",
        "https://cdn.pixabay.com/small/1.jpg",
    ]
    assert control.reports["shot-7"]["code"] is None


def test_a_rate_limited_provider_is_reported_by_its_code(tmp_path: Path) -> None:
    worker, control, cdn = make(tmp_path)
    cdn.status["https://cdn.pixabay.com/big/1.jpg"] = 429
    worker.handle(claim(item("shot-7", hit("pixabay", 1))))
    assert control.reports["shot-7"]["code"] == "footage.rate_limited"


def test_a_file_above_the_limit_is_not_kept(tmp_path: Path) -> None:
    worker, control, _ = make(tmp_path)
    worker.handle(claim(item("shot-7", hit("pixabay", 1), max_bytes=5)))
    assert not [c for c in control.calls if "/files/" in c[1]]
    assert control.reports["shot-7"]["code"] == "footage.no_result"


def test_a_replaced_claim_stops_everything_and_reports_nothing_more(tmp_path: Path) -> None:
    worker, control, _ = make(tmp_path)
    control.stale_on = "/files/shot-7/0"
    assert worker.handle(claim(item("shot-7", hit("pixabay", 1)))) == "stale"
    assert not control.reports
    assert not [c for c in control.calls if c[1].endswith("/complete")]


def test_redirects_are_not_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://evil.example/x"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert fetch(http, ["https://cdn.pixabay.com/x.jpg"], ["cdn.pixabay.com"], 100) is None


def test_a_network_error_is_a_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(DownloadError) as caught:
        fetch(http, ["https://cdn.pixabay.com/x.jpg"], ["cdn.pixabay.com"], 100)
    assert caught.value.code == "footage.provider_error"


def test_the_capability_is_validated_only_when_a_provider_cdn_answers(tmp_path: Path) -> None:
    worker, _, _ = make(tmp_path)
    assert worker.capabilities()[0]["status"] == "validated"

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    worker.http = httpx.Client(transport=httpx.MockTransport(down))
    (report,) = worker.capabilities()
    assert (report["status"], report["reason_code"]) == ("failed", "footage.egress_blocked")
