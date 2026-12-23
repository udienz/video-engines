"""A Video that declares no visual style still packages the story its storyboard draws.

A develop session can leave ``visual_style`` at ``auto`` while writing a run of compose@1
shots. Before this, ``studio_story_document`` returned None for ``auto`` and the builder fell
back to a version 1 bundle with no images in any scene, which the render worker refuses with
``render.bundle_invalid`` after the claim. The builder now reads the storyboard and builds the
story bundle from what it actually draws.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/contract/fixtures/compose-scene/valid"
sys.path.insert(0, str(ROOT / "runner" / "scripts"))

pytest.importorskip("yaml")
import build_bundle  # noqa: E402

from ve_worker_render import bundle as render  # noqa: E402


def workdir(tmp_path: Path, style: str) -> tuple[Path, Path]:
    root = tmp_path
    video_dir = root / "videos" / "auto_compose"
    video_dir.mkdir(parents=True)
    (root / ".studio").mkdir()
    (root / ".studio/task.json").write_text(
        json.dumps(
            {
                "input": {
                    "visual_style": style,
                    "visual_plan": {"width": 1080, "height": 1920, "fps": 30},
                }
            }
        )
    )
    return root, video_dir


def scenes() -> dict[str, Any]:
    return {
        "title": "Sungai",
        "language": "id-ID",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "scenes": [{"id": "S1", "narration": "Satu dua.", "assets": []}],
    }


def test_auto_style_builds_the_compose_story_it_draws(tmp_path: Path) -> None:
    root, video_dir = workdir(tmp_path, "auto")
    compose = json.loads((FIXTURES / "flat.json").read_text())
    (video_dir / "storyboard.json").write_text(
        json.dumps([{"narration": "Satu dua.", "compose": compose}])
    )

    document = build_bundle.studio_story_document(root, video_dir, scenes(), "hyperframes", {})

    assert document is not None
    assert document["schema_version"] == 5
    assert document["renderer"] == "hyperframes"
    assert [scene["shots"][0]["template"] for scene in document["scenes"]] == ["compose@1"]


def test_auto_style_keeps_the_asset_path_when_the_storyboard_draws_nothing(tmp_path: Path) -> None:
    root, video_dir = workdir(tmp_path, "auto")
    (video_dir / "storyboard.json").write_text(json.dumps([{"narration": "Satu dua."}]))

    document = build_bundle.studio_story_document(root, video_dir, scenes(), "hyperframes", {})

    assert document is None


@pytest.mark.parametrize(
    ("style", "fixture", "projection"),
    [
        ("cartoon-2d", "flat.json", "flat"),
        ("cartoon-2.5d", "layered.json", "layered"),
        ("full-3d", "s2.json", "perspective"),
    ],
)
def test_an_explicit_style_builds_the_compose_scene_it_declares(
    tmp_path: Path, style: str, fixture: str, projection: str
) -> None:
    """Each Studio style bounds the scene to its own projection; a bare string has no such bound."""
    root, video_dir = workdir(tmp_path, style)
    compose = json.loads((FIXTURES / fixture).read_text())
    (video_dir / "storyboard.json").write_text(
        json.dumps([{"narration": "Satu dua.", "compose": compose}])
    )

    document = build_bundle.studio_story_document(root, video_dir, scenes(), "hyperframes", {})

    assert document is not None
    shot = document["scenes"][0]["shots"][0]
    assert shot["template"] == "compose@1"
    assert shot["params"]["projection"] == projection


def test_an_explicit_style_refuses_a_scene_with_another_projection(tmp_path: Path) -> None:
    root, video_dir = workdir(tmp_path, "cartoon-2d")
    compose = json.loads((FIXTURES / "layered.json").read_text())
    (video_dir / "storyboard.json").write_text(
        json.dumps([{"narration": "Satu dua.", "compose": compose}])
    )

    with pytest.raises(build_bundle.BundleError, match="projection: expected one of flat"):
        build_bundle.studio_story_document(root, video_dir, scenes(), "hyperframes", {})


@pytest.mark.parametrize(
    ("style", "fixture"),
    [("cartoon-2d", "flat.json"), ("cartoon-2.5d", "layered.json"), ("full-3d", "s2.json")],
)
def test_each_style_packages_a_bundle_the_renderer_accepts(
    tmp_path: Path, style: str, fixture: str
) -> None:
    """The packaged scene of every style passes the render worker's own validation."""
    root, video_dir = workdir(tmp_path, style)
    compose = json.loads((FIXTURES / fixture).read_text())
    (video_dir / "storyboard.json").write_text(
        json.dumps([{"narration": "Satu dua.", "compose": compose}])
    )
    document = build_bundle.studio_story_document(root, video_dir, scenes(), None, {})
    assert document is not None
    source = tmp_path / "render-bundle.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("bundle.json", json.dumps(document))
    public = tmp_path / "public"
    public.mkdir()

    props = render.unpack(source, public, animation_worker=document["schema_version"] == 5)

    shot = props["scenes"][0]["shots"][0]
    assert shot["template"] == "compose@1"
    assert shot["params"]["projection"] == compose["projection"]


@pytest.mark.parametrize(
    ("cells", "version", "drawn"),
    [
        # one cell per scene: drawing fixture, has a picture, visual.type
        ([("", True, None), ("flat", False, None)], 6, ["image", "compose@2"]),
        ([("", True, None), ("layered", False, None)], 6, ["image", "compose@2"]),
        ([("", True, None), ("s2", False, None)], 6, ["image", "compose@1"]),
        (
            [("flat", False, None), ("layered", False, None), ("s2", False, None)],
            6,
            ["compose@2", "compose@2", "compose@1"],
        ),
        ([("s2", False, None), ("s2", False, None)], 6, ["compose@1", "compose@1"]),
        ([("flat", False, None), ("layered", False, None)], 5, ["compose@1", "compose@1"]),
        # a picture and a leftover drawing in one scene
        ([("", True, None), ("flat", True, None)], None, []),
        ([("flat", False, None), ("flat", True, "photo")], 6, ["compose@2", "image"]),
        ([("", True, None), ("flat", True, "drawing")], 6, ["image", "compose@2"]),
        ([("flat", True, None), ("flat", True, None)], 5, ["compose@1", "compose@1"]),
    ],
)
def test_auto_mixes_pictures_and_drawings_the_renderer_accepts(
    tmp_path: Path, cells: list[tuple[str, bool, str | None]], version: int | None, drawn: list[str]
) -> None:
    root, video_dir = workdir(tmp_path, "auto")
    (video_dir / "assets").mkdir()
    document, story, rows = scenes(), [], "| Ref | File | Bytes | SHA-256 |\n|---|---|---|---|\n"
    document["scenes"] = []
    for n, (fixture, pictured, choice) in enumerate(cells, 1):
        scene: dict[str, Any] = {"id": f"S{n}", "narration": "Satu dua."}
        if pictured:
            data = b"\xff\xd8%d" % n
            (video_dir / f"assets/s{n}.jpg").write_bytes(data)
            rows += (
                f"| AST-{n} | `s{n}.jpg` | {len(data)} | `{hashlib.sha256(data).hexdigest()}` |\n"
            )
            scene["assets"] = [f"AST-{n}"]
        if choice:
            scene["visual"] = {"type": choice}
        entry: dict[str, Any] = {"narration": "Satu dua."}
        if fixture:
            entry["compose"] = json.loads((FIXTURES / f"{fixture}.json").read_text())
        document["scenes"].append(scene)
        story.append(entry)
    (video_dir / "assets/ASSET-MANIFEST.md").write_text(rows)
    (video_dir / "storyboard.json").write_text(json.dumps(story))

    files: dict[str, bytes] = {}
    built = build_bundle.studio_story_document(root, video_dir, document, None, files)

    if version is None:  # every scene shows a picture: the version 1 path builds it
        assert built is None
        return
    assert built is not None
    assert built["schema_version"] == version
    shots = [scene["shots"][0] for scene in built["scenes"]]
    assert [shot.get("template", "image") for shot in shots] == drawn
    source, public = tmp_path / "bundle.zip", tmp_path / "public"
    public.mkdir()
    build_bundle._write_bundle(source, built, files)
    render.unpack(source, public, universal=True)


@pytest.mark.parametrize("style", ["full-3d", "auto"])
@pytest.mark.parametrize("available", [False, True])
def test_a_3d_scene_uses_a_scoped_model_or_the_animated_procedural_object(
    tmp_path: Path, available: bool, style: str
) -> None:
    root, folder = workdir(tmp_path, style)
    params = {
        "projection": "perspective",
        "background": "#102030",
        "objects": [
            {"id": "planet", "kind": "sphere", "radius": 2, "color": "#1199dd"},
            {"id": "moon", "kind": "sphere", "radius": 0.5, "color": "#cccccc"},
            {
                "id": "crater",
                "kind": "sphere",
                "radius": 0.2,
                "color": "#000000",
                "parent": "planet",
            },
        ],
        "motions": [{"type": "spin", "target": "planet", "axis": "y", "turns_per_s": 1}],
    }
    entry = {"narration": "Satu dua.", "compose": params, "model_sizes": {"planet": 4, "moon": 1}}
    (folder / "storyboard.json").write_text(json.dumps([entry]))
    data = b"glTF test fixture"
    digest = hashlib.sha256(data).hexdigest()
    if available:
        records = []
        for key, scope in (("planet", "S1"), ("moon", "S2")):
            path = root / ".studio/visual-assets" / key / "body.glb"
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
            records.append(
                {
                    "requirement_key": key,
                    "scene_ids": [scope],
                    "format": "glb",
                    "files": [{"path": path.name, "sha256": digest}],
                }
            )
        (root / ".studio/visual-bindings.json").write_text(json.dumps({"bindings": records}))
    files: dict[str, bytes] = {}
    document = build_bundle.studio_story_document(root, folder, scenes(), "hyperframes", files)
    assert document and document["schema_version"] == 6
    shot = document["scenes"][0]["shots"][0]
    assert shot["params"]["motions"][0]["target"] == "planet"
    planet, moon, *parts = shot["params"]["objects"]
    assert moon["kind"] == "sphere"
    # The procedural parts of a subject are drawn only while the model does not stand for it.
    assert [part["id"] for part in parts] == ([] if available else ["crater"])
    if available:
        assert planet["kind"] == "model" and planet["model"] == digest
        assert shot["models"] == [digest] and files == {f"models/{digest}.glb": data}
        path = root / ".studio/visual-assets/planet/body.glb"
        path.unlink()
        fallback = build_bundle.studio_story_document(root, folder, scenes(), None, {})
        assert fallback and "models" not in fallback["scenes"][0]["shots"][0]
        path.write_bytes(b"tampered")
        with pytest.raises(build_bundle.BundleError, match="hash"):
            build_bundle.studio_story_document(root, folder, scenes(), None, {})
    else:
        assert planet["kind"] == "sphere" and planet["radius"] == 2
        assert "models" not in shot and not files
        source = root / "bundle.zip"
        build_bundle._write_bundle(source, document, files)
        public = root / "public"
        public.mkdir()
        props = render.unpack(source, public)
        assert props["scenes"][0]["shots"][0]["params"]["objects"][0]["id"] == "planet"


@pytest.mark.parametrize("first_result", ["done", "needs_human"])
def test_full_3d_repairs_missing_geometry_before_collection_and_passes_gates(
    tmp_path: Path, first_result: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulate the editor twice, running the actual session loop, gates and worker reader."""
    root, folder = workdir(tmp_path / "work", "full-3d")
    folder = folder.rename(folder.with_name("tower_id_short_std"))
    vid = folder.name
    (folder / "scenes.json").write_text(json.dumps(scenes()))
    (folder / "VIDEO.md").write_text("---\n---\n")
    (folder / "deliverable.md").write_text(
        "---\ndeliverable_id: DEL-tower\ntreatment_id: null\n---\n“Satu dua.”\n"
    )
    (folder / "storyboard.md").write_text("| S1 | Menara |\n")
    (folder / "handoff.md").write_text(
        f"---\nhandoff_id: {vid}\ndeliverable_id: DEL-tower\nbrand_id: demo\n"
        "target_platforms: youtube\nrevision: 1.0\n---\n"
    )
    reviews = folder / "handoffs/reviews"
    reviews.mkdir(parents=True)
    (reviews / f"{vid}-r1.0.md").write_text(
        "- **QA:** PASS\n- **Decision ID:** example\n- **Tanggal:** 2026-12-21\n"
    )
    import evaluate_gates
    import full_3d
    import plan_visuals

    assert evaluate_gates.evaluate(root, vid)["outcome"] == "HOLD"
    result = root / ".studio/result.json"
    result.write_text(json.dumps({"outcome": "needs_human", "reason": "Unsourced 3D claim"}))
    assert not full_3d.needs_geometry(root)
    # A matching catalogue plan also needs no image manifest.
    solar = {**scenes(), "handoff_id": vid, "deliverable_id": "DEL-tower"}
    narration = "Bagaimana Matahari dan Bumi bergerak saat mengorbit?"
    solar["scenes"] = [{"id": "S1", "narration": narration}]
    solar["video"] = {"visual_plan": plan_visuals.build_plan(solar, "science", three_d="prefer")}
    (folder / "scenes.json").write_text(json.dumps(solar))
    brief = folder / "deliverable.md"
    original = brief.read_text()
    brief.write_text(original.replace("Satu dua.", narration))
    assert evaluate_gates.evaluate(root, vid)["outcome"] == "AUTO_ACCEPT"
    result.write_text(json.dumps({"outcome": "done"}))
    assert not full_3d.needs_geometry(root)
    result.unlink()
    brief.write_text(original)
    (folder / "scenes.json").write_text(json.dumps(scenes()))
    trusted = tmp_path / "trusted/scripts"
    trusted.mkdir(parents=True)
    (trusted / "studio_client.py").write_text("print('{\"cancel_requested\":false}')")
    editor = tmp_path / "editor"
    editor.write_text(
        f"""#!{sys.executable}
import json, sys
from pathlib import Path
result = Path(".studio/result.json")
if not result.exists():
    result.write_text(json.dumps({{"outcome": "{first_result}", "reason": "Template 3D tidak ada"}}))
else:
    assert "Full 3D repair" in sys.argv[-1]
    scene = json.loads(Path("{FIXTURES / "s2.json"}").read_text())
    Path("videos/{vid}/storyboard.json").write_text(json.dumps([{{"narration":"Satu dua.","compose":scene}}]))
    result.write_text(json.dumps({{"outcome":"done"}}))
print(json.dumps({{"type":"step_finish", "part":{{"cost":0.01}}}}))
print(json.dumps({{"type":"text"}}))
"""
    )
    editor.chmod(0o700)
    route = {"base_url": "https://router.example/v1", "model": "main"}
    (tmp_path / "claim.json").write_text(json.dumps({"production": {"chat": [route]}}))
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets/chat-key-0").write_text("synthetic-only")
    monkeypatch.setenv("OPENCODE_BIN", str(editor))
    monkeypatch.delenv("RUN_AS", raising=False)
    subprocess.run(
        [
            sys.executable,
            ROOT / "runner/run-session.py",
            tmp_path,
            ROOT / "runner/prompts/studio-develop.md",
            "30",
        ],
        check=True,
    )
    report = json.loads((tmp_path / "usage.json").read_text())
    assert len(report["usage"]["agents"]) == 2
    assert report["total_cost_usd"] == 0.02
    assert evaluate_gates.evaluate(root, vid)["outcome"] == "AUTO_ACCEPT"
    source = tmp_path / "repaired.zip"
    build_bundle.build(root, vid, source)
    # A YAML null in the brief is an absent field, not a treatment named "null".
    assert "treatment_id" not in build_bundle.build(root, vid, source)["deliverable"]
    public = root / "public"
    public.mkdir()
    shot = render.unpack(source, public)["scenes"][0]["shots"][0]
    assert shot["params"]["projection"] == "perspective"
    assert any(m["type"] == "bend" and m["target"] == "tower" for m in shot["params"]["motions"])


def test_full_3d_preserves_owner_template_and_the_next_procedural_shot(tmp_path: Path) -> None:
    root, folder = workdir(tmp_path, "full-3d")
    source = scenes()
    source["scenes"].append({"id": "S2", "narration": "Tiga.", "assets": []})
    compose = json.loads((FIXTURES / "s2.json").read_text())
    (folder / "storyboard.json").write_text(
        json.dumps([{"narration": s["narration"], "compose": compose} for s in source["scenes"]])
    )
    (root / ".studio/scene-visuals.json").write_text(
        json.dumps({"S1": {"template": "phone_mockup@1", "params": {"turns": 1}}})
    )
    document = build_bundle.studio_story_document(root, folder, source, None, {})
    assert document
    bundle = root / "bundle.zip"
    build_bundle._write_bundle(bundle, document, {})
    public = root / "public"
    public.mkdir()
    unpacked = render.unpack(bundle, public)
    assert [s["shots"][0]["template"] for s in unpacked["scenes"]] == [
        "phone_mockup@1",
        "compose@1",
    ]


HUMANOIDS = ROOT / "assets" / "humanoid"


def cast_bundle(
    tmp_path: Path, figures: list[list[dict[str, Any]]], offer: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Build one flat story whose scenes hold these figures, then give them their models."""
    root, video_dir = workdir(tmp_path, "auto")
    task = json.loads((root / ".studio/task.json").read_text())
    (root / ".studio/task.json").write_text(json.dumps({**task, "humanoids": offer}))
    (root / ".studio/models").mkdir()
    for path in HUMANOIDS.glob("*.glb"):
        data = path.read_bytes()
        (root / ".studio/models" / f"{hashlib.sha256(data).hexdigest()}.glb").write_bytes(data)
    story, listed = [], []
    for index, people in enumerate(figures):
        moves = [
            {"type": "action", "target": p["id"], "action": p.pop("does")}
            for p in people
            if "does" in p
        ]
        base = {
            "kind": "figure",
            "body": "biped",
            "height": 3,
            "palette": {"primary": "#112233", "secondary": "#445566", "skin": "#d99b6c"},
        }
        scene = {
            "projection": "flat",
            "background": "#ffffff",
            "objects": [{**base, **p} for p in people],
            "motions": moves,
        }
        story.append({"narration": "Satu dua.", "compose": scene})
        listed.append({"id": f"S{index + 1}", "narration": "Satu dua.", "assets": []})
    (video_dir / "storyboard.json").write_text(json.dumps(story))
    files: dict[str, bytes] = {}
    document = build_bundle.studio_story_document(
        root, video_dir, {**scenes(), "scenes": listed}, "remotion", files
    )
    assert document is not None
    build_bundle.casting.cast(root, document, files)
    return document, files


def model(name: str, *clips: str) -> dict[str, Any]:
    data = (HUMANOIDS / f"humanoid-{name}-v1.glb").read_bytes()
    known = clips or ("idle", "walk", "run", "jump", "sit", "point", "wave", "talk")
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "clips": list(known),
        "asset": name,
        "version": 1,
    }


def drawn(document: dict[str, Any], scene: int) -> dict[str, dict[str, Any]]:
    return {o["id"]: o for o in document["scenes"][scene]["shots"][0]["params"]["objects"]}


def test_people_keep_one_model_and_look_through_the_whole_bundle(tmp_path: Path) -> None:
    offer = {
        "characters": {
            # The owner's own man cannot wave: the approved one takes the part, with the reason.
            "man": {"models": [model("boy", "idle"), model("male")], "colours": {}},
            "woman": {"models": [model("female")], "colours": {"top": "#00ff00"}},
        }
    }
    document, files = cast_bundle(
        tmp_path,
        [
            [{"id": "budi", "does": "walk"}, {"id": "ibu"}, {"id": "tono"}],
            [{"id": "budi", "does": "wave"}, {"id": "raksasa", "palette": GREEN}, {"id": "gadis"}],
        ],
        offer,
    )
    first, second = drawn(document, 0), drawn(document, 1)
    male, female = model("male")["sha256"], model("female")["sha256"]
    assert first["budi"]["rig"] == second["budi"]["rig"] == male
    assert "appearance" not in first["budi"] and "appearance" not in second["budi"]
    assert first["ibu"]["rig"] == female and first["ibu"]["appearance"] == {"top": "#00ff00"}
    # A second man is told apart by the clothes the author gave him.
    assert first["tono"]["rig"] == model("boy")["sha256"]
    assert first["tono"]["appearance"] == {"top": "#112233", "bottom": "#445566"}
    assert "rig" not in second["raksasa"] and "rig" not in second["gadis"]
    cast = {entry["id"]: entry for entry in document["cast"]}
    assert cast["budi"]["reason"] == "missing_clips:walk,wave"
    assert cast["raksasa"]["reason"] == "not_human" and cast["gadis"]["reason"] == "no_model"
    assert "reason" not in cast["ibu"]
    bundle = tmp_path / "bundle.zip"
    build_bundle._write_bundle(bundle, document, files)
    public = tmp_path / "public"
    public.mkdir()
    props = render.unpack(bundle, public, animation_worker=True)
    assert "humanoid-rig" in render.required_features(props)


GREEN = {"primary": "#112233", "secondary": "#445566", "skin": "#3f8f4f"}


@pytest.mark.parametrize(
    ("offer", "reason"),
    [
        ({"characters": {}, "reason": "worker_cannot"}, "worker_cannot"),
        ({"characters": {"man": {"models": [], "reason": "procedural"}}}, "procedural"),
        ({"characters": {"man": {"models": [{**model("male"), "sha256": "0" * 64}]}}}, "model_unreadable"),
    ],
)  # fmt: skip
def test_a_person_without_a_usable_model_keeps_the_built_in_figure(
    tmp_path: Path, offer: dict[str, Any], reason: str
) -> None:
    document, files = cast_bundle(tmp_path, [[{"id": "budi"}]], offer)
    assert "rig" not in drawn(document, 0)["budi"]
    assert "models" not in document["scenes"][0]["shots"][0] and not files
    assert document["cast"] == [{"id": "budi", "character": "man", "reason": reason}]
