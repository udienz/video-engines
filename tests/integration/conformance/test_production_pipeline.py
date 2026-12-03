"""The shipped production workflows, from intake to a passing quality check.

Real PostgreSQL, Redis, Gateway, scheduler, media worker, and FFmpeg. In the render case
Remotion and Piper are stand-ins that still write a real 1080x1920 video and real audio;
the real renderer is exercised by building and running its image.
"""

from __future__ import annotations

import hashlib
import json
import wave
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from harness import Cluster, RunningWorker
from pydantic import SecretStr
from test_end_to_end import ORIGIN, package
from test_media_transcode import make_clip
from test_owner_api import _settings

from ve_api import submitters, workflows
from ve_api.app import create_app
from ve_orchestrator.artifacts import StorageSettings
from ve_worker import Worker
from ve_worker_gateway import enroll
from ve_worker_media.adapter import MediaAdapter
from ve_worker_render.adapter import RenderAdapter, RenderSettings

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]

WORKFLOWS = Path(__file__).resolve().parents[3] / "config" / "workflows"
STAND_IN = (
    "#!/bin/sh\n"
    "ffmpeg -loglevel error -y -f lavfi -i testsrc=duration=1:size=1080x1920:rate=25 "
    '-f lavfi -i sine=duration=1 -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac "$4"\n'
)


def speak(_: str, target: Path) -> None:
    with wave.open(str(target), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\0\0" * 8000)


def bundle(tmp_path: Path) -> Path:
    scene = {"narration": "Halo.", "screen_text": "Halo", "images": ["a.svg"]}
    document = {"schema_version": 1, "title": "Demo", "fps": 25, "width": 1080, "height": 1920}
    path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("bundle.json", json.dumps({**document, "scenes": [scene]}))
        archive.writestr("a.svg", "<svg/>")
    return path


@pytest.mark.parametrize(
    ("name", "role", "artifact_type"),
    [
        ("production-master", "master", "media.video"),
        ("production-render", "render-bundle", "render.bundle"),
    ],
)
def test_a_package_passes_quality_control(
    cluster: Cluster,
    fresh_database_url: str,
    tmp_path: Path,
    name: str,
    role: str,
    artifact_type: str,
) -> None:
    definition: dict[str, Any] = json.loads((WORKFLOWS / f"{name}.json").read_text())
    assert workflows.publish(cluster.engine, "production", definition, "owner-sub") == 1
    assert workflows.publish(cluster.engine, "production", definition, "owner-sub") == 1
    if role == "master":
        content = make_clip(tmp_path / "master.mp4").read_bytes()
    else:
        content = bundle(tmp_path).read_bytes()
    program = tmp_path / "node_modules" / ".bin" / "remotion"
    program.parent.mkdir(parents=True)
    program.write_text(STAND_IN)
    program.chmod(0o755)

    with cluster.engine.begin() as conn:
        submitter = submitters.enroll_submitter(conn, "video-editorial")
        tokens = {w: enroll.enroll_worker(conn, cluster.node, w)[1] for w in ("media", "render")}
    settings = {
        worker: cluster.settings.model_copy(
            update={"worker_token": SecretStr(token), "scratch_dir": tmp_path / f"{worker}-scratch"}
        )
        for worker, token in tokens.items()
    }
    render = RenderAdapter(
        settings["render"],
        RenderSettings(node_modules=tmp_path / "node_modules"),
        speaker=speak,
    )
    workers = [
        RunningWorker(Worker(settings["media"], MediaAdapter(settings["media"]))),
        RunningWorker(Worker(settings["render"], render)),
    ]
    app = create_app(
        _settings(fresh_database_url).model_copy(update={"intake_workflow_key": "production"}),
        StorageSettings(dir=cluster.storage_dir),
    )
    for worker in workers:
        worker.start()
    try:
        with TestClient(app, base_url=ORIGIN) as api:
            bearer = {"Authorization": f"Bearer {submitter}"}
            asset = api.put(
                f"/v1/assets/{hashlib.sha256(content).hexdigest()}",
                params={"artifact_type": artifact_type},
                content=content,
                headers={**bearer, "content-type": "application/octet-stream"},
            ).json()
            request = package(asset["artifact_ref"])
            request["package"]["assets"][0]["role"] = role
            accepted = api.post("/v1/intake", json=request, headers=bearer)
            assert accepted.status_code == 201, accepted.text
            instance = accepted.json()["workflow_instance_id"]
            cluster.wait("success", lambda: cluster.instance_state(instance) == "SUCCEEDED", 120)
    finally:
        for worker in workers:
            worker.stop()
    (verdict,) = cluster.query("SELECT verdict FROM qc_result")
    assert verdict.verdict == "PASS"
