"""A package that carries a render bundle starts the render workflow; any other package does not."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from execsupport import chain_definition, publish
from sqlalchemy import Engine
from test_intake import Api, make_client

from ve_artifacts.filesystem import FilesystemStore

pytestmark = pytest.mark.integration


@pytest.fixture
def api(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[Api]:
    publish(engine, "production", chain_definition(1, with_artifacts=False))
    publish(engine, "production-render", chain_definition(1, with_artifacts=False))
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    with make_client(
        fresh_database_url, store.root, intake_render_workflow_key="production-render"
    ) as client:
        yield Api(client, engine, store)


def workflow_of(api: Api, package_id: str) -> str:
    return str(
        api.rows(
            "SELECT d.key FROM intake_record r"
            " JOIN workflow_instance i ON i.id = r.workflow_instance_id"
            " JOIN workflow_definition d ON d.id = i.workflow_id"
            " WHERE r.package_id = :p",
            p=package_id,
        )[0].key
    )


def test_a_package_with_a_render_bundle_starts_the_render_workflow(api: Api) -> None:
    document = api.package(package__assets__0__role="render-bundle")
    assert api.submit(document).status_code == 201
    assert workflow_of(api, "PH-DEMO-001") == "production-render"


def test_a_package_without_a_bundle_starts_the_usual_workflow(api: Api) -> None:
    document = api.package(package__assets__0__role="master")
    assert api.submit(document).status_code == 201
    assert workflow_of(api, "PH-DEMO-001") == "production"


def test_the_fingerprint_follows_the_workflow_that_ran(api: Api) -> None:
    bundle = api.package(package__assets__0__role="render-bundle")
    master = api.package(package__assets__0__role="master", package__id="PH-DEMO-002")
    master["decision_record"]["package_id"] = "PH-DEMO-002"
    master["decision_record"]["decision_id"] = master["package"]["decision"]["decision_id"] = (
        "DEC-2"
    )
    assert api.submit(bundle).status_code == 201
    assert api.submit(master).status_code == 201
    found: dict[str, Any] = {
        r.package_id: r.render_fingerprint
        for r in api.rows("SELECT package_id, render_fingerprint FROM intake_record")
    }
    assert found["PH-DEMO-001"] != found["PH-DEMO-002"]


def test_without_a_render_workflow_a_bundle_uses_the_usual_one(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> None:
    publish(engine, "production", chain_definition(1, with_artifacts=False))
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    with make_client(fresh_database_url, store.root) as client:
        plain = Api(client, engine, store)
        assert (
            plain.submit(plain.package(package__assets__0__role="render-bundle")).status_code == 201
        )
        assert workflow_of(plain, "PH-DEMO-001") == "production"
