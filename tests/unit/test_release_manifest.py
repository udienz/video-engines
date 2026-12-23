"""The release manifest records what is running and proves drift when a value changes."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "release_manifest", ROOT / "scripts" / "release_manifest.py"
)
assert SPEC and SPEC.loader
release_manifest = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release_manifest)

ENV = """VE_ENVIRONMENT=prod
VE_IMAGE_TAG=abc123
VE_PUBLISH_MODE=sandbox
VE_DATABASE_URL=postgresql://user:secret@db/video
VE_STUDIO_TOKEN_FILE=/run/secrets/token
"""


def test_the_fingerprint_covers_configuration_and_no_secret(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(ENV)
    fingerprint = release_manifest.config_fingerprint(env)

    assert len(fingerprint) == 64
    # A different non-secret value changes the fingerprint; a different secret does not.
    env.write_text(ENV.replace("VE_PUBLISH_MODE=sandbox", "VE_PUBLISH_MODE=live"))
    assert release_manifest.config_fingerprint(env) != fingerprint
    env.write_text(ENV.replace("secret", "another-secret"))
    assert release_manifest.config_fingerprint(env) == fingerprint


def test_every_service_is_named_with_its_immutable_image_id(tmp_path: Path, monkeypatch) -> None:
    answers = {
        ("docker", "ps"): "api-1\nworker-1\n",
        "api-1": 'sha256:aaaa\n"video-engines/api:abc123"\napi',
        "worker-1": 'sha256:bbbb\n"video-engines/worker:abc123"\nworker',
    }

    def fake_run(argv: list[str]) -> str:
        if argv[1] == "ps":
            return answers[("docker", "ps")]
        name = argv[-1]
        image_id, tag, service = answers[name].splitlines()
        if argv[-2] == "{{.Image}}":
            return image_id + "\n"
        if argv[-2] == "{{.Config.Image}}":
            return tag.strip('"') + "\n"
        return service + "\n"

    monkeypatch.setattr(release_manifest, "run", fake_run)
    found = release_manifest.images("video-engines-prod")
    assert set(found) == {"api", "worker"}
    assert found["api"]["image_id"] == "sha256:aaaa"
    assert found["worker"]["image"] == "video-engines/worker:abc123"


def test_the_runner_bundle_is_named_by_its_manifest_digest(tmp_path: Path) -> None:
    release = tmp_path / "runner"
    release.mkdir()
    (release / "manifest.json").write_text(
        json.dumps(
            {
                "bundle_version": "abc123",
                "engine_commit": "0123456789abcdef",
                "content_source": {"repository": "udienz/video-editorial", "commit": "def456"},
                "files": {"scripts/studio_client.py": "0" * 64},
            }
        )
    )
    found = release_manifest.runner(release)
    assert found["bundle_version"] == "abc123"
    assert found["engine_commit"] == "0123456789abcdef"
    assert found["files"] == 1
    assert len(str(found["manifest_sha256"])) == 64


def test_verify_reports_a_replaced_runner_bundle() -> None:
    recorded: dict[str, object] = {
        "source_commit": "abc123",
        "images": {"api": {"image": "video-engines/api:abc123"}},
        "runner": {"bundle_version": "abc123", "engine_commit": "1111111"},
    }
    assert release_manifest.drift(recorded, dict(recorded)) == []
    assert release_manifest.drift(recorded, {**recorded, "runner": {"bundle_version": "old"}}) == [
        "runner"
    ]
