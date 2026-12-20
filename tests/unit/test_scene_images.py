"""scene_images fills every scene of a Studio Video from the image router and drops code drawings."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "runner" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import generate_image as gi  # noqa: E402
import scene_images  # noqa: E402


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

    def fake_request(url: str, model: str, k: str, prompt: str, width: int, height: int) -> bytes:
        prompts.append(prompt)
        return b"\x89PNG fake"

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


def test_without_a_router_nothing_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VE_IMAGE_URL", raising=False)
    monkeypatch.delenv("VE_IMAGE_MODEL", raising=False)
    monkeypatch.delenv("VE_IMAGE_KEY_FILE", raising=False)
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

    def quota(url: str, model: str, k: str, prompt: str, width: int, height: int) -> bytes:
        calls.append(prompt)
        raise gi.ImageError("HTTP 502: 429 you have used up your daily free allocation")

    monkeypatch.setattr(gi, "request_image", quota)
    assert scene_images.main([str(folder)]) == 0
    assert len(calls) == 1  # stops after the first quota refusal
    scenes = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))["scenes"]
    assert "assets" not in scenes[0]
    storyboard = json.loads((folder / "storyboard.json").read_text(encoding="utf-8"))
    assert "compose" in storyboard[0]
