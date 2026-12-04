"""The render bundle is untrusted input: validation and narration timing, without Node or Piper."""

from __future__ import annotations

import json
import wave
import zipfile
from pathlib import Path
from typing import Any

import pytest

from ve_worker_render import bundle as render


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


IMAGE = "assets/../a.svg"  # the file that `bundle` puts in the zip


def scene(**changes: Any) -> dict[str, Any]:
    return {"narration": "x", "screen_text": "x", "images": [IMAGE]} | changes


@pytest.mark.parametrize(
    "changes",
    [
        {"fps": 24},
        {"fps": 30},
        {"title": "x" * render.MAX_TEXT},
        {"scenes": [scene() for _ in range(render.MAX_SCENES)]},
        {"scenes": [scene(images=[IMAGE] * render.MAX_IMAGES)]},
        {"scenes": [scene(narration="x" * render.MAX_TEXT, screen_text="x" * render.MAX_TEXT)]},
        {"scenes": [scene(images=[IMAGE, IMAGE])], "handoff_id": "PH-1", "revision": "1.0"},
    ],
)
def test_the_limits_of_contract_version_1_are_accepted(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(bundle(tmp_path, **({"scenes": [scene()]} | changes)), public)
    assert props["scenes"]


@pytest.mark.parametrize(
    "changes",
    [
        {"width": 1920, "height": 1080},
        {"fps": 60},
        {"title": ""},
        {"title": "x" * (render.MAX_TEXT + 1)},
        {"scenes": [scene() for _ in range(render.MAX_SCENES + 1)]},
        {"scenes": [scene(images=[])]},
        {"scenes": [scene(images=[IMAGE] * (render.MAX_IMAGES + 1))]},
        {"scenes": [scene(narration="x" * (render.MAX_TEXT + 1))]},
        {"scenes": [scene(screen_text=" ")]},
        {"scenes": [scene(images=["a.gif"])]},
        {"scenes": "not a list"},
    ],
)
def test_what_contract_version_1_refuses_is_refused(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    with pytest.raises(render.BundleError):
        render.unpack(bundle(tmp_path, **({"scenes": [scene()]} | changes)), tmp_path)


def test_a_file_over_the_size_limit_is_refused(tmp_path: Path) -> None:
    big = tmp_path / "big.zip"
    with zipfile.ZipFile(big, "w") as archive:
        archive.writestr("bundle.json", "x" * (render.MAX_FILE_BYTES + 1))
    with pytest.raises(render.BundleError, match="larger"):
        render.unpack(big, tmp_path)


def test_something_that_is_not_a_zip_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "bundle.zip"
    path.write_text("not a zip")
    with pytest.raises(render.BundleError, match="not a render bundle"):
        render.unpack(path, tmp_path)


def test_a_path_outside_the_folder_is_never_written_to(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "bundle.json",
            json.dumps(
                {
                    "schema_version": 1,
                    "title": "t",
                    "fps": 25,
                    "width": 1080,
                    "height": 1920,
                    "scenes": [scene(images=["../escape.svg"])],
                }
            ),
        )
        archive.writestr("../escape.svg", "<svg/>")
    props = render.unpack(path, public)
    assert props["scenes"][0]["images"] == ["image0.svg"]
    assert not (tmp_path / "escape.svg").exists()
    assert [p.name for p in public.iterdir()] == ["image0.svg"]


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


def test_a_narration_is_split_into_the_sentences_the_voice_speaks() -> None:
    assert render.sentences("Satu. Dua koma 3,5 sampai 5,2. Tiga?") == [
        "Satu.",
        "Dua koma 3,5 sampai 5,2.",
        "Tiga?",
    ]


def test_sentence_cues_follow_the_voice_after_the_lead_in() -> None:
    cues = render.cues("Satu. Dua.", [1.0, 2.0], 25)
    lead = round(render.LEAD_SECONDS * 25)
    assert cues == [
        {"text": "Satu.", "start": lead, "frames": 25},
        {"text": "Dua.", "start": round((render.LEAD_SECONDS + 1.0) * 25), "frames": 50},
    ]


@pytest.mark.parametrize("spoken", [None, [], [1.0], [1.0, 1.0, 1.0]])
def test_no_cues_when_the_voice_gives_no_matching_timing(spoken: list[float] | None) -> None:
    assert render.cues("Satu. Dua.", spoken, 25) is None


def test_narrate_adds_cues_only_when_the_voice_reports_its_sentences(tmp_path: Path) -> None:
    def speak(_: str, target: Path) -> list[float]:
        with wave.open(str(target), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\0\0" * 24000)  # three seconds
        return [1.0, 2.0]

    props = {"fps": 25, "scenes": [{"id": "scene0", "narration": "Satu. Dua."}]}
    render.narrate(props, tmp_path, speak)
    assert [c["text"] for c in props["scenes"][0]["cues"]] == ["Satu.", "Dua."]
    assert props["scenes"][0]["frames"] == 90  # 0.25 + 3 + 0.35 seconds at 25 fps
