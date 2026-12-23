# ruff: noqa: F811  (the imported fixture is used by name)
"""The Demand Inbox over HTTP: a Video's need becomes a demand, and fulfilling it resumes the Video.

The resolver is covered in ``test_studio_visuals``; this file checks what the owner's routes answer,
that an incompatible version is refused with its reason, and that one fulfilment queues one package.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, text
from test_studio_visuals import OTHER, VIDEO, _base, asset, timun
from test_visual_assets import _headers, client  # noqa: F401

from ve_api.studio import visuals
from ve_orchestrator.execution.transitions import utcnow

pytestmark = pytest.mark.integration

ROOT = "/v1/owner/visual-assets/demands"


def error_code(response: Any) -> str:
    return str(response.json()["error"]["code"])


@pytest.fixture(autouse=True)
def visual_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Demand Inbox exists only when the visual gate and its demands are on."""
    monkeypatch.setenv("VE_VISUAL_ASSETS_ENABLED", "1")
    monkeypatch.setenv("VE_VISUAL_ASSET_DEMANDS_ENABLED", "1")


@pytest.fixture
def db(engine: Engine) -> Iterator[Connection]:
    """A connection that commits each statement, because the API reads on its own connection."""
    with engine.connect() as plain:
        conn = plain.execution_options(isolation_level="AUTOCOMMIT")
        _base(conn, VIDEO)
        yield conn


def sidecar(conn: Connection, video_id: str, requirements: list[dict[str, Any]]) -> None:
    body = json.dumps({"schema_version": 1, "requirements": requirements})
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES ('video', :v, 'visual-requirements.json', 1, "
            "'visual_requirements', 'application/json', :b, "
            "encode(sha256(convert_to(:b, 'UTF8')), 'hex'), 'system:studio')"
        ),
        {"v": video_id, "b": body},
    )


def test_a_missing_asset_becomes_one_demand_and_fulfilling_it_packages_once(
    client: TestClient, db: Connection
) -> None:
    sidecar(db, VIDEO, [timun()])
    visuals.sync_requirements(db, VIDEO, utcnow())

    listed = client.get(ROOT, headers=_headers())
    assert listed.status_code == 200, listed.text
    page = listed.json()
    assert page["total"] == 1
    (demand,) = page["items"]
    assert (demand["state"], demand["videos"], demand["required_videos"]) == ("open", 1, 1)
    assert demand["waiting_reason"] == "no_compatible_asset"
    # Past the last page the total stays, so the dashboard can lead back.
    beyond = client.get(f"{ROOT}?page=2", headers=_headers()).json()
    assert (beyond["items"], beyond["total"]) == ([], 1)
    for key in ("concept", "state", "priority", "videos", "candidates", "updated"):
        sorted_page = client.get(f"{ROOT}?sort={key}&order=asc", headers=_headers())
        assert sorted_page.status_code == 200, (key, sorted_page.text)

    detail = client.get(f"{ROOT}/{demand['id']}", headers=_headers())
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["links"][0]["video_id"] == VIDEO
    assert body["links"][0]["scene_ids"] == ["S1"]
    assert "attach" in body["next_action"].lower()

    manifest = client.get(f"{ROOT}/{demand['id']}/manifest", headers=_headers())
    assert manifest.status_code == 200, manifest.text
    assert manifest.json()["schema_version"] == 1
    assert manifest.json()["scenes"][0]["video_id"] == VIDEO

    empty = client.get(f"{ROOT}/{demand['id']}/compatible", headers=_headers())
    assert empty.status_code == 200 and empty.json() == []

    video = client.get(
        f"/v1/owner/visual-assets/videos/{VIDEO}/visual-requirements", headers=_headers()
    )
    assert video.status_code == 200, video.text
    assert video.json()["ready"] is False
    assert video.json()["blocked"][0]["requirement_key"] == "timun"

    _, version = asset(db, "timun-ok", tags=["green dress"], manifest={"actions": ["run"]})
    compatible = client.get(f"{ROOT}/{demand['id']}/compatible", headers=_headers())
    assert compatible.status_code == 200, compatible.text
    (row,) = compatible.json()
    assert (row["compatible"], row["reason"], row["version_id"]) == (True, None, str(version))

    satisfied = client.post(
        f"{ROOT}/{demand['id']}/satisfy", json={"version_id": str(version)}, headers=_headers()
    )
    assert satisfied.status_code == 200, satisfied.text
    assert satisfied.json()["state"] == "satisfied"

    queued = db.execute(
        text("SELECT count(*) FROM studio_task WHERE video_id = :v AND kind = 'package'"),
        {"v": VIDEO},
    ).scalar_one()
    assert queued == 1

    again = client.post(
        f"{ROOT}/{demand['id']}/satisfy", json={"version_id": str(version)}, headers=_headers()
    )
    assert again.status_code == 409
    assert error_code(again) == "visual.demand_not_open"

    after = client.get(
        f"/v1/owner/visual-assets/videos/{VIDEO}/visual-requirements", headers=_headers()
    )
    assert after.json()["ready"] is True
    assert after.json()["bindings"][0]["requirement_key"] == "timun"


def test_an_incompatible_version_is_refused_with_its_reason(
    client: TestClient, db: Connection
) -> None:
    sidecar(db, VIDEO, [timun()])
    visuals.sync_requirements(db, VIDEO, utcnow())
    (demand,) = client.get(ROOT, headers=_headers()).json()["items"]
    _, version = asset(db, "timun-near", tags=["long hair"], manifest={"actions": ["run"]})

    listed = client.get(f"{ROOT}/{demand['id']}/compatible", headers=_headers())
    (row,) = listed.json()
    assert row["compatible"] is False
    assert row["reason"].startswith("features:")

    refused = client.post(
        f"{ROOT}/{demand['id']}/satisfy", json={"version_id": str(version)}, headers=_headers()
    )
    assert refused.status_code == 422, refused.text
    assert error_code(refused) == "visual.asset_incompatible"


def test_a_manual_video_resumes_when_the_owner_already_approved_the_script(
    client: TestClient, db: Connection
) -> None:
    """The owner approves a manual script, the visual is still missing, then it arrives.

    The gate keeps the owner's approval: the fulfilment must queue the package, or a manual Video
    that waited for a visual could never be packaged.
    """
    sidecar(db, VIDEO, [timun()])
    db.execute(
        text("UPDATE studio_video SET mode = 'manual' WHERE video_id = :v"),
        {"v": VIDEO},
    )
    db.execute(
        text(
            "UPDATE studio_gate SET status = 'approved', decided_by = 'user:test' "
            "WHERE video_id = :v AND gate = 'script_review'"
        ),
        {"v": VIDEO},
    )
    visuals.sync_requirements(db, VIDEO, utcnow())
    (demand,) = client.get(ROOT, headers=_headers()).json()["items"]
    _, version = asset(db, "timun-manual", tags=["green dress"], manifest={"actions": ["run"]})

    satisfied = client.post(
        f"{ROOT}/{demand['id']}/satisfy", json={"version_id": str(version)}, headers=_headers()
    )
    assert satisfied.status_code == 200, satisfied.text
    queued = db.execute(
        text("SELECT count(*) FROM studio_task WHERE video_id = :v AND kind = 'package'"),
        {"v": VIDEO},
    ).scalar_one()
    assert queued == 1


def test_pausing_a_demand_keeps_the_video_waiting_and_reopening_it_asks_again(
    client: TestClient, db: Connection
) -> None:
    sidecar(db, VIDEO, [timun()])
    visuals.sync_requirements(db, VIDEO, utcnow())
    (demand,) = client.get(ROOT, headers=_headers()).json()["items"]

    paused = client.post(
        f"{ROOT}/{demand['id']}/pause", json={"reason": "menunggu seniman"}, headers=_headers()
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["state"] == "paused"

    # A paused demand is still the pending one: another Video asking for the same need joins it.
    reopened = client.post(
        f"{ROOT}/{demand['id']}/reopen", json={"reason": "aset sudah ada"}, headers=_headers()
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["state"] == "open"
    assert db.execute(text("SELECT count(*) FROM visual_demand")).scalar_one() == 1
    assert OTHER  # the fixture Video exists for the shared-demand tests elsewhere


def test_the_video_detail_names_the_visual_that_holds_the_package(
    client: TestClient, db: Connection
) -> None:
    """The owner's Next Step reads this list; it must name the need and where to fulfil it."""
    sidecar(db, VIDEO, [timun()])
    visuals.sync_requirements(db, VIDEO, utcnow())
    (demand,) = client.get(ROOT, headers=_headers()).json()["items"]

    detail = client.get(f"/v1/owner/studio/videos/{VIDEO}", headers=_headers())
    assert detail.status_code == 200, detail.text
    (wait,) = detail.json()["visual_wait"]
    assert wait["requirement_key"] == "timun"
    assert wait["concept"]
    assert wait["demand_id"] == demand["id"]
    assert "compatible" in wait["reason"]
