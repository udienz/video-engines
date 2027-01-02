"""Requirements and demands: reuse, dedup, incompatibility, fulfilment, resume, frozen bindings.

These tests exercise the module against a migrated PostgreSQL database, with rows inserted
directly, so a failure names the resolver rule that broke rather than a fixture helper.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Connection, Engine, text

from ve_api.studio import visuals, workflow
from ve_api.visual_assets import registry
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.execution.transitions import utcnow

pytestmark = pytest.mark.integration

VIDEO = "celeng_id_short_one"
OTHER = "celeng_id_short_two"
SLUG = "celeng"


@pytest.fixture(autouse=True)
def visual_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests cover the gate and its demands, so both switches are on.

    A deployment that has not opted in keeps them off; ``test_the_gate_is_inert_when_it_is_off``
    covers that side.
    """
    monkeypatch.setenv("VE_VISUAL_ASSETS_ENABLED", "1")
    monkeypatch.setenv("VE_VISUAL_ASSET_DEMANDS_ENABLED", "1")


@pytest.fixture
def conn(engine: Engine) -> Iterator[Connection]:
    with engine.begin() as connection:
        _base(connection, VIDEO)
        _base(connection, OTHER, revision=1)
        yield connection


def _base(conn: Connection, video_id: str, revision: int = 1) -> None:
    family_id = "fam_one" if video_id == VIDEO else "fam_two"
    family_slug = SLUG if video_id == VIDEO else "celeng-two"
    conn.execute(
        text(
            "INSERT INTO studio_preset (preset_key, title, brand_id, format, defaults, source_sha) "
            "VALUES ('short_story', 'Story', 'brand', 'short', '{}'::jsonb, 'x') "
            "ON CONFLICT DO NOTHING"
        )
    )
    conn.execute(
        text(
            "INSERT INTO studio_topic (topic_id, title, brand_id) VALUES ('top', 'Top', 'brand') "
            "ON CONFLICT DO NOTHING"
        )
    )
    conn.execute(
        text(
            "INSERT INTO studio_family (family_id, family_slug, title, topic_id) "
            "VALUES (:f, :slug, 'Celeng', 'top') ON CONFLICT (family_id) DO NOTHING"
        ),
        {"f": family_id, "slug": family_slug},
    )
    conn.execute(
        text(
            "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
            "preset_key, mode, editorial_status, video_revision, gate_policy) VALUES "
            "(:v, :f, 'id', 'short', 'one', 'short_story', 'automatic', 'in_review', :r, "
            "'{}'::jsonb)"
        ),
        {
            "v": video_id,
            "f": family_id,
            "r": revision,
        },
    )
    conn.execute(
        text(
            "INSERT INTO studio_gate (video_id, video_revision, gate, status, decided_by) "
            "VALUES (:v, :r, 'script_review', 'auto', 'studio-policy')"
        ),
        {"v": video_id, "r": revision},
    )


def sidecar(
    conn: Connection, video_id: str, requirements: list[dict[str, Any]], *, named: bool = False
) -> None:
    version = {"contract": "visual-requirements@1"} if named else {"schema_version": 1}
    body = json.dumps({**version, "requirements": requirements})
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES ('video', :v, 'visual-requirements.json', "
            "(SELECT coalesce(max(version), 0) + 1 FROM studio_document WHERE scope_id = :v "
            "AND path = 'visual-requirements.json'), 'visual_requirements', 'application/json', :b, encode(sha256(convert_to(:b, 'UTF8')), 'hex'), 'system:studio')"
        ),
        {"v": video_id, "b": body},
    )


def asset(
    conn: Connection,
    slug: str,
    *,
    category: str = "character",
    tags: list[str] | None = None,
    format: str = "glb",
    manifest: dict[str, Any] | None = None,
    status: str = "approved",
    size: int = 11,
    source_id: UUID | None = None,
) -> tuple[UUID, UUID]:
    if source_id is None:
        source_id = conn.scalar(
            text(
                "INSERT INTO visual_asset_source (license_id, commercial_use, derivative_allowed, verification_status) "
                "VALUES ('CC0-1.0',true,true,'verified') RETURNING id"
            )
        )
    asset_id = conn.execute(
        text(
            "INSERT INTO visual_asset (slug, name, category, tags) "
            "VALUES (:s, :s, :c, :t) RETURNING id"
        ),
        {"s": slug, "c": category, "t": tags or []},
    ).scalar_one()
    artifact_id = conn.execute(
        text(
            "INSERT INTO artifact (artifact_type, storage_provider, object_key, size_bytes, "
            "sha256,state,promoted_at) VALUES ('studio.asset', 'primary', :k, :size, :sha,'PROMOTED',now()) RETURNING id"
        ),
        {"k": f"visual/{slug}@{size}", "size": size, "sha": f"{size:064d}"},
    ).scalar_one()
    version_id = conn.execute(
        text(
            "INSERT INTO visual_asset_version (asset_id, version, artifact_id, sha256, format, "
            "manifest, status, created_by, source_id) VALUES (:a, 1, :art, :sha, :f, "
            "CAST(:m AS jsonb), :s, 'test', :source) RETURNING id"
        ),
        {
            "source": source_id,
            "a": asset_id,
            "art": artifact_id,
            "sha": f"{size:064d}",
            "f": format,
            "m": json.dumps(manifest or {}),
            "s": status,
        },
    ).scalar_one()
    conn.execute(
        text(
            "INSERT INTO visual_asset_file (version_id, role, relative_path, artifact_id, sha256, "
            "bytes) VALUES (:v, 'model', :p, :a, :sha, :size)"
        ),
        {
            "v": version_id,
            "p": f"{slug}.{format}",
            "a": artifact_id,
            "sha": f"{size:064d}",
            "size": size,
        },
    )
    return asset_id, version_id


def timun(features: list[str] | None = None) -> dict[str, Any]:
    return {
        "requirement_key": "timun",
        "concept": "Timun Mas escaping the giant",
        "category": "character",
        "scene_ids": ["S1"],
        "required": True,
        "features": features if features is not None else ["green dress"],
        "actions": ["run"],
    }


def demands(conn: Connection) -> list[Any]:
    return conn.execute(text("SELECT * FROM visual_demand ORDER BY created_at")).all()


def requirements(conn: Connection, video_id: str = VIDEO) -> list[Any]:
    return conn.execute(
        text("SELECT * FROM visual_requirement WHERE video_id = :v ORDER BY requirement_key"),
        {"v": video_id},
    ).all()


def test_two_videos_with_the_same_need_share_one_demand(conn: Connection) -> None:
    sidecar(conn, VIDEO, [timun()])
    sidecar(conn, OTHER, [timun()])
    first = visuals.sync_requirements(conn, VIDEO, utcnow())
    second = visuals.sync_requirements(conn, OTHER, utcnow())
    assert (first["demands"], second["demands"]) == (1, 1)
    rows = demands(conn)
    assert len(rows) == 1  # deduplicated by compatibility, not by Video
    linked = conn.execute(
        text("SELECT count(*) FROM visual_requirement WHERE demand_id = :d"),
        {"d": rows[0].id},
    ).scalar_one()
    assert linked == 2
    ready, blocked = visuals.gate(conn, VIDEO, 1)
    assert (ready, blocked[0]["requirement_key"]) == (False, "timun")


def test_new_words_for_the_same_need_are_resolved_again(conn: Connection) -> None:
    """A revised picture keeps no version chosen for its old words; the same words keep theirs."""
    _, version = asset(conn, "timun-mas", tags=["green dress"], manifest={"actions": ["run"]})
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    conn.execute(text("UPDATE visual_requirement SET resolved_version_id = :v"), {"v": version})

    def pinned(concept: str) -> Any:
        keep = conn.execute(text("SELECT * FROM visual_requirement")).one()
        fact = {
            "requirement_key": keep.requirement_key,
            "concept": concept,
            "category": keep.category,
            "scene_ids": keep.scene_ids,
            "shot_ids": keep.shot_ids,
            "required": keep.required,
            "projection": keep.projection,
            "style": keep.style,
            "features": keep.features,
            "actions": keep.actions,
            "factuality": keep.factuality,
            "preferred_formats": keep.preferred_formats,
            "continuity_key": keep.continuity_key,
            "source": keep.source,
        }
        visuals._upsert_requirement(conn, VIDEO, 1, fact, utcnow())
        return conn.execute(text("SELECT resolved_version_id FROM visual_requirement")).scalar_one()

    assert pinned("Timun Mas escaping the giant") == version
    assert pinned("A hard-boiled egg cut in half") is None


@pytest.mark.parametrize("named", [False, True])
def test_an_approved_exact_version_satisfies_without_a_demand(
    conn: Connection, named: bool
) -> None:
    source_id = conn.scalar(
        text(
            "INSERT INTO visual_asset_source (license_id, commercial_use, derivative_allowed) "
            "VALUES ('CC0-1.0',true,true) RETURNING id"
        )
    )
    _, version = asset(
        conn,
        "timun-mas",
        tags=["green dress", "long hair"],
        manifest={"actions": ["run"]},
        source_id=source_id,
    )
    brief = "A girl in a green dress"
    assert not visuals.planning_assets(conn, brief, "full-3d")
    conn.execute(
        text("UPDATE visual_asset_source SET verification_status='verified' WHERE id=:s"),
        {"s": source_id},
    )
    conn.execute(
        text(
            "UPDATE artifact SET state='PROMOTED', promoted_at=now() "
            "WHERE id=(SELECT artifact_id FROM visual_asset_version WHERE id=:v)"
        ),
        {"v": version},
    )
    assert visuals.planning_assets(conn, brief, "full-3d")[0]["features"] == [
        "green dress",
        "asset:timun-mas",
    ]
    assert not visuals.planning_assets(conn, brief, "cartoon-2d")
    (mixed,) = visuals.planning_assets(conn, brief, "auto")
    assert (mixed["preferred_formats"], mixed["projection"]) == (["glb"], "perspective")
    assert not visuals.planning_assets(conn, "Gelombang laut di malam hari", "auto")
    (unmatched,) = visuals.planning_assets(conn, "timun-mas", "full-3d")
    assert unmatched["name"] and unmatched["features"][-1].startswith("asset:")
    # Migrated legacy models have no descriptive tags, and a brief may be in another language:
    # full 3D lists them by name, and the resolver still checks category and actions.
    slug = "armchair-pillows-75987e27"
    _, chair = asset(
        conn,
        slug,
        category="prop",
        tags=["legacy-runtime"],
        manifest={"legacy": {"path": "chair.glb"}},
        size=12,
        source_id=source_id,
    )
    assert not visuals.planning_assets(conn, slug, "cartoon-2d")
    offered = visuals.planning_assets(conn, "Kursi empuk menunggu pembaca", "full-3d")
    assert [f"asset:{slug}"] in [entry["features"] for entry in offered]
    assert not visuals.planning_assets(conn, "Kursi empuk menunggu pembaca", "auto")
    (named_in_auto,) = visuals.planning_assets(conn, f"Use `{slug}`", "auto")
    assert named_in_auto["features"] == [f"asset:{slug}"]
    match = visuals.planning_assets(conn, f"Use `{slug}`", "full-3d")[0]
    assert match["features"] == [f"asset:{slug}"] and match["name"]
    spec = visuals.Spec(
        "chair", "prop", "perspective", "full-3d", tuple(match["features"]), (), "any", ("glb",)
    )
    found = visuals.find_reusable(conn, spec)
    assert found and found.row.version_id == chair
    # A model that stands still never shows a movement, also when the session names it exactly.
    assert match["actions"] == []
    assert not visuals.find_reusable(conn, replace(spec, actions=("bantal turun-naik",)))
    sidecar(conn, VIDEO, [timun()], named=named)
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    assert row.resolution == "reusable" and row.resolved_version_id is not None
    assert demands(conn) == []
    assert visuals.gate(conn, VIDEO, 1)[0] is True
    visuals.freeze(conn, VIDEO, 1, utcnow())
    conn.execute(
        text("UPDATE visual_asset_source SET verification_status='rejected' WHERE id=:s"),
        {"s": source_id},
    )
    assert not visuals.planning_assets(conn, brief, "full-3d")
    assert not visuals.find_reusable(conn, visuals.spec_of(row))
    assert any("licence" in problem for problem in visuals.verify(conn, VIDEO, 1))
    visuals.resolve_requirement(conn, row.id, utcnow())
    assert requirements(conn)[0].resolved_version_id is None


def test_a_need_resolved_to_a_model_nobody_saw_goes_to_the_reviewed_recipe(
    conn: Connection,
) -> None:
    """A 44-triangle egg of a curated import was chosen for every egg, and chosen again later."""
    asset(conn, "egg", category="prop", tags=["egg"], size=44)
    sidecar(
        conn,
        VIDEO,
        [
            {
                "requirement_key": "telur",
                "concept": "A whole boiled egg",
                "category": "prop",
                "scene_ids": ["S1"],
                "required": True,
                "features": [],
            }
        ],
    )
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    assert (row.resolution, row.resolved_version_id) == ("demand", None)
    # Once a model from the recipe is approved it is the one chosen, and nothing asks again.
    _, smooth = asset(
        conn, "egg-smooth", category="prop", tags=["egg"], size=45,
        manifest={"procedural": {"reviewed_recipe": "egg.sculta"}},
    )  # fmt: skip
    conn.execute(text("UPDATE visual_asset SET name = 'Egg' WHERE slug = 'egg-smooth'"))
    visuals.resolve_requirement(conn, row.id, utcnow())
    (row,) = requirements(conn)
    assert (row.resolution, row.resolved_version_id) == ("reusable", smooth)
    # A need that pins the rough egg by slug (the session read it in the shortlist) still accepts
    # the model made for it: attaching it to the demand used to crash on the missing slug.
    pinned = visuals.Spec(
        "A whole boiled egg", "prop", "any", None, ("asset:egg",), (), "any", ("glb",)
    )
    demand = visuals.demand_for(conn, pinned, utcnow())
    visuals.attach_candidate(conn, demand, smooth, visuals.ACTOR, utcnow())


def test_the_planning_shortlist_stays_bounded_and_ranks_what_the_brief_names(
    conn: Connection,
) -> None:
    """Every AI request carries the shortlist, so it must not grow with the whole catalog.

    A brief is matched by words, and a migrated legacy model carries no descriptive tag, so full 3D
    lists the other compatible models by name. That listing is capped: an inventory of 30 models
    reaches the session as 24 entries, and the one the brief names comes first.
    """
    for number in range(30):
        asset(
            conn,
            f"legacy-{number:02d}",
            category="prop",
            tags=["legacy-runtime"],
            manifest={"legacy": {"path": f"legacy-{number:02d}.glb"}},
            size=number + 1,
        )
    offered = visuals.planning_assets(conn, "Bangku taman di pagi hari", "full-3d")
    assert len(offered) == 24
    assert offered[0]["features"] == ["asset:legacy-00"]
    assert all(entry["name"] for entry in offered)


def test_a_requirement_that_names_no_feature_never_binds_an_unrelated_model(
    conn: Connection,
) -> None:
    """Category alone does not make an asset the thing the Video must show.

    A session may write a requirement with no ``features``. Matching only the category then bound
    whatever approved model the category happened to hold, so a wall painting resolved to a chair:
    the gate reported success and ``freeze`` pinned the wrong subject.
    """
    asset(
        conn,
        "kursi-kayu",
        category="prop",
        tags=["legacy-runtime"],
        manifest={"legacy": {"path": "chair.glb"}},
    )
    sidecar(
        conn,
        VIDEO,
        [
            {
                "requirement_key": "lukisan",
                "concept": "Lukisan dinding di atas meja",
                "category": "prop",
                "scene_ids": ["S1"],
                "required": True,
                "features": [],
            }
        ],
    )
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    assert row.resolved_version_id is None
    assert row.resolution != "reusable"
    # The asset's own name still reaches it, so no reuse is lost by the rule.
    sidecar(
        conn,
        OTHER,
        [
            {
                "requirement_key": "kursi",
                "concept": "Kursi kayu di sudut perpustakaan",
                "category": "prop",
                "scene_ids": ["S1"],
                "required": True,
                "features": [],
            }
        ],
    )
    visuals.sync_requirements(conn, OTHER, utcnow())
    (other,) = requirements(conn, OTHER)
    assert other.resolution == "reusable" and other.resolved_version_id is not None
    # Two models answer to one word: the one the concept names wins over the older one, so a
    # "Moon globe" is not drawn as the first "Moon-like rock" of the registry.
    asset(conn, "batu-mirip-bulan", category="astronomy", tags=["bulan"], size=21)
    _, globe = asset(conn, "bola-bulan", category="astronomy", tags=["bulan"], size=22)
    named = visuals.spec_of(
        SimpleNamespace(
            concept="Bola bulan dengan kawah", category="astronomy", projection="perspective",
            style=None, features=["bulan"], actions=[], factuality="any", preferred_formats=["glb"],
        )
    )  # fmt: skip
    found = visuals.find_reusable(conn, named)
    assert found is not None and found.row.version_id == globe


def test_a_draft_version_is_never_used(conn: Connection) -> None:
    asset(
        conn,
        "timun-draft",
        tags=["green dress"],
        manifest={"actions": ["run"]},
        status="draft",
    )
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    assert row.resolution == "demand"


def test_a_missing_feature_is_incompatible_and_keeps_the_demand_waiting(conn: Connection) -> None:
    _, version = asset(conn, "timun-near", tags=["long hair"], manifest={"actions": ["run"]})
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    with pytest.raises(UnprocessableError) as caught:
        visuals.satisfy(conn, row.demand_id, version, visuals.ACTOR, utcnow())
    assert "features:green dress" in str(caught.value)
    assert visuals.gate(conn, VIDEO, 1)[0] is False


def test_a_missing_action_is_incompatible(conn: Connection) -> None:
    _, version = asset(conn, "timun-still", tags=["green dress"], manifest={"actions": ["stand"]})
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    with pytest.raises(UnprocessableError) as caught:
        visuals.satisfy(conn, row.demand_id, version, visuals.ACTOR, utcnow())
    assert "actions:run" in str(caught.value)
    # Attaching it for review is refused with the same reason, before anyone reviews it.
    with pytest.raises(UnprocessableError) as attached:
        visuals.attach_candidate(conn, row.demand_id, version, visuals.ACTOR, utcnow())
    assert attached.value.code == "visual.asset_incompatible"
    assert conn.execute(text("SELECT count(*) FROM visual_demand_candidate")).scalar_one() == 0


@pytest.mark.parametrize(
    ("format", "moves", "resolution"),
    [
        ("glb", [], "demand"),  # it stands still, so it cannot explain the movement
        ("glb", ["wheel turns"], "demand"),  # it moves, but not the part the scene explains
        ("glb", ["heavy pestle lifts and drops"], "reusable"),
        ("png", [], "reusable"),  # a flat picture has no parts: the composition moves it whole
    ],
)
def test_a_need_for_movement_takes_only_a_model_that_shows_it(
    conn: Connection, format: str, moves: list[str], resolution: str
) -> None:
    asset(
        conn, "rice-pounder", category="prop", tags=["rice pounder"], format=format,
        manifest={"actions": moves} if moves else {},
    )  # fmt: skip
    need = {**timun([]), "category": "prop", "concept": "Rice pounder with a pestle"}
    sidecar(conn, VIDEO, [{**need, "actions": ["pestle rises and falls"]}])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    assert requirements(conn)[0].resolution == resolution


def test_a_rigid_spin_of_the_whole_object_takes_a_still_model(conn: Connection) -> None:
    """A still model has no moving parts; turning whole about one axis needs none."""
    _, version = asset(conn, "endurance-ring", category="prop", tags=["ring"], manifest={})
    assert visuals.moving_actions(["ring berputar pelan", "panel terbuka"]) == ["panel terbuka"]
    need = {
        **timun([]), "category": "prop", "concept": "Endurance ring",
        "features": ["ring"], "actions": ["ring berputar pelan"],
    }  # fmt: skip
    sidecar(conn, VIDEO, [need])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    assert (row.resolution, row.resolved_version_id) == ("reusable", version)
    assert visuals.gate(conn, VIDEO, 1)[0] is True


def test_approving_a_candidate_satisfies_and_packages_once(conn: Connection) -> None:
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    _, version = asset(conn, "timun-ok", tags=["green dress"], manifest={"actions": ["run"]})
    candidate = visuals.attach_candidate(conn, row.demand_id, version, visuals.ACTOR, utcnow())
    visuals.decide_candidate(conn, candidate, "approved", visuals.ACTOR, utcnow(), "matches")
    assert conn.execute(text("SELECT state FROM visual_demand")).scalar_one() == "satisfied"
    assert requirements(conn)[0].resolution == "satisfied"
    queued = conn.execute(
        text("SELECT count(*) FROM studio_task WHERE kind = 'package'")
    ).scalar_one()
    assert queued == 1
    # a repeated approval is refused with its reason, so a lost event cannot double a package
    with pytest.raises(ConflictError):
        visuals.satisfy(conn, row.demand_id, version, visuals.ACTOR, utcnow())
    again = conn.execute(
        text("SELECT count(*) FROM studio_task WHERE kind = 'package'")
    ).scalar_one()
    assert again == queued


def test_a_quarantined_fulfilling_version_reopens_and_blocks_again(conn: Connection) -> None:
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    _, version = asset(conn, "timun-ok", tags=["green dress"], manifest={"actions": ["run"]})
    visuals.satisfy(conn, row.demand_id, version, visuals.ACTOR, utcnow())
    conn.execute(
        text("UPDATE visual_asset_version SET status = 'quarantined' WHERE id = :v"),
        {"v": version},
    )
    visuals.reconcile_demand(conn, row.demand_id, utcnow())
    (reopened,) = demands(conn)
    # Searched for again by itself, not parked under a reason nothing acts on.
    assert (reopened.state, reopened.waiting_reason) == ("open", visuals.SEARCHING[0])
    assert requirements(conn)[0].resolution == "demand"
    assert visuals.gate(conn, VIDEO, 1)[0] is False


def _package_tasks(conn: Connection) -> list[tuple[str, list[str]]]:
    rows = conn.execute(
        text("SELECT status, input FROM studio_task WHERE kind = 'package' ORDER BY created_at")
    )
    return [
        (row.status, [b["version_id"] for b in row.input.get("visual_bindings", [])])
        for row in rows
    ]


@pytest.mark.parametrize("claimed", [False, True])
def test_a_withdrawn_version_leaves_the_package_and_is_replaced(
    conn: Connection, claimed: bool
) -> None:
    """Queued: made anew at once. Claimed: replaced when the runner sends it. Never held."""
    from ve_api.studio import materialize

    _, bad = asset(conn, "timun-bad", tags=["green dress"], manifest={"actions": ["run"]})
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    task = workflow.enqueue_package(conn, VIDEO, utcnow())
    assert task is not None and _package_tasks(conn) == [("queued", [str(bad)])]
    _, good = asset(conn, "timun-good", tags=["green dress"], manifest={"actions": ["run"]}, size=9)
    if claimed:
        conn.execute(text("UPDATE studio_task SET status = 'claimed'"))
    registry.change_status(
        conn, version_id=bad, target="quarantined", actor=visuals.ACTOR, reason="wrong",
        expected_status="approved",
    )  # fmt: skip
    visuals.withdraw(conn, bad, utcnow())
    if claimed:
        # The model is no longer handed out, and what the runner built with it is not sent.
        served = {item.path for item in materialize.build_manifest(conn, task)}
        assert not any("timun-bad" in path for path in served)
        attempt = SimpleNamespace(video_id=VIDEO)
        assert workflow.after_package(conn, attempt, {}, utcnow()) is None  # type: ignore[arg-type]
    old = "claimed" if claimed else "cancelled"
    assert sorted(_package_tasks(conn)) == [(old, [str(bad)]), ("queued", [str(good)])]
    assert visuals.verify(conn, VIDEO, 1) == []
    status = text("SELECT editorial_status FROM studio_video WHERE video_id = :v")
    assert conn.execute(status, {"v": VIDEO}).scalar_one() == "approved"


def test_scene_assets_without_a_sidecar_never_block(conn: Connection) -> None:
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES ('video', :v, 'scenes.json', 1, 'scenes', "
            "'application/json', :b, encode(sha256(convert_to(:b, 'UTF8')), 'hex'), 'system:studio')"
        ),
        {
            "v": VIDEO,
            "b": json.dumps(
                {
                    "language": "id",
                    "width": 1080,
                    "height": 1920,
                    "fps": 30,
                    "title": "x",
                    "scenes": [{"id": "S1", "narration": "a", "assets": ["Lilin bulat"]}],
                }
            ),
        },
    )
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    assert (row.source, row.required, row.resolution) == ("scenes", False, "made")
    assert demands(conn) == []
    assert visuals.gate(conn, VIDEO, 1)[0] is True


def test_bindings_freeze_the_exact_version_and_its_files(conn: Connection) -> None:
    _, version = asset(
        conn, "timun-ok", tags=["green dress"], manifest={"actions": ["run"]}, size=7
    )
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    frozen = visuals.freeze(conn, VIDEO, 1, utcnow())
    assert frozen[0]["version_id"] == str(version)
    (binding,) = visuals.bindings(conn, VIDEO, 1)
    assert binding.sha256 == f"{7:064d}" and binding.files[0]["bytes"] == 7
    assert visuals.verify(conn, VIDEO, 1) == []
    body = conn.execute(
        text(
            "SELECT body FROM studio_document WHERE scope_id = :v AND path = 'visual-bindings.json'"
        ),
        {"v": VIDEO},
    ).scalar_one()
    assert json.loads(body)["bindings"][0]["version_id"] == str(version)
    # a second freeze of the same revision is a no-op, not a second binding
    visuals.freeze(conn, VIDEO, 1, utcnow())
    assert len(visuals.bindings(conn, VIDEO, 1)) == 1
    # A revision that asks for something else replaces the pin; the same words keep it.
    _, other = asset(
        conn, "timun-lain", tags=["green dress", "red scarf"], manifest={"actions": ["run"]}, size=8
    )
    for features, expected in ((["green dress"], version), (["red scarf"], other)):
        sidecar(conn, VIDEO, [timun(features)])
        visuals.sync_requirements(conn, VIDEO, utcnow())
        visuals.freeze(conn, VIDEO, 1, utcnow())
        (binding,) = visuals.bindings(conn, VIDEO, 1)
        assert binding.version_id == expected
    # The same subject in one more scene is bound there too, not left as a plain drawing.
    sidecar(conn, VIDEO, [{**timun(["red scarf"]), "scene_ids": ["S1", "S9"]}])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    visuals.freeze(conn, VIDEO, 1, utcnow())
    (binding,) = visuals.bindings(conn, VIDEO, 1)
    assert (binding.version_id, binding.scene_ids) == (other, ["S1", "S9"])


def test_a_frozen_binding_carries_the_render_input_and_never_a_preview(conn: Connection) -> None:
    """A preview is a picture of the asset, not the asset: the bundle builder wants one image."""
    asset_id, version = asset(conn, "lampion-ok", category="prop", format="png", tags=["lampion"])
    conn.execute(
        text(
            "INSERT INTO visual_asset_file (version_id, role, relative_path, artifact_id, sha256, "
            "bytes) SELECT :v, 'image', 'image/lampion.png', artifact_id, sha256, bytes "
            "FROM visual_asset_file WHERE version_id = :v"
        ),
        {"v": version},
    )
    conn.execute(
        text(
            "INSERT INTO visual_asset_file (version_id, role, relative_path, artifact_id, sha256, "
            "bytes) SELECT :v, 'preview', 'preview/lampion.png', artifact_id, sha256, bytes "
            "FROM visual_asset_file WHERE version_id = :v AND role = 'image'"
        ),
        {"v": version},
    )
    sidecar(
        conn,
        VIDEO,
        [
            {
                "requirement_key": "lampion",
                "concept": "Lampion kertas",
                "category": "prop",
                "scene_ids": ["S1"],
                "required": True,
                "features": ["lampion"],
                "preferred_formats": ["png"],
            }
        ],
    )
    visuals.sync_requirements(conn, VIDEO, utcnow())
    assert requirements(conn)[0].resolved_version_id == version
    frozen = visuals.freeze(conn, VIDEO, 1, utcnow())
    files = frozen[0]["files"]
    assert sorted(f["role"] for f in files) == ["image", "model"]
    assert asset_id  # the binding points at the asset the version belongs to


def test_verify_reports_a_binding_whose_version_was_withdrawn(conn: Connection) -> None:
    _, version = asset(conn, "timun-ok", tags=["green dress"], manifest={"actions": ["run"]})
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    visuals.freeze(conn, VIDEO, 1, utcnow())
    conn.execute(
        text("UPDATE visual_asset_version SET status = 'deprecated' WHERE id = :v"), {"v": version}
    )
    problems = visuals.verify(conn, VIDEO, 1)
    assert problems and "deprecated" in problems[0]


def test_sync_is_idempotent_and_a_dropped_requirement_removes_only_itself(conn: Connection) -> None:
    sidecar(
        conn,
        VIDEO,
        [timun(), {**timun(), "requirement_key": "market", "category": "place", "features": []}],
    )
    visuals.sync_requirements(conn, VIDEO, utcnow())
    assert len(requirements(conn)) == 2
    sidecar_count = conn.execute(text("SELECT count(*) FROM studio_document")).scalar_one()
    assert sidecar_count == 1
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES ('video', :v, 'visual-requirements.json', 2, "
            "'visual_requirements', 'application/json', :b, "
            "encode(sha256(convert_to(:b, 'UTF8')), 'hex'), 'system:studio')"
        ),
        {"v": VIDEO, "b": json.dumps({"schema_version": 1, "requirements": [timun()]})},
    )
    visuals.sync_requirements(conn, VIDEO, utcnow())
    assert [row.requirement_key for row in requirements(conn)] == ["timun"]
    states = sorted(row.state for row in demands(conn))
    assert states == ["cancelled", "open"]  # the dropped need leaves no pending demand


def test_the_package_materializes_the_frozen_files_and_the_bindings_document(
    conn: Connection,
) -> None:
    from ve_api.studio import materialize

    _, version = asset(
        conn, "timun-ok", tags=["green dress"], manifest={"actions": ["run"]}, size=7
    )
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    visuals.freeze(conn, VIDEO, 1, utcnow())
    task_id = conn.execute(
        text(
            "INSERT INTO studio_task (video_id, kind, max_attempts) "
            "VALUES (:v, 'package', 2) RETURNING task_id"
        ),
        {"v": VIDEO},
    ).scalar_one()
    files = {item.path: item for item in materialize.build_manifest(conn, task_id)}
    model = files[".studio/visual-assets/timun/timun-ok.glb"]
    assert (model.sha256, model.size, model.kind) == (f"{7:064d}", 7, "asset")
    assert model.object_key  # the bytes come from the artifact store, never from the source
    bindings = files[".studio/visual-bindings.json"]
    assert bindings.body is not None
    assert json.loads(bindings.body)["bindings"][0]["version_id"] == str(version)
    # The video's own bindings document is not a session file: the runner reads the generated one.
    assert "visual-bindings.json" not in files


def test_a_version_without_a_file_list_still_carries_its_own_artifact(conn: Connection) -> None:
    """A .glb registered without a manifest file list is one file: its own artifact."""
    from ve_api.studio import materialize

    _, version = asset(
        conn, "timun-satu", tags=["green dress"], manifest={"actions": ["run"]}, size=9
    )
    conn.execute(text("DELETE FROM visual_asset_file WHERE version_id = :v"), {"v": version})
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    visuals.freeze(conn, VIDEO, 1, utcnow())
    task_id = conn.execute(
        text(
            "INSERT INTO studio_task (video_id, kind, max_attempts) "
            "VALUES (:v, 'package', 2) RETURNING task_id"
        ),
        {"v": VIDEO},
    ).scalar_one()
    files = {item.path: item for item in materialize.build_manifest(conn, task_id)}
    model = files[".studio/visual-assets/timun/timun-satu.glb"]
    assert (model.sha256, model.size, model.kind) == (f"{9:064d}", 9, "asset")
    assert model.object_key


def test_enqueue_package_waits_for_a_required_visual_and_says_why(conn: Connection) -> None:
    from ve_api.studio import workflow

    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    assert workflow.enqueue_package(conn, VIDEO, utcnow()) is None
    assert conn.execute(text("SELECT count(*) FROM studio_task")).scalar_one() == 0
    report = conn.execute(
        text(
            "SELECT report FROM studio_gate WHERE video_id = :v AND video_revision = 1 "
            "AND gate = 'script_review'"
        ),
        {"v": VIDEO},
    ).scalar_one()
    assert report["visual_wait"]["blocked_count"] == 1
    assert report["visual_wait"]["blocked"][0]["requirement_key"] == "timun"

    _, version = asset(conn, "timun-ok", tags=["green dress"], manifest={"actions": ["run"]})
    (row,) = conn.execute(text("SELECT id, demand_id FROM visual_requirement")).all()
    visuals.satisfy(conn, row.demand_id, version, visuals.ACTOR, utcnow())
    assert (
        conn.execute(text("SELECT count(*) FROM studio_task WHERE kind = 'package'")).scalar_one()
        == 1
    )


def test_resume_waits_for_the_owner_when_the_script_gate_still_asks(conn: Connection) -> None:
    """Fulfilling a demand never decides the script: a pending review keeps the package back."""
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    conn.execute(
        text(
            "UPDATE studio_gate SET status = 'pending', decided_by = NULL "
            "WHERE video_id = :v AND gate = 'script_review'"
        ),
        {"v": VIDEO},
    )
    (row,) = requirements(conn)
    _, version = asset(conn, "timun-ok", tags=["green dress"], manifest={"actions": ["run"]})
    visuals.satisfy(conn, row.demand_id, version, visuals.ACTOR, utcnow())
    assert requirements(conn)[0].resolution == "satisfied"
    assert (
        conn.execute(text("SELECT count(*) FROM studio_task WHERE kind = 'package'")).scalar_one()
        == 0
    )
    assert (
        conn.execute(
            text("SELECT editorial_status FROM studio_video WHERE video_id = :v"), {"v": VIDEO}
        ).scalar_one()
        == "in_review"
    )


def test_a_superseded_video_is_never_resumed_by_a_late_approval(conn: Connection) -> None:
    """The revision was replaced; an approval arriving later must not package the old one."""
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    conn.execute(
        text("UPDATE studio_video SET editorial_status = 'superseded' WHERE video_id = :v"),
        {"v": VIDEO},
    )
    (row,) = requirements(conn)
    _, version = asset(conn, "timun-ok", tags=["green dress"], manifest={"actions": ["run"]})
    visuals.satisfy(conn, row.demand_id, version, visuals.ACTOR, utcnow())
    assert (
        conn.execute(text("SELECT count(*) FROM studio_task WHERE kind = 'package'")).scalar_one()
        == 0
    )


def test_the_gate_is_inert_when_the_switch_is_off(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disabled gate still resolves needs, without a demand or block."""
    monkeypatch.setenv("VE_VISUAL_ASSETS_ENABLED", "0")
    asset(conn, "timun-still", tags=["green dress"], manifest={"actions": ["stand"]})
    sidecar(conn, VIDEO, [timun()])
    assert visuals.sync_requirements(conn, VIDEO, utcnow()) == {
        "requirements": 1,
        "resolved": 1,
        "demands": 0,
    }
    (row,) = requirements(conn)
    assert row.resolved_version_id is None
    assert row.demand_id is None
    assert demands(conn) == []
    assert visuals.gate(conn, VIDEO, 1) == (True, [])


def test_a_missing_action_blocks_with_the_capability_and_how_to_recover(
    conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With demands off, the requirement waits with the action it lacks, never a demand."""
    monkeypatch.setenv("VE_VISUAL_ASSET_DEMANDS_ENABLED", "0")
    asset(conn, "timun-still", tags=["green dress"], manifest={"actions": ["stand"]})
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    assert row.resolution == "capability_gap" and row.demand_id is None
    assert conn.execute(text("SELECT count(*) FROM visual_demand")).scalar_one() == 0
    ready, blocked = visuals.gate(conn, VIDEO, 1)
    assert ready is False
    (item,) = blocked
    assert item["capability_gap"]["channel"] == "actions"
    assert item["capability_gap"]["needed"] == ["run"]
    assert "action 'run'" in item["capability_gap"]["recovery"]
    assert "Visual Assets" in visuals.block_reason(blocked)


def test_a_demand_still_records_the_gap_it_waits_for(conn: Connection) -> None:
    """With demands on, the demand is created and its reason still names the missing action."""
    asset(conn, "timun-still", tags=["green dress"], manifest={"actions": ["stand"]})
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    assert row.resolution == "demand"
    ready, blocked = visuals.gate(conn, VIDEO, 1)
    assert ready is False
    assert blocked[0]["capability_gap"]["channel"] == "actions"


# --- the engine decides what a package may wait for (VR2) ----------------------------------------


def storyboard_document(conn: Connection, entries: list[dict[str, Any]]) -> None:
    """The document the bundle builder reads to decide which requirements a shot binds."""
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES ('video', :v, 'storyboard.json', 1, "
            "'storyboard', 'application/json', :b, "
            "encode(sha256(convert_to(:b, 'UTF8')), 'hex'), 'system:studio')"
        ),
        {"v": VIDEO, "b": json.dumps(entries)},
    )


@pytest.mark.parametrize(
    ("objects", "category", "resolution", "ready", "searched"),
    [
        ([{"id": "timun", "kind": "box"}], "object", "made", True, True),
        ([{"id": "stem", "kind": "box"}], "object", "made", True, True),
        ([{"id": "stem", "kind": "rect"}], "diagram", "made", True, False),
        ([{"id": "title", "kind": "label"}], "object", "demand", False, True),
        ([], "object", "demand", False, True),
        ([{"id": "stem", "kind": "rect"}], "place", "made", True, True),
    ],
)
def test_a_need_is_made_by_its_scenes_or_reported_as_missing(
    conn: Connection,
    objects: list[dict[str, Any]],
    category: str,
    resolution: str,
    ready: bool,
    searched: bool,
) -> None:
    """The engine never turns a need into an optional one, and a drawn one holds nothing."""
    storyboard_document(conn, [{"narration": "a", "compose": {"objects": objects}}])
    # A place that only a model can show is searched like an object; a drawn diagram is not.
    formats = {"preferred_formats": ["glb"]} if category == "place" else {}
    sidecar(conn, VIDEO, [{**timun(), "category": category, "actions": [], **formats}])
    visuals.sync_requirements(conn, VIDEO, utcnow())

    (row,) = requirements(conn)
    assert row.required is True
    assert row.resolution == resolution
    assert visuals.gate(conn, VIDEO, 1)[0] is ready
    assert len(demands(conn)) == int(searched)
    if resolution == "made" and searched:
        # A model that comes after the package serves later Videos: this one keeps its picture.
        conn.execute(text("UPDATE studio_video SET editorial_status = 'approved'"))
        _, version = asset(conn, "timun-ok", category="prop", tags=["green dress"])
        visuals.satisfy(conn, row.demand_id, version, visuals.ACTOR, utcnow())
        assert requirements(conn)[0].resolution == "made"
        assert conn.execute(text("SELECT count(*) FROM studio_task")).scalar_one() == 0


@pytest.mark.parametrize(
    ("concept", "resolution"),
    [("A soda can with bubbles", "reusable"), ("A watering can", "capability_gap")],
)
def test_another_word_for_an_object_finds_the_prop_it_names(
    conn: Connection, monkeypatch: pytest.MonkeyPatch, concept: str, resolution: str
) -> None:
    monkeypatch.setenv("VE_VISUAL_ASSET_DEMANDS_ENABLED", "0")
    asset(conn, "can-1", category="prop", tags=["soda can"])
    need = {**timun([]), "concept": concept, "category": "object", "actions": []}
    sidecar(conn, VIDEO, [need])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    assert requirements(conn)[0].resolution == resolution


def test_a_reader_storyboard_does_not_erase_the_bindings_of_the_machine_one(
    conn: Connection,
) -> None:
    """A session writes storyboard.json for the bundle and storyboard.md for a reader."""
    storyboard_document(
        conn,
        [{"narration": "a", "compose2": {"bindings": {"hero": "timun"}, "scene": {"objects": []}}}],
    )
    reader = "| S1 | timun | compose@2 |\n"
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES ('video', :v, 'storyboard.md', 1, "
            "'storyboard', 'text/markdown', :b, "
            "encode(sha256(convert_to(:b, 'UTF8')), 'hex'), 'system:studio')"
        ),
        {"v": VIDEO, "b": reader},
    )
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())

    (row,) = requirements(conn)
    assert row.required is True
    assert row.resolution == "demand"


def test_a_bound_alias_only_accepts_an_image_and_names_the_gap(conn: Connection) -> None:
    """A compose@2 alias is drawn as a sprite, so the demand asks for the formats it can draw.

    The GLB of the same need never satisfies it: the bundle builder would refuse it after the
    render was claimed, and the owner would read a packaging failure instead of a missing image.
    """
    storyboard_document(
        conn,
        [{"narration": "a", "compose2": {"bindings": {"hero": "timun"}, "scene": {"objects": []}}}],
    )
    _, model = asset(conn, "timun-3d", tags=["green dress"], manifest={"actions": ["run"]})
    need = {key: value for key, value in timun().items() if key != "actions"}
    sidecar(conn, VIDEO, [need])
    visuals.sync_requirements(conn, VIDEO, utcnow())

    (row,) = requirements(conn)
    assert list(row.preferred_formats) == list(visuals.COMPOSE2_IMAGE_FORMATS)
    assert row.resolution == "demand"
    ready, blocked = visuals.gate(conn, VIDEO, 1)
    assert ready is False
    assert blocked[0]["capability_gap"]["channel"] == "format"
    assert blocked[0]["capability_gap"]["needed"] == ["png", "jpg", "jpeg", "webp"]
    with pytest.raises(UnprocessableError) as caught:
        visuals.attach_candidate(conn, row.demand_id, model, visuals.ACTOR, utcnow())
    assert "format:png,jpg,jpeg,webp" in str(caught.value)


def test_a_requirement_a_shot_binds_stays_required_and_holds_the_package(
    conn: Connection,
) -> None:
    storyboard_document(
        conn,
        [{"narration": "a", "compose2": {"bindings": {"hero": "timun"}, "scene": {"objects": []}}}],
    )
    sidecar(conn, VIDEO, [timun()])
    visuals.sync_requirements(conn, VIDEO, utcnow())

    (row,) = requirements(conn)
    assert row.required is True
    assert row.resolution == "demand"
    assert len(demands(conn)) == 1
    blocked, detail = visuals.gate(conn, VIDEO, 1)
    assert blocked is False and detail[0]["requirement_key"] == "timun"


@pytest.mark.parametrize("available", [True, False])
@pytest.mark.parametrize("gate_enabled", [True, False])
def test_full_3d_packages_a_procedural_subject_with_or_without_an_approved_model(
    conn: Connection, available: bool, gate_enabled: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ve_api.studio import materialize, workflow

    monkeypatch.setenv("VE_VISUAL_ASSETS_ENABLED", "1" if gate_enabled else "0")

    conn.execute(
        text("UPDATE studio_video SET visual_style = 'full-3d' WHERE video_id = :v"), {"v": VIDEO}
    )
    subject = {"id": "planet", "kind": "sphere", "radius": 2, "color": "#0088dd"}
    storyboard_document(
        conn,
        [
            {
                "narration": "Bumi berputar.",
                "compose": {
                    "projection": "perspective",
                    "background": "#001122",
                    "objects": [subject],
                },
                "model_sizes": {"planet": 4},
            }
        ],
    )
    sidecar(
        conn,
        VIDEO,
        [
            {
                "requirement_key": "planet",
                "concept": "Earth",
                "category": "prop",
                "projection": "perspective",
                "preferred_formats": ["glb"],
                "scene_ids": ["S1"],
            }
        ],
    )
    if available:
        asset(
            conn, "earth", category="prop", tags=["Earth"], manifest={"projection": "perspective"}
        )
    visuals.sync_requirements(conn, VIDEO, utcnow())
    assert len(demands(conn)) == int(not available)  # for a later Video; this one never waits
    package_id = workflow.enqueue_package(conn, VIDEO, utcnow())
    assert package_id is not None
    files = {item.path: item for item in materialize.build_manifest(conn, package_id)}
    assert (".studio/visual-assets/planet/earth.glb" in files) is available
    for kind in ("revise", "scene_visual"):
        task_id = conn.scalar(
            text("INSERT INTO studio_task (video_id, kind) VALUES (:v, :k) RETURNING task_id"),
            {"v": VIDEO, "k": kind},
        )
        assert task_id
        task = next(
            f for f in materialize.build_manifest(conn, task_id) if f.path == ".studio/task.json"
        )
        assert task.body and json.loads(task.body)["input"]["visual_style"] == "full-3d"


def _scenes_document(conn: Connection, scenes: list[dict[str, Any]]) -> None:
    body = json.dumps(
        {"language": "id", "width": 1080, "height": 1920, "fps": 30, "title": "x", "scenes": scenes}
    )
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES ('video', :v, 'scenes.json', 1, 'scenes', "
            "'application/json', :b, encode(sha256(convert_to(:b, 'UTF8')), 'hex'), 'system:studio')"
        ),
        {"v": VIDEO, "b": body},
    )


def test_an_empty_sidecar_is_valid_but_still_reads_the_scene_assets(conn: Connection) -> None:
    """An empty requirements list must not hide the assets the scenes themselves declare."""
    sidecar(conn, VIDEO, [])
    _scenes_document(conn, [{"id": "S1", "narration": "a", "assets": ["Lilin bulat"]}])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    assert (row.source, row.required) == ("scenes", False)


def test_an_overlong_concept_is_salvaged_and_recorded(conn: Connection) -> None:
    item = {**timun(), "concept": "x" * 400, "projection": [], "factuality": {}}
    sidecar(conn, VIDEO, [item])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    (row,) = requirements(conn)
    assert len(row.concept) == 300
    assert (row.projection, row.factuality) == ("any", "any")
    action = "studio.visual_requirements.repaired"
    assert conn.execute(
        text("SELECT count(*) FROM audit_event WHERE action = :a"), {"a": action}
    ).scalar_one()


@pytest.mark.parametrize(
    ("models", "moving", "expected"),
    [
        ([], [], ["motion.not_shown"]),  # moves, nothing reported as shown (plan only)
        (
            [],
            [{"scene_id": "S1", "shown": False, "reason": "motion.no_model"}],
            ["motion.not_shown"],
        ),
        ([{"scene_id": "S1", "shown": True, "reason": None}], [], ["motion.not_shown"]),
        # A shown motion of some other picture never proves that the requested model was used.
        (
            [],
            [{"scene_id": "S1", "shown": True, "reason": None}],
            ["models.not_in_render"],
        ),
        (
            [{"scene_id": "S1", "shown": True, "reason": None}],
            [{"scene_id": "S1", "shown": True, "reason": None}],
            [],
        ),
    ],
)
def test_required_motion_that_is_not_shown_is_a_reported_limitation(
    conn: Connection,
    models: list[dict[str, Any]],
    moving: list[dict[str, Any]],
    expected: list[str],
) -> None:
    """A bound or made need is never called verified from the plan alone (it does not block)."""
    sidecar(conn, VIDEO, [{**timun(), "preferred_formats": ["glb"], "actions": ["run"]}])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    conn.execute(text("UPDATE visual_requirement SET resolution = 'made'"))
    found = visuals.motion_limitations(conn, VIDEO, 1, models, moving)
    assert [item["reason"] for item in found] == expected


@pytest.mark.parametrize(
    ("models", "expected"),
    [
        ([], ["models.not_in_render"]),  # the model was made but is absent from the bundle
        (
            [{"scene_id": "S1", "shown": False, "reason": "models.missing"}],
            ["models.not_in_render"],
        ),
        ([{"scene_id": "S1", "shown": True, "reason": None}], []),
    ],
)
def test_a_model_missing_from_the_render_bundle_is_reported(
    conn: Connection, models: list[dict[str, Any]], expected: list[str]
) -> None:
    sidecar(conn, VIDEO, [{**timun(), "preferred_formats": ["glb"], "actions": []}])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    conn.execute(text("UPDATE visual_requirement SET resolution = 'made'"))
    found = visuals.motion_limitations(conn, VIDEO, 1, models, [])
    assert [item["reason"] for item in found] == expected


def test_a_static_scene_and_a_valid_package_report_no_limitation(conn: Connection) -> None:
    sidecar(conn, VIDEO, [{**timun(), "actions": [], "preferred_formats": ["png"]}])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    conn.execute(text("UPDATE visual_requirement SET resolution = 'made'"))
    assert visuals.motion_limitations(conn, VIDEO, 1, [], []) == []


def test_a_required_model_without_an_asset_still_holds_the_package(conn: Connection) -> None:
    sidecar(conn, VIDEO, [{**timun(), "preferred_formats": ["glb"]}])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    assert visuals.gate(conn, VIDEO, 1)[0] is False


NARRATION = "Bumi berputar pelan. Bulan mengorbit bumi setiap bulan."
BEAT = {
    "moves": "moon",
    "action": "orbits",
    "from": "left",
    "to": "right",
    "purpose": "The Moon circles the Earth.",
    "cue": "Bulan mengorbit",
}
SHOWN = [{"scene_id": "S1", "shown": True, "reason": None}]


def _choreographed_scene(conn: Connection, kind: str) -> None:
    visual = {"type": kind, "choreography": [BEAT]}
    _scenes_document(conn, [{"id": "S1", "narration": NARRATION, "visual": visual}])


def _findings(conn: Connection, models: Any, moving: Any, fallbacks: Any = None) -> list[Any]:
    found = visuals.motion_limitations(conn, VIDEO, 1, models, moving, fallbacks)
    return [(item["status"], item["reason"]) for item in found]


def test_an_animated_model_delivered_through_the_moving_path_is_no_failure(
    conn: Connection,
) -> None:
    sidecar(conn, VIDEO, [])
    _choreographed_scene(conn, "model")
    visuals.sync_requirements(conn, VIDEO, utcnow())
    assert _findings(conn, SHOWN, SHOWN) == []
    assert _findings(conn, [], SHOWN) == []  # a model scene's moving entry is its model moving


@pytest.mark.parametrize(
    ("kind", "models", "moving", "expected"),
    [
        # Empty sidecar, choreographed model, the movement is missing or refused.
        ("model", SHOWN, [], [("limitation", "motion.not_shown")]),
        # Empty sidecar, choreographed vector, the movement was refused.
        (
            "vector",
            [],
            [{"scene_id": "S1", "shown": False, "reason": "motion.picture_has_no_parts"}],
            [("limitation", "motion.not_shown")],
        ),
        # A legitimate static scene without choreography reports nothing.
        ("static", [], [], []),
    ],
)
def test_choreography_is_checked_although_the_asset_is_optional(
    conn: Connection, kind: str, models: Any, moving: Any, expected: list[Any]
) -> None:
    sidecar(conn, VIDEO, [])
    if kind == "static":
        visual: dict[str, Any] = {"type": "ai_image"}
    else:
        visual = {"type": kind, "choreography": [BEAT]}
    _scenes_document(
        conn,
        [{"id": "S1", "narration": NARRATION, "visual": visual, "assets": ["AST-1"]}],
    )
    visuals.sync_requirements(conn, VIDEO, utcnow())
    assert _findings(conn, models, moving) == expected


def test_a_recovered_scene_with_an_ai_still_is_a_fallback_not_a_delivery(
    conn: Connection,
) -> None:
    conn.execute(
        text(
            "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, media_type, "
            "body, body_sha256, created_by) VALUES ('video', :v, 'visual-requirements.json', 1, "
            "'visual_requirements', 'application/json', '{\"schema_version\": 1, "
            "\"requirements\": 3}', repeat('0', 64), 'system:studio')"
        ),
        {"v": VIDEO},
    )
    _choreographed_scene(conn, "vector")
    visuals.sync_requirements(conn, VIDEO, utcnow())
    fallbacks = {"items": [{"scene_id": "S1", "reason": "fallback.no_drawing"}]}
    found = visuals.motion_limitations(conn, VIDEO, 1, [], [], fallbacks)
    assert [(item["status"], item["substitute"]) for item in found] == [
        ("fallback", "fallback.no_drawing")
    ]


def test_one_shown_object_does_not_vouch_for_another_in_the_same_scene(conn: Connection) -> None:
    other = {**timun(), "requirement_key": "moon", "concept": "the Moon"}
    glb = {"preferred_formats": ["glb"], "actions": []}
    # Sort the two models at positions 100 and 101, across the report display limit.
    stills = [{**timun(), "requirement_key": f"a{i}", "actions": []} for i in range(99)]
    sidecar(conn, VIDEO, [*stills, {**timun(), **glb}, {**other, **glb}])
    visuals.sync_requirements(conn, VIDEO, utcnow())
    conn.execute(text("UPDATE visual_requirement SET resolution = 'made'"))
    by_key = [{**SHOWN[0], "requirement_keys": ["timun"]}]
    found = visuals.motion_limitations(conn, VIDEO, 1, by_key, [])
    assert [(item["requirement_key"], item["status"]) for item in found] == [("moon", "limitation")]
    # An older report names only the scene: two needs cannot be told apart, so it is unverified.
    assert _findings(conn, SHOWN, []) == [
        ("unverified", "models.scene_level_only"),
        ("unverified", "models.scene_level_only"),
    ]
