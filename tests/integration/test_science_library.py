"""The scientific library: a reviewed list becomes approved assets, found in both languages.

Nothing covered this before: the entries are written by the coordinator, not by an owner's import,
so their provenance, their originals and the refusal of changed bytes are only proved here.
"""

from __future__ import annotations

import hashlib
import io
import json
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import text
from test_visual_asset_work import Lab, lab  # noqa: F401

from ve_api.studio import visuals
from ve_api.visual_assets import discovery, fetch, generated, imports, science
from ve_contracts import model, science_templates
from ve_contracts.visual_requirements import VisualRequirementsV1

pytestmark = pytest.mark.integration

ROOT = "/v1/owner/visual-assets"


def _photo(width: int, height: int) -> bytes:
    out = io.BytesIO()
    Image.effect_noise((width, height), 40).convert("RGB").save(out, format="JPEG")
    return out.getvalue()


def _entry(ident: str, kind: str, **more: Any) -> dict[str, Any]:
    return {
        "id": ident,
        "kind": kind,
        "category": "geology.volcanology",
        "name": {"en": f"{ident} in English", "id": f"{ident} dari dekat"},
        "description": {"en": "A test entry.", "id": "Entri uji."},
        "keywords": ["gunung api", "volcano", "indonesia"],
        "dimension": "2d",
        "type": "photo",
        "accuracy": "measured",
        "limitations": {"en": "Seen from one side.", "id": "Dilihat dari satu sisi."},
        "creator": "A. Photographer",
        "license_id": "CC0-1.0",
        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "attribution": "A. Photographer, CC0",
        **more,
    }


@pytest.fixture
def library(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> Lab:  # noqa: F811
    big, changed = _photo(3000, 1500), _photo(64, 64)
    page = "https://example.org/file"
    entries = (
        _entry("changed", "image", source={
            "page": page, "url": "https://example.org/changed.jpg", "sha256": "0" * 64,
        }),
        _entry("eruption", "image", source={
            "page": page, "url": "https://example.org/big.jpg",
            "sha256": hashlib.sha256(big).hexdigest(),
        }),
        _entry(
            "water", "molecule", category="chemistry.molecules", dimension="3d", type="molecule",
            keywords=["air", "water"], source={"page": page},
            data={"atoms": [["O", 0, 0, 0], ["H", 0.8, 0.5, 0], ["H", -0.8, 0.5, 0]],
                  "bonds": [[0, 1], [0, 2]]},
        ),
    )  # fmt: skip
    bodies = {"https://example.org/big.jpg": big, "https://example.org/changed.jpg": changed}
    monkeypatch.setattr(science, "catalogue", lambda: entries)

    def download(url: str, *, user_agent: str, **_: Any) -> fetch.Document:
        assert "+https://" in user_agent  # Wikimedia answers 429 to a client without a contact
        return fetch.Document(bodies[url], url, "image/jpeg", None)

    monkeypatch.setattr(fetch, "download_document", download)
    monkeypatch.setattr(science, "_retry", {})
    return lab


def _seed(library: Lab) -> None:
    for _ in range(4):
        science.seed_one(library.deps)


def _search(library: Lab, **params: str) -> list[dict[str, Any]]:
    response = library.client.get(ROOT, params=params)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def test_the_reviewed_entries_become_approved_assets_with_their_originals(library: Lab) -> None:
    _seed(library)

    with library.deps.engine.connect() as conn:
        rows = {
            row.ident: row
            for row in conn.execute(
                text(
                    "SELECT v.manifest->'science'->>'id' AS ident, v.id, v.status, v.format, "
                    "v.artifact_id, v.manifest FROM visual_asset_version v"
                )
            )
        }
        files = {
            row.role: row.relative_path
            for row in conn.execute(
                text("SELECT role, relative_path FROM visual_asset_file WHERE version_id = :v"),
                {"v": rows["eruption"].id},
            )
        }
    # The bytes that changed since the review are refused; the other entries do not wait for them.
    assert set(rows) == {"eruption", "water"}
    assert {row.status for row in rows.values()} == {"approved"}
    assert files["source"] == "source/original.jpg"
    assert files["preview"] == "preview/poster.jpg"
    assert rows["eruption"].manifest["science"]["limitations"]["en"] == "Seen from one side."
    assert rows["water"].format == "glb"


def test_the_library_is_searched_in_both_languages_and_filtered(library: Lab) -> None:
    _seed(library)

    assert [item["kind"] for item in _search(library, q="dekat gunung")] == ["photo"]
    assert [item["kind"] for item in _search(library, q="volcano")] == ["photo"]
    assert [item["dimension"] for item in _search(library, domain="chemistry")] == ["3d"]
    assert [item["kind"] for item in _search(library, dimension="2d")] == ["photo"]
    assert _search(library, kind="map") == []
    (photo,) = _search(library, kind="photo")
    assert photo["names"]["id"] == "eruption dari dekat"
    assert (photo["license_id"], bool(photo["thumbnail_artifact_id"])) == ("CC0-1.0", True)

    detail = library.client.get(f"{ROOT}/{photo['id']}").json()
    assert detail["descriptions"]["id"] == "Entri uji."

    choices = library.client.get(f"{ROOT}/choices").json()
    assert choices["kinds"] == ["molecule", "photo"]
    assert {"geology", "chemistry", "physics"} <= set(choices["domains"])
    assert len(choices["templates"]) == len(science_templates.FAMILIES)


def test_a_brief_is_offered_the_pictures_it_names_until_they_are_withdrawn(library: Lab) -> None:
    _seed(library)
    with library.deps.engine.begin() as conn:
        (offer,) = visuals.library_pictures(conn, "Bagaimana gunung api terbentuk?")
        assert visuals.library_pictures(conn, "Sejarah kopi") == []
        # The language of the narration is not a place.
        assert visuals.library_pictures(conn, "Sejarah kopi. Narasi bahasa Indonesia.") == []
        assert len(visuals.library_pictures(conn, "Kopi dari Indonesia")) == 1
        # A word every picture has counts for less than one only a few have.
        weight = visuals.rarity(
            [["bulan"], ["indonesia"], ["indonesia"], ["indonesia", "jawa barat"]]
        )
        assert weight["jawa barat"] > weight["bulan"] > weight["indonesia"]
        assert (offer["license"], offer["file"][-4:]) == ("CC0-1.0", ".jpg")
        assert offer["limitations"] == "Seen from one side."
        conn.execute(
            text(
                "UPDATE visual_asset_version SET status = 'quarantined', reason = 'test' "
                "WHERE id = :v"
            ),
            {"v": offer["version_id"]},
        )
        assert visuals.library_pictures(conn, "Bagaimana gunung api terbentuk?") == []
    _seed(library)  # the entry is known, so a withdrawn picture does not come back
    assert len(_search(library, kind="photo")) == 1


def test_a_poster_is_never_frozen_into_a_bundle_as_the_picture(library: Lab) -> None:
    _seed(library)
    with library.deps.engine.connect() as conn:
        sizes = {
            row.role: row.size_bytes
            for row in conn.execute(
                text(
                    "SELECT f.role, x.size_bytes FROM visual_asset_file f "
                    "JOIN artifact x ON x.id = f.artifact_id JOIN visual_asset_version v "
                    "ON v.id = f.version_id WHERE v.manifest->'science'->>'id' = 'eruption'"
                )
            )
        }
    assert sizes["preview"] < sizes["image"] < sizes["source"]


def test_an_offered_model_can_be_asked_for_in_the_words_of_the_offer(library: Lab) -> None:
    """The category of a scientific model has a dot, which the sidecar once refused: every
    requirement of the Video was dropped with it, and its drawing was rendered instead."""
    _seed(library)
    with library.deps.engine.connect() as conn:
        (offer,) = visuals.planning_assets(conn, "Bentuk molekul air", "auto")
        assert offer.pop("name") == "water in English"
        asked = VisualRequirementsV1.model_validate(
            {
                "schema_version": 1,
                "requirements": [
                    {"requirement_key": "water", "concept": "water", "scene_ids": ["S1"], **offer}
                ],
            }
        )
        found = visuals.find_reusable(conn, visuals.spec_of(asked.requirements[0]))
    assert offer["category"] == "chemistry.molecules"
    assert found is not None and found.row.format == "glb"


def _studio_picture(library: Lab, name: str, model: str, *, scene: str = "S1") -> str:
    """One AI picture of the Video ``bulan-sabit``, stored the way an accepted task stores it."""
    body = _photo(108, 192)
    stored = imports.store_bytes(library.deps, body, media_type="image/jpeg", actor=generated.SEED)
    video = "bulan-sabit_id_short_std"
    with library.deps.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_asset (scope_type, scope_id, asset_id, artifact_id, path, role, "
                "scene_id, provenance) VALUES ('video', :v, :a, :x, :p, 'asset', :s, "
                "CAST(:made AS jsonb))"
            ),
            {
                "v": video, "a": name, "x": stored.artifact_id, "s": scene,
                "p": f"videos/{video}/assets/{name}.jpg",
                "made": json.dumps({"generator": "ai", "model": model, "prompt": "A crescent"}),
            },
        )  # fmt: skip
    return stored.sha256


def test_existing_ai_pictures_join_the_library_and_only_safe_ones_are_offered(
    library: Lab,
) -> None:
    # Nothing covered this: AI pictures reach the library from finished Videos, without an owner.
    video, clear = "bulan-sabit_id_short_std", "sd15-local"
    documents = {
        "scenes.json": {
            "publish": {"tags": ["what if", "astronomi", "bulan"]},
            "scenes": [{"id": "S1", "assets": ["AST-AI-S1", "AST-AI-S2"]}],
        }
    }
    with library.deps.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_preset (preset_key, title, brand_id, format, defaults, "
                "source_sha) VALUES ('p', 'P', 'science', 'short', '{}'::jsonb, 'x') "
                "ON CONFLICT DO NOTHING"
            )
        )
        conn.execute(
            text(
                "INSERT INTO studio_family (family_id, family_slug, title) VALUES ('f', 'f', 'What if')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
                "preset_key, mode, editorial_status) VALUES (:v, 'f', 'id', 'short', 'std', "
                "'p', 'automatic', 'draft')"
            ),
            {"v": video},
        )
    used, unclear, unused = (
        _studio_picture(library, name, model)
        for name, model in (("one", clear), ("two", "a/reseller"), ("three", clear))
    )
    rows = "".join(
        f"| {ref} | `x.jpg` | 1 | `{sha}` | gambar buatan AI | ilustratif | S1 |\n"
        for ref, sha in (("AST-AI-S1", used), ("AST-AI-S2", unclear), ("AST-AI-S3", unused))
    )
    bodies = {"scenes.json": json.dumps(documents["scenes.json"]), "assets/ASSET-MANIFEST.md": rows}
    with library.deps.engine.begin() as conn:
        for path, body in bodies.items():
            conn.execute(
                text(
                    "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, "
                    "media_type, body, body_sha256, created_by) VALUES ('video', :v, :p, 1, "
                    "'scenes', 'text/plain', :b, :h, 'test')"
                ),
                {
                    "v": video,
                    "p": f"videos/{video}/{path}",
                    "b": body,
                    "h": hashlib.sha256(body.encode()).hexdigest(),
                },
            )
    assert generated.adopt_one(library.deps) is None  # the Video is not approved yet
    with library.deps.engine.begin() as conn:
        conn.execute(text("UPDATE studio_video SET editorial_status = 'approved'"))
    assert {generated.adopt_one(library.deps) for _ in range(4)} == {used, unclear, unused, None}

    with library.deps.engine.connect() as conn:
        status = {
            row.sha256: row.status
            for row in conn.execute(text("SELECT sha256, status FROM visual_asset_version"))
        }
        assert status == {used: "approved", unclear: "draft", unused: "draft"}
        (offer,) = visuals.library_illustrations(conn, "Kenapa bulan sabit miring?")
        assert (offer["sha256"], offer["shows"], offer["width"]) == (used, "A crescent", 108)
        # The field of a Video says nothing about what its picture shows.
        assert visuals.library_illustrations(conn, "What if: sejarah astronomi") == []
        # Never a photo of the library, a requirement's asset, or a planning subject.
        assert visuals.library_pictures(conn, "Kenapa bulan sabit miring?") == []
        assert visuals._approved_versions(conn, generated.CATEGORY) == []
        assert visuals.planning_assets(conn, "Bulan sabit", "cartoon-2d") == []
    assert len(_search(library, kind="ai_image")) == 3
    assert "ai_image" in library.client.get(f"{ROOT}/choices").json()["kinds"]

    with library.deps.engine.begin() as conn:
        # Two translations of the same Video are one story, not two more uses.
        conn.execute(
            text(
                "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
                "preset_key, mode) SELECT 'same-' || n, family_id, 'l' || n, format, edition, "
                "preset_key, mode FROM studio_video, generate_series(1, 2) n"
            )
        )
        conn.execute(
            text(
                "INSERT INTO studio_asset (scope_type, scope_id, asset_id, artifact_id, path, role) "
                "SELECT 'video', 'same-' || n, 'x', id, 'x.jpg', 'asset' "
                "FROM artifact, generate_series(1, 2) n WHERE sha256 = :s"
            ),
            {"s": used},
        )
        assert len(visuals.library_illustrations(conn, "Bulan sabit")) == 1
        conn.execute(
            text(
                "INSERT INTO studio_asset (scope_type, scope_id, asset_id, artifact_id, path, role) "
                "SELECT 'video', 'later-' || n, 'x', id, 'x.jpg', 'asset' "
                "FROM artifact, generate_series(1, 2) n WHERE sha256 = :s"
            ),
            {"s": used},
        )
        assert visuals.library_illustrations(conn, "Bulan sabit") == []  # seen often enough

    # An old picture is looked at once, when a Video is about to use it. A refused one leaves the
    # library, and the answer is kept so that nobody asks again.
    from ve_api.studio import runner

    def refuse(step: str, payload: dict[str, Any], picture: bytes | None) -> dict[str, Any]:
        return {"foreign_text": False, "what": "", "indecent": True, "shows": "a bare limb"}

    def nobody(step: str, payload: dict[str, Any], picture: bytes | None) -> dict[str, Any]:
        raise AssertionError("asked a second time")

    asker = SimpleNamespace(engine=library.deps.engine, look_router=refuse)
    assert runner._library_problem(asker, used, b"x") == "a bare limb"
    asker.look_router = nobody
    assert runner._library_problem(asker, used, b"x") == "a bare limb"
    with library.deps.engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT status FROM visual_asset_version WHERE sha256 = :s"), {"s": used}
            ).scalar_one()
            == "quarantined"
        )


def test_the_shipped_catalogue_is_complete_and_licensed() -> None:
    entries = json.loads(science._LOCAL.read_text(encoding="utf-8"))["entries"]
    ids = [entry["id"] for entry in entries]
    assert len(ids) == len(set(ids))
    for entry in entries:
        assert entry["name"]["id"] and entry["name"]["en"] and entry["keywords"], entry["id"]
        assert entry["creator"] and entry["attribution"], entry["id"]
        assert entry["license_id"] in discovery.LICENSES, entry["id"]
        assert entry["source"]["page"].startswith("https://"), entry["id"]
        if entry["kind"] in ("molecule", "ribbon", "crystal"):
            (product,) = science._products(None, entry)  # type: ignore[arg-type]
            assert model.validate(product.body) <= 50_000, entry["id"]
