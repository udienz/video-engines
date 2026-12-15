"""The Produksi panel: what the render used wins over what the workflow and the bundle ask for."""

from __future__ import annotations

from ve_api.studio.routes import describe

WORKFLOW = {"engine": "libra", "model": "Libra-TTS", "voice": "nina"}


def test_before_a_render_the_workflow_and_the_bundle_are_shown() -> None:
    info = describe("production-render", {}, WORKFLOW, "hyperframes")
    assert info.tts is not None and info.renderer is not None
    assert (info.tts.engine, info.tts.model, info.tts.nfe, info.tts.voice, info.tts.source) == (
        "libra",
        "Libra-TTS",
        None,
        "nina",
        "workflow",
    )
    assert (info.renderer.name, info.renderer.source) == ("hyperframes", "bundle")


def test_a_finished_render_says_what_it_used() -> None:
    rendered = {
        "renderer": "remotion",
        "narration": {"engine": "libra", "model": "libra-1", "voice": "sari", "nfe": None},
    }
    info = describe("production-render", rendered, WORKFLOW, "hyperframes")
    assert info.tts is not None and info.renderer is not None
    assert (info.tts.engine, info.tts.voice, info.tts.source) == ("libra", "sari", "render")
    assert (info.renderer.name, info.renderer.source) == ("remotion", "render")


def test_nothing_known_is_none_not_a_guess() -> None:
    info = describe(None, {"narration": {"engine": 5}}, None, None)
    assert info.tts is None and info.renderer is None and info.workflow_key is None
