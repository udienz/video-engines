"""The render fingerprint at intake: recorded, compared with earlier revisions, and shown."""

from __future__ import annotations

from typing import Any

import pytest
from test_intake import Api
from test_video_identity import VIDEO, accepted, api, v2  # noqa: F401

from ve_api import inventory_videos

pytestmark = pytest.mark.integration


def warning_codes(answer: dict[str, Any]) -> list[str]:
    return [w["code"] for w in answer["warnings"]]


def fingerprints(api: Api) -> dict[str, str | None]:  # noqa: F811
    return {
        r.package_revision: r.render_fingerprint
        for r in api.rows("SELECT package_revision, render_fingerprint FROM intake_record")
    }


def test_a_metadata_only_revision_is_recognised_and_still_produced(api: Api) -> None:  # noqa: F811
    first = accepted(api, v2(api))
    assert "intake.render_input_unchanged" not in warning_codes(first)
    second = accepted(
        api, v2(api, package_revision="1.1", title="Judul baru", description="Deskripsi baru")
    )
    assert "intake.render_input_unchanged" in warning_codes(second)
    (said,) = [w for w in second["warnings"] if w["code"] == "intake.render_input_unchanged"]
    assert "revision 1.0" in said["message"] and "produced again" in said["message"]
    found = fingerprints(api)
    assert found["1.0"] == found["1.1"] and found["1.0"] is not None
    assert api.count("workflow_instance") == 2  # nothing is reused yet


def test_another_render_input_is_not_recognised(api: Api) -> None:  # noqa: F811
    accepted(api, v2(api))
    other = v2(api, package_revision="1.1")
    ref = api.upload(b"another video").json()["artifact_ref"]
    other["package"]["assets"][0]["artifact_ref"] = ref
    second = accepted(api, other)
    assert "intake.render_input_unchanged" not in warning_codes(second)
    found = fingerprints(api)
    assert found["1.0"] != found["1.1"]


def test_only_revisions_of_the_same_video_are_compared(api: Api) -> None:  # noqa: F811
    accepted(api, v2(api))
    elsewhere = accepted(api, v2(api, "fractal-pola-alam_en_short_std"))
    assert "intake.render_input_unchanged" not in warning_codes(elsewhere)


def test_the_video_status_shows_the_fingerprint_and_the_revision_it_repeats(
    api: Api,  # noqa: F811
) -> None:
    accepted(api, v2(api))
    accepted(api, v2(api, package_revision="1.1", title="Judul baru"))
    ref = api.upload(b"another video").json()["artifact_ref"]
    changed = v2(api, package_revision="1.2")
    changed["package"]["assets"][0]["artifact_ref"] = ref
    accepted(api, changed)
    reply = api.client.get(f"/v1/videos/{VIDEO}", headers=api.headers)
    assert reply.status_code == 200, reply.text
    first, second, third = reply.json()["packages"]
    assert first["same_render_input_as"] is None
    assert second["same_render_input_as"] == "1.0"
    assert third["same_render_input_as"] is None
    assert (
        first["render_fingerprint"] == second["render_fingerprint"] != third["render_fingerprint"]
    )


def test_the_inventory_detail_shows_it_per_revision(api: Api) -> None:  # noqa: F811
    accepted(api, v2(api))
    accepted(api, v2(api, package_revision="1.1", title="Judul baru"))
    with api.engine.connect() as conn:
        detail = inventory_videos.get_video(conn, VIDEO)
    assert detail is not None
    newest, oldest = detail.revisions
    assert (oldest.same_render_input_as, newest.same_render_input_as) == (None, "1.0")
    assert oldest.render_fingerprint == newest.render_fingerprint is not None


def test_a_package_accepted_before_the_fingerprint_has_none_and_is_never_matched(
    api: Api,  # noqa: F811
) -> None:
    accepted(api, v2(api))
    # what an intake record from before migration 0012 looks like: the trigger forbids UPDATE
    with api.engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE intake_record DISABLE TRIGGER USER")
        conn.exec_driver_sql("UPDATE intake_record SET render_fingerprint = NULL")
        conn.exec_driver_sql("ALTER TABLE intake_record ENABLE TRIGGER USER")
    second = accepted(api, v2(api, package_revision="1.1", title="Judul baru"))
    assert "intake.render_input_unchanged" not in warning_codes(second)
    assert fingerprints(api)["1.0"] is None and fingerprints(api)["1.1"] is not None
