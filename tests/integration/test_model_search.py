"""From a missing object to an approved model: the library, then the free catalogs.

The catalogs, the picture reader and the check render are stand-ins. The jobs, the demand and the
registry are the real ones.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import io
import json
import struct
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from PIL import Image
from sqlalchemy import text
from test_visual_acquire import HEADERS, IMAGE, NOW, Lab, lab  # noqa: F401  the fixture
from test_visual_asset_work import glb

from ve_api.studio import sculta, visuals
from ve_api.studio.owner import retry_studio_task
from ve_api.visual_assets import demand_search, engines, generation, imports, jobs, looks, stills
from ve_api.visual_assets.fetch import Document, DownloadError
from ve_api.visual_assets.imports import Deps
from ve_api.visual_assets.settings import VisualAssetSettings
from ve_orchestrator import app_settings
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
        self.build = glb()
        self.file = glb()  # what every catalog entry downloads
        self.look: dict[str, Any] = dict(GOOD)
        self.missing: list[str] = []  # required details the look cannot see
        self.names: dict[str, Any] = {"names": [], "single_object": True, "form": "object"}
        self.preview: dict[str, Any] = dict(GOOD)
        self.first_sight: dict[str, Any] = {
            "without_labels": "the Earth", "recognisable": True, "indecent": False,
        }  # fmt: skip
        self.recipe: dict[str, Any] = {
            "suitable": True, "parts": ["tubes"], "recipe": "x = 1", "motion": "", "moments": [],
        }  # fmt: skip
        self.motion: dict[str, Any] = {
            "moves": True, "correct": True, "together": True, "problems": [],
        }  # fmt: skip
        self.scene: dict[str, Any] | None = None  # what a scene says besides its picture
        self.drawn: list[tuple[int, int]] = []
        self.writer = "databyte/openai/gpt-5.6-luna"
        self.asked: list[dict[str, Any]] = []
        self.deps = Deps(
            engine=base.engine, store=base.store, storage=base.storage,
            settings=VisualAssetSettings(), acquire_fetch=self.fetch, look_router=self.see,
            recipe_router=self.write,
        )  # fmt: skip

    def write(self, payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
        self.asked.append(payload)
        if "illustration" in payload:
            return {"suitable": True, "script": payload["illustration"]}, self.writer
        return self.recipe, self.writer

    def fetch(self, url: str, **_: Any) -> Document:
        answers = {"https://api.polyhaven.com/assets?t=models": json.dumps(self.catalog).encode()}
        for name in self.catalog:
            model = f"https://dl.polyhaven.org/file/{name}.glb"
            listing = {"gltf": {"1k": {"gltf": {"url": model}}}}
            answers[f"https://api.polyhaven.com/files/{name}"] = json.dumps(listing).encode()
            answers[model] = self.file
        if url not in answers:
            raise DownloadError("visual.url_unreachable", url)
        return Document(answers[url], url, "application/octet-stream", None)

    def see(self, step: str, payload: dict[str, Any], _picture: bytes | None) -> dict[str, Any]:
        if step == "name_object":
            return self.names
        if step == "look_at_motion":
            return self.motion
        if step == "look_at_recipe" and "wanted_picture" in payload:
            return {**self.preview, **self.first_sight}
        if step == "look_at_recipe":
            return self.preview
        if "required_details" in payload:
            return {**self.look, "missing": self.missing}
        return self.look

    def generation(self, on: bool) -> None:
        with self.lab.engine.begin() as conn:
            app_settings.put(conn, "visual.model3d.generate", str(on).lower(), actor=OWNER)

    def need(self, concept: str, **spec: Any) -> UUID:
        wanted = visuals.Spec(
            concept,
            spec.get("category", "object"),
            "any",
            None,
            spec.get("features", ()),
            spec.get("actions", ()),
            spec.get("factuality", "any"),
            spec.get("formats", ()),
        )
        with self.lab.engine.begin() as conn:
            return visuals.demand_for(conn, wanted, NOW)

    def video_need(self, picture: str, kind: str = "model", **frame: int) -> UUID:
        """The demand of a Video whose one model or vector scene came without a sidecar."""
        from test_studio_visuals import VIDEO, _base

        scene = {"id": "S1", "visual": {"type": kind, "picture": picture}, **(self.scene or {})}
        with self.lab.engine.begin() as conn:
            _base(conn, VIDEO)
            conn.execute(
                text(
                    "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, "
                    "media_type, body, body_sha256, created_by) VALUES ('video', :v, "
                    "'scenes.json', 1, 'scenes', 'application/json', :b, "
                    "encode(sha256(convert_to(:b, 'UTF8')), 'hex'), 'system:studio')"
                ),
                {"v": VIDEO, "b": json.dumps({**frame, "scenes": [scene]})},
            )
            visuals.sync_requirements(conn, VIDEO, datetime.now(UTC))
            return conn.execute(text("SELECT id FROM visual_demand")).scalar_one()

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
            jobs.generate_one(self.deps)
            jobs.tick(self.deps)


def _drawing(script: str, **_: Any) -> bytes:
    """A small picture of its own for every script."""
    out = io.BytesIO()
    Image.new("RGB", (8, 8), "#" + hashlib.sha256(script.encode()).hexdigest()[:6]).save(out, "PNG")
    return out.getvalue()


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
    # Neither is Sculta itself: the pinned binary has its own tests (test_sculta.py).
    monkeypatch.setattr(sculta, "spec", lambda: "the language")
    monkeypatch.setattr(sculta, "prepare", lambda source: (source, []))
    monkeypatch.setattr(sculta, "build", lambda _, kind: made.build if kind == "glb" else IMAGE)
    # Nor the other engines, which the image build pins.
    monkeypatch.setattr(engines, "reference", lambda name: f"the {name} language")
    monkeypatch.setattr(engines, "rootcause", lambda _recipe: glb())
    monkeypatch.setattr(
        engines,
        "animate",
        lambda model, script: (model, ["arm and post"] if script == "crash" else []),
    )
    monkeypatch.setattr(engines, "motion_sheet", lambda _model: IMAGE)
    monkeypatch.setattr(engines, "installed", lambda _name: True)

    def render(_model: bytes, *, width: int, height: int, sheet: bool = False) -> bytes:
        if not sheet:
            made.drawn.append((width, height))
        return IMAGE

    monkeypatch.setattr(engines, "render", render)
    monkeypatch.setattr(engines, "illustrate", _drawing)
    monkeypatch.setattr(engines, "digest", lambda _name: "0" * 64)
    return made


def test_a_catalog_model_is_found_checked_and_approved_without_a_person(world: World) -> None:
    world.catalog = CATALOG
    world.names |= {"names": ["wall clock", "jam dinding"]}
    clock = world.need("Jam dinding tua dengan jarum hitam", features=("black hands", "round"))
    world.run(4)
    assert world.reason(clock)[0] == "satisfied"
    (model,) = world.models()
    assert (model.name, model.status) == ("Wall Clock", "approved")
    # The next Video that names it takes it from the library, and nothing is downloaded again.
    # A subject category and words no tag repeats do not hide it: the model is looked at again.
    again = world.need("A wall clock", category="science.instruments", features=("two hands",))
    world.run(3)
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
    world.generation(False)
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


def test_a_rough_model_stands_in_only_where_no_image_can(world: World) -> None:
    """Full 3D takes a rough model of the object; a scene that may be an image keeps its picture."""
    world.generation(False)
    world.catalog = CATALOG
    world.look = {**GOOD, "detail": "low_poly"}
    world.need("Wall clock", formats=("glb",))
    world.run(4)
    assert len(world.models()) == 1
    world.catalog = {}
    full_3d = world.need("Wall clock", formats=("glb",))
    world.run(3)
    assert world.reason(full_3d)[0] == "satisfied"
    auto = world.need("Wall clock", formats=("glb", "png"))
    world.run(3)
    assert world.reason(auto)[0] != "satisfied"


def test_a_library_model_only_a_synonym_names_is_looked_at_first(world: World) -> None:
    """A careless synonym once let a bush stand for a potato plant."""
    world.generation(False)
    world.catalog = CATALOG
    world.names |= {"names": ["wall clock"]}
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


@pytest.mark.parametrize(("missing", "taken"), [([], True), (["open cracks"], False)])
def test_a_library_model_is_looked_at_for_a_detail_nothing_says_it_has(
    world: World, missing: list[str], taken: bool
) -> None:
    """A smooth "Red rock" was bound to "fractured rock with open cracks" without a look."""
    from test_studio_visuals import VIDEO, _base, sidecar

    world.generation(False)
    world.catalog = CATALOG
    world.need("Wall clock")
    world.run(4)
    world.catalog, world.missing = {}, missing
    need = {
        "requirement_key": "clock", "concept": "Cracked wall clock", "category": "prop",
        "scene_ids": ["S1"], "features": ["open cracks"],
    }  # fmt: skip
    with world.lab.engine.begin() as conn:
        _base(conn, VIDEO)
        sidecar(conn, VIDEO, [need])
        visuals.sync_requirements(conn, VIDEO, datetime.now(UTC))
        demand = conn.execute(
            text("SELECT demand_id FROM visual_requirement WHERE video_id = :v"), {"v": VIDEO}
        ).scalar_one()
    assert demand is not None  # the name alone no longer binds it
    world.run(4)
    assert world.reason(demand) == (("satisfied", None) if taken else ("open", "no_catalog_model"))


def test_every_question_fits_a_strict_router() -> None:
    """OpenAI refuses a schema whose fields are not all required."""
    for schema in (looks.Look, looks.DetailLook, looks.DrawingLook, demand_search.Names):
        asked = schema.model_json_schema()
        assert set(asked["required"]) == set(asked["properties"])


def test_what_no_model_should_show_keeps_its_picture(world: World) -> None:
    world.catalog = CATALOG
    world.names |= {"names": ["wall clock"], "single_object": False}
    demand = world.need("A crowd at the wall clock")
    world.run(3)
    assert world.reason(demand) == ("open", "not_a_single_object")
    assert world.models() == []


def test_an_object_no_catalog_has_ends_with_a_reason(world: World) -> None:
    world.generation(False)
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


def _dense(triangles: int) -> bytes:
    """A model of ``triangles`` copies of one triangle: over the budget, otherwise well formed."""
    buf = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0) * triangles
    document = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [{"buffer": 0, "byteLength": len(buf)}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": triangles * 3, "type": "VEC3"}
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
    }
    raw = json.dumps(document).encode()
    raw += b" " * (-len(raw) % 4)
    head = struct.pack("<4s4I", b"glTF", 2, 28 + len(raw) + len(buf), len(raw), 0x4E4F534A)
    return head + raw + struct.pack("<2I", len(buf), 0x004E4942) + buf


@pytest.mark.parametrize("ending", ["fits", "too slow", "cancelled", "keeps dying"])
def test_a_catalog_model_over_the_budget_is_shrunk_on_its_own_lane(
    world: World, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    from test_studio_visuals import VIDEO

    world.generation(False)
    world.catalog, world.file = {"wall_clock": CATALOG["wall_clock"]}, _dense(50_001)
    asked: list[dict[str, int]] = []

    def shrink(_data: bytes, **limits: int) -> tuple[bytes, dict[str, Any]]:
        asked.append(limits)
        if ending == "cancelled":
            with world.lab.engine.begin() as conn:
                job = conn.execute(text("SELECT id FROM visual_asset_job WHERE kind = 'acquire'"))
                jobs.cancel(conn, job_id=job.scalar_one(), actor=OWNER, now=datetime.now(UTC))
        if ending in ("too slow", "cancelled"):  # a cancelled job stays cancelled either way
            raise sculta.BuildError("hullyeah.timeout", "it takes too long")
        return glb(), {"optimizer": "hullyeah", "triangles_before": 50_001}

    monkeypatch.setattr(engines, "within_contract", shrink)
    clock = world.video_need("Wall clock")
    world.run(4)
    # The passes queue the shrink and never run it; no Video waits for it.
    assert world.reason(clock) == ("open", "model_optimizing") and not asked
    with world.lab.engine.begin() as conn:
        assert visuals.models_pending(conn, VIDEO, 1, datetime.now(UTC)) == []
        if ending == "keeps dying":  # each earlier run ended with the process
            conn.execute(text("UPDATE visual_asset_job SET result = result || '{\"runs\": 3}'"))
    assert jobs.optimize_one(world.deps) and not jobs.optimize_one(world.deps)
    world.run(6)
    if ending == "fits":
        assert asked == [{"seconds": 45 * 60, "nice": 10, "max_triangles": 50_000}]
        assert world.reason(clock)[0] == "satisfied"
        (model,) = world.models()
        optimization = model.manifest["acquired"]["optimization"]
        assert optimization["triangles_before"] == 50_001 and optimization["triangles_after"] == 1
        assert optimization["source_sha256"] != hashlib.sha256(glb()).hexdigest()
    else:
        assert world.models() == []
        assert world.reason(clock) == ("open", "no_catalog_model")
        with world.lab.engine.connect() as conn:
            status = conn.execute(text("SELECT status FROM visual_asset_job")).scalar_one()
        assert status == {"too slow": "needs_action", "keeps dying": "failed"}.get(ending, ending)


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
        # Still searching when the wait ends: generating the model gets its own 20 minutes.
        late = NOW + timedelta(minutes=46)
        assert visuals.models_pending(conn, VIDEO, 1, late) == waiting
        assert visuals.models_pending(conn, VIDEO, 1, late + timedelta(minutes=19)) == waiting
        assert visuals.models_pending(conn, VIDEO, 1, late + timedelta(minutes=21)) == []


@pytest.mark.parametrize(
    ("writer", "vendor"), [("gpt-5.6-luna", "OpenAI"), ("qwen/qwen3.8-max", None)]
)
def test_a_model_no_catalog_has_is_generated_and_then_reused(
    world: World, writer: str, vendor: str | None
) -> None:
    world.writer = writer  # terms nobody read are recorded as such and stop nothing
    world.catalog = CATALOG
    demand = world.need("Angklung")
    world.run(6)
    assert world.reason(demand) == ("satisfied", None)
    (model,) = world.models()
    assert (model.status, model.license_id) == ("approved", "LicenseRef-VideoEngines-Generated")
    made = model.manifest["procedural"]
    assert (made["engine"], made["recipe_model"], made["copyright"], made["attempts"]) == (
        "sculta",
        world.writer,
        "not_asserted",
        1,
    )
    assert (made["terms"] or {}).get("vendor") == vendor
    with world.lab.engine.connect() as conn:
        roles = set(conn.execute(text("SELECT role FROM visual_asset_file")).scalars())
    assert "source" in roles  # the recipe stays with the model
    again = world.need("An angklung", category="science.instruments")
    world.run(2)
    assert world.reason(again)[0] == "satisfied"
    assert len(world.models()) == 1 and len(world.asked) == 1


@pytest.mark.parametrize(
    ("name", "later", "aka", "recipe"),
    [
        ("Egg", "A boiled chicken egg", ["egg", "chicken egg"], "egg.sculta"),
        ("Candle", "A lit candle", ["candle"], "candle.sculta"),
        ("Rock", "A boulder on the beach", ["rock", "boulder"], "rock.sculta"),
    ],
)
def test_a_rough_library_model_is_replaced_by_a_reviewed_recipe(
    world: World, name: str, later: str, aka: list[str], recipe: str
) -> None:
    """A low-poly egg stood for every egg until a smooth one could be made without a model call."""
    world.generation(False)
    world.catalog = {name.lower(): {"name": name}}
    world.look = {**GOOD, "detail": "low_poly"}
    first = world.need(name)
    world.run(4)
    assert world.reason(first)[0] == "satisfied" and len(world.models()) == 1
    world.generation(True)
    world.catalog = {}
    world.look = GOOD
    world.names |= {"names": aka}
    world.build = glb(2)
    second = world.need(later, category="science.biology")
    world.run(6)
    assert world.reason(second) == ("satisfied", None)
    _rough, smooth = world.models()
    assert smooth.manifest["procedural"]["reviewed_recipe"] == recipe and not world.asked
    third = world.need(name, category="science.biology")
    world.run(3)
    assert world.reason(third)[0] == "satisfied" and len(world.models()) == 2


def test_three_refused_recipes_end_it_and_the_owner_may_try_again(world: World) -> None:
    world.preview = {**GOOD, "detail": "primitive", "problems": ["no tubes"]}
    demand = world.video_need("A bamboo angklung")  # one a Video still needs when reopened
    world.run(10)
    assert world.reason(demand) == ("open", "model_generation_failed")
    assert world.models() == []
    assert [len(p.get("refused_attempts", [])) for p in world.asked] == [0, 1, 2]
    assert world.asked[1]["refused_attempts"][0] == {
        "code": "model.primitive",
        "detail": "the preview was refused; no tubes",
    }
    world.preview = GOOD
    with world.lab.engine.begin() as conn:
        visuals.set_state(conn, demand, "open", OWNER, NOW, "try again")
    world.run(6)
    assert world.reason(demand)[0] == "satisfied"


def test_a_generated_model_that_renders_wrong_is_never_approved(world: World) -> None:
    world.look = {**GOOD, "object_matches": False}
    demand = world.need("Angklung")
    world.run(14)
    assert world.reason(demand) == ("open", "model_generation_failed")
    assert [m.status for m in world.models()] == ["draft"]
    assert len(world.asked) == 3


@pytest.mark.parametrize(
    ("change", "factuality", "reason", "calls"),
    [
        ({"recipe": {"suitable": False, "parts": [], "recipe": "", "motion": "",
                     "moments": []}}, "any",
         "not_a_single_object", 1),
        ({}, "documentary", "needs_documentary_source", 0),
    ],
)  # fmt: skip
def test_what_must_not_be_generated_keeps_its_picture(
    world: World, change: dict[str, Any], factuality: str, reason: str, calls: int
) -> None:
    for name, value in change.items():
        setattr(world, name, value)
    demand = world.need("Angklung", factuality=factuality)
    world.run(6)
    assert world.reason(demand) == ("open", reason)
    assert world.models() == [] and len(world.asked) == calls


def test_without_a_router_the_demand_says_what_to_configure(world: World) -> None:
    world.deps = replace(world.deps, recipe_router=None)
    demand = world.need("Angklung")
    world.run(6)
    assert world.reason(demand) == ("open", "generation_router_unconfigured")


def test_a_package_without_a_sidecar_still_asks_for_its_models(world: World) -> None:
    demand = world.video_need("A bamboo angklung")
    with world.lab.engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT r.requirement_key, r.concept, d.waiting_reason FROM visual_requirement r "
                "JOIN visual_demand d ON d.id = r.demand_id WHERE d.id = :d"
            ),
            {"d": demand},
        ).one()
    assert tuple(row) == ("model-s1", "A bamboo angklung", "no_compatible_asset")


def _files(world: World) -> set[str]:
    with world.lab.engine.connect() as conn:
        return set(conn.execute(text("SELECT relative_path FROM visual_asset_file")).scalars())


@pytest.mark.parametrize(
    ("form", "motion", "builder"),
    [("plant", "", "rootcause"), ("terrain", "", "rootcause"), ("object", "shake", "sculta")],
)
def test_each_need_goes_to_its_engine(world: World, form: str, motion: str, builder: str) -> None:
    world.names["form"] = form
    world.names["single_object"] = form != "terrain"  # a dune field is many dunes
    world.recipe["motion"] = motion
    demand = world.need("Angklung")
    world.run(6)
    assert world.reason(demand) == ("satisfied", None)
    (model,) = world.models()
    assert model.manifest["procedural"]["engine"] == builder
    assert ("source/motion.bd" in _files(world)) is bool(motion)


@pytest.mark.parametrize(
    ("kind", "frame", "path"),
    [
        ("render", {}, stills.PORTRAIT),
        ("render", {"width": 1920, "height": 1080}, stills.LANDSCAPE),
        ("model", {}, None),  # a scene that turns its model asks for no still
    ],
)
def test_a_render_scene_gets_the_still_of_its_frame(
    world: World, kind: str, frame: dict[str, int], path: str | None
) -> None:
    world.video_need("A bamboo angklung", kind, **frame)
    world.run(8)
    assert {f for f in _files(world) if f.startswith("render/")} == ({path} if path else set())
    assert world.drawn == ([stills.SIZES[path]] if path else [])


@pytest.mark.parametrize("works", [True, False])
def test_the_package_waits_for_its_still_and_never_for_a_failed_one(
    world: World, monkeypatch: pytest.MonkeyPatch, works: bool
) -> None:
    """The model arrived four seconds before its still once, and the scene lost the still."""
    monkeypatch.setenv("VE_VISUAL_JOBS_ENABLED", "1")
    from test_studio_visuals import VIDEO

    packages = text("SELECT count(*) FROM studio_task WHERE kind = 'package'")
    draw = stills.render_one
    monkeypatch.setattr(stills, "render_one", lambda *_: None)
    world.video_need("A bamboo angklung", "render")
    world.run(8)
    now = datetime.now(UTC)
    with world.lab.engine.begin() as conn:
        assert stills.pending(conn, VIDEO, now) == ["A bamboo angklung"]
        assert conn.execute(packages).scalar_one() == 0
        assert stills.pending(conn, VIDEO, now + stills.WAIT + timedelta(minutes=1)) == []
    if not works:

        def broken(*_: Any, **__: Any) -> bytes:
            raise sculta.BuildError("jolteon.timeout", "it takes too long")

        monkeypatch.setattr(engines, "render", broken)
    draw(world.deps, now)
    with world.lab.engine.begin() as conn:
        assert visuals.release_waiting(conn, now) == 1
        assert conn.execute(packages).scalar_one() == 1
        recorded = conn.execute(
            text("SELECT detail->>'reason_code' FROM visual_asset_validation WHERE result = 'warn'")
        ).scalars()
        assert list(recorded) == ([] if works else ["jolteon.timeout"])
    assert (stills.PORTRAIT in _files(world)) is works


def test_a_retried_package_gets_the_drawing_that_came_while_it_was_held(world: World) -> None:
    """The input was frozen when the task was queued, so a retry kept failing for the picture."""
    from test_studio_visuals import VIDEO

    world.video_need("A bamboo angklung", "vector")
    with world.lab.engine.begin() as conn:
        task = conn.execute(
            text(
                "INSERT INTO studio_task (video_id, kind, status, hold_reason, max_attempts, input)"
                " SELECT video_id, 'package', 'hold', 'no visual for S1', 1, jsonb_build_object("
                "'video_id', video_id, 'video_revision', video_revision) FROM studio_video "
                "WHERE video_id = :v RETURNING task_id"
            ),
            {"v": VIDEO},
        ).scalar_one()
    world.run(8)
    with world.lab.engine.begin() as conn:
        retry_studio_task(conn, task, reason="The drawing is there", actor=OWNER)
        row = conn.execute(
            text("SELECT status, input FROM studio_task WHERE task_id = :t"), {"t": task}
        ).one()
    assert row.status == "queued"
    assert len(row.input["visual_bindings"]) == 1


@pytest.mark.parametrize(
    ("concept", "recipe", "actions"),
    [
        (
            "Earth-Moon system with an ocean layer",
            "earth_moon.sculta",
            ("Moon moves along orbit", "ocean bulge follows the Moon"),
        ),
        ("Funnel-shaped bay", "funnel_bay.sculta", ("water rises in the bay",)),
        ("Funnel-shaped tidal bay", "funnel_bay.sculta", ("water rises in the bay",)),
    ],
)
def test_a_moving_object_comes_from_a_reviewed_recipe_without_a_model_call(
    world: World, concept: str, recipe: str, actions: tuple[str, ...]
) -> None:
    """Tide scenes need the Moon to orbit and the bay water to rise; no model call is made."""
    world.build = glb(3)
    world.names["single_object"] = False  # the router calls a system of two bodies many objects
    demand = world.need(concept, actions=actions)
    world.run(8)
    assert world.reason(demand)[0] == "satisfied" and not world.asked
    (model,) = world.models()
    assert model.manifest["actions"] == list(actions)
    assert model.manifest["procedural"]["reviewed_recipe"] == recipe
    # A longer wording still holds every word of the known name.
    assert generation.reviewed_motion([f"{concept} seen from above"]) == recipe.removesuffix(
        ".sculta"
    )


@pytest.mark.parametrize(
    ("concept", "form", "action"),
    [("Wall clock", "object", "pendulum swings"), ("Narrow river delta", "terrain", "water rises")],
)
def test_a_need_for_movement_is_generated_and_looked_at(
    world: World, concept: str, form: str, action: str
) -> None:
    """The catalog's clock stands still, so it cannot show that the pendulum swings.

    A landform whose water rises is built as a schematic block with Sculta, not by RootCause.
    """
    world.catalog = CATALOG
    world.recipe["motion"] = "swing"
    world.names["form"] = form
    clock = world.need(concept, actions=(action,))
    world.run(8)
    assert world.reason(clock)[0] == "satisfied"
    (model,) = world.models()
    assert model.manifest["actions"] == [action]
    assert world.asked[0]["required_movement"] == [action]
    assert ("landform_note" in world.asked[0]) is (form == "terrain")


def test_a_rigid_spin_takes_the_still_catalog_model(world: World) -> None:
    """The catalog's model stands still, and so does the one asked to turn whole about its axis."""
    world.catalog = CATALOG
    world.names |= {"names": ["wall clock", "jam dinding"]}
    clock = world.need("Jam dinding", actions=("clock spins about its axis",))
    world.run(6)
    assert world.reason(clock)[0] == "satisfied"
    (model,) = world.models()
    assert (model.name, model.status) == ("Wall Clock", "approved")
    assert "actions" not in model.manifest and not world.asked


def test_a_rigid_spin_is_made_as_a_still_model(world: World) -> None:
    """A whole-object spin needs no moving parts: the recipe is asked for no movement."""
    world.catalog = CATALOG
    demand = world.need("Seismograph", actions=("drum berputar pelan",))
    world.run(10)
    assert world.reason(demand)[0] == "satisfied"
    (model,) = world.models()
    assert "actions" not in model.manifest
    (asked,) = world.asked
    assert asked["required_movement"] == []


@pytest.mark.parametrize(
    ("motion", "form", "reason", "refused"),
    [
        ("", "object", "model_generation_failed", ("motion.missing", "needs a motion script")),
        ("swing", "object", "model_generation_failed", ("motion.wrong", "never reaches")),
        ("crash", "object", "model_generation_failed", ("motion.wrong", "arm and post")),
        ("", "plant", "movement_not_possible", None),
    ],
)
def test_a_movement_nobody_can_show_ends_with_a_reason(
    world: World, motion: str, form: str, reason: str, refused: tuple[str, str] | None
) -> None:
    world.recipe["motion"] = motion
    world.names["form"] = form
    world.motion |= {"together": False, "problems": ["the pestle never reaches the mortar"]}
    demand = world.need("Rice pounder", actions=("pestle falls",))
    world.run(14)
    assert world.reason(demand) == ("open", reason)
    # The still model is not taken instead, and the next recipe is told what was wrong.
    assert world.models() == [] and len(world.asked) == (3 if refused else 0)
    if refused:
        (first,) = world.asked[1]["refused_attempts"]
        assert first["code"] == refused[0] and refused[1] in first["detail"]


def test_a_movement_nobody_can_show_falls_back_to_the_still_catalog_model(world: World) -> None:
    """After the attempts are used up the catalog's model is taken, and the scene never waits on."""
    world.catalog = {"rice_pounder": {"name": "Rice Pounder"}}
    world.names |= {"names": ["rice pounder", "lesung"]}
    world.recipe["motion"] = "swing"
    world.motion |= {"together": False, "problems": ["the pestle never reaches the mortar"]}
    demand = world.need("Rice pounder", actions=("pestle falls",))
    world.run(20)
    assert world.reason(demand) == ("satisfied", None)
    (model,) = world.models()
    assert (model.name, model.status) == ("Rice Pounder", "approved")
    assert "actions" not in model.manifest and len(world.asked) == 3


def test_a_refused_motion_is_corrected_without_another_model(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The model that passed keeps its recipe and its look; only the clip is written again."""
    first = {**world.recipe, "motion": "crash"}
    answers = iter([first, {**first, "recipe": "", "motion": "swing"}])
    see, steps = world.see, list[str]()

    def write(payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
        world.asked.append(payload)
        return next(answers), world.writer

    def look(step: str, *rest: Any) -> dict[str, Any]:
        steps.append(step)
        return see(step, *rest)

    world.deps = dataclasses.replace(world.deps, recipe_router=write, look_router=look)
    demand = world.need("Rice pounder", actions=("pestle falls",))
    world.run(14)
    assert world.reason(demand)[0] == "satisfied"
    assert world.asked[1]["model_passed"] and world.asked[1]["previous_motion"] == "crash"
    assert world.asked[1]["refused_attempts"][0]["code"] == "motion.collision"
    assert steps.count("look_at_recipe") == 1


@pytest.mark.parametrize("path", ["library", "candidate"])
def test_a_quarantined_model_is_replaced_without_a_person(world: World, path: str) -> None:
    demand = world.video_need("A bamboo angklung")
    world.run(6)
    assert world.reason(demand)[0] == "satisfied"
    with world.lab.engine.connect() as conn:
        version = conn.execute(text("SELECT satisfied_version_id FROM visual_demand")).scalar_one()
        candidate = conn.execute(text("SELECT id FROM visual_demand_candidate")).scalar_one()
    world.recipe = {**world.recipe, "recipe": "x = 2"}
    base = "/v1/owner/visual-assets"
    if path == "library":
        url, body = f"{base}/versions/{version}/quarantine", {"reason": "the tubes are missing"}
    else:
        url = f"{base}/demands/candidates/{candidate}/decision"
        body = {"decision": "quarantined", "reason": "the tubes are missing"}
    assert world.lab.client.post(url, json=body, headers=HEADERS).status_code == 200
    assert world.reason(demand) == ("open", "no_compatible_asset")
    world.build = glb(2)
    world.run(8)
    assert world.reason(demand)[0] == "satisfied"
    assert [m.status for m in world.models()] == ["quarantined", "approved"]


@pytest.mark.parametrize("fault", [{"indecent": True}, {"recognisable": False}])
def test_a_drawing_a_viewer_would_misread_goes_back_to_its_author(
    world: World, fault: dict[str, bool]
) -> None:
    seen = world.first_sight
    world.first_sight = {**seen, **fault, "without_labels": "something else entirely"}
    demand = world.video_need("A lower leg cut open, showing its nerve", "vector")
    world.run(4)
    assert world.models() == [] and world.reason(demand)[0] == "open"
    refused = world.asked[-1]["refused_attempts"][0]
    assert refused["code"] == "model.misread" and "something else entirely" in refused["detail"]
    world.first_sight = seen
    world.run(4)
    assert world.reason(demand) == ("satisfied", None)


def test_two_illustrations_are_written_side_by_side(world: World) -> None:
    """A Video waits for its slowest drawing, not for all of them one after the other."""
    both = threading.Barrier(2)

    def write(payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
        both.wait(timeout=5)  # breaks, and fails the job, when the calls come one at a time
        return world.write(payload)

    world.deps = dataclasses.replace(
        world.deps, recipe_router=write, settings=VisualAssetSettings(jobs_interval_seconds=0.1)
    )
    demands = [
        world.need(f"The layers of {what}, cut open", category="vector-portrait", formats=("png",))
        for what in ("the Earth", "the atmosphere")
    ]
    for _ in demands:
        jobs.tick(world.deps)  # one pass turns one need into a job

    async def work() -> None:
        stop = asyncio.Event()
        running = asyncio.create_task(jobs.run_generators(world.deps, stop))
        for _ in range(100):
            await asyncio.sleep(0.1)
            if len(world.models()) == 2:
                break
        stop.set()
        await running

    asyncio.run(work())
    assert len(world.models()) == 2 and not both.broken
    jobs.tick(world.deps)
    assert [world.reason(demand)[0] for demand in demands] == ["satisfied"] * 2


def test_a_drawing_is_made_once_and_reused_for_the_same_description(world: World) -> None:
    def need(concept: str) -> UUID:
        return world.need(concept, category="vector-portrait", formats=("png",))

    demand = world.video_need("The layers of the Earth, cut open, with labels", "vector")
    world.run(4)
    assert world.reason(demand) == ("satisfied", None)
    again = need("The layers of the Earth, cut open, with labels")
    world.run(2)
    assert world.reason(again)[0] == "satisfied"
    assert len(world.models()) == 1 and len(world.asked) == 1
    other = need("The layers of the atmosphere, cut open, with labels")
    world.run(4)
    assert world.reason(other) == ("satisfied", None)
    assert len(world.models()) == 2


@pytest.mark.parametrize("works", [True, False])
def test_a_choreographed_drawing_is_made_in_layers_or_stays_a_still(
    world: World, works: bool
) -> None:
    beat = {
        "moves": "seafloor", "action": "jumps up", "from": "level", "to": "higher",
        "purpose": "The ground lifts the water.", "cue": "Dasar laut naik",
    }  # fmt: skip
    picture = "The sea, cut open"
    world.scene = {
        "narration": "Dasar laut naik.",
        "visual": {"type": "vector", "picture": picture, "choreography": [beat]},
    }
    still = {"dx": 0, "dy": 0, "turn": 0, "scale": 1, "opacity": 1}
    answer = {
        "suitable": True, "background": "#102030",
        "layers": [
            {"name": n, "script": f"{n} = 1", "depth": 0, "pivot": [4, 4], **still}
            for n in ("water", "floor")
        ],
        "motions": [
            {"beat": 1, "layer": "floor", **still, "dy": -300 if works else 0,
             "ease": "out", "path": "straight", "times": 0}
        ],
    }  # fmt: skip

    def write(payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
        world.asked.append(payload)
        return answer, world.writer

    shapes: dict[str, list[float]] = {}
    played: list[Any] = []

    def look(step: str, payload: dict[str, Any], picture: bytes | None) -> dict[str, Any]:
        with Image.open(io.BytesIO(picture or b"")) as image:
            shapes.setdefault(step, []).append(image.width / image.height)
        if step == "look_at_motion":
            played.append(payload["played"])
        return world.see(step, payload, picture)

    world.deps = dataclasses.replace(world.deps, recipe_router=write, look_router=look)
    demand = world.video_need(picture, "vector")
    world.run(10)
    # Either way the scene has its drawing; only one that was seen to move says that it does.
    assert world.reason(demand)[0] == "satisfied"
    assert world.asked[0]["beats"][0]["action"] == "jumps up"
    (made,) = world.models()
    files = _files(world)
    if works:
        assert made.manifest["actions"] == ["seafloor jumps up"] and len(world.asked) == 1
        # The description names the state before too, so the last look sees every state.
        assert shapes["look_at_recipe"] == shapes["look_at_motion"]
        # The look is told which layer moves and how often, as a shake is seen only at its peak.
        assert played == [[{"beat": 1, "layer": "floor", "times": 0}]]
        assert {"motion.json", "layers/00-water.png", "layers/01-floor.png"} <= files
        pictures = [f for f in files if f.endswith(".png") and not f.startswith("layers/")]
        assert len(pictures) == 1, "a compose@2 scene takes the one finished picture"
    else:
        assert "moves nothing" in made.manifest["motion_refused"]["reason"]
        assert "actions" not in made.manifest and "motion.json" not in files
        assert len(world.asked) == 3
