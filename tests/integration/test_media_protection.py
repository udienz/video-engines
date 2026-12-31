"""Published videos carry the shared logo and the channel links (issue #704).

Only a protected copy of a finished master can be approved or handed off, a quality override does
not open a way around it, and the block under the description is the one the handoff pinned.
"""

from __future__ import annotations

import asyncio
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from execsupport import OWNER, FakeWorker, at, promoted_artifact, settings, task_ids
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine, text
from test_media_protect import clip
from test_publication_gate import Production, report, running_check
from test_publishing import REMOTE, VAULT, WRITE, FakeAdapter, api, owned  # noqa: F401
from test_video_finality import of_video, ready

from ve_api import video_protection
from ve_contracts import video_fingerprint
from ve_orchestrator import (
    app_settings,
    artifacts,
    description_footer,
    protection,
    publication,
    publishing,
)
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution import attempts
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.publishing import Remote
from ve_persistence import audit

# The `api` fixture is imported by name, so every test that takes it "redefines" the import.
# ruff: noqa: F811
pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
CHANNEL = "https://www.youtube.com/@example-channel"
RUN = settings(timeouts_seconds={"echo": 3600, "ffmpeg": 3600, "qc": 3600})


@pytest.fixture(autouse=True)
def protection_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_MEDIA_PROTECTION", "1")
    # The API's own pass would race the passes a test runs itself.
    monkeypatch.setattr(video_protection, "PASS_SECONDS", 3600)


@pytest.fixture
def storage(tmp_path: Path) -> artifacts.StorageSettings:
    # "test" is the provider of the outputs the other helpers write.
    settings = artifacts.StorageSettings(dir=tmp_path / "store", provider="test")
    settings.store().initialize()  # type: ignore[attr-defined]
    return settings


def asset(
    engine: Engine, storage: artifacts.StorageSettings, data: bytes, kind: str
) -> artifacts.Asset:
    upload = storage.store().upload(storage.max_artifact_bytes)
    upload.write(data)
    return artifacts.register_asset(
        engine,
        storage,
        upload,
        upload.seal(),
        artifact_type=kind,
        media_type="application/octet-stream",
        actor=OWNER,
    )


def save_logo(engine: Engine, storage: artifacts.StorageSettings, data: bytes = b"logo") -> int:
    stored = asset(engine, storage, data, "brand.logo")
    with engine.begin() as conn:
        return protection.save_logo(
            conn, artifact_id=stored.artifact_id, sha256=stored.sha256, actor=OWNER
        )


def master_of(engine: Engine, codec_only: bool = False) -> Production:
    ready(engine)
    production = running_check(engine)
    document = report(production.video)
    if codec_only:  # a master the protection step must re-encode
        document["verdict"] = "FAIL"
        document["findings"] = [
            {"rule": "media.video_codec", "passed": False, "severity": "failure"}
        ]
    production.complete(document)
    return production


def protect(engine: Engine, storage: artifacts.StorageSettings) -> int:
    return protection.protect_pass(engine, storage.store(), storage)


def run_protection(engine: Engine, storage: artifacts.StorageSettings) -> UUID:
    """Do what the workers would do with the started run, and return the protected output."""
    with engine.connect() as conn:
        instance = conn.execute(
            text("SELECT protection_instance_id FROM media_protection ORDER BY id DESC LIMIT 1")
        ).scalar_one()
    worker = FakeWorker.register(
        engine, RUN, "protector", capabilities=("media.protect", "media.qc"), max_concurrency=2
    )
    ids = task_ids(engine, instance)
    with engine.begin() as conn:
        dispatch_ready(conn, RUN, now=at(7))
    video = promoted_artifact(engine, "media.video")
    sidecar = asset(
        engine, storage, b'{"algorithm": "a", "version": 1, "frames": []}', "protection.report"
    ).artifact_id
    attempt, _ = worker.run(ids["protect"], at(8), outputs={"video": video, "report": sidecar})
    with engine.begin() as conn:
        for output, slot in ((video, "video"), (sidecar, "report")):
            conn.execute(
                text(
                    "UPDATE artifact SET produced_by_attempt_id = :a, output_slot = :s "
                    "WHERE id = :id"
                ),
                {"a": attempt, "s": slot, "id": output},
            )
        dispatch_ready(conn, RUN, now=at(9))
    check = worker.current_attempt(ids["check"])
    claimed = worker.claim(check.id, at(10))
    worker.start(check.id, claimed.generation, at(11))
    written = promoted_artifact(engine, "qc.report")
    with engine.begin() as conn:
        attempts.complete(
            conn,
            check.id,
            worker.id,
            claimed.generation,
            {"report": written},
            reports={written: report(video)},
            now=at(12),
        )
    return video


def copy_of(master: Production, protected: UUID) -> Production:
    return Production(
        master.engine, master.instance, protected, master.check, master.attempt,
        master.generation, master.worker,
    )  # fmt: skip


def code_of(call: Any, *args: Any, **kwargs: Any) -> str:
    with pytest.raises((ConflictError, NotFoundError, UnprocessableError)) as caught:
        call(*args, **kwargs)
    return caught.value.code


def status(engine: Engine, artifact_id: UUID) -> str:
    with engine.connect() as conn:
        return protection.statuses(conn, [artifact_id])[artifact_id].state


def test_only_the_protected_copy_can_be_approved_and_uploaded(
    engine: Engine, storage: artifacts.StorageSettings, tmp_path: Path
) -> None:
    master = master_of(engine)
    # Neither an approval nor a quality override lets the clean master out.
    assert code_of(master.decide) == "publication.unprotected"
    assert code_of(master.decide, reason="looks fine", qc_override=True) == (
        "publication.unprotected"
    )
    assert protect(engine, storage) == 0
    assert status(engine, master.video) == "waiting_logo"

    version = save_logo(engine, storage)
    assert protect(engine, storage) == 1
    assert protect(engine, storage) == 0  # one run per master
    assert status(engine, master.video) == "running"
    video = run_protection(engine, storage)
    assert protect(engine, storage) == 1  # the result is recorded
    protected = copy_of(master, video)
    assert status(engine, video) == "protected"
    assert code_of(master.decide) == "publication.unprotected"

    protected.decide()
    # The official channel has no address yet: nothing is queued.
    assert code_of(protected.hand_off) == "footer.channel_missing"
    with engine.begin() as conn:
        description_footer.save(
            conn,
            text="Watch more",
            links=[],
            profiles=[("youtube", "Example", CHANNEL)],
            actor=OWNER,
        )
    publication_id = protected.hand_off().publication_id

    # A later change of the footer or the logo leaves what was approved as it was.
    with engine.begin() as conn:
        description_footer.save(
            conn, text="Changed", links=[], profiles=[("youtube", "Example", CHANNEL)], actor=OWNER
        )
    assert save_logo(engine, storage, b"another logo") > version
    assert protect(engine, storage) == 0

    path = tmp_path / "video.mp4"
    path.write_bytes(b"video")

    class Store:
        def readable_path(self, key: str) -> Path:
            return path

    adapter = FakeAdapter(Remote("yt-1", "https://www.youtube.com/watch?v=yt-1"))
    publishing.run_pass(engine, VAULT, {"youtube": adapter}, Store(), now=NOW)  # type: ignore[dict-item,arg-type]
    described = adapter.calls[0][0].metadata.description
    assert described is not None and described.endswith(f"Watch more\n\nExample: {CHANNEL}")
    assert publication_id


def test_a_master_with_a_wrong_codec_is_approved_through_its_protected_copy(
    engine: Engine, storage: artifacts.StorageSettings
) -> None:
    master = master_of(engine, codec_only=True)
    assert status(engine, master.video) == "waiting_logo"  # still a candidate: not quarantined
    save_logo(engine, storage)
    assert protect(engine, storage) == 1
    video = run_protection(engine, storage)
    assert protect(engine, storage) == 1
    copy_of(master, video).decide()  # the copy's own passing check decides, not the master's


def test_a_master_whose_protected_copy_was_published_can_be_protected_again(
    engine: Engine, storage: artifacts.StorageSettings, tmp_path: Path
) -> None:
    master = master_of(engine)
    save_logo(engine, storage)
    assert protect(engine, storage) == 1
    protected = copy_of(master, run_protection(engine, storage))
    assert protect(engine, storage) == 1

    protected.decide()
    with engine.begin() as conn:
        description_footer.save(
            conn, text="", links=[], profiles=[("youtube", "Example", CHANNEL)], actor=OWNER
        )
    protected.hand_off()
    path = tmp_path / "video.mp4"
    path.write_bytes(b"video")

    class Store:
        def readable_path(self, key: str) -> Path:
            return path

    adapter = FakeAdapter(Remote("yt-1", "https://www.youtube.com/watch?v=yt-1"))
    publishing.run_pass(engine, VAULT, {"youtube": adapter}, Store(), now=NOW)  # type: ignore[dict-item,arg-type]
    with engine.connect() as conn:
        assert (
            conn.execute(text("SELECT state FROM publication_attempt")).scalar_one() == "PUBLISHED"
        )

    started = protection.reprotect(engine, storage.store(), storage, master.video, OWNER)
    assert started is not None
    with engine.connect() as conn:
        runs = conn.execute(
            text("SELECT count(*) FROM media_protection WHERE source_artifact_id = :s"),
            {"s": master.video},
        ).scalar_one()
    assert runs == 2


def test_a_queued_unprotected_upload_is_stopped(
    engine: Engine, storage: artifacts.StorageSettings, monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:  # fmt: skip
    # Approved and queued before protection existed.
    monkeypatch.setenv("VE_MEDIA_PROTECTION", "0")
    master = master_of(engine)
    master.decide()
    publication_id = master.hand_off().publication_id
    monkeypatch.setenv("VE_MEDIA_PROTECTION", "1")

    adapter = FakeAdapter()
    publishing.run_pass(engine, VAULT, {"youtube": adapter}, None, now=NOW)  # type: ignore[dict-item,arg-type]
    assert adapter.calls == []
    (row,) = master.rows(
        "SELECT state, error_code FROM publication_attempt WHERE publication_id = :p",
        p=publication_id,
    )
    assert (row.state, row.error_code) == ("FAILED", "publish.unprotected")
    with engine.begin() as conn:
        assert code_of(publishing.retry, conn, publication_id, actor=OWNER, reason="again") == (
            "publication.unprotected"
        )
    assert publication.auto_pass(engine) == 0


def test_the_footer_keeps_what_is_there_and_cuts_nothing() -> None:
    footer = {"text": "Follow us", "links": [{"label": "A", "url": CHANNEL}]}
    assert description_footer.compose("Story", footer, 500) == f"Story\n\nFollow us\n\nA: {CHANNEL}"
    # Already written by the owner: not repeated.
    assert description_footer.compose(f"Follow us {CHANNEL}", footer, 500) == (
        f"Follow us {CHANNEL}"
    )
    assert code_of(description_footer.compose, "x" * 480, footer, 500) == (
        "publish.footer_too_long"
    )
    for url in (
        "ftp://example.org/a",
        "https://localhost/a",
        "https://10.0.0.1/a",
        "https://user:pass@example.org/a",
        "https://example.org/a?access_token=x",
    ):
        assert code_of(description_footer.check_url, url) == "footer.invalid", url


def test_the_api_loop_runs_the_pass_with_its_writable_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The orchestrator cannot run it: its artifact store is mounted read-only.
    stop, seen = asyncio.Event(), []

    def passed(*args: Any) -> int:
        seen.append(args)
        stop.set()
        return 0

    monkeypatch.setattr(video_protection, "PASS_SECONDS", 0.01)
    monkeypatch.setattr(protection, "protect_pass", passed)
    state = SimpleNamespace(engine="engine", store="store", storage="storage")
    asyncio.run(video_protection.run_protection_loop(SimpleNamespace(state=state), stop))
    assert seen == [("engine", "store", "storage")]


# --- the owner API -----------------------------------------------------------------------------


def png(alpha: int, side: int = 256) -> bytes:
    picture = Image.new("RGBA", (side, side), (200, 0, 0, 255))
    picture.putpixel((0, 0), (0, 0, 0, alpha))
    buffer = io.BytesIO()
    picture.save(buffer, "PNG")
    return buffer.getvalue()


def test_the_logo_upload_takes_a_transparent_png_only(
    api: TestClient, storage: artifacts.StorageSettings
) -> None:
    def put(data: bytes) -> Any:
        return api.put("/v1/owner/protection/logo", content=data, headers=WRITE)

    for bad in (b"not a picture", png(255), png(0, side=64)):
        assert put(bad).json()["error"]["code"] == "protection.logo_invalid"
    saved = put(png(0))
    assert saved.status_code == 200, saved.text
    assert saved.json()["logo"]["version"] == 1
    assert api.get("/v1/owner/protection/logo", headers=REMOTE).content == png(0)
    # The appearance fields show the value in force before the owner ever saves one.
    fields = api.get("/v1/owner/managed-settings", headers=REMOTE).json()
    shown = {f["key"]: f["effective"] for f in fields if f["key"].startswith("protection.")}
    assert shown == {"protection.logo.width_percent": "6.0", "protection.logo.opacity": "0.85"}


def test_one_approval_shows_the_targets_and_hands_off_the_protected_copy(
    api: TestClient, engine: Engine, storage: artifacts.StorageSettings
) -> None:
    ready(engine)
    master = of_video(engine, running_check(engine))
    master.complete(report(master.video))
    owned(engine)
    save_logo(engine, storage)
    protect(engine, storage)
    video = run_protection(engine, storage)
    protect(engine, storage)

    def get(path: str) -> Any:
        return api.get(path, headers=REMOTE).json()

    # The master is reviewed as its protected copy, with the findings of both.
    (item,) = get("/v1/owner/reviews")["items"]
    assert item["artifact"]["id"] == str(video)
    assert item["protection"]["state"] == "protected"
    assert len(item["qc"]) == 2
    assert get(f"/v1/owner/reviews?artifact_id={master.video}")["items"] == [item]

    plan = get(f"/v1/owner/publication-plan?artifact_id={video}")
    assert (plan["mode"], plan["approve"]) == ("planned", ["youtube"])
    assert plan["missing_channels"] == ["youtube"]
    # The owner reads who will see the video before approving, not after the upload.
    assert plan["targets"][0]["privacy"] == "private"
    with engine.begin() as conn:
        app_settings.put(
            conn, "publish.youtube.privacy", "public", actor=audit.Actor("user", "owner")
        )
    plan = get(f"/v1/owner/publication-plan?artifact_id={video}")
    assert plan["targets"][0]["privacy"] == "public"

    footer = {
        "expected_version": None,
        "text": "",
        "links": [],
        "channels": [{"destination_id": "youtube", "label": "Example", "url": CHANNEL}],
    }
    saved = api.put("/v1/owner/publishing-footer", json=footer, headers=WRITE)
    assert saved.json()["preview"] == f"Example: {CHANNEL}", saved.text
    stale = api.put("/v1/owner/publishing-footer", json=footer, headers=WRITE)
    assert stale.json()["error"]["code"] == "footer.stale"

    def approve(**changes: Any) -> Any:
        body = {"artifact_id": str(video), "sha256": "a" * 64, "destinations": ["youtube"]}
        return api.post("/v1/owner/publication-approvals", json=body | changes, headers=WRITE)

    assert approve(sha256="b" * 64).json()["error"]["code"] == "approval.stale"
    assert approve(destinations=["other"]).json()["error"]["code"] == "approval.plan_changed"
    assert master.rows("SELECT * FROM publication") == []
    assert approve().status_code == 201
    assert get(f"/v1/owner/publication-plan?artifact_id={video}")["approve"] == []
    # The production no longer waits for the owner.
    assert get("/v1/owner/summary")["awaiting_review"] == 0


@pytest.mark.ffmpeg
def test_a_suspect_video_is_matched_or_cleared(
    api: TestClient, engine: Engine, storage: artifacts.StorageSettings, tmp_path: Path
) -> None:
    master = master_of(engine)
    owned(engine)
    save_logo(engine, storage)
    protect(engine, storage)
    run_protection(engine, storage)
    protect(engine, storage)
    known = clip(tmp_path / "known.mp4", "testsrc2", "270x480")
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE media_protection SET fingerprint = CAST(:f AS jsonb)"),
            {
                "f": json.dumps(
                    {
                        "algorithm": video_fingerprint.ALGORITHM,
                        "version": video_fingerprint.VERSION,
                        "frames": video_fingerprint.of_file(known),
                    }
                )
            },
        )

    def check(path: Path) -> Any:
        return api.post("/v1/owner/protection/verify", content=path.read_bytes(), headers=WRITE)

    found = check(known).json()
    assert found["result"] == "candidate", found
    assert found["matches"][0]["score"] >= video_fingerprint.MIN_SCORE
    other = clip(tmp_path / "other.mp4", "mandelbrot", "270x480")
    assert check(other).json()["result"] == "none"
    (tmp_path / "broken").write_bytes(b"no video")
    assert check(tmp_path / "broken").json()["error"]["code"] == "protection.suspect_unreadable"
    assert master.video
