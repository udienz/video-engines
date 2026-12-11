# ruff: noqa: F811  (the imported fixtures are used by name)
"""The pronunciation lexicon of a Family and the voice profile of a preset."""

from __future__ import annotations

import json

import pytest
from test_studio_handoff import VIDEO, Flow, api  # noqa: F401
from test_studio_owner import PREFIX, flow  # noqa: F401
from test_studio_scenes import start

from ve_contracts.models import StudioPresetV1
from ve_persistence import audit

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


# --- voice preview -----------------------------------------------------------------------------

LIBRA = {"engine": "libra", "model": "Libra-TTS", "voice": "nina"}


def _give_voice(flow: Flow, voice: dict | None = LIBRA) -> None:
    from sqlalchemy import text

    with flow.engine.begin() as conn:
        conn.execute(
            text("UPDATE studio_preset SET defaults = defaults || CAST(:d AS jsonb)"),
            {"d": json.dumps({"voice": voice} if voice else {})},
        )


def _preview(flow: Flow, text_: str = "NASA mengukur bumi."):
    return flow.api.post(
        f"{PREFIX}/videos/{VIDEO}/voice-preview",
        json={"text": text_},
        headers={"Origin": "https://lan.internal:8443", "X-CSRF-Token": "owner-csrf"},
    )


def test_a_preview_is_a_tts_instance_with_the_voice_and_the_lexicon_applied(flow: Flow) -> None:
    start(flow)
    assert _preview(flow).status_code == 409  # the preset has no voice yet
    _give_voice(flow)
    put(flow, {"entries": [ENTRY]})
    started = _preview(flow)
    assert started.status_code == 201, started.text
    instance = started.json()["instance_id"]
    assert _preview(flow).status_code == 409  # one at a time
    waiting = flow.api.get(f"{PREFIX}/voice-previews/{instance}").json()
    assert waiting["ready"] is False and waiting["task_state"] in ("READY", "PENDING")
    # the published definition carries the profile, and the spoken script the respelling
    payload = flow.one(
        "SELECT v.payload FROM workflow_definition_version v JOIN workflow_instance i "
        f"ON i.definition_version_id = v.id WHERE i.id = '{instance}'"
    )
    (task,) = payload["tasks"]
    assert task["parameters"] == LIBRA and task["task_type"] == "media.tts"
    assert flow.api.get(f"{PREFIX}/voice-previews/{instance}/audio").status_code == 404  # not ready


def test_a_finished_preview_serves_its_first_wav_and_the_text_is_bounded(flow: Flow) -> None:
    import io
    import wave
    import zipfile

    from sqlalchemy import text

    from ve_contracts.narration import AUDIO_TYPE
    from ve_orchestrator import artifacts

    start(flow)
    _give_voice(flow)
    assert _preview(flow, "x" * 301).status_code == 422
    instance = _preview(flow).json()["instance_id"]
    wav = io.BytesIO()
    with wave.open(wav, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        out.writeframes(b"\0\0" * 2400)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("narration.json", "{}")
        zf.writestr("scene1.wav", wav.getvalue())
    state = flow.api.app.state
    upload = state.store.upload(state.storage.max_artifact_bytes)
    upload.write(archive.getvalue())
    stored = artifacts.register_asset(
        state.engine,
        state.storage,
        upload,
        upload.seal(),
        artifact_type=AUDIO_TYPE,
        media_type="application/zip",
        actor=audit.Actor("system", "test"),
    )
    upload.abort()
    with flow.engine.begin() as conn:
        task = conn.execute(
            text("SELECT id FROM task_instance WHERE workflow_instance_id = :i"), {"i": instance}
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO task_artifact (task_id, role, name, artifact_id) "
                "VALUES (:t, 'output', 'narration', :a)"
            ),
            {"t": task, "a": stored.artifact_id},
        )
        conn.execute(
            text("UPDATE task_instance SET state = 'SUCCEEDED' WHERE id = :t"), {"t": task}
        )
        conn.execute(
            text("UPDATE workflow_instance SET state = 'SUCCEEDED' WHERE id = :i"), {"i": instance}
        )
    assert flow.api.get(f"{PREFIX}/voice-previews/{instance}").json()["ready"] is True
    audio = flow.api.get(f"{PREFIX}/voice-previews/{instance}/audio")
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/wav"
    assert audio.content == wav.getvalue()
    assert _preview(flow).status_code == 201  # the first one is over, so another may start


def test_the_respelling_matches_the_editorial_lexicon() -> None:
    from ve_api.studio.voice_preview import spoken

    entries = [
        {"from": "bumi", "to": "boo-mi"},
        {"from": "Kerak bumi", "to": "kerak buumi"},
        {"from": "NASA", "to": "nasa", "case": True},
    ]
    # the same vector as video-editorial tests/test_lexicon.py
    assert (
        spoken("NASA, Nasa, Kerak bumi, bumiputra.", entries)
        == "nasa, Nasa, kerak buumi, bumiputra."
    )
