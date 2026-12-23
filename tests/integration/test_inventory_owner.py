"""The owner's inventory reads, and the promise that inventory never touches production."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_intake import Api, revise
from test_inventory_query import EDITORIAL, GIT, add, seed_intake
from test_owner_api import _register_owner_session, _settings

from ve_api import inventory_query
from ve_api.app import create_app
from ve_api.inventory_producers import enroll_producer
from ve_artifacts import FilesystemStore
from ve_orchestrator.artifacts import StorageSettings

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "https://lan.internal:8443"


@pytest.fixture
def owner(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[TestClient]:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    settings = _settings(fresh_database_url).model_copy(
        update={"intake_workflow_key": "production"}
    )
    app = create_app(settings, StorageSettings(dir=store.root))
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        _register_owner_session(engine, "owner-token", "owner-csrf")
        client.cookies.set("ve_owner_session", "owner-token", domain="lan.internal", path="/")
        client.cookies.set("ve_owner_csrf", "owner-csrf", domain="lan.internal", path="/")
        yield client


def test_reads_need_owner_session(owner: TestClient, engine: Engine) -> None:
    with engine.begin() as conn:
        token = enroll_producer(conn, "video_editorial")
    for path in ("/v1/owner/inventory", "/v1/owner/inventory/PH-1/1"):
        assert owner.get(path).status_code in (200, 404)
        anonymous = TestClient(owner.app, base_url=ORIGIN)
        assert anonymous.get(path).status_code == 401
        by_token = TestClient(owner.app, base_url=ORIGIN)
        assert by_token.get(path, headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_there_are_no_write_routes_under_the_owner_inventory(owner: TestClient) -> None:
    for method in ("post", "put", "patch", "delete"):
        r = getattr(owner, method)("/v1/owner/inventory")
        assert r.status_code in (401, 403, 404, 405)
    paths = owner.app.openapi()["paths"]  # type: ignore[attr-defined]
    for path, operations in paths.items():
        if path.startswith("/v1/owner/inventory"):
            assert set(operations) == {"get"}


def test_detail_unknown_key_is_404(owner: TestClient) -> None:
    r = owner.get("/v1/owner/inventory/PH-NONE/1")
    assert r.status_code == 404 and r.json()["error"]["code"] == "inventory.not_found"


def test_detail_has_editorial_authority_and_sync_times(owner: TestClient, engine: Engine) -> None:
    with engine.begin() as conn:
        add(conn, EDITORIAL, title="Fractal")
        add(conn, GIT, repository={"url": "https://github.com/x/y", "path": "p"})
    body = owner.get("/v1/owner/inventory/PH-1/1").json()
    assert body["editorial_authority"] == "video_editorial"
    item = body["item"]
    assert item["title"] == "Fractal" and item["repository"]["path"] == "p"
    assert item["editorial_synced_at"] and item["repository_synced_at"]
    assert body["timeline"] == []
    listed = owner.get("/v1/owner/inventory", params={"page_size": 1}).json()
    assert listed["items"][0]["package_id"] == "PH-1"
    assert (listed["total"], listed["page"], listed["page_size"]) == (1, 1, 1)


def test_list_filters_and_bad_values(owner: TestClient, engine: Engine) -> None:
    seed_intake(engine, "PH-9", "1")
    with engine.begin() as conn:
        add(conn, EDITORIAL, title="One")
    assert len(owner.get("/v1/owner/inventory").json()["items"]) == 2
    only = owner.get("/v1/owner/inventory", params={"producer": "engine"}).json()["items"]
    assert [i["package_id"] for i in only] == ["PH-9"]
    for order, first in (("asc", "PH-1"), ("desc", "PH-9")):
        page = owner.get("/v1/owner/inventory", params={"sort": "package", "order": order}).json()
        assert page["items"][0]["package_id"] == first
    for key in ("title", "editorial", "updated"):
        assert owner.get("/v1/owner/inventory", params={"sort": key}).status_code == 200
    assert owner.get("/v1/owner/inventory", params={"sort": "created_at; --"}).status_code == 422
    for params in (
        {"editorial_status": "published"},
        {"page_size": 0},
        {"page": 0},
        {"page_size": 101},
    ):
        assert owner.get("/v1/owner/inventory", params=params).status_code == 422


def test_inventory_failure_does_not_break_intake(
    owner: TestClient, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from execsupport import chain_definition, publish, start_instance

    publish(engine, "production", chain_definition(1, with_artifacts=False))
    api = Api(owner, engine, FilesystemStore(tmp_path / "store"))
    first = api.package()

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("inventory is down")

    monkeypatch.setattr(inventory_query, "list_items", broken)
    assert owner.get("/v1/owner/inventory").status_code == 500
    assert api.submit(first).status_code == 201
    monkeypatch.undo()

    # The tables themselves are gone: intake and a workflow instance still run.
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE inventory_event, inventory_item, inventory_credential"))
    assert owner.get("/v1/owner/inventory").status_code == 500
    assert api.submit(revise(first, "2.0", "DEC-2")).status_code == 201
    assert start_instance(engine, "production") is not None
    assert api.count("intake_record") == 2


def test_production_code_never_references_inventory() -> None:
    sources = list((ROOT / "services" / "orchestrator" / "src").rglob("*.py"))
    sources += (ROOT / "services" / "api" / "src" / "ve_api").glob("intake*.py")
    assert sources
    assert [str(p) for p in sources if "inventory" in p.read_text().lower()] == []


def test_inventory_modules_do_not_write_operational_tables() -> None:
    api = ROOT / "services" / "api" / "src" / "ve_api"
    forbidden = ("intake_record", "workflow_instance", "task_instance", "approval", "publication")
    for name in ("inventory_register.py", "inventory.py", "inventory_owner.py"):
        source = (api / name).read_text()
        for table in forbidden:
            assert f"INSERT INTO {table}" not in source and f"UPDATE {table}" not in source


def test_detail_opens_the_item_the_list_links_to(owner: TestClient, engine: Engine) -> None:
    seed_intake(engine, "PH-1", "1.10")
    with engine.begin() as conn:
        add(conn, EDITORIAL, package_id="PH-1", package_revision="1.10", title="Ten")
        add(conn, EDITORIAL, package_id="PH-1", package_revision="1.1", title="One")
    for item in owner.get("/v1/owner/inventory").json()["items"]:
        r = owner.get(f"/v1/owner/inventory/{item['package_id']}/{item['package_revision']}")
        assert r.status_code == 200 and r.json()["item"] == item
