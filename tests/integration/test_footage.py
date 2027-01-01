"""The footage service over HTTP and through its loop, against a real PostgreSQL and a store on
disk, with the providers replaced by a fake transport.

These tests prove the flow and that no key reaches a row, a response, or a notification. They do
not prove Pexels or Pixabay accept the requests: the clients have never run against the real
services.
"""

from __future__ import annotations

import hashlib
import json
import struct
import zlib
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine
from test_intake import Api, make_client
from test_managed_configuration import KEY

from ve_api import submitters
from ve_artifacts import FilesystemStore
from ve_orchestrator import credentials, footage
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.footage_providers import Pexels, Pixabay, Provider, RateLimiter
from ve_orchestrator.vault import Vault
from ve_persistence import audit

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
VAULT = Vault(KEY)
OWNER = audit.Actor("user", "test-owner")
PIXABAY_KEY = "PIXABAY-SECRET-KEY-1234"
PEXELS_KEY = "PEXELS-SECRET-KEY-5678"


def png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IEND", b"")


def mp4(width: int = 1920, height: int = 1080, seconds: float = 10.0) -> bytes:
    """The boxes of an MP4 that inspect_video reads, with no media inside."""

    def box(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", 8 + len(body)) + kind + body

    mvhd = struct.pack(">BxxxIIII", 0, 0, 0, 1000, round(seconds * 1000)).ljust(100, b"\x00")
    tkhd = (b"\x00" * 76 + struct.pack(">II", width << 16, height << 16)).ljust(84, b"\x00")
    return box(b"ftyp", b"isom\x00\x00\x02\x00") + box(
        b"moov", box(b"mvhd", mvhd) + box(b"trak", box(b"tkhd", tkhd))
    )


class Fake:
    """Pixabay and Pexels as one transport; counts the searches it answers."""

    def __init__(self) -> None:
        self.searches: list[httpx.Request] = []
        self.broken = False
        self.broken_images: set[int] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.broken:
            raise ValueError("a bug in the fake, not a network error")
        host, path = request.url.host, request.url.path
        if host == "pixabay.com" and path == "/api/videos/":
            self.searches.append(request)
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "id": 40,
                            "pageURL": "https://pixabay.com/videos/v-40/",
                            "user": "Clipper",
                            "duration": 10,
                            "videos": {
                                "large": {
                                    "url": "https://cdn.pixabay.com/video/40.mp4",
                                    "width": 1080,
                                    "height": 1920,
                                    "size": 1000,
                                }
                            },
                        }
                    ]
                },
            )
        if host == "pixabay.com" and path == "/api/":
            self.searches.append(request)
            hits = [
                {
                    "id": n,
                    "pageURL": f"https://pixabay.com/photos/p-{n}/",
                    "user": f"User{n}",
                    "largeImageURL": f"https://cdn.pixabay.com/photo/{n}.jpg",
                }
                for n in (1, 2, 5, 6, 7)
            ]
            return httpx.Response(200, json={"hits": hits})
        if host == "api.pexels.com":
            self.searches.append(request)
            photos = [
                {
                    "id": n,
                    "url": f"https://www.pexels.com/photo/p-{n}/",
                    "photographer": f"Photographer{n}",
                    "src": {"large2x": f"https://images.pexels.com/photos/{n}/big.jpeg"},
                }
                for n in (3, 4, 8, 9, 10)
            ]
            return httpx.Response(200, json={"photos": photos})
        if path.endswith(".mp4"):
            return httpx.Response(200, content=mp4(1080, 1920, 10.0))
        if host in ("cdn.pixabay.com", "images.pexels.com"):
            n = (
                int(path.rsplit("/", 1)[-1].split(".")[0])
                if host == "cdn.pixabay.com"
                else int(path.split("/")[2])
            )
            if n in self.broken_images:
                return httpx.Response(200, content=b"not-an-image")
            return httpx.Response(200, content=png(n + 2, 3))
        return httpx.Response(404)


class Service:
    def __init__(self, api: Api, store: FilesystemStore) -> None:
        self.api, self.store = api, store
        self.fake = Fake()
        http = self.http = httpx.Client(transport=httpx.MockTransport(self.fake))
        self.providers: dict[str, Provider] = {
            "pexels": Pexels(http, RateLimiter(100, 3600)),
            "pixabay": Pixabay(http, RateLimiter(100, 60)),
        }

    def set_keys(self, *, pixabay: bool = True, pexels: bool = False) -> None:
        with self.api.engine.begin() as conn:
            if pixabay:
                credentials.store(conn, VAULT, "footage.pixabay_api_key", PIXABAY_KEY, actor=OWNER)
            if pexels:
                credentials.store(conn, VAULT, "footage.pexels_api_key", PEXELS_KEY, actor=OWNER)

    def run(self) -> int:
        return footage.run_pass(
            self.api.engine,
            VAULT,
            self.providers,
            self.store,
            StorageSettings(dir=self.store.root),
            now=NOW,
        )

    def body(self, *items: dict[str, Any], round: int = 0) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "package_id": "PH-FRACTAL-004-001",
            "package_revision": "r3",
            "round": round,
            "items": list(items) or [self.item()],
        }

    @staticmethod
    def item(**changes: Any) -> dict[str, Any]:
        return {
            "id": "shot-7",
            "media_type": "photo",
            "queries": ["fractal"],
            "licenses": ["pixabay-content-license", "pexels-license"],
            "orientation": "any",
            "providers": ["pixabay", "pexels"],
            **changes,
        }

    def post(self, document: Any, headers: dict[str, str] | None = None) -> Any:
        return self.api.client.post(
            "/v1/footage/requests",
            content=json.dumps(document).encode(),
            headers=self.api.headers if headers is None else headers,
        )

    def get(self, request_id: str, headers: dict[str, str] | None = None) -> Any:
        return self.api.client.get(
            f"/v1/footage/requests/{request_id}",
            headers=self.api.headers if headers is None else headers,
        )


@pytest.fixture
def service(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[Service]:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    with make_client(fresh_database_url, store.root) as client:
        yield Service(Api(client, engine, store), store)


def test_a_request_is_resolved_and_its_candidates_can_be_downloaded(service: Service) -> None:
    service.set_keys(pixabay=True, pexels=True)
    created = service.post(service.body())
    assert created.status_code == 202
    assert created.json()["status"] == "pending"
    assert service.run() == 1
    answer = service.get(created.json()["request_id"]).json()
    assert answer["status"] == "done"
    (item,) = answer["items"]
    assert item["state"] == "found"
    # The best of each provider first; the tie in rank goes to the first provider listed.
    assert [c["provider"] for c in item["candidates"]] == ["pixabay", "pexels", "pixabay"]
    first = item["candidates"][0]
    assert first["author"] == "User1"
    assert first["license"] == "pixabay-content-license"
    assert first["source_url"] == "https://pixabay.com/photos/p-1/"
    assert (first["mime_type"], first["width"], first["height"]) == ("image/png", 3, 3)
    file = service.api.client.get(
        f"/v1/footage/candidates/{first['sha256']}", headers=service.api.headers
    )
    assert file.status_code == 200
    assert file.headers["content-type"] == "image/png"
    assert hashlib.sha256(file.content).hexdigest() == first["sha256"]
    assert len(file.content) == first["size_bytes"]


def test_search_keeps_a_reserve_when_early_provider_hits_fail_byte_inspection(
    service: Service,
) -> None:
    service.set_keys(pixabay=True, pexels=True)
    service.fake.broken_images = {1, 3, 2, 4}
    created = service.post(service.body(service.item(orientation="any")))
    service.run()
    answer = service.get(created.json()["request_id"]).json()
    candidates = answer["items"][0]["candidates"]
    assert len(candidates) == 3
    assert [candidate["provider"] for candidate in candidates] == ["pixabay", "pexels", "pixabay"]
    assert candidates[0]["source_url"].endswith("/p-5/")


def test_downloaded_dimensions_must_match_the_requested_orientation(service: Service) -> None:
    service.set_keys(pixabay=True, pexels=True)
    created = service.post(service.body(service.item(orientation="portrait")))
    service.run()
    answer = service.get(created.json()["request_id"]).json()
    assert answer["items"][0]["state"] == "failed"
    assert answer["items"][0]["error"]["code"] == "footage.no_result"


def test_the_same_body_is_the_same_request(service: Service) -> None:
    service.set_keys()
    first = service.post(service.body())
    second = service.post(service.body())
    assert (first.status_code, second.status_code) == (202, 200)
    assert first.json()["request_id"] == second.json()["request_id"]
    assert service.api.count("footage_request") == 1


def test_a_submitter_sees_only_its_own_requests_and_candidates(service: Service) -> None:
    service.set_keys()
    request_id = service.post(service.body()).json()["request_id"]
    service.run()
    sha = service.get(request_id).json()["items"][0]["candidates"][0]["sha256"]
    with service.api.engine.begin() as conn:
        token = submitters.enroll_submitter(conn, "someone-else")
    other = {"Authorization": f"Bearer {token}"}
    assert service.get(request_id, other).status_code == 404
    assert service.api.client.get(f"/v1/footage/candidates/{sha}", headers=other).status_code == 404
    assert service.get(request_id, {}).status_code == 401


def test_a_missing_key_fails_the_item_and_notifies_the_owner_once(service: Service) -> None:
    first = service.post(service.body()).json()["request_id"]
    second = service.post(service.body(round=1)).json()["request_id"]
    service.run()
    for request_id in (first, second):
        answer = service.get(request_id).json()
        assert answer["status"] == "failed"
        assert answer["items"][0]["error"]["code"] == "footage.credential_missing"
    assert service.fake.searches == []
    sent = service.api.rows("SELECT kind, payload FROM notification ORDER BY id")
    # Two providers are missing; each is told once, however many requests asked for it.
    assert [(r.kind, r.payload["provider"]) for r in sent] == [
        ("footage.credential_missing", "pexels"),
        ("footage.credential_missing", "pixabay"),
    ]


def test_a_video_item_is_found_stored_and_served_as_mp4(service: Service) -> None:
    service.set_keys()
    video = service.item(id="shot-9", media_type="video", providers=["pixabay"], min_seconds=5)
    request_id = service.post(service.body(service.item(), video)).json()["request_id"]
    service.run()
    answer = service.get(request_id).json()
    assert answer["status"] == "done"
    clip = next(i for i in answer["items"] if i["id"] == "shot-9")["candidates"][0]
    assert (clip["media_type"], clip["mime_type"], clip["duration_seconds"]) == (
        "video",
        "video/mp4",
        10.0,
    )
    served = service.api.client.get(
        f"/v1/footage/candidates/{clip['sha256']}", headers=service.api.headers
    )
    assert served.headers["content-type"] == "video/mp4"


def test_a_clip_outside_the_asked_length_is_not_a_candidate(service: Service) -> None:
    service.set_keys()
    video = service.item(media_type="video", providers=["pixabay"], max_seconds=5)
    request_id = service.post(service.body(video)).json()["request_id"]
    service.run()
    answer = service.get(request_id).json()
    assert answer["items"][0]["error"]["code"] == "footage.no_result"


def test_a_license_outside_the_allowlist_is_dropped(service: Service) -> None:
    service.set_keys()
    body = service.body(service.item(licenses=["cc0"]))
    request_id = service.post(body).json()["request_id"]
    service.run()
    answer = service.get(request_id).json()
    assert answer["items"][0]["error"]["code"] == "footage.no_result"


def test_a_search_is_kept_for_24_hours(service: Service) -> None:
    service.set_keys()
    service.post(service.body(service.item(providers=["pixabay"])))
    service.post(service.body(service.item(providers=["pixabay"]), round=1))
    service.run()
    assert len(service.fake.searches) == 1  # the second request is answered from the cache
    assert service.api.count("footage_cache") == 1


def test_no_key_reaches_a_row_a_response_or_a_notification(service: Service) -> None:
    service.set_keys(pixabay=True, pexels=True)
    texts = []
    created = service.post(service.body())
    texts.append(created.text)
    service.run()
    texts.append(service.get(created.json()["request_id"]).text)
    for table in (
        "audit_event",
        "footage_request",
        "footage_candidate",
        "footage_cache",
        "artifact",
        "notification",
    ):
        for row in service.api.rows(f"SELECT row_to_json(t)::text AS j FROM {table} t"):
            texts.append(row.j)
    blob = "\n".join(texts)
    assert PIXABAY_KEY not in blob
    assert PEXELS_KEY not in blob
    # The key does go to the provider, where it belongs.
    assert any(r.url.params.get("key") == PIXABAY_KEY for r in service.fake.searches)
    assert any(r.headers.get("authorization") == PEXELS_KEY for r in service.fake.searches)


def test_a_request_that_breaks_the_loop_goes_back_to_the_queue(service: Service) -> None:
    service.set_keys()
    request_id = service.post(service.body()).json()["request_id"]
    service.fake.broken = True
    assert service.run() == 0
    assert service.get(request_id).json()["status"] == "pending"
    service.fake.broken = False
    assert service.run() == 1
    assert service.get(request_id).json()["status"] == "done"


@pytest.mark.parametrize(
    "change",
    [
        {"round": 3},
        {"items": []},
        {"submitter": "video-editorial"},
    ],
)
def test_a_body_outside_the_contract_is_refused(service: Service, change: dict[str, Any]) -> None:
    response = service.post({**service.body(), **change})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "footage.contract_invalid"
    assert service.api.count("footage_request") == 0


def test_a_repeated_item_id_is_refused(service: Service) -> None:
    response = service.post(service.body(service.item(), service.item()))
    assert response.status_code == 422
    assert "unique" in response.json()["error"]["message"]


def test_the_candidate_route_validates_the_hash(service: Service) -> None:
    response = service.api.client.get(
        "/v1/footage/candidates/not-a-hash", headers=service.api.headers
    )
    assert response.status_code == 422


# --- credits from the engine's own provenance ---------------------------------------------------


def test_credits_come_from_stored_provenance_of_this_submitter_only(service: Service) -> None:
    import io
    import zipfile

    from sqlalchemy import text

    from ve_orchestrator import footage_credits

    picture, other = png(8, 8), png(9, 9)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("bundle.json", "{}")
        archive.writestr("S1/a.png", picture)
        archive.writestr("S1/b.png", other)
    data = buffer.getvalue()
    sha = hashlib.sha256(data).hexdigest()
    upload = service.api.client.put(
        f"/v1/assets/{sha}",
        params={"artifact_type": "render.bundle"},
        content=data,
        headers={**service.api.headers, "content-type": "application/zip"},
    )
    assert upload.status_code == 201, upload.text
    artifact_id = upload.json()["artifact_id"]
    with service.api.engine.begin() as conn:
        mine = conn.execute(
            text("SELECT id FROM submitter_credential WHERE name = 'video-editorial'")
        ).scalar_one()
        foreign = submitters.enroll_submitter(conn, "someone-else")
        theirs = conn.execute(
            text("SELECT id FROM submitter_credential WHERE name = 'someone-else'")
        ).scalar_one()
        del foreign
        for owner, digest, author in (
            (mine, hashlib.sha256(picture).hexdigest(), "Ada"),
            (theirs, hashlib.sha256(other).hexdigest(), "Not Mine"),
        ):
            request_id = conn.execute(
                text(
                    "INSERT INTO footage_request (submitter_credential_id, package_id, "
                    "package_revision, round, content_sha256, request, state) "
                    "VALUES (:o, 'P', '1', 0, :c, '{}'::jsonb, 'done') RETURNING id"
                ),
                {"o": owner, "c": hashlib.sha256(author.encode()).hexdigest()},
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO footage_candidate (request_id, item_id, rank, artifact_id, "
                    "sha256, provider, source_url, author, license, mime_type, width, height, "
                    "size_bytes) VALUES (:r, 'i', 1, :a, :s, 'pexels', "
                    "'https://www.pexels.com/photo/1/', :u, 'Pexels License', 'image/png', "
                    "8, 8, 10)"
                ),
                {"r": request_id, "a": artifact_id, "s": digest, "u": author},
            )
    assets = [{"role": "render-bundle", "artifact_id": artifact_id, "sha256": sha}]
    with service.api.engine.connect() as conn:
        found = footage_credits.for_assets(conn, service.api.store, assets, mine)
        none = footage_credits.for_assets(conn, service.api.store, [], mine)
    assert [c.author for c in found] == ["Ada"]
    assert none == []

    # A CC BY model is credited from the registry, with or without a submitter.
    with service.api.engine.begin() as conn:
        conn.execute(
            text(
                "WITH s AS (INSERT INTO visual_asset_source (source_url, license_id, attribution) "
                "VALUES ('https://sketchfab.com/m', 'CC-BY-4.0', 'Mosque by Bo') RETURNING id), "
                "a AS (INSERT INTO visual_asset (slug, name, category) "
                "VALUES ('mosque', 'Mosque', 'prop') RETURNING id) "
                "INSERT INTO visual_asset_version (asset_id, version, artifact_id, sha256, format, "
                "source_id, created_by) SELECT a.id, 1, :artifact, :sha, 'glb', s.id, 'test' "
                "FROM a, s"
            ),
            {"artifact": artifact_id, "sha": hashlib.sha256(other).hexdigest()},
        )
    with service.api.engine.connect() as conn:
        both = footage_credits.for_assets(conn, service.api.store, assets, mine)
        unsent = footage_credits.for_assets(conn, service.api.store, assets, None)
    assert [c.author for c in both] == ["Mosque by Bo", "Ada"]
    assert [c.author for c in unsent] == ["Mosque by Bo"]

    # So is a free Standard model of Sketchfab.
    with service.api.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE visual_asset_source SET license_id = 'LicenseRef-Sketchfab-Free-Standard' "
                "WHERE source_url = 'https://sketchfab.com/m'"
            )
        )
    with service.api.engine.connect() as conn:
        free = footage_credits.for_assets(conn, service.api.store, assets, None)
    assert [c.author for c in free] == ["Mosque by Bo"]
