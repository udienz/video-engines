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
        {"schema_version": 3},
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


# ---- version 2: shots bound to narration words ----

NARRATION = "Satu dua tiga. Empat lima enam tujuh."  # 7 words, 2 sentences


def shot(shot_id: str, words: list[int], **changes: Any) -> dict[str, Any]:
    return {
        "id": shot_id,
        "kind": "still_image",
        "image": IMAGE,
        "words": words,
        "transition_in": {"type": "cut", "duration_ms": 0},
        "motion": "none",
    } | changes


def scene_v2(shots: list[dict[str, Any]] | None = None, **changes: Any) -> dict[str, Any]:
    if shots is None:
        shots = [
            shot("a", [0, 3]),
            shot("b", [3, 7], transition_in={"type": "crossfade", "duration_ms": 400}),
        ]
    return {"narration": NARRATION, "shots": shots} | changes


def v2(tmp_path: Path, *scenes: dict[str, Any]) -> dict[str, Any]:
    public = tmp_path / "public"
    public.mkdir(parents=True, exist_ok=True)
    return render.unpack(
        bundle(tmp_path, schema_version=2, scenes=list(scenes or [scene_v2()])), public
    )


def test_a_version_2_bundle_gives_shots_bound_to_words_and_the_same_image_once(
    tmp_path: Path,
) -> None:
    props = v2(tmp_path)
    shots = props["scenes"][0]["shots"]
    assert [s["words"] for s in shots] == [[0, 3], [3, 7]]
    assert [s["image"] for s in shots] == ["image0.svg", "image0.svg"]
    assert shots[1]["transition"] == "crossfade" and shots[1]["fadeMs"] == 400
    assert props["scenes"][0]["screenText"] == ""  # optional in version 2
    assert len(list((tmp_path / "public").iterdir())) == 1


def test_a_shot_may_carry_its_own_screen_text(tmp_path: Path) -> None:
    props = v2(tmp_path, scene_v2([shot("a", [0, 7], screen_text="Judul")], screen_text="Adegan"))
    assert props["scenes"][0]["shots"][0]["screenText"] == "Judul"
    assert props["scenes"][0]["screenText"] == "Adegan"


@pytest.mark.parametrize(
    "scene_changes",
    [
        {"shots": []},
        {"shots": [shot("a", [0, 3])]},  # does not cover the 7 words
        {"shots": [shot("a", [0, 3]), shot("b", [4, 7])]},  # a gap
        {"shots": [shot("a", [0, 4]), shot("b", [3, 7])]},  # an overlap
        {"shots": [shot("a", [0, 8])]},  # past the last word
        {"shots": [shot("a", [0, 3]), shot("a", [3, 7])]},  # same id twice
        {"shots": [shot("a", [0, 7], transition_in={"type": "wipe", "duration_ms": 0})]},
        {"shots": [shot("a", [0, 7], transition_in={"type": "cut", "duration_ms": 1001})]},
        {"shots": [shot("a", [0, 7], transition_in={"type": "cut", "duration_ms": -1})]},
        {"shots": [shot("a", [0, 7], motion="spin")]},
        {"shots": [shot("a", [0, 7], image="a.gif")]},
        {"shots": [shot("a", [0, 7], image="missing.svg")]},
        {"shots": [shot("a", [0, 7], kind="x" * 65)]},
        {"shots": [shot("x" * 65, [0, 7])]},
        {"shots": [shot("a", [0, 7])], "images": [IMAGE]},  # a version 2 scene holds no images
    ],
)
def test_what_version_2_refuses_is_refused(tmp_path: Path, scene_changes: dict[str, Any]) -> None:
    with pytest.raises(render.BundleError):
        v2(tmp_path, scene_v2(**scene_changes))


def test_the_first_shot_of_a_bundle_must_start_with_a_cut(tmp_path: Path) -> None:
    fade = {"type": "crossfade", "duration_ms": 300}
    with pytest.raises(render.BundleError, match="cut"):
        v2(tmp_path, scene_v2([shot("a", [0, 7], transition_in=fade)]))
    props = v2(
        tmp_path, scene_v2(), scene_v2([shot("c", [0, 7], transition_in=fade)])
    )  # later scenes may fade
    assert len(props["scenes"]) == 2


def test_the_shot_and_image_limits_of_version_2(tmp_path: Path) -> None:
    many = [shot(f"s{i}", [i, i + 1]) for i in range(render.MAX_SHOTS_PER_SCENE)]
    props = v2(tmp_path, scene_v2(many, narration=" ".join(["w"] * render.MAX_SHOTS_PER_SCENE)))
    assert len(props["scenes"][0]["shots"]) == render.MAX_SHOTS_PER_SCENE
    over = [shot(f"s{i}", [i, i + 1]) for i in range(render.MAX_SHOTS_PER_SCENE + 1)]
    with pytest.raises(render.BundleError):
        v2(
            tmp_path / "x",
            scene_v2(over, narration=" ".join(["w"] * (render.MAX_SHOTS_PER_SCENE + 1))),
        )
    scenes = [
        scene_v2([shot(f"s{n}-{i}", [i, i + 1]) for i in range(40)], narration=" ".join(["w"] * 40))
        for n in range(render.MAX_SHOTS // 40 + 1)
    ]
    with pytest.raises(render.BundleError, match="shots"):
        v2(tmp_path / "y", *scenes[: render.MAX_SHOTS // 40 + 1])


def test_a_version_1_bundle_with_a_shots_field_still_renders_by_its_images(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    document = scene() | {"shots": "ignored"}
    props = render.unpack(bundle(tmp_path, scenes=[document]), public)
    assert "shots" not in props["scenes"][0]


def timed_scene(shots: list[dict[str, Any]], frames: int = 150) -> dict[str, Any]:
    return {"id": "scene0", "narration": NARRATION, "frames": frames, "shots": shots}


def test_shots_start_at_the_first_word_they_name_using_the_sentence_cues() -> None:
    cues = render.cues(NARRATION, [1.0, 2.0], 25)
    scene = timed_scene(
        [
            {"words": [0, 3], "transition": "cut", "fadeMs": 0, "motion": "none"},
            {"words": [3, 7], "transition": "crossfade", "fadeMs": 400, "motion": "none"},
        ]
    )
    render.place_shots(scene, cues, 25)
    first, second = scene["shots"]
    assert first["start"] == 0
    assert second["start"] == cues[1]["start"]  # word 3 opens the second sentence
    assert first["frames"] + second["frames"] == scene["frames"]
    assert first["start"] + first["frames"] == second["start"]
    assert second["fade"] == 10  # 400 ms at 25 fps


def test_without_sentence_cues_words_are_spread_over_the_spoken_part_of_the_scene() -> None:
    scene = timed_scene(
        [
            {"words": [0, 4], "transition": "cut", "fadeMs": 0, "motion": "none"},
            {"words": [4, 7], "transition": "cut", "fadeMs": 0, "motion": "none"},
        ]
    )
    render.place_shots(scene, None, 25)
    lead = round(render.LEAD_SECONDS * 25)
    assert lead < scene["shots"][1]["start"] < scene["frames"]
    assert sum(s["frames"] for s in scene["shots"]) == scene["frames"]


def test_a_fade_never_swallows_a_neighbouring_shot() -> None:
    cues = render.cues(NARRATION, [1.0, 2.0], 25)
    scene = timed_scene(
        [
            {"words": [0, 3], "transition": "cut", "fadeMs": 0, "motion": "none"},
            {"words": [3, 7], "transition": "dip", "fadeMs": 1000, "motion": "none"},
        ]
    )
    render.place_shots(scene, cues, 25)
    first, second = scene["shots"]
    assert second["fade"] == min(25, second["frames"] // 2, first["frames"] // 2)
    assert first["fade"] == 0


def test_a_shot_shorter_than_a_frame_is_refused() -> None:
    scene = timed_scene(
        [
            {"words": [0, 1], "transition": "cut", "fadeMs": 0, "motion": "none"},
            {"words": [1, 2], "transition": "cut", "fadeMs": 0, "motion": "none"},
            {"words": [2, 7], "transition": "cut", "fadeMs": 0, "motion": "none"},
        ],
        frames=3,
    )
    with pytest.raises(render.BundleError, match="less than one frame"):
        render.place_shots(scene, None, 25)


def test_narrate_places_the_shots_of_a_version_2_scene(tmp_path: Path) -> None:
    def speak(_: str, target: Path) -> list[float]:
        with wave.open(str(target), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\0\0" * 24000)  # three seconds
        return [1.0, 2.0]

    props = v2(tmp_path)
    props["scenes"][0]["narration"] = NARRATION
    render.narrate(props, tmp_path, speak)
    shots = props["scenes"][0]["shots"]
    assert [s["frames"] for s in shots] == [shots[1]["start"], 90 - shots[1]["start"]]
    assert all("fadeMs" not in s and "fade" in s for s in shots)
