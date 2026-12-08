"""The reuse key: what reaches the audio changes it, what does not reach the audio never does."""

from __future__ import annotations

import pytest

from ve_contracts.narration import reuse_key

SHA = "a" * 64
PARAMS = {"engine": "f5", "model": "F5-TTS-INDO-FINETUNE-V2", "nfe": 32}


def test_the_key_is_stable_and_ignores_key_order() -> None:
    assert reuse_key(SHA, PARAMS) == reuse_key(SHA, dict(reversed(PARAMS.items())))
    assert len(reuse_key(SHA, PARAMS)) == 64


@pytest.mark.parametrize(
    "changed",
    [
        ("script", "b" * 64),
        ("engine", "piper"),
        ("model", "F5-TTS-INDO-FINETUNE-V3"),
        ("nfe", 16),
    ],
)
def test_anything_that_reaches_the_audio_changes_the_key(changed: tuple[str, object]) -> None:
    name, value = changed
    script = value if name == "script" else SHA
    params = PARAMS if name == "script" else {**PARAMS, name: value}
    assert reuse_key(str(script), params) != reuse_key(SHA, PARAMS)
