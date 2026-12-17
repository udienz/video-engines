"""A package that carries a render bundle starts the render workflow; any other package does not."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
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


def render_definition(capability: str) -> dict[str, Any]:
    """A definition whose one render task only a worker advertising ``capability`` may claim."""
    return {
        "schema_version": 2,
        "name": capability.replace(".", "-"),
        "instance_inputs": [
            {
                "id": "render-bundle",
                "asset": {"role": "render-bundle"},
                "artifact_type": "render.bundle",
                "contract_version": 1,
            }
        ],
        "tasks": [
            {
                "id": "render",
                "task_type": "media.render",
                "task_class": "render",
                "requires": {"capabilities": [capability]},
                "inputs": [
                    {
                        "name": "bundle",
                        "instance_input": "render-bundle",
                        "artifact_type": "render.bundle",
                        "contract_version": 1,
                    }
                ],
                "outputs": [
                    {"name": "video", "artifact_type": "media.video", "contract_version": 1}
                ],
            }
        ],
        "edges": [],
    }


def bundle_zip(*templates: str) -> bytes:
    """A zip holding the bundle.json the worker reads, naming one template per shot."""
    document = {
        "scenes": [
            {
                "shots": [{"template": template, "params": {}} for template in templates],
            }
        ]
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
    return buffer.getvalue()


def submit_bundle(api: Api, *templates: str) -> Any:
    data = bundle_zip(*templates)
    uploaded = api.client.put(
        f"/v1/assets/{hashlib.sha256(data).hexdigest()}",
        params={"artifact_type": "render.bundle"},
        content=data,
        headers={**api.headers, "content-type": "application/zip"},
    )
    assert uploaded.status_code in (200, 201), uploaded.text
    ref = uploaded.json()["artifact_ref"]
    return api.submit(
        api.package(
            package__assets__0__role="render-bundle",
            package__assets__0__artifact_ref=ref,
        )
    )


def test_a_three_d_bundle_starts_the_three_d_workflow(api: Api) -> None:
    publish(api.engine, "production-render-3d", render_definition("media.render.3d"))
    assert submit_bundle(api, "orbit_object").status_code == 201
    assert workflow_of(api, "PH-DEMO-001") == "production-render-3d"


def test_a_bundle_routes_by_what_it_draws_without_a_configured_render_key(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> None:
    """The usual workflow renders bundles, so its 3D sibling is chosen from the bundle itself."""
    publish(engine, "production", chain_definition(1, with_artifacts=False))
    publish(engine, "production-render-3d", render_definition("media.render.3d"))
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    with make_client(fresh_database_url, store.root) as client:
        plain = Api(client, engine, store)
        assert submit_bundle(plain, "orbit_object").status_code == 201
        assert workflow_of(plain, "PH-DEMO-001") == "production-render-3d"


def test_without_a_sibling_the_bundle_keeps_the_workflow_it_would_have_started(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> None:
    """No published definition advertises the renderer: the package is not refused at intake.

    A worker that cannot draw it reports the missing capability, and the scheduler resumes the task
    once one that can is online, so the bundle is drawn instead of blocked at the door.
    """
    publish(engine, "production", chain_definition(1, with_artifacts=False))
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    with make_client(fresh_database_url, store.root) as client:
        plain = Api(client, engine, store)
        assert submit_bundle(plain, "orbit_object").status_code == 201
        assert workflow_of(plain, "PH-DEMO-001") == "production"


def test_an_animation_bundle_starts_the_animation_workflow(api: Api) -> None:
    publish(api.engine, "production-render-animation", render_definition("media.render.animation"))
    assert submit_bundle(api, "story-run@1").status_code == 201
    assert workflow_of(api, "PH-DEMO-001") == "production-render-animation"


def test_a_configured_render_key_keeps_the_bundle_when_no_sibling_is_published(
    api: Api,
) -> None:
    assert submit_bundle(api, "orbit_object").status_code == 201
    assert workflow_of(api, "PH-DEMO-001") == "production-render"
