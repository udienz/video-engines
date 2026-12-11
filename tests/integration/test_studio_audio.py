# ruff: noqa: F811  (the imported fixtures are used by name)
"""The pronunciation lexicon of a Family and the voice profile of a preset."""

from __future__ import annotations

import json

import pytest
from test_studio_handoff import VIDEO, Flow, api  # noqa: F401
from test_studio_owner import PREFIX, flow  # noqa: F401
from test_studio_scenes import start

from ve_contracts.models import StudioPresetV1

pytestmark = pytest.mark.integration

ENTRY = {"from": "NASA", "to": "na-sa", "case": False}


def put(flow: Flow, body: dict, video: str = VIDEO):
    return flow.api.put(
        f"{PREFIX}/videos/{video}/lexicon",
        json=body,
        headers={"Origin": "https://lan.internal:8443", "X-CSRF-Token": "owner-csrf"},
    )


def test_a_lexicon_is_versioned_and_repackages_an_approved_video(flow: Flow) -> None:
    start(flow, "automatic")  # approved
    flow.claim("package")  # a package task is open: no second one is queued
    assert flow.api.get(f"{PREFIX}/videos/{VIDEO}/lexicon").json() == {"version": 0, "entries": []}
    first = put(flow, {"entries": [ENTRY]})
    assert first.status_code == 200 and first.json() == {"version": 1, "repackage": False}
    assert put(flow, {"entries": [ENTRY]}).json()["version"] == 1  # same content: same version
    with flow.engine.begin() as conn:
        from sqlalchemy import text

        conn.execute(text("UPDATE studio_task SET status = 'cancelled' WHERE kind = 'package'"))
    second = put(flow, {"entries": [ENTRY, {"from": "LED", "to": "el-i-di", "case": True}]})
    assert second.json() == {"version": 2, "repackage": True}
    assert (
        flow.one("SELECT count(*) FROM studio_task WHERE kind = 'package' AND status = 'queued'")
        == 1
    )
    body = flow.one(
        "SELECT body FROM studio_document WHERE kind = 'lexicon' ORDER BY version DESC LIMIT 1"
    )
    assert [e["from"] for e in json.loads(body)["entries"]] == ["NASA", "LED"]
    assert flow.api.get(f"{PREFIX}/videos/{VIDEO}/lexicon").json()["version"] == 2


def test_a_bad_lexicon_is_refused(flow: Flow) -> None:
    start(flow)
    assert put(flow, {"entries": [ENTRY, {**ENTRY, "to": "x"}]}).status_code == 409  # twice
    assert put(flow, {"entries": [{"from": "", "to": "x"}]}).status_code == 422
    assert put(flow, {"entries": [{"from": "a" * 81, "to": "x"}]}).status_code == 422
    assert put(flow, {"entries": [ENTRY] * 501}).status_code == 422
    assert put(flow, {"entries": [ENTRY]}, video="nope_id_short_std").status_code == 404


def test_a_voice_profile_must_fit_its_engine() -> None:
    base = {
        "preset_key": "p",
        "title": "p",
        "brand_id": "b",
        "format": "short",
        "defaults": {
            "gate_policy": "assisted",
            "fps": 30,
            "width": 1080,
            "height": 1920,
            "target_seconds": 60,
            "language": "id-ID",
        },
    }

    def preset(voice: dict) -> StudioPresetV1:
        return StudioPresetV1.model_validate(
            {**base, "defaults": {**base["defaults"], "voice": voice}}
        )

    assert preset({"engine": "libra", "model": "Libra-TTS", "voice": "nina"}).defaults.voice
    assert preset({"engine": "f5", "model": "F5-TTS-INDO-FINETUNE-V2", "nfe": 32}).defaults.voice
    for bad in (
        {"engine": "libra", "model": "Libra-TTS"},  # no voice
        {"engine": "libra", "model": "Libra-TTS", "voice": "nobody"},
        {"engine": "libra", "model": "Libra-TTS", "voice": "nina", "nfe": 32},
        {"engine": "f5", "model": "m"},  # no steps
        {"engine": "f5", "model": "m", "nfe": 32, "voice": "nina"},
    ):
        with pytest.raises(ValueError):
            preset(bad)
