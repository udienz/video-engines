"""The narration is spoken once: one production, one synthesis, whatever happens after it.

Real PostgreSQL, Redis, Gateway, scheduler, and workers (media, TTS, render) through the
shipped ``production-render`` workflow. The Libra voice is a stand-in that counts every text it is
asked to speak, and Remotion is a stand-in that still writes a real 1080x1920 video; so a count
here is the number of times the platform made speech.
"""

from __future__ import annotations

import hashlib
import json
import wave
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from harness import Cluster, RunningWorker
from pydantic import SecretStr
from test_end_to_end import ORIGIN, package
from test_owner_api import _settings

from ve_api import submitters, workflows
from ve_api.app import create_app
from ve_orchestrator.artifacts import StorageSettings
from ve_worker import Worker
from ve_worker_gateway import enroll
from ve_worker_media.adapter import MediaAdapter
from ve_worker_render.adapter import RenderAdapter, RenderSettings
from ve_worker_render.narration import TtsAdapter, TtsSettings

pytestmark = [pytest.mark.integration, pytest.mark.ffmpeg]

WORKFLOWS = Path(__file__).resolve().parents[3] / "config" / "workflows"
# $4 is the output path. The first run is killed (a transient failure) when ``FAIL_ONCE`` is set.
STAND_IN = (
    "#!/bin/sh\n"
    'if [ -n "$FAIL_ONCE" ] && [ ! -e "$FAIL_ONCE" ]; then touch "$FAIL_ONCE"; kill -9 $$; fi\n'
    "ffmpeg -loglevel error -y -f lavfi -i testsrc=duration=1:size=1080x1920:rate=25 "
    '-f lavfi -i sine=duration=1 -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac "$4"\n'
)


class Voice:
    """The stand-in for Libra: counts every text it is asked to speak and writes real audio."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def __call__(self, text: str, target: Path) -> list[float]:
        self.texts.append(text)
        with wave.open(str(target), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\0\0" * 8000)
        return [1.0]


@dataclass
class Stack:
    cluster: Cluster
    api: TestClient
    bearer: dict[str, str]
    voice: Voice
    sent: int = 0

    def upload(self, content: bytes, artifact_type: str) -> str:
        asset = self.api.put(
            f"/v1/assets/{hashlib.sha256(content).hexdigest()}",
            params={"artifact_type": artifact_type},
            content=content,
            headers={**self.bearer, "content-type": "application/octet-stream"},
        ).json()
        return str(asset["artifact_ref"])

    def send(
        self,
        narration: str,
        picture: str = "a",
        parameters: dict[str, Any] | None = None,
        more: tuple[tuple[str, str], ...] = (),
    ) -> str:
        """One package: the render bundle (pictures and text) and the narration script.

        ``more`` adds further scenes, each as ``(narration, picture)``.
        """
        self.sent += 1
        found = ((narration, picture), *more)
        scenes = [
            {"narration": text, "screen_text": drawn, "images": [f"{n}.svg"]}
            for n, (text, drawn) in enumerate(found)
        ]
        document = {"schema_version": 1, "title": "Demo", "fps": 25, "width": 1080, "height": 1920}
        bundle = self.cluster.storage_dir.parent / f"bundle{self.sent}.zip"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.writestr("bundle.json", json.dumps({**document, "scenes": scenes}))
            for n, (_, drawn) in enumerate(found):
                archive.writestr(f"{n}.svg", f"<svg><!--{drawn}--></svg>")
        script = {
            "schema_version": 1,
            "language": "id",
            "scenes": [{"id": f"S{n}", "narration": text} for n, (text, _) in enumerate(found, 1)],
        }
        request = package(self.upload(bundle.read_bytes(), "render.bundle"))
        request["package"]["id"] = request["decision_record"]["package_id"] = (
            f"PH-NAR-{self.sent:03d}"
        )
        request["package"]["decision"]["decision_id"] = f"DEC-NAR-{self.sent}"
        request["decision_record"]["decision_id"] = f"DEC-NAR-{self.sent}"
        (bundle_asset,) = request["package"]["assets"]
        bundle_asset["role"] = "render-bundle"
        request["package"]["assets"].append(
            {
                "asset_id": "AST-2",
                "required": True,
                "role": "narration-script",
                "artifact_ref": self.upload(
                    json.dumps(script, sort_keys=True).encode(), "narration.script"
                ),
            }
        )
        accepted = self.api.post("/v1/intake", json=request, headers=self.bearer)
        assert accepted.status_code == 201, accepted.text
        instance = str(accepted.json()["workflow_instance_id"])
        self.cluster.wait(
            "success", lambda: self.cluster.instance_state(instance) == "SUCCEEDED", 120
        )
        return instance

    def task(self, instance: str, node: str) -> Any:
        (row,) = self.cluster.query(
            "SELECT t.id, t.state, t.state_reason_code, t.attempt_count, "
            "(SELECT count(*) FROM task_attempt a WHERE a.task_id = t.id) AS attempts "
            "FROM task_instance t WHERE t.workflow_instance_id = :i AND t.node_id = :n",
            i=instance,
            n=node,
        )
        return row


@pytest.fixture
def stack(
    cluster: Cluster, fresh_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Stack]:
    definition: dict[str, Any] = json.loads((WORKFLOWS / "production-render.json").read_text())
    assert workflows.publish(cluster.engine, "production", definition, "owner-sub") == 1
    program = tmp_path / "node_modules" / ".bin" / "remotion"
    program.parent.mkdir(parents=True)
    program.write_text(STAND_IN)
    program.chmod(0o755)
    monkeypatch.setenv("FAIL_ONCE", "")

    names = ("media", "tts", "render")
    with cluster.engine.begin() as conn:
        submitter = submitters.enroll_submitter(conn, "video-editorial")
        tokens = {w: enroll.enroll_worker(conn, cluster.node, w)[1] for w in names}
    settings = {
        w: cluster.settings.model_copy(
            update={"worker_token": SecretStr(token), "scratch_dir": tmp_path / f"{w}-scratch"}
        )
        for w, token in tokens.items()
    }
    voice = Voice()
    workers = [
        RunningWorker(Worker(settings["media"], MediaAdapter(settings["media"]))),
        RunningWorker(
            Worker(
                settings["tts"],
                TtsAdapter(settings["tts"], TtsSettings(voice_engine="libra"), speaker=voice),
            )
        ),
        RunningWorker(
            Worker(
                settings["render"],
                RenderAdapter(
                    settings["render"], RenderSettings(node_modules=tmp_path / "node_modules")
                ),
            )
        ),
    ]
    app = create_app(
        _settings(fresh_database_url).model_copy(update={"intake_workflow_key": "production"}),
        StorageSettings(dir=cluster.storage_dir),
    )
    for worker in workers:
        worker.start()
    try:
        with TestClient(app, base_url=ORIGIN) as api:
            yield Stack(cluster, api, {"Authorization": f"Bearer {submitter}"}, voice)
    finally:
        for worker in workers:
            worker.stop()


def test_a_normal_production_speaks_once_and_passes_quality_control(stack: Stack) -> None:
    instance = stack.send("Halo dunia.")
    assert stack.voice.texts == ["Halo dunia."]
    assert stack.task(instance, "narrate").attempts == 1
    (verdict,) = stack.cluster.query("SELECT verdict FROM qc_result")
    assert verdict.verdict == "PASS"
    (audio,) = stack.cluster.query(
        "SELECT provenance FROM artifact WHERE artifact_type = 'audio.narration'"
    )
    assert audio.provenance["engine"] == "libra" and audio.provenance["reuse_key"]


def test_a_render_retry_uses_the_narration_that_exists(
    stack: Stack, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAIL_ONCE", str(tmp_path / "failed-once"))
    instance = stack.send("Halo dunia.")
    render = stack.task(instance, "render")
    assert render.attempts == 2  # the first attempt was killed, the second succeeded
    assert stack.voice.texts == ["Halo dunia."]  # still the one synthesis
    (count,) = stack.cluster.query(
        "SELECT count(*) AS n FROM artifact WHERE artifact_type = 'audio.narration'"
    )
    assert count.n == 1


def test_a_visual_change_does_not_speak_again_but_a_text_change_does(stack: Stack) -> None:
    first = stack.send("Halo dunia.", picture="a")
    second = stack.send("Halo dunia.", picture="b")  # same narration, different picture and bundle
    assert stack.voice.texts == ["Halo dunia."]
    reused = stack.task(second, "narrate")
    assert (reused.state, reused.state_reason_code, reused.attempts) == (
        "SUCCEEDED",
        "tts.reused",
        0,
    )
    assert stack.task(first, "narrate").attempts == 1
    (count,) = stack.cluster.query(
        "SELECT count(*) AS n FROM artifact WHERE artifact_type = 'audio.narration'"
    )
    assert count.n == 1  # both videos were drawn over the same artifact

    third = stack.send("Halo semuanya.", picture="b")  # the narration changed: speak again
    assert stack.voice.texts == ["Halo dunia.", "Halo semuanya."]
    assert stack.task(third, "narrate").attempts == 1


def test_one_changed_scene_of_several_keeps_the_narration_and_passes_quality_control(
    stack: Stack,
) -> None:
    second_scene = ("Sampai jumpa.", "b")
    first = stack.send("Halo dunia.", picture="a", more=(second_scene,))
    changed = stack.send("Halo dunia.", picture="c", more=(second_scene,))  # only scene 1
    assert stack.voice.texts == ["Halo dunia.", "Sampai jumpa."]  # once per scene, not again
    assert stack.task(changed, "narrate").state_reason_code == "tts.reused"
    used = stack.cluster.query(
        "SELECT a.id, a.sha256 FROM task_artifact ta JOIN task_instance t ON t.id = ta.task_id "
        "JOIN artifact a ON a.id = ta.artifact_id "
        "WHERE t.node_id = 'narrate' AND ta.role = 'output' "
        "AND t.workflow_instance_id IN (:a, :b)",
        a=first,
        b=changed,
    )
    assert len(used) == 2 and len({(row.id, row.sha256) for row in used}) == 1
    verdicts = stack.cluster.query("SELECT verdict FROM qc_result")
    assert [row.verdict for row in verdicts] == ["PASS", "PASS"]
