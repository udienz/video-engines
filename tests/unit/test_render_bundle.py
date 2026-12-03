"""The render bundle is untrusted input: validation and narration timing, without Node or Piper."""

from __future__ import annotations

import importlib.util
import json
import wave
import zipfile
from pathlib import Path
from typing import Any

import pytest

SPEC = importlib.util.spec_from_file_location(
    "render_bundle", Path(__file__).resolve().parents[2] / "workers" / "render" / "render_bundle.py"
)
assert SPEC and SPEC.loader
render = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(render)


def bundle(tmp_path: Path, **changes: Any) -> Path:
    document: dict[str, Any] = {
        "schema_version": 1,
        "title": "Demo",
        "fps": 25,
        "width": 1080,
        "height": 1920,
        "scenes": [{"narration": "Halo.", "screen_text": "Halo", "images": ["assets/../a.svg"]}],
    }
    document.update(changes)
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
        archive.writestr("assets/../a.svg", "<svg/>")
    return path


def test_images_are_written_under_generated_names_only(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(bundle(tmp_path), public)
    assert props["scenes"][0]["images"] == ["image0.svg"]
    assert [p.name for p in public.iterdir()] == ["image0.svg"]
    assert not (tmp_path / "a.svg").exists()


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 2},
        {"fps": 500},
        {"scenes": []},
        {"scenes": [{"narration": "", "screen_text": "x", "images": ["assets/../a.svg"]}]},
        {"scenes": [{"narration": "x", "screen_text": "x", "images": ["missing.svg"]}]},
        {"scenes": [{"narration": "x", "screen_text": "x", "images": ["bundle.json"]}]},
    ],
)
def test_a_bad_bundle_is_refused(tmp_path: Path, changes: dict[str, Any]) -> None:
    with pytest.raises(render.BundleError):
        render.unpack(bundle(tmp_path, **changes), tmp_path)


def test_the_voice_sets_the_length_of_each_scene(tmp_path: Path) -> None:
    def speak(_: str, target: Path) -> None:
        with wave.open(str(target), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\0\0" * 16000)  # two seconds

    props = {"fps": 25, "scenes": [{"id": "scene0", "narration": "x"}]}
    assert render.narrate(props, tmp_path, speak) == pytest.approx(65 / 25)
    assert props["scenes"][0]["frames"] == 65
