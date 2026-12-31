"""E2 renderer parity: one frozen bundle, both renderers, the same picture and the same audio.

Remotion and HyperFrames are first-class backends (VISUAL-ASSET-STUDIO-PLAN.md §27). These tests
pin the shared input: the same bundle, the same image bytes, the same scene and shot timing, the
same caption rule and one canonical WAV. What each backend draws beyond that is a named gap, never
a silent substitution. The browser and Remotion themselves are not run here (E2-03 does that).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import wave
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_render_bundle import narration_zip

from ve_worker import TaskFailureError
from ve_worker_render import bundle as render
from ve_worker_render import hyperframes as hf
from ve_worker_render.adapter import (
    REMOTION_FEATURES,
    RenderAdapter,
    renderer_features,
    renderer_templates,
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "e2-parity"
CAL = "Kalimat pertama untuk cerita."  # four words: two shots cover the scene
SECOND = "Baris kedua dengan kata tambahan."


def parity_bundle(tmp_path: Path, **changes: Any) -> Path:
    """A version 2 bundle: two scenes, three images, crossfade, dip, slow push, screen text."""
    document: dict[str, Any] = {
        "schema_version": 2,
        "title": "Parity",
        "fps": 25,
        "width": 1080,
        "height": 1920,
        "scenes": [
            {
                "narration": CAL,
                "screen_text": "Parity satu",
                "shots": [
                    {
                        "id": "s1",
                        "words": [0, 2],
                        "transition_in": {"type": "cut", "duration_ms": 0},
                        "image": "assets/a.svg",
                    },
                    {
                        "id": "s2",
                        "words": [2, 4],
                        "transition_in": {"type": "crossfade", "duration_ms": 400},
                        "motion": "slow_push",
                        "image": "assets/b.svg",
                        "screen_text": "Parity dua",
                    },
                ],
            },
            {
                "narration": SECOND,
                "screen_text": "Parity tiga",
                "shots": [
                    {
                        "id": "s3",
                        "words": [0, 5],
                        "transition_in": {"type": "dip", "duration_ms": 500},
                        "image": "assets/c.svg",
                    },
                ],
            },
        ],
    }  # fmt: skip
    document.update(changes)
    path = tmp_path / "parity.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
        for name, body in (("a", "<svg id='a'/>"), ("b", "<svg id='b'/>"), ("c", "<svg id='c'/>")):
            archive.writestr(f"assets/{name}.svg", body)
    return path


def staged(tmp_path: Path, source: Path) -> tuple[dict[str, Any], Path]:
    """The props both renderers receive, from the same bundle and the same canonical narration."""
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(source, public)
    archive = narration_zip(
        tmp_path / "narration.zip",
        [scene["narration"] for scene in props["scenes"]],
        spoken=[1.0],  # one sentence per scene, spoken exactly as long as the scene
    )
    total, _ = render.apply_narration(props, public, archive)
    props.pop("renderer")
    props.pop("renderer_reason")
    props.pop("music")
    assert total > 0
    return props, public


def test_a_plain_2d_bundle_has_no_gap_in_either_backend(tmp_path: Path) -> None:
    props, _ = staged(tmp_path, parity_bundle(tmp_path))
    assert hf.gaps(props, 1.0) == ()
    assert hf.gaps(props, 0.5) == ()  # a smaller picture is drawn, not downgraded
    assert {"2d", "captions", "transitions", "landscape", "scale"} <= set(
        renderer_features(("hyperframes",))["hyperframes"]
    )
    assert set(renderer_features(("hyperframes",))["hyperframes"]) <= set(REMOTION_FEATURES)


def test_the_page_receives_the_same_timing_and_the_same_assets(tmp_path: Path) -> None:
    props, public = staged(tmp_path, parity_bundle(tmp_path))
    page = hf.project(props, public, tmp_path / "hf", 1.0)
    html = (page / "index.html").read_text()
    start = html.index('id="props">') + len('id="props">')
    drawn = json.loads(html[start : html.index("</script>", start)].replace("<\\/", "</"))
    assert drawn["width"] == props["width"] and drawn["height"] == props["height"]
    assert drawn["fps"] == props["fps"]
    for shown, copied in zip(drawn["scenes"], props["scenes"], strict=True):
        assert shown["frames"] == copied["frames"]
        assert shown["cues"] == copied["cues"]
        assert [shot["start"] for shot in shown["shots"]] == [
            shot["start"] for shot in copied["shots"]
        ]
        assert "audio" not in shown
    for name in {i for s in props["scenes"] for i in s["images"]} | {
        shot["image"] for s in props["scenes"] for shot in s.get("shots", [])
    }:
        assert (page / "assets" / name).read_bytes() == (public / name).read_bytes()


def test_both_backends_get_one_canonical_wav_at_the_scene_starts(tmp_path: Path) -> None:
    props, public = staged(tmp_path, parity_bundle(tmp_path))
    clip = tmp_path / "narration.wav"
    seconds = hf.narration(props, public, clip)
    frames = sum(scene["frames"] for scene in props["scenes"])
    assert seconds == pytest.approx(frames / props["fps"], abs=1e-6)
    with wave.open(str(clip)) as out:
        assert out.getframerate() == 8000 and out.getnchannels() == 1
        assert out.getnframes() == round(seconds * 8000)
    # Remotion reads the same per-scene WAVs through its own sequence; the timeline is the proof
    # that both put each scene at the same second.
    timeline = render.timeline(props)
    assert [entry["start_seconds"] for entry in timeline] == [
        round(sum(s["frames"] for s in props["scenes"][:i]) / props["fps"], 3)
        for i in range(len(props["scenes"]))
    ]


@pytest.mark.skipif(
    shutil.which("node") is None, reason="node is needed to run the shared page logic"
)
def test_the_shared_caption_rule_matches_the_frozen_picture(tmp_path: Path) -> None:
    props, _ = staged(tmp_path, parity_bundle(tmp_path))
    (tmp_path / "props.json").write_text(json.dumps(props))
    frames = "0,3,7,12,18,24,30,45"
    done = subprocess.run(
        [
            "node",
            str(FIXTURE / "frame-state.mjs"),
            str(Path(hf.__file__).parent.parent.parent / "hyperframes" / "scene-state.js"),
            str(tmp_path / "props.json"),
            frames,
        ],
        capture_output=True,
        check=True,
        text=True,
        timeout=120,
    )  # fmt: skip
    assert json.loads(done.stdout) == json.loads((FIXTURE / "frame-state.json").read_text())


@pytest.mark.skipif(
    shutil.which("node") is None, reason="node is needed to run the shared page logic"
)
def test_a_long_picture_shot_changes_its_framing_with_the_sentences() -> None:
    """One picture held for several sentences moves in and out; a drawing is never cropped."""
    page = Path(hf.__file__).parent.parent.parent / "hyperframes" / "scene-state.js"
    cues = [{"start": n * 100, "frames": 100} for n in range(3)]
    shot = {"image": "a.jpg", "start": 0, "frames": 300, "motion": "slow_push"}
    short = {**shot, "frames": 45}
    cases = [
        *([shot, cues, frame] for frame in (0, 99, 100, 199, 200, 299)),
        [short, [{"start": 0, "frames": 20}, {"start": 20, "frames": 25}], 30],
        [{**shot, "image": "a.svg"}, cues, 150],
        [{**shot, "motion": "none"}, cues, 150],
    ]
    code = (
        f"import {{pictureView}} from {json.dumps(page.as_uri())};"
        f"console.log(JSON.stringify({json.dumps(cases)}.map(([s, c, f]) => pictureView(s, c, f, 25))))"
    )
    done = subprocess.run(
        ["node", "--input-type=module", "-e", code],
        capture_output=True, check=True, text=True, timeout=60,
    )  # fmt: skip
    views = json.loads(done.stdout)
    scales = [view["scale"] for view in views]
    assert scales[0] == 1 and 1 < scales[1] < 1.1  # wide, pushing in slowly
    assert scales[2] > 1.15 and scales[4] < 1.1  # closer on the next sentence, then wide again
    assert views[0]["x"] < views[5]["x"]  # a picture wider than the frame is panned
    assert scales[6] < 1.1  # a sentence too short to read a new framing keeps the old one
    assert views[7] == {"scale": 1, "x": 50, "whole": True}
    assert views[8] == {"scale": 1, "x": 50, "whole": False}


def test_both_compositions_use_one_picture_rule() -> None:
    """A picture fills the frame in both renderers, framed by the shared ``pictureView``."""
    root = Path(__file__).resolve().parents[2] / "workers" / "render"
    composition = (root / "remotion" / "src" / "index.tsx").read_text()
    assert (
        "pictureView" in composition
        and "#area { position: absolute; inset: 0;"
        in (root / "hyperframes" / "template.html").read_text()
    )
    assert render.SHOT_AREA == (1080, 1920)


def test_both_compositions_use_one_caption_rule() -> None:
    """Remotion imports the HyperFrames module; neither may grow its own chunking again."""
    root = Path(__file__).resolve().parents[2] / "workers" / "render"
    composition = (root / "remotion" / "src" / "index.tsx").read_text()
    assert 'from "../../hyperframes/scene-state.js"' in composition
    assert "chunkAt" in composition
    assert "i += 7" not in composition  # the 7-word cut lives in scene-state.js only
    page = (root / "hyperframes" / "scene-state.js").read_text()
    assert "export const chunkAt" in page and "export { captionAt }" in page


def test_a_landscape_bundle_is_drawn_with_the_wide_layout(tmp_path: Path) -> None:
    """Portrait and landscape are one page and one rule, not a second renderer mode."""
    props, public = staged(tmp_path, parity_bundle(tmp_path, width=1920, height=1080))
    assert hf.gaps(props, 1.0) == ()
    page = hf.project(props, public, tmp_path / "hf", 1.0)
    html = (page / "index.html").read_text()
    assert 'data-wide="true"' in html and 'data-width="1920" data-height="1080"' in html
    assert '#root[data-wide="true"] #headline' in html  # the wide layout, as Remotion uses


def test_auto_picks_the_first_enabled_backend_that_draws_every_needed_feature(
    tmp_path: Path,
) -> None:
    """`auto` is resolved from the host, in the operator's order, and never downgraded."""
    props, _ = staged(tmp_path, parity_bundle(tmp_path))
    stub = SimpleNamespace(_render=SimpleNamespace(enabled=("hyperframes", "remotion")))
    name, choice = RenderAdapter._auto_renderer(stub, props, 1.0)
    assert name == "hyperframes"
    assert choice["missing"] == {}
    stub._render.enabled = ("remotion", "hyperframes")
    assert RenderAdapter._auto_renderer(stub, props, 1.0)[0] == "remotion"


def test_auto_fails_by_name_when_no_backend_draws_the_bundle(tmp_path: Path) -> None:
    """A feature neither backend carries is a named gap, not a render on the other one."""
    props, _ = staged(tmp_path, parity_bundle(tmp_path))
    props["scenes"][0]["shots"][0]["template"] = "mystery@9"
    stub = SimpleNamespace(_render=SimpleNamespace(enabled=("hyperframes", "remotion")))
    with pytest.raises(TaskFailureError) as refused:
        RenderAdapter._auto_renderer(stub, props, 1.0)
    assert refused.value.reason_code == "render.capability_gap"
    assert "mystery@9" in refused.value.detail["needed"]
    assert refused.value.detail["missing"]["hyperframes"]
    assert refused.value.detail["missing"]["remotion"]


def test_the_advertisement_names_the_templates_each_backend_can_draw() -> None:
    """Features say a backend draws the catalogue; this says which templates are on the host."""
    templates = renderer_templates(("hyperframes", "remotion"))
    assert set(templates) == {"hyperframes", "remotion"}
    assert "compose@1" in templates["remotion"]
    assert set(templates["hyperframes"]) <= set(templates["remotion"])
