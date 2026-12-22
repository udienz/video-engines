# ruff: noqa: F811  (the imported fixtures are used by name)
"""Add a language: a translation is a new Video of the same Family that reuses the pictures."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text
from test_studio_handoff import SCENES, SLUG, VIDEO, Flow, _doc, api, develop_files  # noqa: F401
from test_studio_owner import PREFIX, flow, owner_post  # noqa: F401
from test_studio_scenes import FILE, MANIFEST, SHA, SVG, start

pytestmark = pytest.mark.integration

EN = f"{SLUG}_en_short_std"
FAMILY_ID = "fam_01M9J3QWCD4WAD6FKB613Q5R90"


def translated(video_id: str = EN, language: str = "en-US", ids: tuple[str, ...] = ("S1",)) -> list:
    narration = "Why does a candle flame look round?"
    scenes = {
        **SCENES,
        "language": language,
        "scenes": [{**s, "narration": narration} for s in SCENES["scenes"]],
    }
    scenes["scenes"] = [dict(scenes["scenes"][0], id=i) for i in ids]
    scenes["scenes"][0]["assets"] = ["AST-API-HOOK"]
    return [
        _doc(
            f"videos/{video_id}/VIDEO.md",
            f"---\nvideo_id: {video_id}\nfamily_id: {FAMILY_ID}\nlanguage: {language}\n"
            "format: short\nedition: std\nvideo_revision: 1\n---\n",
        ),
        _doc(f"videos/{video_id}/deliverable.md", f"# Script\n\n“{narration}”\n"),
        _doc(f"videos/{video_id}/storyboard.md", "| S1 | flame | - |\n"),
        _doc(f"videos/{video_id}/scenes.json", json.dumps(scenes)),
        _doc(f"videos/{video_id}/assets/ASSET-MANIFEST.md", MANIFEST),
    ]


def approved(flow: Flow) -> None:
    start(flow, "automatic")  # develop done; the script gate passes by itself


def add(flow: Flow, language: str = "en-US"):
    return owner_post(flow, f"/videos/{VIDEO}/languages", {"language": language})


def test_a_language_is_a_new_video_in_the_family_without_new_pictures(flow: Flow) -> None:
    approved(flow)
    # A dashboard Video created before automatic private upload was enabled.
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_video SET gate_policy = gate_policy - 'stop_at'"))
    assert add(flow).status_code == 201
    assert add(flow).status_code == 409  # already being made
    claim = flow.claim("translate")
    assert claim["input"]["language"] == "en-US"
    path = f"videos/{EN}/assets/{FILE}"
    flow.upload(claim, path, SVG)  # the same picture, copied unchanged
    entry = {"path": path, "sha256": SHA, "media_type": "image/svg+xml"}
    machine = _doc(
        f"videos/{EN}/storyboard.json",
        json.dumps([{"narration": "Why does a candle flame look round?"}]),
    )
    done = flow.complete(claim, [*translated(), machine, entry])
    assert done.status_code == 200 and done.json()["video"] == 1, done.text
    row = flow.api.get(f"{PREFIX}/videos/{EN}")
    assert row.status_code == 200 and row.json()["language"] == "en-US"
    assert row.json()["stop_at"] == "ready"
    assert flow.one("SELECT count(DISTINCT family_id) FROM studio_video") == 1  # the same Family
    # no picture task, and the picture is the very same artifact
    assert flow.one("SELECT count(*) FROM studio_task WHERE kind = 'scene_visual'") == 0
    assert (
        flow.one(
            "SELECT count(DISTINCT artifact_id) FROM studio_asset WHERE path LIKE '%/assets/api-hook.svg'"
        )
        == 1
    )
    assert flow.one(f"SELECT count(*) FROM studio_asset WHERE scope_id = '{EN}'") == 1
    listed = flow.api.get(f"{PREFIX}/videos/{VIDEO}/languages").json()["videos"]
    assert {v["language"] for v in listed} == {"id-ID", "en-US"}
    assert add(flow).status_code == 409  # the language now exists


def test_a_translation_cannot_touch_the_source_or_change_the_scenes(flow: Flow) -> None:
    approved(flow)
    add(flow)
    claim = flow.claim("translate")
    other = flow.complete(claim, [_doc(f"videos/{VIDEO}/deliverable.md", "changed")])
    assert other.status_code == 422  # the source stays as it is
    extra = flow.complete(claim, translated(ids=("S1", "S9")))
    assert extra.status_code == 422 and "scene IDs" in extra.text


def test_only_an_approved_studio_video_can_be_translated(flow: Flow) -> None:
    start(flow)  # assisted: still waiting at the script gate
    assert add(flow).status_code == 409
    assert (
        owner_post(flow, f"/videos/{VIDEO}/languages", {"language": "not a language"}).status_code
        == 422
    )
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_video SET editorial_status = 'approved', owner = 'git'"))
    assert add(flow).status_code == 409
