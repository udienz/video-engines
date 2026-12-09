"""Video families and videos behind intake contract v2, against a real PostgreSQL."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from execsupport import chain_definition, publish
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from test_intake import Api, codes, make_client

from ve_api import submitters
from ve_artifacts import FilesystemStore

pytestmark = pytest.mark.integration


@pytest.fixture
def api(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[Api]:
    publish(engine, "production", chain_definition(1, with_artifacts=False))
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    with make_client(fresh_database_url, store.root) as client:
        yield Api(client, engine, store)


FAMILY = "fam_01JF9Q3T6Z8M2K4N7P5R1V0WXY"
OTHER_FAMILY = "fam_01JF9Q3T6Z8M2K4N7P5R1V0WXZ"
VIDEO = "fractal-pola-alam_id_short_std"


def v2(api: Api, video_id: str = VIDEO, **changes: Any) -> dict[str, Any]:
    """A version 2 request for one video; ``changes`` replace package fields."""
    document = api.package()
    package = document["package"]
    package.pop("deliverable_id")
    slug, lang, form, edition = video_id.split("_")
    package.update(
        id=video_id,
        family_id=FAMILY,
        family_slug=slug,
        topic_id="TOP-FRACTAL-001",
        series_id="SER-FRACTAL-001",
        episode_number=3,
        language={"id": "id-ID", "en": "en-US", "ar": "ar"}.get(lang, lang),
        format=form,
        edition=edition,
        video_revision=1,
        package_revision="1.0",
    )
    package.update(changes)
    for key in [k for k, v in changes.items() if v is None]:
        del package[key]
    document["schema_version"] = 2
    record = document["decision_record"]
    record["package_id"] = video_id
    record["package_revision"] = package["package_revision"]
    decision = f"DEC-{video_id}-{package['package_revision']}"
    record["decision_id"] = package["decision"]["decision_id"] = decision
    return document


def accepted(api: Api, document: dict[str, Any], status: int = 201) -> dict[str, Any]:
    r = api.submit(document)
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    return body


def refused(api: Api, document: dict[str, Any], code: str, status: int) -> None:
    r = api.submit(document)
    assert r.status_code == status, r.text
    assert codes(r) == [code]


# --- accepting ---------------------------------------------------------------------------------


def test_a_v2_package_registers_its_family_video_and_package_revision(api: Api) -> None:
    accepted(api, v2(api))
    family = api.rows("SELECT * FROM video_family")
    assert [
        (f.family_id, f.family_slug, f.topic_id, f.series_id, f.episode_number) for f in family
    ] == [(FAMILY, "fractal-pola-alam", "TOP-FRACTAL-001", "SER-FRACTAL-001", 3)]
    video = api.rows("SELECT * FROM video")
    assert [(v.video_id, v.family_id, v.lang, v.language, v.format, v.edition) for v in video] == [
        (VIDEO, FAMILY, "id", "id-ID", "short", "std")
    ]
    package = api.rows("SELECT * FROM video_package")
    assert [(p.package_id, p.package_revision, p.video_id, p.video_revision) for p in package] == [
        (VIDEO, "1.0", VIDEO, 1)
    ]


def test_languages_and_formats_of_one_family_are_separate_videos(api: Api) -> None:
    for video_id in (VIDEO, "fractal-pola-alam_en_short_std", "fractal-pola-alam_id_long_std"):
        accepted(api, v2(api, video_id))
    assert api.count("video_family") == 1
    assert api.count("video") == 3


def test_a_new_package_revision_of_a_video_is_another_row_of_the_same_video(api: Api) -> None:
    accepted(api, v2(api))
    second = accepted(api, v2(api, package_revision="1.1"))
    assert [w["code"] for w in second["warnings"]] == [
        "intake.earlier_revision_exists",
        "intake.render_input_unchanged",
    ]
    accepted(api, v2(api, video_revision=2, package_revision="2.0"))
    assert api.count("video") == 1
    rows = api.rows(
        "SELECT package_revision, video_revision FROM video_package ORDER BY created_at"
    )
    assert [(r.package_revision, r.video_revision) for r in rows] == [
        ("1.0", 1),
        ("1.1", 1),
        ("2.0", 2),
    ]


def test_the_same_v2_revision_again_is_a_replay(api: Api) -> None:
    document = v2(api)
    first = accepted(api, document)
    again = accepted(api, document, status=200)
    assert again["replayed"] is True
    assert again["workflow_instance_id"] == first["workflow_instance_id"]
    assert api.count("video_package") == 1


def test_a_v1_package_still_works_and_creates_no_video(api: Api) -> None:
    accepted(api, api.package())
    assert api.count("video") == 0 and api.count("video_package") == 0


def test_concurrent_first_videos_of_a_family_create_the_family_once(api: Api) -> None:
    documents = [
        v2(api, f"fractal-pola-alam_{lang}_short_std") for lang in ("id", "en", "ar", "fr")
    ]
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(api.submit, documents))
    assert [a.status_code for a in answers] == [201] * 4
    assert api.count("video_family") == 1
    assert api.count("video") == 4


# --- refusing ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"language": "en-US"}, "package"),  # the ID says id
        ({"family_slug": "other"}, "package"),
        ({"package_revision": "2.0"}, "package"),  # video_revision is 1
        ({"episode_number": None}, "package"),  # a series needs an episode number
        ({"audio_language": "en"}, "package"),  # the audio is the video's language
        ({"family_id": "fam_short"}, "package.family_id"),
        ({"format": "vertical"}, "package.format"),
        ({"language": None}, "package.language"),
    ],
)
def test_an_inconsistent_v2_package_is_a_contract_error(
    api: Api, changes: dict[str, Any], path: str
) -> None:
    r = api.submit(v2(api, **changes))
    assert r.status_code == 422, r.text
    assert codes(r) == ["intake.contract_invalid"]
    assert any(e["path"].startswith(path) for e in r.json()["errors"])
    assert api.count("video_family") == 0 and api.count("intake_record") == 0


def test_a_known_family_with_other_facts_is_refused(api: Api) -> None:
    accepted(api, v2(api))
    for changes in (
        {"topic_id": "TOP-FRACTAL-002"},
        {"episode_number": 4},
        {"series_id": None, "episode_number": None},
    ):
        refused(
            api,
            v2(api, "fractal-pola-alam_en_short_std", **changes),
            "intake.video_identity_mismatch",
            409,
        )
    assert api.count("video") == 1


def test_a_slug_or_episode_taken_by_another_family_is_refused(api: Api) -> None:
    accepted(api, v2(api))
    refused(
        api,
        v2(api, family_id=OTHER_FAMILY, package_revision="1.1"),
        "intake.video_identity_mismatch",
        409,
    )
    refused(
        api,
        v2(api, "other-episode_id_short_std", family_id=OTHER_FAMILY),
        "intake.video_identity_mismatch",
        409,
    )
    assert api.count("video_family") == 1


def test_a_lower_video_revision_than_one_accepted_is_refused(api: Api) -> None:
    accepted(api, v2(api, video_revision=2, package_revision="2.0"))
    refused(api, v2(api, package_revision="1.1"), "intake.revision_regressed", 409)
    assert api.count("video_package") == 1


def test_identity_rows_cannot_change(api: Api) -> None:
    accepted(api, v2(api))
    for statement, code in (
        ("UPDATE video_family SET topic_id = 'TOP-X-001'", "ve.video_identity_immutable"),
        ("DELETE FROM video_family", "ve.video_identity_immutable"),
        ("UPDATE video SET edition = 'ext'", "ve.video_identity_immutable"),
        ("DELETE FROM video", "ve.video_identity_immutable"),
        ("UPDATE video_package SET video_revision = 9", "ve.video_identity_immutable"),
        ("DELETE FROM video_package", "ve.video_identity_immutable"),
    ):
        with pytest.raises(DBAPIError, match=code.replace(".", r"\.")), api.engine.begin() as conn:
            conn.execute(text(statement))


# --- reading -----------------------------------------------------------------------------------


def test_any_submitter_reads_a_video_and_its_revisions(api: Api) -> None:
    accepted(api, v2(api))
    accepted(api, v2(api, video_revision=2, package_revision="2.0"))
    with api.engine.begin() as conn:
        other = submitters.enroll_submitter(conn, "inventory-adapter")
    r = api.client.get(f"/v1/videos/{VIDEO}", headers={"Authorization": f"Bearer {other}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["video_id"] == VIDEO
    assert body["family"] == {
        "family_id": FAMILY,
        "family_slug": "fractal-pola-alam",
        "topic_id": "TOP-FRACTAL-001",
        "series_id": "SER-FRACTAL-001",
        "episode_number": 3,
    }
    assert (body["language"], body["format"], body["edition"]) == ("id-ID", "short", "std")
    assert (body["finalized_at"], body["final_package_revision"]) == (None, None)
    assert [(p["video_revision"], p["package_revision"]) for p in body["packages"]] == [
        (1, "1.0"),
        (2, "2.0"),
    ]
    assert body["packages"][0]["stages"]["publication"] == "none"
    # Only where a package stands; its instance and output stay with the sender.
    assert set(body["packages"][0]) == {
        "package_revision",
        "video_revision",
        "status",
        "stages",
        "accepted_at",
        "render_fingerprint",
        "same_render_input_as",
    }


def test_an_unknown_video_is_not_found_and_reading_needs_a_credential(api: Api) -> None:
    r = api.client.get("/v1/videos/nothing_id_short_std", headers=api.headers)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "video.not_found"
    assert api.client.get(f"/v1/videos/{VIDEO}").status_code == 401
