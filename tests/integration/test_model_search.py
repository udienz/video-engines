"""From a missing object to an approved model: the library, then the free catalogs.

The catalogs, the picture reader and the check render are stand-ins. The jobs, the demand and the
registry are the real ones.
"""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from test_visual_acquire import IMAGE, NOW, Lab, lab  # noqa: F401  the fixture
from test_visual_asset_work import glb

from ve_api.studio import visuals
from ve_api.visual_assets import demand_search, imports, jobs, looks
from ve_api.visual_assets.fetch import Document, DownloadError
from ve_api.visual_assets.imports import Deps
from ve_api.visual_assets.settings import VisualAssetSettings
from ve_persistence import audit

pytestmark = pytest.mark.integration

OWNER = audit.Actor("user", "owner-1")
CATALOG = {
    "wall_clock": {"name": "Wall Clock"},
    "clock_tower": {"name": "Clock Tower"},
}
GOOD = {
    "object_matches": True,
    "whole": True,
    "textured": True,
    "detail": "detailed",
    "problems": [],
}


class World:
    """Everything outside the API, and what was asked of it."""

    def __init__(self, base: Lab) -> None:
        self.lab = base
        self.catalog: dict[str, Any] = {}
        self.look: dict[str, Any] = dict(GOOD)
        self.names: dict[str, Any] = {"names": [], "single_object": True}
        self.deps = Deps(
            engine=base.engine, store=base.store, storage=base.storage,
            settings=VisualAssetSettings(), acquire_fetch=self.fetch, look_router=self.see,
        )  # fmt: skip

    def fetch(self, url: str, **_: Any) -> Document:
        answers = {"https://api.polyhaven.com/assets?t=models": json.dumps(self.catalog).encode()}
        for name in self.catalog:
            model = f"https://dl.polyhaven.org/file/{name}.glb"
            listing = {"gltf": {"1k": {"gltf": {"url": model}}}}
            answers[f"https://api.polyhaven.com/files/{name}"] = json.dumps(listing).encode()
            answers[model] = glb()
        if url not in answers:
            raise DownloadError("visual.url_unreachable", url)
        return Document(answers[url], url, "application/octet-stream", None)

    def see(self, step: str, _payload: dict[str, Any], _picture: bytes | None) -> dict[str, Any]:
        return self.names if step == "name_object" else self.look

    def need(self, concept: str, **spec: Any) -> UUID:
        wanted = visuals.Spec(
            concept,
            spec.get("category", "object"),
            "any",
            None,
            spec.get("features", ()),
            (),
            spec.get("factuality", "any"),
            (),
        )
        with self.lab.engine.begin() as conn:
            return visuals.demand_for(conn, wanted, NOW)

    def reason(self, demand: UUID) -> tuple[str, str]:
        with self.lab.engine.connect() as conn:
            row = visuals.demand(conn, demand)
            return row.state, row.waiting_reason

    def models(self) -> list[Any]:
        with self.lab.engine.connect() as conn:
            return list(
                conn.execute(
                    text(
                        "SELECT a.name, v.status, v.manifest, s.license_id FROM "
                        "visual_asset_version v JOIN visual_asset a ON a.id = v.asset_id "
                        "JOIN visual_asset_source s ON s.id = v.source_id ORDER BY v.created_at"
                    )
                )
            )

    def run(self, passes: int = 12) -> None:
        for _ in range(passes):
            with self.lab.engine.begin() as conn:  # nobody waits for the clock here
                conn.execute(
                    text(
                        "UPDATE visual_asset_job SET next_attempt_at = now() - interval '1 day', "
                        "lease_expires_at = CASE WHEN status = 'running' "
                        "THEN now() - interval '1 day' END"
                    )
                )
            jobs.tick(self.deps)


@pytest.fixture
def world(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> World:  # noqa: F811
    monkeypatch.setenv("VE_VISUAL_ASSET_DEMANDS_ENABLED", "1")
    monkeypatch.setenv("VE_VISUAL_ACQUIRE_ENABLED", "1")
    monkeypatch.setenv("VE_VISUAL_SEED_SCIENCE", "0")
    made = World(lab)
    sheet = imports.store_bytes(made.deps, IMAGE, media_type="image/png", actor=OWNER)

    rendered = SimpleNamespace(
        id=uuid4(),
        status="succeeded",
        reason=None,
        result={"contact_artifact_id": str(sheet.artifact_id)},
    )
    # The short render itself is covered by the preview tests.
    monkeypatch.setattr(looks, "_render", lambda *_: rendered)
    return made


def test_a_catalog_model_is_found_checked_and_approved_without_a_person(world: World) -> None:
    world.catalog = CATALOG
    world.names = {"names": ["wall clock", "jam dinding"], "single_object": True}
    clock = world.need("Jam dinding tua dengan jarum hitam", features=("black hands", "round"))
    world.run(4)
    assert world.reason(clock)[0] == "satisfied"
    (model,) = world.models()
    assert (model.name, model.status) == ("Wall Clock", "approved")
    # The next Video that names it takes it from the library, and nothing is downloaded again.
    # A subject category and words no tag repeats describe the object; they do not hide it.
    again = world.need("A wall clock", category="science.instruments", features=("two hands",))
    world.run(1)
    assert world.reason(again)[0] == "satisfied" and len(world.models()) == 1


@pytest.mark.parametrize(
    ("look", "taken"),
    [
        ({"detail": "low_poly"}, True),  # a simple model of the object is still the object
        ({"detail": "primitive"}, False),
        ({"whole": False}, False),
        ({"object_matches": False}, False),
    ],
)
def test_the_look_decides_and_a_refused_model_is_not_tried_twice(
    world: World, look: dict[str, Any], taken: bool
) -> None:
    world.catalog = CATALOG
    world.look = {**GOOD, **look}
    clock = world.need("Wall clock")
    world.run(6)
    state, reason = world.reason(clock)
    if taken:
        assert state == "satisfied"
    else:
        assert (state, reason) == ("open", "no_catalog_model")
        assert [m.status for m in world.models()] == ["draft"]


def test_a_library_model_only_a_synonym_names_is_looked_at_first(world: World) -> None:
    """A careless synonym once let a bush stand for a potato plant."""
    world.catalog = CATALOG
    world.names = {"names": ["wall clock"], "single_object": True}
    world.need("Wall clock")
    world.run(4)
    assert len(world.models()) == 1
    world.catalog = {}
    world.look = {**GOOD, "object_matches": False}
    other = world.need("Barometer")
    world.run(4)
    assert world.reason(other) == ("open", "no_catalog_model")
    world.look = GOOD
    same = world.need("Penunjuk waktu")
    world.run(4)
    assert world.reason(same)[0] == "satisfied"


def test_every_question_fits_a_strict_router() -> None:
    """OpenAI refuses a schema whose fields are not all required."""
    for schema in (looks.Look, demand_search.Names):
        asked = schema.model_json_schema()
        assert set(asked["required"]) == set(asked["properties"])


def test_what_no_model_should_show_keeps_its_picture(world: World) -> None:
    world.catalog = CATALOG
    world.names = {"names": ["wall clock"], "single_object": False}
    demand = world.need("A crowd at the wall clock")
    world.run(3)
    assert world.reason(demand) == ("open", "not_a_single_object")
    assert world.models() == []


def test_an_object_no_catalog_has_ends_with_a_reason(world: World) -> None:
    world.catalog = CATALOG
    demand = world.need("Seismograph")
    world.run(3)
    assert world.reason(demand) == ("open", "no_catalog_model")
    # The next Video that needs it searches again, but not on the same day.
    assert world.need("Seismograph") == demand
    assert world.reason(demand) == ("open", "no_catalog_model")
    with world.lab.engine.begin() as conn:
        conn.execute(text("UPDATE visual_demand SET updated_at = :o"), {"o": NOW - timedelta(2)})
    assert world.need("Seismograph") == demand
    assert world.reason(demand) == ("open", "no_compatible_asset")


def test_the_wait_for_a_model_ends(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A Video whose model is still being looked for is packaged with its picture in the end."""
    monkeypatch.setenv("VE_VISUAL_JOBS_ENABLED", "1")
    from test_studio_visuals import VIDEO, _base, sidecar, timun

    with world.lab.engine.begin() as conn:
        _base(conn, VIDEO)
        sidecar(conn, VIDEO, [{**timun([]), "category": "object", "actions": []}])
        conn.execute(
            text(
                "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, "
                "media_type, body, body_sha256, created_by) VALUES ('video', :v, 'scenes.json', "
                "1, 'scenes', 'application/json', :b, encode(sha256(convert_to(:b, 'UTF8')), "
                "'hex'), 'system:studio')"
            ),
            {"v": VIDEO, "b": json.dumps({"scenes": [{"id": "S1", "visual": {"type": "model"}}]})},
        )
        visuals.sync_requirements(conn, VIDEO, NOW)
        assert visuals.gate(conn, VIDEO, 1)[0] is True
        waiting = visuals.models_pending(conn, VIDEO, 1, NOW)
        assert waiting == ["Timun Mas escaping the giant"]
        visuals.hold_for_models(conn, VIDEO, 1, waiting, NOW)
        assert visuals.release_waiting(conn, NOW) == 0
        late = NOW + timedelta(minutes=46)
        assert visuals.models_pending(conn, VIDEO, 1, late) == []
