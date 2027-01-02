"""scene_images fills every scene of a Studio Video from the image router and drops code drawings."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "runner" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import generate_image as gi  # noqa: E402
import scene_images  # noqa: E402
import studio_client  # noqa: E402
import studio_package  # noqa: E402


def video_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "videos" / "demo_id_short_std"
    (folder / "assets").mkdir(parents=True)
    (folder / "scenes.json").write_text(
        json.dumps(
            {
                "language": "id",
                "title": "Demo",
                "width": 1080,
                "height": 1920,
                "fps": 30,
                "scenes": [
                    {"id": "S1", "narration": "Pasir panas di siang hari."},
                    {"id": "S2", "narration": "Malam dingin.", "screen_text": "Dingin"},
                    {"id": "S3", "narration": "Sudah bergambar.", "assets": ["AST-1"]},
                ],
            }
        ),
        encoding="utf-8",
    )
    (folder / "storyboard.json").write_text(
        json.dumps(
            [
                {"narration": "Pasir panas di siang hari.", "compose": {"projection": "flat"}},
                {"narration": "Malam dingin.", "compose": {"projection": "flat"}},
                {"narration": "Sudah bergambar.", "compose": {"projection": "flat"}},
            ]
        ),
        encoding="utf-8",
    )
    return folder


@pytest.fixture
def router(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    key = tmp_path / "key"
    key.write_text("secret\n", encoding="utf-8")
    monkeypatch.setenv("VE_IMAGE_URL", "https://router.example/v1")
    monkeypatch.setenv("VE_IMAGE_MODEL", "image")
    monkeypatch.setenv("VE_IMAGE_KEY_FILE", str(key))
    prompts: list[str] = []

    def fake_sizes(url: str, model: str, k: str, timeout: int = 30) -> tuple:
        return ((512, 512), (512, 896), (576, 1024))

    def fake_request(
        url: str, model: str, k: str, prompt: str, width: int, height: int, size: str | None = None
    ) -> bytes:
        prompts.append(prompt)
        return b"\x89PNG fake"

    monkeypatch.setattr(gi, "sizes_for", fake_sizes)
    monkeypatch.setattr(gi, "request_image", fake_request)
    monkeypatch.setattr(gi, "to_jpeg", lambda data, width, height: b"jpeg-" + data[:4])
    return prompts


def test_each_scene_without_a_picture_gets_one(tmp_path: Path, router: list[str]) -> None:
    folder = video_folder(tmp_path)
    assert scene_images.main([str(folder)]) == 0
    scenes = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))["scenes"]
    assert scenes[0]["assets"] == ["AST-AI-S1"]
    assert scenes[1]["assets"] == ["AST-AI-S2"]
    assert scenes[2]["assets"] == ["AST-1"]  # kept
    assert len(router) == 2
    manifest = (folder / "assets" / "ASSET-MANIFEST.md").read_text(encoding="utf-8")
    assert "| AST-AI-S1 | `ai-s1.jpg` |" in manifest
    assert (folder / "assets" / "ai-s2.jpg").is_file()
    storyboard = json.loads((folder / "storyboard.json").read_text(encoding="utf-8"))
    assert storyboard[0] == {"narration": "Pasir panas di siang hari."}
    assert "compose" in storyboard[2]  # a scene it did not touch keeps its drawing


def test_after_the_first_picture_the_others_are_asked_for_together(
    tmp_path: Path, router: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One picture takes a minute or more, so a package must not wait for them one by one."""
    folder = video_folder(tmp_path)
    document = json.loads((folder / "scenes.json").read_text())
    document["scenes"] = [{"id": f"S{n}", "narration": f"Kalimat {n}."} for n in range(1, 5)]
    (folder / "scenes.json").write_text(json.dumps(document))
    (folder / "storyboard.json").unlink()
    together = threading.Barrier(scene_images.PARALLEL, timeout=5)
    asked: list[str] = []

    def request(*args: object, **kwargs: object) -> bytes:
        asked.append(str(args[3]))
        if len(asked) > 1:  # the first one runs alone, so a refusal is paid for once
            together.wait()
        return b"\x89PNG fake"

    monkeypatch.setattr(gi, "request_image", request)
    assert scene_images.main([str(folder)]) == 0
    scenes = json.loads((folder / "scenes.json").read_text())["scenes"]
    assert len({scene["assets"][0] for scene in scenes}) == len(asked) == 4


def test_every_scene_without_a_picture_gets_one_whatever_it_chose(
    tmp_path: Path, router: list[str]
) -> None:
    folder = video_folder(tmp_path)
    path = folder / "scenes.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["scenes"] = [
        {"id": f"S{n}", "narration": f"Adegan {n}.", "visual": visual}
        for n, visual in enumerate(
            [
                {"type": "drawing"},
                {"type": "photo"},
                {"type": "ai_image", "picture": "A molten sea seen from space."},
                {"type": "hologram"},
            ],
            1,
        )
    ]
    path.write_text(json.dumps(document), encoding="utf-8")
    assert scene_images.main([str(folder)]) == 0
    scenes = json.loads(path.read_text(encoding="utf-8"))["scenes"]
    assert [bool(scene.get("assets")) for scene in scenes] == [True, True, True, True]
    # The described picture is what the router is asked for; without one, the scene's own text.
    # Pictures are asked for side by side, so the order they arrive in is not fixed.
    asked = sorted(prompt.partition(".")[0] for prompt in router)
    assert asked == ["A molten sea seen from space", "Adegan 1", "Adegan 2", "Adegan 4"]


def test_portrait_scene_asks_for_a_portrait_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = video_folder(tmp_path)
    key = tmp_path / "key"
    key.write_text("secret\n", encoding="utf-8")
    monkeypatch.setenv("VE_IMAGE_URL", "https://router.example/v1")
    monkeypatch.setenv("VE_IMAGE_MODEL", "image")
    monkeypatch.setenv("VE_IMAGE_KEY_FILE", str(key))
    sizes: list[str | None] = []
    monkeypatch.setattr(
        gi, "sizes_for", lambda url, model, k, timeout=30: ((512, 512), (512, 768), (768, 512))
    )

    def fake_request(url, model, k, prompt, width, height, size=None):
        sizes.append(size)
        return b"\x89PNG fake"

    monkeypatch.setattr(gi, "request_image", fake_request)
    monkeypatch.setattr(gi, "to_jpeg", lambda data, width, height: b"jpeg")
    assert scene_images.main([str(folder)]) == 0
    # 1080x1920 is 9:16: the 512x768 portrait size, not a square to crop later.
    assert set(sizes) == {"512x768"}


def test_a_chosen_library_picture_is_used_without_the_router(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Nothing covered reuse: it must cost no request, and refuse a file Studio did not send as is.
    for name in (*gi.ENV, *gi.FALLBACK_ENV):
        monkeypatch.delenv(name, raising=False)
    folder = video_folder(tmp_path)
    library = tmp_path / ".studio" / "library"
    library.mkdir(parents=True)
    offers = []
    for name, sent in (("good", b"picture"), ("changed", b"other"), ("refused", b"picture")):
        (library / f"{name}.jpg").write_bytes(b"picture")
        offers.append(
            {
                "file": f".studio/library/{name}.jpg", "shows": "A dune", "model": "m",
                "width": 1080, "height": 1920, "sha256": gi.hashlib.sha256(sent).hexdigest(),
            }
        )  # fmt: skip
    (tmp_path / ".studio" / "task.json").write_text(
        json.dumps({"input": {"library_illustrations": offers}}), encoding="utf-8"
    )
    (tmp_path / ".studio" / "photo-looks.json").write_text(  # what Studio said when it looked
        json.dumps({"refused.jpg": "a bare body"}), encoding="utf-8"
    )
    document = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))
    document["scenes"].append({"id": "S4", "narration": "Gambar yang ditolak."})
    for scene, offer in zip(document["scenes"], [*offers[:2], None, offers[2]], strict=True):
        if offer:
            scene["visual"] = {"type": "ai_image", "library_picture": offer["file"]}
    (folder / "scenes.json").write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert scene_images.main([str(folder)]) == 0

    scenes = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))["scenes"]
    assert [scene.get("assets") for scene in scenes] == [["AST-AI-S1"], None, ["AST-1"], None]
    assert (folder / "assets" / "ai-s1.jpg").read_bytes() == b"picture"
    assert "gambar buatan AI" in (folder / "assets" / "ASSET-MANIFEST.md").read_text("utf-8")
    logged = (tmp_path / ".studio" / "image-provenance.jsonl").read_text("utf-8")
    assert json.loads(logged)["model"] == "m"
    err = capsys.readouterr().err
    assert "S2: .studio/library/changed.jpg tidak dipakai" in err
    assert "S4: .studio/library/refused.jpg tidak dipakai: ditolak saat dilihat: a bare body" in err


def test_without_a_router_nothing_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VE_IMAGE_URL", raising=False)
    monkeypatch.delenv("VE_IMAGE_MODEL", raising=False)
    monkeypatch.delenv("VE_IMAGE_KEY_FILE", raising=False)
    monkeypatch.delenv("VE_IMAGE_FALLBACK_URL", raising=False)
    monkeypatch.delenv("VE_IMAGE_FALLBACK_MODEL", raising=False)
    monkeypatch.delenv("VE_IMAGE_FALLBACK_KEY_FILE", raising=False)
    folder = video_folder(tmp_path)
    before = (folder / "scenes.json").read_bytes()
    assert scene_images.main([str(folder)]) == 0
    assert (folder / "scenes.json").read_bytes() == before
    assert not (folder / "assets" / "ASSET-MANIFEST.md").exists()


def test_quota_failure_keeps_code_drawing_and_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = video_folder(tmp_path)
    key = tmp_path / "key"
    key.write_text("secret\n", encoding="utf-8")
    monkeypatch.setenv("VE_IMAGE_URL", "https://router.example/v1")
    monkeypatch.setenv("VE_IMAGE_MODEL", "image")
    monkeypatch.setenv("VE_IMAGE_KEY_FILE", str(key))
    calls = []
    monkeypatch.setattr(gi, "sizes_for", lambda url, model, k, timeout=30: ())

    def quota(url, model, k, prompt, width, height, size=None):
        calls.append(prompt)
        raise gi.ImageError("HTTP 502: 429 you have used up your daily free allocation")

    monkeypatch.setattr(gi, "request_image", quota)
    assert scene_images.main([str(folder)]) == 0
    assert len(calls) == 1  # stops after the first quota refusal
    scenes = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))["scenes"]
    assert "assets" not in scenes[0]
    storyboard = json.loads((folder / "storyboard.json").read_text(encoding="utf-8"))
    assert "compose" in storyboard[0]


def test_fallback_provider_is_used_when_the_first_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = video_folder(tmp_path)
    key = tmp_path / "key"
    key.write_text("secret\n", encoding="utf-8")
    fallback_key = tmp_path / "fallback-key"
    fallback_key.write_text("other\n", encoding="utf-8")
    monkeypatch.setenv("VE_IMAGE_URL", "http://image-local:20129/v1")
    monkeypatch.setenv("VE_IMAGE_MODEL", "sd15-local")
    monkeypatch.setenv("VE_IMAGE_KEY_FILE", str(key))
    monkeypatch.setenv("VE_IMAGE_FALLBACK_URL", "https://router.example/v1")
    monkeypatch.setenv("VE_IMAGE_FALLBACK_MODEL", "gpt-image-1")
    monkeypatch.setenv("VE_IMAGE_FALLBACK_KEY_FILE", str(fallback_key))
    monkeypatch.setattr(gi, "sizes_for", lambda url, model, k, timeout=30: ())
    used: list[str] = []

    def fake_request(url, model, k, prompt, width, height, size=None):
        used.append(url)
        if "image-local" in url:
            raise gi.ImageError("penyedia gambar menjawab HTTP 500", 500)
        return b"\x89PNG fake"

    monkeypatch.setattr(gi, "request_image", fake_request)
    monkeypatch.setattr(gi, "to_jpeg", lambda data, width, height: b"jpeg")
    assert scene_images.main([str(folder)]) == 0
    assert used == ["http://image-local:20129/v1", "https://router.example/v1"] * 2
    provenance = (folder / "assets" / "ai-s1.prompt.json").read_text(encoding="utf-8")
    assert json.loads(provenance)["provider"] == "fallback"
    scenes = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))["scenes"]
    assert scenes[0]["assets"] == ["AST-AI-S1"]
    # The single-picture command of a scene_visual task uses the second provider too.
    manifest = folder / "assets" / "ASSET-MANIFEST.md"
    used.clear()
    assert (
        gi.main(["--manifest", str(manifest), "--name", "x", "--scene", "S1", "--prompt", "p"]) == 0
    )
    assert used == ["http://image-local:20129/v1", "https://router.example/v1"]
    record = (folder / "assets" / "ai-x.prompt.json").read_text(encoding="utf-8")
    assert json.loads(record)["model"] == "gpt-image-1"


def test_retry_after_is_honoured_on_busy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A 503 busy from the serialized local engine is transient, not a permanent failure."""
    waits: list[float] = []
    monkeypatch.setattr(gi.time, "sleep", lambda seconds: waits.append(seconds))
    attempts = []

    def urlopen(request, timeout=0):
        attempts.append(request.full_url)
        if len(attempts) == 1:
            raise _http_error(503, {"Retry-After": "7"})
        return _Reply({"data": [{"b64_json": "aGk="}]})

    monkeypatch.setattr(gi.urllib.request, "urlopen", urlopen)
    image = gi.request_image("http://image-local:20129/v1", "m", "k", "p", 512, 768, "576x1024")
    assert image == b"hi"
    assert len(attempts) == 2
    assert waits and 7 <= waits[0] <= 8.01


def test_qwencloud_uses_the_native_image_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its compatible-mode address answers 404 to /images/generations."""
    calls: list = []
    content = [{"image": "https://oss.example/p.png"}]

    def urlopen(request, timeout=0):
        calls.append(request)
        if isinstance(request, str):
            return io.BytesIO(b"png")
        return _Reply({"output": {"choices": [{"message": {"content": content}}]}})

    monkeypatch.setattr(gi.urllib.request, "urlopen", urlopen)
    url = "https://token-plan.maas.qwencloudapi.com/compatible-mode/v1"
    assert gi.request_image(url, "qwen-image-3.0-pro", "k", "p", 1080, 1920) == b"png"
    assert calls[0].full_url == ("https://token-plan.maas.qwencloudapi.com" + gi.DASHSCOPE_PATH)
    body = json.loads(calls[0].data)
    assert body["model"] == "qwen-image-3.0-pro"
    assert body["parameters"]["size"] == "1080*1920"


def test_size_is_dropped_when_the_provider_refuses_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cloud provider that rejects the size (HTTP 400) is asked again without it."""
    bodies: list[dict] = []

    def urlopen(request, timeout=0):
        bodies.append(json.loads(request.data))
        if len(bodies) == 1:
            raise _http_error(400, {})
        return _Reply({"data": [{"b64_json": "aGk="}]})

    monkeypatch.setattr(gi.urllib.request, "urlopen", urlopen)
    assert (
        gi.request_image("https://api/v1", "dall-e-3", "k", "p", 1080, 1920, "1024x1792") == b"hi"
    )
    assert bodies[0]["size"] == "1024x1792"
    assert "size" not in bodies[1]


def test_unreadable_fallback_key_still_uses_the_primary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreadable fallback key drops that provider only; the primary keeps making pictures."""
    folder = video_folder(tmp_path)
    key = tmp_path / "key"
    key.write_text("secret\n", encoding="utf-8")
    monkeypatch.setenv("VE_IMAGE_URL", "http://image-local:20129/v1")
    monkeypatch.setenv("VE_IMAGE_MODEL", "sd15-local")
    monkeypatch.setenv("VE_IMAGE_KEY_FILE", str(key))
    monkeypatch.setenv("VE_IMAGE_FALLBACK_URL", "https://router.example/v1")
    monkeypatch.setenv("VE_IMAGE_FALLBACK_MODEL", "image")
    monkeypatch.setenv("VE_IMAGE_FALLBACK_KEY_FILE", str(tmp_path / "missing-key"))
    monkeypatch.setattr(gi, "sizes_for", lambda url, model, k, timeout=30: ())
    used: list[str] = []

    def fake_request(url, model, k, prompt, width, height, size=None):
        used.append(url)
        return b"\x89PNG fake"

    monkeypatch.setattr(gi, "request_image", fake_request)
    monkeypatch.setattr(gi, "to_jpeg", lambda data, width, height: b"jpeg")
    assert scene_images.main([str(folder)]) == 0
    assert used == ["http://image-local:20129/v1"] * 2
    scenes = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))["scenes"]
    assert scenes[0]["assets"] == ["AST-AI-S1"]


def _http_error(code: int, headers: dict[str, str]) -> Exception:
    import urllib.error

    return urllib.error.HTTPError("http://x", code, "err", headers, None)  # type: ignore[arg-type]


class _Reply:
    def __init__(self, payload: dict) -> None:
        self._data = json.dumps(payload).encode()

    def read(self, size: int = -1) -> bytes:
        return self._data

    def __enter__(self) -> _Reply:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


@pytest.mark.parametrize(
    "task",
    [
        {"input": {"visual_plan": {"style": "full-3d"}}, "overrides": {"visual_style": "auto"}},
        {"input": {"visual_style": "full-3d"}},
        {"overrides": {"visual_style": "full-3d"}},
        {"input": {"visual_style": "cartoon-2d"}},
        {"input": {"visual_style": "cartoon-2.5d"}},
    ],
)
def test_every_style_gets_pictures_never_shapes(
    tmp_path: Path, router: list[str], task: dict[str, object]
) -> None:
    folder = video_folder(tmp_path)
    (tmp_path / ".studio").mkdir()
    (tmp_path / ".studio/task.json").write_text(json.dumps(task))
    assert scene_images.main([str(folder)]) == 0
    assert router and all("no flat geometric shapes" in prompt for prompt in router)


def test_packaging_follows_the_handoff_revision() -> None:
    built = {"video": {"video_revision": 2}, "front": {"revision": "1.1"}}
    studio_package.align_revision(built)
    assert built["video"]["video_revision"] == 1


def test_packaging_lends_a_picture_only_to_a_scene_about_the_same_thing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A requirement names the object two scenes share; a 3D template plan is dropped."""
    folder = tmp_path / "videos" / "v"
    folder.mkdir(parents=True)
    shot = {"animation_brief": {"render": {"mode": "3d"}}}
    document = {
        "scenes": [{"id": "S1"}, {"id": "S2", "assets": ["a"]}, {"id": "S3"}],
        "video": {"visual_plan": {"scenes": [{"shots": [shot]}]}},
    }
    (folder / "scenes.json").write_text(json.dumps(document))
    requirement = {"requirement_key": "rock", "scene_ids": ["S1", "S2", "S3"]}
    (folder / "visual-requirements.json").write_text(json.dumps({"requirements": [requirement]}))
    studio_package.pictures_and_models(tmp_path, "v")
    packed = json.loads((folder / "scenes.json").read_text())
    assert [scene["assets"] for scene in packed["scenes"]] == [["a"]] * 3
    assert "visual_plan" not in packed["video"]

    assert not (folder / "package/borrowed.json").exists()  # its own subject: nothing to look at

    # S3 shares nothing with S2: it borrows the nearest picture and says so, unless the owner
    # switched that off. Then it is named, never given the picture of another subject.
    requirement["scene_ids"] = ["S1", "S2"]
    (folder / "visual-requirements.json").write_text(json.dumps({"requirements": [requirement]}))
    (folder / "scenes.json").write_text(json.dumps(document))
    studio_package.pictures_and_models(tmp_path, "v")
    assert json.loads((folder / "scenes.json").read_text())["scenes"][2]["assets"] == ["a"]
    borrowed = json.loads((folder / "package/borrowed.json").read_text())
    assert borrowed == {"total": 3, "scenes": [{"scene_id": "S3", "from_scene_id": "S2"}]}
    (tmp_path / ".studio").mkdir()
    (tmp_path / ".studio/production.json").write_text('{"nearby_picture": false}')
    (folder / "scenes.json").write_text(json.dumps(document))
    with pytest.raises(studio_package.build_bundle.BundleError) as refused:
        studio_package.pictures_and_models(tmp_path, "v")
    assert "no visual for S3: " in str(refused.value) and "S1:" not in str(refused.value)
    # The runner tells a missing picture from a broken document by the exit code.
    assert isinstance(refused.value, studio_package.MissingPictureError)
    for error, code in ((refused.value, 3), (ValueError("scenes: not a list"), 4)):
        monkeypatch.setattr(studio_package, "build", Mock(side_effect=error))
        assert studio_package.main([str(tmp_path), "v"]) == code
    assert not (folder / "package/borrowed.json").exists()  # no report of an earlier build
    (tmp_path / ".studio/production.json").unlink()

    # A photo stays evidence, and so does a shot that asks for it: neither borrows a picture.
    document["video"] = {
        "visual_plan": {"scenes": [{"id": "S1", "shots": [{"evidence_required": True}]}]}
    }
    document["scenes"] = [{"id": "S1"}, {"id": "S2", "assets": ["a"]}]
    (folder / "visual-requirements.json").write_text(json.dumps({"requirements": []}))
    (folder / "scenes.json").write_text(json.dumps(document))
    with pytest.raises(studio_package.build_bundle.BundleError, match="S1: "):
        studio_package.pictures_and_models(tmp_path, "v")
    del document["video"]
    document["scenes"] = [
        {"id": "S1", "assets": ["a"], "visual": {"type": "ai_image"}},
        {"id": "S2", "visual": {"type": "photo"}},
    ]
    (folder / "scenes.json").write_text(json.dumps(document))
    with pytest.raises(studio_package.build_bundle.BundleError, match="S2: "):
        studio_package.pictures_and_models(tmp_path, "v")


@pytest.mark.parametrize("fallback_answers", [True, False])
def test_a_provider_out_of_balance_is_asked_once(
    tmp_path: Path, router: list[str], monkeypatch: pytest.MonkeyPatch, fallback_answers: bool
) -> None:
    folder = video_folder(tmp_path)
    for name in ("URL", "MODEL", "KEY_FILE"):
        value = str(tmp_path / "key") if name == "KEY_FILE" else "https://second.example/v1"
        monkeypatch.setenv(f"VE_IMAGE_FALLBACK_{name}", value)
    asked: list[str] = []

    def answer(url: str, *args: object) -> bytes:
        asked.append(url)
        if "second" in url and fallback_answers:
            return b"\x89PNG fake"
        raise gi.ImageError("penyedia gambar menjawab HTTP 402", 402)

    monkeypatch.setattr(gi, "request_image", answer)
    report = tmp_path / "failures.json"
    assert scene_images.main([str(folder), "--failures", str(report)]) == 0
    assert asked.count("https://router.example/v1") == 1
    assert asked.count("https://second.example/v1") == (2 if fallback_answers else 1)
    reasons = json.loads(report.read_text())
    assert sorted(reasons) == ([] if fallback_answers else ["S1", "S2"])
    assert all("primary:" in why and "fallback:" in why for why in reasons.values())


def test_a_spent_budget_counts_as_payment_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    error = _http_error(422, {})
    error.read = lambda size=-1: b'{"error": {"message": "Budget has been exceeded!"}}'  # type: ignore[attr-defined]

    def refuse(*args: object, **kwargs: object) -> object:
        raise error

    monkeypatch.setattr(gi.urllib.request, "urlopen", refuse)
    with pytest.raises(gi.ImageError) as raised:
        gi.request_image("https://router.example/v1", "m", "k", "p", 1080, 1920)
    assert raised.value.status == 402


def _solid(color: str) -> bytes:
    argv = ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"color={color}:s=320x320"]
    argv += ["-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "pipe:1"]
    return subprocess.run(argv, capture_output=True, check=True).stdout


@pytest.mark.ffmpeg
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_a_black_picture_is_a_failed_picture() -> None:
    """A provider answered 200 with a picture that was black all over, and the Video showed it."""
    with pytest.raises(gi.ImageError, match="hitam"):
        gi.to_jpeg(_solid("black"), 108, 192)
    assert gi.to_jpeg(_solid("0x303030"), 108, 192)[:2] == b"\xff\xd8"  # dark, not black


def test_a_test_stack_can_switch_paid_pictures_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from ve_api.studio import production

    def settings_read(conn: object) -> dict[str, str]:
        raise AssertionError("the copied settings were read")

    monkeypatch.setattr(production.app_settings, "stored", settings_read)
    monkeypatch.setenv("VE_PAID_PROVIDERS", "off")
    assert production.image_settings(None, None) is None  # type: ignore[arg-type]


@pytest.mark.parametrize("picture", ["A cold night sky", "x" * 700])
def test_prompt_for_appends_the_claim_and_keeps_it_when_truncated(picture: str) -> None:
    scene = {"id": "S1", "visual": {"picture": picture}, "screen_text": "Dingin"}
    prompt = scene_images.prompt_for(scene)
    claim = "The picture must make this claim visible: Dingin."
    assert prompt.endswith(claim)
    assert len(prompt) <= 600
    room = 600 - len(claim) - 1
    assert prompt == f"{picture[:room]} {claim}"


def test_a_retry_pays_only_for_the_pictures_that_are_missing(
    tmp_path: Path, router: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The provider stalled on one of five pictures; the retry then made the other four again."""
    folder = video_folder(tmp_path)
    scene = json.loads((folder / "scenes.json").read_text())["scenes"][0]
    prompt = scene_images.prompt_for(scene) + scene_images.CINEMATIC + scene_images.NO_SHAPES
    kept = tmp_path / ".studio/kept-pictures"
    kept.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(gi, "is_black", lambda data: False)  # CI has no FFmpeg
    picture = b"\xff\xd8 the picture the failed package had"
    (kept / "ai-s1.jpg").write_bytes(picture)
    (kept / "ai-s1.prompt.json").write_text(json.dumps({"model": "m", "prompt": prompt}))
    assert scene_images.main([str(folder)]) == 0
    assert (folder / "assets/ai-s1.jpg").read_bytes() == picture
    assert len(router) == 1  # only the other scene without a picture
    assert scene_images.kept_picture(tmp_path, "s1", prompt + " changed") is None


def test_a_photo_with_foreign_text_is_replaced_and_kept_when_nothing_can_replace_it(
    tmp_path: Path, router: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = video_folder(tmp_path)
    path = folder / "scenes.json"
    document = json.loads(path.read_text())
    credit = "Foto: Badan Berita (CC BY 4.0), https://news.example/1"
    photo = {"type": "photo", "search_terms": ["mud volcano crater"]}
    document["scenes"] = [
        {"id": "S1", "narration": "Lumpur.", "assets": ["AST-P1"], "visual": photo}
    ]
    document["publish"] = {"description": f"Isi.\n{credit}"}
    path.write_text(json.dumps(document))
    manifest = folder / "assets" / "ASSET-MANIFEST.md"
    manifest.write_text(
        scene_images.MANIFEST_HEADER + "| AST-P1 | `photo-1.jpg` | 1 | `x` | k | o | S1 |\n"
    )
    (folder / "assets" / "photo-1.source.json").write_text(
        json.dumps(
            {
                "attribution": "Badan Berita",
                "license": "CC BY 4.0",
                "source_url": "https://news.example/1",
            }
        )
    )
    looks = tmp_path / studio_client.PHOTO_LOOKS
    looks.parent.mkdir(exist_ok=True)
    looks.write_text(json.dumps({"photo-1.jpg": "a news caption across the picture"}))

    monkeypatch.delenv("VE_IMAGE_URL")
    studio_package.pictures(tmp_path, folder.name)
    assert json.loads(path.read_text()) == document  # nothing else to show: the photo stays

    monkeypatch.setenv("VE_IMAGE_URL", "https://router.example/v1")

    def made(command: list[str], **kwargs: object) -> None:
        scene_images.main([command[2]])

    monkeypatch.setattr(studio_package.subprocess, "run", made)
    plan = {"scenes": [{"id": "S1", "shots": [{"evidence_required": True}]}]}
    evidence = {**document, "video": {"visual_plan": plan}}
    path.write_text(json.dumps(evidence))
    studio_package.pictures(tmp_path, folder.name)
    assert json.loads(path.read_text()) == evidence  # an AI picture cannot stand for evidence

    path.write_text(json.dumps(document))
    studio_package.pictures(tmp_path, folder.name)
    after = json.loads(path.read_text())
    assert after["scenes"][0]["assets"] == ["AST-AI-S1"]
    assert "mud volcano crater" in router[-1]  # the picture shows what the photo was to show
    assert after["publish"]["description"] == "Isi."  # its credit goes with it


def test_the_runner_asks_about_every_photo_and_goes_on_without_a_picture_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    claim = tmp_path / "claim.json"
    base = "videos/demo_id_short_std/assets"
    names = ("photo-a.jpg", "ai-s1.jpg", "photo-b.png", "photo-c.jpg")
    files = [{"path": f"{base}/{name}", "sha256": name[-5] * 64, "kind": "asset"} for name in names]
    claim.write_text("{}")
    task = {"attempt_id": "A", "generation": 2, "materialize": files}
    monkeypatch.setattr(studio_client, "load_claim", lambda path: task)
    (tmp_path / ".studio").mkdir()
    folder = tmp_path / base
    folder.mkdir(parents=True)
    (folder / "ASSET-MANIFEST.md").write_text(
        scene_images.MANIFEST_HEADER + "| AST-A | `photo-a.jpg` | 1 | `x` | k | o | S1 |\n"
    )
    photo = {"type": "photo", "search_terms": ["ice cube"]}
    scenes = [{"id": "S1", "assets": ["AST-A"], "visual": photo}, {"id": "S2"}]
    (folder.parent / "scenes.json").write_text(json.dumps({"scenes": scenes}))
    answers = {
        "a": {"checked": True, "problem": "a watermark"},
        "1": {"checked": True, "problem": "garbled words"},
        "b": {"checked": False, "problem": None},
    }
    asked: list[str] = []
    wanted: list[object] = []
    kinds: list[object] = []

    def call(method: str, path: str, payload: dict | None = None, **kw: object) -> dict:
        asked.append(path.split("/")[4][0])
        wanted.append((payload or {})["wanted"])
        kinds.append((payload or {})["kind"])
        return answers[asked[-1]]

    monkeypatch.setattr(studio_client, "call_json", call)
    assert studio_client.main(["photo-looks", str(claim), str(tmp_path)]) == 0
    assert asked == ["a", "1", "b"]  # nobody can look: the rest is not asked for
    assert kinds == ["photo", "ai", "photo"]  # an AI picture is asked about words, not its object
    assert wanted == [["ice cube"], [], []]  # what the photo must show, as its scene says
    written = json.loads((tmp_path / studio_client.PHOTO_LOOKS).read_text())
    assert written == {"photo-a.jpg": "a watermark", "ai-s1.jpg": "garbled words"}


def _scenes(folder: Path, scenes: list[dict]) -> None:
    (folder / "scenes.json").write_text(json.dumps({"scenes": scenes}), encoding="utf-8")


def _fallbacks(tmp_path: Path) -> list[dict]:
    path = studio_package.fallbacks_path(tmp_path, "demo_id_short_std")
    return json.loads(path.read_text(encoding="utf-8"))["items"] if path.is_file() else []


def test_a_vector_scene_without_a_drawing_falls_back_and_says_so(tmp_path: Path) -> None:
    folder = video_folder(tmp_path)
    _scenes(folder, [{"id": "S1", "visual": {"type": "vector"}}])
    studio_package.engine_pictures(tmp_path, "demo_id_short_std")
    (item,) = _fallbacks(tmp_path)
    assert (item["scene_id"], item["to"], item["reason"]) == (
        "S1",
        "ai_image",
        "fallback.no_drawing",
    )


def test_a_replaced_picture_for_the_same_ref_leaves_one_manifest_row(tmp_path: Path) -> None:
    folder = video_folder(tmp_path)
    scene = {"id": "S1"}
    for data in (b"one", b"two"):
        studio_package.register(folder, scene, "AST-ENGINE-S1", "engine-s1.png", data, "x")
    text = (folder / "assets" / "ASSET-MANIFEST.md").read_text(encoding="utf-8")
    assert text.count("| AST-ENGINE-S1 |") == 1


def test_a_refusal_for_older_bytes_is_cleared_and_recorded(tmp_path: Path) -> None:
    folder = video_folder(tmp_path)
    (folder / "assets" / "p.jpg").write_bytes(b"new bytes")
    (folder / "assets" / "ASSET-MANIFEST.md").write_text(
        "| Ref | File |\n| AST-1 | `p.jpg` |\n", encoding="utf-8"
    )
    _scenes(folder, [{"id": "S1", "narration": "a", "assets": ["AST-1"]}])
    (tmp_path / ".studio").mkdir()
    (tmp_path / ".studio/photo-looks.json").write_text('{"p.jpg": "news caption"}')
    (tmp_path / ".studio/photo-looks-sha.json").write_text('{"p.jpg": "0000"}')
    studio_package.pictures(tmp_path, "demo_id_short_std")
    assert json.loads((tmp_path / ".studio/photo-looks.json").read_text()) == {}
    assert [item["reason"] for item in _fallbacks(tmp_path)] == ["fallback.qa_stale"]
