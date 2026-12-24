"""The owner's visual asset registry: upload, register, search, review, and read the bytes.

The bytes are uploaded first and registered second, so a version always points at an artifact the
store already holds. The rules a version cannot break (content written once, approved versions
neither deleted nor returned to draft, validations append-only) live in the database; this file
checks the API on top of them, plus the checksum that proves the bytes are still the ones recorded.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_owner_api import _register_owner_session, _settings

from ve_api.app import create_app
from ve_artifacts import FilesystemStore
from ve_orchestrator.artifacts import StorageSettings

pytestmark = pytest.mark.integration

ORIGIN = "https://lan.internal:8443"
ROOT = "/v1/owner/visual-assets"
GLB = b"glTF\x02\x00\x00\x00fixture-bytes"


def error_code(response: Any) -> str:
    """The stable code of a refused request; the body wraps it in ``error``."""
    return str(response.json()["error"]["code"])


def _headers() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}


@pytest.fixture
def client(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[TestClient]:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    app = create_app(_settings(fresh_database_url), StorageSettings(dir=store.root))
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as test_client:
        _register_owner_session(engine, "owner-token", "owner-csrf")
        test_client.cookies.set("ve_owner_session", "owner-token", domain="lan.internal", path="/")
        test_client.cookies.set("ve_owner_csrf", "owner-csrf", domain="lan.internal", path="/")
        yield test_client


def _upload(
    client: TestClient,
    body: bytes,
    content_type: str = "model/gltf-binary",
) -> dict[str, Any]:
    sha256 = hashlib.sha256(body).hexdigest()
    response = client.put(
        f"{ROOT}/objects/{sha256}?content_type={content_type}",
        content=body,
        headers=_headers(),
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _version_body(uploaded: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "artifact_id": uploaded["artifact_id"],
        "sha256": uploaded["sha256"],
        "format": "glb",
        "manifest": {"schema_version": 1, "capabilities": {"rigged": False}},
        "source": {
            "creator": "fixture-author",
            "license_id": "CC0-1.0",
            "source_url": "https://example.test/forest-giant",
        },
    }
    body.update(overrides)
    return body


def _register(
    client: TestClient,
    *,
    slug: str = "forest-giant",
    name: str = "Forest giant",
    category: str = "character",
    tags: list[str] | None = None,
    body: bytes = GLB,
) -> dict[str, Any]:
    uploaded = _upload(client, body)
    response = client.post(
        ROOT,
        json={
            "slug": slug,
            "name": name,
            "category": category,
            "tags": tags or ["folklore", "giant"],
            "description": "A stylized giant for the Timun Mas scenes",
            "version": _version_body(uploaded),
        },
        headers=_headers(),
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_registering_uploads_once_and_replays_the_same_version(client: TestClient) -> None:
    asset = _register(client)
    assert asset["slug"] == "forest-giant"
    assert asset["versions"] == 1
    assert asset["latest_version"] == 1
    assert asset["status"] == "draft"
    assert asset["formats"] == ["glb"]
    version = asset["version_list"][0]
    assert version["status"] == "draft"
    assert version["created_by"].startswith("user:")
    assert version["source"]["verification_status"] == "unverified"
    assert version["manifest"]["capabilities"] == {"rigged": False}

    # The same bytes are one artifact and one version, not two.
    again = _upload(client, GLB)
    assert again["created"] is False
    replay = client.post(
        f"{ROOT}/{asset['id']}/versions",
        json=_version_body(again),
        headers=_headers(),
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == version["id"]

    # A new body is a second version.
    fresh = _upload(client, GLB + b"v2")
    added = client.post(
        f"{ROOT}/{asset['id']}/versions",
        json=_version_body(fresh),
        headers=_headers(),
    )
    assert added.status_code == 201, added.text
    assert added.json()["version"] == 2


def test_registration_refuses_a_sha_that_is_not_the_artifacts(client: TestClient) -> None:
    uploaded = _upload(client, GLB)
    response = client.post(
        ROOT,
        json={
            "slug": "wrong-sha",
            "name": "Wrong SHA",
            "category": "prop",
            "version": _version_body(
                {**uploaded, "sha256": hashlib.sha256(b"something else").hexdigest()}
            ),
        },
        headers=_headers(),
    )
    assert response.status_code == 422
    assert error_code(response) == "visual.asset_invalid"


def test_search_filters_by_text_tag_format_and_status(client: TestClient) -> None:
    giant = _register(client)
    _register(client, slug="toba-lake", name="Lake Toba", category="place", tags=["landscape"])

    def slugs(query: str) -> list[str]:
        response = client.get(f"{ROOT}{query}")
        assert response.status_code == 200, response.text
        return [item["slug"] for item in response.json()["items"]]

    assert slugs("?q=toba") == ["toba-lake"]
    assert slugs("?category=character") == [giant["slug"]]
    assert slugs("?tag=landscape") == ["toba-lake"]
    # Newest first, so the asset registered second comes back first.
    assert slugs("?format=glb") == ["toba-lake", giant["slug"]]
    assert slugs("?format=wav") == []
    assert slugs("?status=draft") == ["toba-lake", giant["slug"]]

    version_id = giant["version_list"][0]["id"]
    approved = client.post(
        f"{ROOT}/versions/{version_id}/approve",
        json={"reason": "checked against the storyboard", "evidence": {"reviewer": "owner"}},
        headers=_headers(),
    )
    assert approved.status_code == 200, approved.text
    assert slugs("?status=approved") == [giant["slug"]]

    page = client.get(f"{ROOT}?limit=1").json()
    assert len(page["items"]) == 1
    assert page["next_cursor"]
    rest = client.get(f"{ROOT}?limit=1&cursor={page['next_cursor']}").json()
    assert [item["slug"] for item in rest["items"]] == [
        slug for slug in ("toba-lake", giant["slug"]) if slug not in {"", page["items"][0]["slug"]}
    ]
    assert rest["next_cursor"] is None

    both = sorted(["toba-lake", giant["slug"]], key=lambda s: s != "toba-lake")
    names = {"toba-lake": "Lake Toba", giant["slug"]: giant["name"]}
    by_name = sorted(both, key=lambda slug: names[slug].lower())
    assert slugs("?sort=name&order=asc") == by_name
    assert slugs("?sort=name&order=desc") == by_name[::-1]
    for sort in ("category", "status", "versions", "created", "updated"):
        first_page = client.get(f"{ROOT}?sort={sort}&order=asc&limit=1").json()
        next_page = client.get(
            f"{ROOT}?sort={sort}&order=asc&limit=1&cursor={first_page['next_cursor']}"
        ).json()
        walked = [item["slug"] for item in first_page["items"] + next_page["items"]]
        assert sorted(walked) == sorted(both) and next_page["next_cursor"] is None, sort
    assert client.get(f"{ROOT}?sort=slug").status_code == 422
    assert client.get(f"{ROOT}?sort=name&cursor=not-a-cursor").status_code == 422


def test_the_details_of_an_asset_can_be_corrected_without_touching_its_versions(
    client: TestClient, engine: Engine
) -> None:
    asset = _register(client)
    path = f"{ROOT}/{asset['id']}"

    def events() -> list[Any]:
        with engine.connect() as conn:
            return list(
                conn.execute(
                    text(
                        "SELECT before, after FROM audit_event "
                        "WHERE action = 'visual_asset.changed' ORDER BY occurred_at"
                    )
                )
            )

    # Only the fields that were sent and differ are written; spaces and repeats are cleaned.
    changed = client.patch(
        path,
        json={"name": "  Buto Ijo ", "tags": ["raksasa", "giant", " raksasa "]},
        headers=_headers(),
    )
    assert changed.status_code == 200, changed.text
    after = changed.json()
    assert (after["name"], after["tags"]) == ("Buto Ijo", ["raksasa", "giant"])
    for field in ("slug", "category", "description", "version_list"):
        assert after[field] == asset[field]
    assert client.get(ROOT, params={"tag": "raksasa"}).json()["items"][0]["name"] == "Buto Ijo"
    assert [tuple(row) for row in events()] == [
        (
            {"name": "Forest giant", "tags": ["folklore", "giant"]},
            {"name": "Buto Ijo", "tags": ["raksasa", "giant"]},
        )
    ]

    # The same values again change nothing; a description and the tags can be emptied.
    assert client.patch(path, json={"name": "Buto Ijo"}, headers=_headers()).status_code == 200
    assert len(events()) == 1
    emptied = client.patch(path, json={"description": "", "tags": []}, headers=_headers()).json()
    assert (emptied["description"], emptied["tags"]) == (None, [])

    for bad in (
        {"name": "  "},
        {"name": None},
        {"category": ""},
        {"category": "x" * 65},
        {"tags": None},
        {"tags": [""]},
        {"slug": "buto-ijo"},
    ):
        assert client.patch(path, json=bad, headers=_headers()).status_code == 422, bad
    assert client.patch(path, json={"name": "Tanpa CSRF"}).status_code == 401
    assert client.get(path).json()["name"] == "Buto Ijo"


def test_review_moves_only_the_statuses_that_are_open(client: TestClient) -> None:
    asset = _register(client)
    version_id = asset["version_list"][0]["id"]

    def review(action: str, **body: Any) -> Any:
        return client.post(
            f"{ROOT}/versions/{version_id}/{action}",
            json={"reason": f"{action} for the test", **body},
            headers=_headers(),
        )

    stale = review("approve", expected_status="quarantined")
    assert stale.status_code == 409
    assert error_code(stale) == "visual.stale_revision"

    approved = review("approve", expected_status="draft")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["approved_by"].startswith("user:")
    assert approved.json()["approved_at"] is not None

    again = review("approve")
    assert again.status_code == 409
    assert error_code(again) == "visual.invalid_transition"

    quarantined = review("quarantine")
    assert quarantined.status_code == 200
    assert quarantined.json()["status"] == "quarantined"
    assert quarantined.json()["reason"] == "quarantine for the test"

    deprecated = review("deprecate")
    assert deprecated.status_code == 200
    assert deprecated.json()["status"] == "deprecated"
    assert review("approve").status_code == 409
    assert review("quarantine").status_code == 409


def test_checksum_records_what_the_bytes_are_now(client: TestClient, tmp_path: Path) -> None:
    asset = _register(client)
    version = asset["version_list"][0]

    first = client.post(f"{ROOT}/versions/{version['id']}/checksum", headers=_headers())
    assert first.status_code == 200, first.text
    assert first.json()["ok"] is True
    assert first.json()["sha256"] == version["sha256"]

    detail = client.get(f"{ROOT}/versions/{version['id']}").json()
    assert [item["result"] for item in detail["validations"]] == ["pass"]
    assert detail["validations"][0]["kind"] == "technical"

    # Damage the stored object: the registry reports it instead of pretending nothing happened.
    # The area also holds the store's own marker, and pathlib's glob matches it: pick the object.
    (object_file,) = [
        path for path in (tmp_path / "store" / "objects").glob("*") if path.name != ".ve-store"
    ]
    object_file.chmod(0o644)  # the store writes objects read-only
    object_file.write_bytes(b"tampered")
    after = client.post(f"{ROOT}/versions/{version['id']}/checksum", headers=_headers())
    assert after.json()["ok"] is False
    assert [
        item["result"]
        for item in client.get(f"{ROOT}/versions/{version['id']}").json()["validations"]
    ] == [
        "pass",
        "fail",
    ]


def test_content_is_served_with_a_safe_type(client: TestClient) -> None:
    asset = _register(client)
    version = asset["version_list"][0]
    served = client.get(f"{ROOT}/versions/{version['id']}/content")
    assert served.status_code == 200
    assert served.content == GLB
    # A model is not something a browser renders, so it is an opaque download.
    assert served.headers["content-type"] == "application/octet-stream"
    assert served.headers["x-content-type-options"] == "nosniff"

    png = b"\x89PNG\r\n\x1a\nfixture"
    uploaded = _upload(client, png, content_type="image/png")
    added = client.post(
        f"{ROOT}/{asset['id']}/versions",
        json=_version_body(uploaded, format="png"),
        headers=_headers(),
    )
    assert added.status_code == 201, added.text
    image = client.get(f"{ROOT}/versions/{added.json()['id']}/content")
    assert image.headers["content-type"] == "image/png"


def test_missing_and_unknown_ids_are_scoped_not_found(client: TestClient) -> None:
    unknown = "00000000-0000-4000-8000-000000000000"
    assert error_code(client.get(f"{ROOT}/{unknown}")) == "visual.asset_not_found"
    assert error_code(client.get(f"{ROOT}/versions/{unknown}")) == "visual.version_not_found"
    assert error_code(client.get(f"{ROOT}?cursor=not-a-cursor")) == "visual.bad_cursor"


def test_writes_need_the_session_origin_and_csrf(client: TestClient) -> None:
    anonymous = TestClient(client.app, base_url=ORIGIN)
    assert anonymous.get(ROOT).status_code == 401

    body = b"anonymous bytes"
    sha256 = hashlib.sha256(body).hexdigest()
    no_csrf = client.put(
        f"{ROOT}/objects/{sha256}",
        content=body,
        headers={"Origin": ORIGIN},
    )
    # A write without the CSRF header is refused before anything is read.
    assert no_csrf.status_code == 401
    wrong_origin = client.put(
        f"{ROOT}/objects/{sha256}",
        content=body,
        headers={"Origin": "https://attacker.example", "X-CSRF-Token": "owner-csrf"},
    )
    assert wrong_origin.status_code == 401


def test_verifying_a_source_takes_its_rights_from_the_licence(client: TestClient) -> None:
    version = _register(client)["version_list"][0]

    def verify(version_id: str) -> Any:
        return client.post(
            f"{ROOT}/versions/{version_id}/verify-source",
            json={"reason": "checked the licence page"},
            headers=_headers(),
        )

    verified = verify(version["id"])
    assert verified.status_code == 200, verified.text
    source = verified.json()["source"]
    assert source["verification_status"] == "verified"
    assert source["commercial_use"] and source["derivative_allowed"]
    assert source["checked_by"].startswith("user:")

    uploaded = _upload(client, GLB + b"nc")
    body = _version_body(uploaded, source={"license_id": "CC-BY-NC-4.0"})
    added = client.post(f"{ROOT}/{version['asset_id']}/versions", json=body, headers=_headers())
    refused = verify(added.json()["id"])
    assert refused.status_code == 422
    assert error_code(refused) == "visual.license_not_commercial"
