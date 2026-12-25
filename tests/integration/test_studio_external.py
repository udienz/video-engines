"""Editorial packages from outside: accepted as one new Video, or refused with nothing stored."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import re
import runpy
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine, text
from test_owner_api import _register_owner_session, _settings
from test_studio_requests import ORIGIN, PRESET, _count, _token, _write_presets

from ve_api.app import create_app
from ve_api.studio import external, external_pictures, workflow
from ve_api.studio.credentials import enroll
from ve_api.studio.presets import sync_presets
from ve_artifacts import FilesystemStore
from ve_orchestrator import app_settings
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence import audit
from ve_worker_render import bundle

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = json.loads((ROOT / "examples/editorial-submission/package.json").read_text())
VIDEO = "es-mengapung_id_short_std"
FOLDER = f"videos/{VIDEO}"
FAMILY = "families/es-mengapung/FAMILY.md"
URL = "/v1/studio/editorial"
SCIENCE = {
    **PRESET,
    "brand_id": "science",
    "defaults": {**PRESET["defaults"], "gate_policy": "automatic"},
}
LONG = {
    **SCIENCE,
    "preset_key": "science-long",
    "format": "long",
    "defaults": {**SCIENCE["defaults"], "width": 1920, "height": 1080, "target_seconds": 600},
}
STUDIO_TABLES = (
    "studio_request", "studio_task", "studio_task_attempt", "studio_document", "studio_topic",
    "studio_family", "studio_video", "studio_gate", "studio_cost", "audit_event",
    "inventory_item", "visual_requirement", "service_heartbeat",
)  # fmt: skip


@pytest.fixture
def api(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[TestClient]:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    settings = _settings(fresh_database_url).model_copy(
        update={"studio_checker": ROOT / "runner/scripts/studio_check.py"}
    )
    app = create_app(settings, StorageSettings(dir=store.root))
    with engine.begin() as conn:
        _write_presets(tmp_path / "presets", SCIENCE, LONG)
        sync_presets(conn, tmp_path / "presets", "a" * 40)
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def client(engine: Engine) -> dict[str, str]:
    return _token(engine, "scheduler", "editorial_submit")


def _rehash(package: dict[str, Any]) -> dict[str, Any]:
    for entry in package["files"]:
        entry["sha256"] = hashlib.sha256(entry["body"].encode()).hexdigest()
    return package


def _edited(path: str, old: str, new: str) -> dict[str, Any]:
    package = copy.deepcopy(EXAMPLE)
    entry = next(f for f in package["files"] if f["path"] == path)
    assert old in entry["body"]
    entry["body"] = entry["body"].replace(old, new)
    return _rehash(package)


def _other(slug: str, title: str, serial: str) -> dict[str, Any]:
    """The example as another Video: its own identity, topic and title."""
    body = json.dumps(EXAMPLE, ensure_ascii=False)
    for old, new in (
        ("es-mengapung", slug),
        ("ICEFLOAT", serial),
        ("fam_01KDAE8Q7RVX5M2N9TBWG4HCJS", "fam_" + serial.ljust(26, "0")),
        ("Kenapa Es Mengapung di Air?", title),
    ):
        body = body.replace(old, new)
    return _rehash(json.loads(body))


def _submit(api: TestClient, headers: dict[str, str], package: Any, key: str = "k1") -> Any:
    content = package if isinstance(package, bytes) else json.dumps(package).encode()
    return api.post(
        f"{URL}/submissions", content=content, headers={**headers, "Idempotency-Key": key}
    )


def _preflight(api: TestClient, headers: dict[str, str], package: Any) -> dict[str, Any]:
    answer = api.post(f"{URL}/preflight", content=json.dumps(package).encode(), headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _image(kind: str = "JPEG", size: tuple[int, int] = (1080, 1180), shade: int = 90) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (shade, 120, 160)).save(out, format=kind)
    return out.getvalue()


def _upload(api: TestClient, headers: dict[str, str], data: bytes) -> Any:
    return api.post(f"{URL}/pictures", content=data, headers=headers)


def _pictured(*pictures: dict[str, Any]) -> dict[str, Any]:
    """The example with pictures: a scene that shows one has no drawing."""
    package = copy.deepcopy(EXAMPLE)
    shown = {picture["scene_id"] for picture in pictures}
    entry = next(f for f in package["files"] if f["path"].endswith("storyboard.json"))
    story = json.loads(entry["body"])
    for index, scene in enumerate(story):
        if f"S{index + 1}" in shown:
            del scene["compose"]
    entry["body"] = json.dumps(story)
    return _rehash({**package, "pictures": list(pictures)})


def _snapshot(engine: Engine) -> dict[str, int]:
    return {table: _count(engine, f"SELECT count(*) FROM {table}") for table in STUDIO_TABLES}


def _codes(answer: Any) -> set[str]:
    details = answer.json()["error"]["details"]
    return {p["code"] for p in details.get("problems", [])} | {answer.json()["error"]["code"]}


def test_a_package_becomes_a_video_that_only_waits_for_packaging(
    api: TestClient, engine: Engine, client: dict[str, str]
) -> None:
    before = _snapshot(engine)
    report = _preflight(api, client, EXAMPLE)
    assert (report["ok"], report["problems"], report["advice"]) == (True, [], [])
    assert (report["video_id"], report["plan"]["style"]) == (VIDEO, "auto")
    assert _snapshot(engine) == before  # a preflight keeps nothing

    made = _submit(api, client, EXAMPLE)
    assert made.status_code == 201, made.text
    view = made.json()
    assert (view["replayed"], view["video_id"], view["status"]) == (False, VIDEO, "in_production")
    assert view["next_step"]["code"] == "wait"
    assert view["video_url"] == f"https://video.example/#/studio/{VIDEO}"
    with engine.connect() as conn:
        tasks = conn.execute(
            text("SELECT kind, status, attempts FROM studio_task ORDER BY created_at, kind")
        ).all()
        assert ("develop", "succeeded", 1) in [tuple(t) for t in tasks]
        assert ("package", "queued", 0) in [tuple(t) for t in tasks]
        assert conn.execute(text("SELECT runner, outcome FROM studio_task_attempt")).one() == (
            "external:scheduler",
            "succeeded",
        )
        assert conn.execute(text("SELECT sum(usd) FROM studio_cost")).scalar_one() == 0
        video = conn.execute(text("SELECT mode, gate_policy, preset_key FROM studio_video")).one()
        assert (video.mode, video.preset_key) == ("automatic", "science-short")
        assert video.gate_policy["stop_at"] == "ready"  # the publishing rule did not change
        accepted = conn.execute(
            text(
                "SELECT actor_id, after FROM audit_event "
                "WHERE action = 'studio.submission.accepted'"
            )
        ).one()
        assert accepted.actor_id == "studio-editorial_submit:scheduler"
        assert accepted.after["source"] == {"agent": "example-client"}

    # A lost answer: the same package, with files and keys in another order, is the same send.
    shuffled = dict(reversed(EXAMPLE.items())) | {"files": EXAMPLE["files"][::-1]}
    after = _snapshot(engine)
    again = _submit(api, client, shuffled)
    assert (again.status_code, again.json()["replayed"]) == (200, True)
    assert again.json()["submission_id"] == view["submission_id"]
    changed = {**EXAMPLE, "source": {"agent": "someone-else"}}
    conflict = _submit(api, client, changed)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "studio.idempotency_conflict"
    assert _snapshot(engine) == after

    # The runner finds a package task and never the develop task.
    runner = _token(engine, "runner", "runner")
    claim = "/v1/studio/runner/claim"
    assert api.post(f"{claim}?kinds=develop", headers=runner).status_code == 204
    claimed = api.post(claim, headers=runner).json()
    assert (claimed["kind"], claimed["video_id"]) == ("package", VIDEO)
    sent = {f["path"]: f["sha256"] for f in EXAMPLE["files"]}
    given = {f["path"]: f["sha256"] for f in claimed["materialize"]}
    assert {path: given.get(path) for path in sent} == sent


def test_a_long_preset_takes_a_long_package(
    api: TestClient, engine: Engine, client: dict[str, str]
) -> None:
    body = json.dumps(EXAMPLE, ensure_ascii=False).replace("_id_short_std", "_id_long_std")
    package = json.loads(body)
    package["request"] |= {
        "preset_key": "science-long",
        "overrides": {"target_duration_seconds": 600},
    }
    size = {f"{FOLDER}/scenes.json": ('"width": 1080', '"width": 1920'),
            f"{FOLDER}/VIDEO.md": ("format: short", "format: long")}  # fmt: skip
    for entry in package["files"]:
        short = entry["path"].replace("_id_long_std", "_id_short_std")
        if short in size:
            entry["body"] = entry["body"].replace(*size[short])
        if short.endswith("scenes.json"):
            entry["body"] = entry["body"].replace('"height": 1920', '"height": 1080')
    answer = _submit(api, client, _rehash(package))
    assert answer.status_code == 201, answer.text
    assert answer.json()["video_id"] == "es-mengapung_id_long_std"
    assert _count(engine, "SELECT count(*) FROM studio_video WHERE format='long'") == 1


def test_one_send_wins_when_two_arrive_together(
    api: TestClient, engine: Engine, client: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, together = external.inspect, Barrier(2, timeout=60)

    def inspect(*args: Any) -> Any:
        found = real(*args)
        together.wait()  # both have passed every check before either one writes
        return found

    monkeypatch.setattr(external, "inspect", inspect)
    with ThreadPoolExecutor(2) as pool:
        same = list(pool.map(lambda _: _submit(api, client, EXAMPLE, "same"), range(2)))
    assert sorted(r.status_code for r in same) == [200, 201], [r.text for r in same]
    assert len({r.json()["submission_id"] for r in same}) == 1

    title = "Bagaimana Pelangi Terbentuk?"
    pair = [_other("pelangi-a", title, "RAYNA"), _other("pelangi-b", title.upper(), "RAYNB")]
    with ThreadPoolExecutor(2) as pool:
        both = list(pool.map(lambda i: _submit(api, client, pair[i], f"t{i}"), range(2)))
    assert sorted(r.status_code for r in both) == [201, 409], [r.text for r in both]
    loser = next(r for r in both if r.status_code == 409)
    assert loser.json()["error"]["code"] == "studio.duplicate_topic"
    assert _count(engine, "SELECT count(*) FROM studio_video") == 2


def test_a_title_a_schedule_accepted_is_taken(
    api: TestClient, engine: Engine, client: dict[str, str]
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_task (kind, status, input) VALUES ('discover', 'succeeded', "
                "CAST(:i AS jsonb))"
            ),
            {"i": json.dumps({"accepted_title": "kenapa es mengapung di air",
                              "accepted_language": "id", "accepted_format": "short"})},
        )  # fmt: skip
    listed = api.get(f"{URL}/topics", params={"preset": "science-short"}, headers=client).json()
    assert listed["titles"] == ["kenapa es mengapung di air"] and listed["next_after"] is None
    assert api.get(f"{URL}/topics?language=en", headers=client).json()["titles"] == []
    assert [p["code"] for p in _preflight(api, client, EXAMPLE)["problems"]] == [
        "studio.duplicate_topic"
    ]
    refused = _submit(api, client, EXAMPLE)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "studio.duplicate_topic"
    # The refusal did not use up the key: another topic goes through with it.
    assert _submit(api, client, _other("pelangi", "Pelangi", "RAYN")).status_code == 201


def test_a_native_session_waits_for_the_title_a_submission_holds(
    api: TestClient, engine: Engine, client: dict[str, str]
) -> None:
    """Both paths take one lock per title, so a schedule cannot accept it meanwhile."""
    with engine.connect() as native, ThreadPoolExecutor(1) as pool:
        work = native.begin()
        assert not workflow.title_taken(native, "Kenapa es mengapung di air", "id-ID", "short")
        sent = pool.submit(_submit, api, client, EXAMPLE)
        native.execute(
            text(
                "INSERT INTO studio_task (kind, status, input) VALUES ('discover', 'succeeded', "
                "CAST(:i AS jsonb))"
            ),
            {"i": json.dumps({"accepted_title": "Kenapa es mengapung di air",
                              "accepted_language": "id-ID", "accepted_format": "short"})},
        )  # fmt: skip
        with engine.connect() as other:
            for _ in range(600):
                waiting = other.execute(
                    text("SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND NOT granted")
                ).scalar_one()
                if waiting or sent.done():
                    break
                other.execute(text("SELECT pg_sleep(0.1)"))
        assert waiting and not sent.done()
        work.commit()
        assert sent.result(timeout=60).json()["error"]["code"] == "studio.duplicate_topic"
    assert _count(engine, "SELECT count(*) FROM studio_video") == 0


def test_identities_that_exist_are_refused(
    api: TestClient, engine: Engine, client: dict[str, str]
) -> None:
    assert _submit(api, client, EXAMPLE).status_code == 201
    kept = _snapshot(engine)
    # The same folder names under a new title.
    reused = _rehash(json.loads(json.dumps(EXAMPLE).replace("Kenapa Es Mengapung", "Es Terapung")))
    refused = _submit(api, client, reused, "k2")
    assert refused.status_code == 409
    assert _codes(refused) == {"studio.duplicate_slug", "studio.document_conflict"}
    # A new Family may join the Topic only with the Topic document Studio already has.
    joined = _other("es-laut", "Es di Laut", "SEAWATER")
    topic = next(f for f in EXAMPLE["files"] if f["path"].startswith("topics/"))
    files = [f for f in joined["files"] if not f["path"].startswith("topics/")]
    for entry in files:
        entry["body"] = entry["body"].replace("TOP-SCI-SEAWATER-001", "TOP-SCI-ICEFLOAT-001")
    altered = {**topic, "body": topic["body"] + "\nMore.\n"}
    clash = _submit(api, client, _rehash({**joined, "files": [*files, altered]}), "k3")
    assert (clash.status_code, clash.json()["error"]["code"]) == (409, "studio.document_conflict")
    assert _snapshot(engine) == kept
    assert _submit(
        api, client, _rehash({**joined, "files": [*files, topic]}), "k3"
    ).status_code == 201  # fmt: skip
    # An id only the inventory knows.
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO inventory_item (package_id, package_revision, artifact_type, "
                "created_by_producer) VALUES (:p, '1.0', 'handoff', 'video_editorial')"
            ),
            {"p": "pelangi_id_short_std"},
        )
    known = _submit(api, client, _other("pelangi", "Pelangi", "RAYN"), "k4")
    assert (known.status_code, known.json()["error"]["code"]) == (409, "studio.identity_conflict")


DEEP = b'{"schema_version":1,"request":' + b'{"overrides":' * 3000 + b"1" + b"}" * 3001


def _with(**request: Any) -> dict[str, Any]:
    return {**EXAMPLE, "request": {**EXAMPLE["request"], **request}}


def _plus(path: str, body: str = "x", media_type: str = "text/markdown") -> dict[str, Any]:
    extra = {"path": path, "body": body, "media_type": media_type, "sha256": ""}
    return _rehash({**EXAMPLE, "files": [*copy.deepcopy(EXAMPLE["files"]), extra]})


REFUSED: dict[str, tuple[Callable[[], Any], str]] = {
    "not-json": (lambda: b"{", "schema.json_invalid"),
    "too-deep": (lambda: DEEP, "schema."),
    "nul": (lambda: _with(input_text="a\x00b"), "schema.text_invalid"),
    "surrogate": (
        lambda: json.dumps(_with(overrides={"note": "\ud800"})).encode(), "schema."),
    "unknown-field": (lambda: {**EXAMPLE, "publish": True}, "schema.extra_forbidden"),
    "sha": (
        lambda: {**EXAMPLE, "files": [{**EXAMPLE["files"][0], "sha256": "0" * 64}, *EXAMPLE["files"][1:]]},
        "studio.document_sha_mismatch"),
    "missing-document": (
        lambda: {**EXAMPLE, "files": [f for f in EXAMPLE["files"] if not f["path"].endswith("handoff.md")]},
        "studio.document_missing"),
    "traversal": (lambda: _plus("videos/../../etc/x.md"), "studio.path_not_accepted"),
    "asset": (lambda: _plus(f"{FOLDER}/assets/a.svg"), "studio.path_not_accepted"),
    "package": (lambda: _plus(f"{FOLDER}/package/decision.json"), "studio.path_not_accepted"),
    "frozen-bindings": (
        lambda: _plus(f"{FOLDER}/visual-bindings.json"), "studio.path_not_accepted"),
    "media-type": (
        lambda: _plus("concepts/a.md", media_type="text/html"), "studio.media_type_invalid"),
    "second-video": (lambda: _plus("videos/x_id_short_std/VIDEO.md"), "studio.document_repeated"),
    "mode": (lambda: _with(mode="assisted"), "studio.mode_not_allowed"),
    "preset": (lambda: _with(preset_key="none"), "studio.preset_not_found"),
    "format": (
        lambda: _with(preset_key="science-long", overrides={"target_duration_seconds": 600}),
        "studio.request_mismatch"),
    "duration": (
        lambda: _with(overrides={"target_duration_seconds": 600}), "studio.visual_conflict"),
    "style": (lambda: _with(overrides={"visual_style": "oil"}), "studio.visual_conflict"),
    "style-offline": (
        lambda: _with(overrides={"visual_style": "cartoon-2.5d"}), "studio.visual_conflict"),
    "request-language": (lambda: _with(language="en"), "studio.request_mismatch"),
    "revision": (
        lambda: _edited(f"{FOLDER}/VIDEO.md", "video_revision: 1", "video_revision: 2"),
        "studio.request_mismatch"),
    "brand": (
        lambda: _edited(f"{FOLDER}/handoff.md", "brand_id: science", "brand_id: other"),
        "studio.request_mismatch"),
    "size": (
        lambda: _edited(f"{FOLDER}/scenes.json", '"fps": 30', '"fps": 60'),
        "studio.request_mismatch"),
    "folder": (
        lambda: _edited(FAMILY, "family_slug: es-mengapung", "family_slug: es"),
        "studio.identity_invalid"),
    "title": (
        lambda: _edited(FAMILY, "title: Kenapa Es Mengapung di Air?", "title:"),
        "studio.title_missing"),
    "narration": (
        lambda: _edited(f"{FOLDER}/deliverable.md", "Massanya tetap sama", "Massanya sama"),
        "check.narration"),
    "drawing": (
        lambda: _edited(f"{FOLDER}/storyboard.json", '"radius": 0.6', '"radius": 0'),
        "check.scene"),
    "qa-note": (
        lambda: _edited(
            f"{FOLDER}/handoffs/reviews/{VIDEO}-r1.0.md", "**QA:** PASS", "**QA:** FAIL"),
        "check.gate."),
    "picture": (
        lambda: _edited(f"{FOLDER}/storyboard.json", '"projection": "layered"', '"projection": "x"'),
        "check.scene"),
}  # fmt: skip


@pytest.mark.parametrize("case", REFUSED)
def test_a_refused_package_stores_nothing(
    api: TestClient, engine: Engine, client: dict[str, str], case: str
) -> None:
    build, code = REFUSED[case]
    package = build()
    before = _snapshot(engine)
    refused = _submit(api, client, package)
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"] == "studio.submission_invalid"
    assert any(c.startswith(code) for c in _codes(refused)), refused.text
    assert "ve-editorial-" not in refused.text  # no server path leaks
    if not isinstance(package, bytes):
        report = _preflight(api, client, package)
        assert report["ok"] is False
        assert any(p["code"].startswith(code) for p in report["problems"])
    assert _snapshot(engine) == before


def test_uploaded_pictures_become_the_pictures_of_their_scenes(
    api: TestClient, engine: Engine, client: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    photo, drawn = _image(), _image("PNG", shade=30)
    sha, other = (hashlib.sha256(data).hexdigest() for data in (photo, drawn))
    package = _pictured(
        {
            "scene_id": "S1",
            "sha256": sha,
            "type": "photo",
            "credit": "Budi / Wikimedia Commons",
            "license": "CC BY-SA 4.0",
            "source_url": "https://commons.wikimedia.org/wiki/File:Es.jpg",
        },
        {"scene_id": "S5", "sha256": other, "type": "ai_image", "credit": "flux"},
        {"scene_id": "S5", "sha256": sha, "type": "photo", "credit": "Budi"},
    )
    early = _preflight(api, client, package)
    assert {(p["code"], p["field"]) for p in early["problems"]} == {
        ("studio.picture_missing", f"pictures.{n}.sha256") for n in range(3)
    }

    first = _upload(api, client, photo)
    assert first.status_code == 201, first.text
    assert first.json() == {
        "sha256": sha, "media_type": "image/jpeg", "width": 1080, "height": 1180,
        "size_bytes": len(photo),
    }  # fmt: skip
    assert _upload(api, client, photo).status_code == 200  # a lost answer is sent again
    assert _upload(api, client, drawn).status_code == 201

    before = _snapshot(engine)
    together = len(photo) + len(drawn)  # the photo shows in two scenes and counts once
    monkeypatch.setattr(external_pictures, "MAX_TOTAL_BYTES", together - 1)
    (heavy,) = _preflight(api, client, package)["problems"]
    assert (heavy["code"], heavy["field"]) == ("studio.pictures_too_large", "pictures")
    monkeypatch.setattr(external_pictures, "MAX_TOTAL_BYTES", together)
    report = _preflight(api, client, package)
    assert (report["ok"], report["problems"]) == (True, [])
    assert _snapshot(engine) == before
    made = _submit(api, client, package)
    assert made.status_code == 201, made.text
    assert _submit(api, client, package).json()["replayed"] is True

    with engine.connect() as conn:
        scenes = json.loads(
            conn.execute(
                text("SELECT body FROM studio_document WHERE path = :p"),
                {"p": f"{FOLDER}/scenes.json"},
            ).scalar_one()
        )
        assets = {
            row.path: row
            for row in conn.execute(
                text(
                    "SELECT a.path, a.scene_id, a.provenance, x.sha256 FROM studio_asset a "
                    "JOIN artifact x ON x.id = a.artifact_id"
                )
            )
        }
    jpeg, png = f"{FOLDER}/assets/photo-{sha[:16]}.jpg", f"{FOLDER}/assets/ai-{other[:16]}.png"
    assert {path: row.sha256 for path, row in assets.items()} == {jpeg: sha, png: other}
    assert assets[png].scene_id == "S5"
    assert assets[jpeg].provenance == {
        "source": "editorial_submission",
        "client": "scheduler",
        "type": "photo",
        "credit": "Budi / Wikimedia Commons",
        "license": "CC BY-SA 4.0",
        "source_url": "https://commons.wikimedia.org/wiki/File:Es.jpg",
    }
    assert [len(scene.get("assets", [])) for scene in scenes["scenes"]] == [1, 0, 0, 0, 2]
    assert [scene["visual"]["type"] for scene in scenes["scenes"]][:2] == ["photo", "drawing"]
    assert scenes["publish"]["description"].splitlines()[-2:] == [
        "Foto: Budi / Wikimedia Commons (CC BY-SA 4.0), "
        "https://commons.wikimedia.org/wiki/File:Es.jpg",
        "Foto: Budi",
    ]

    # The package task gets the bytes, and the builder accepts them as they were stored.
    claimed = api.post("/v1/studio/runner/claim", headers=_token(engine, "runner", "runner")).json()
    given = {f["path"]: f["sha256"] for f in claimed["materialize"]}
    assert (claimed["kind"], given[jpeg], given[png]) == ("package", sha, other)


PICTURE = {"scene_id": "S1", "type": "photo", "credit": "Budi"}


@pytest.mark.parametrize(
    ("change", "request_", "code"),
    [
        ({"scene_id": "S9"}, {}, "studio.picture_scene_unknown"),
        ({"credit": None}, {}, "studio.picture_source_missing"),
        ({}, {"overrides": {"visual_style": "cartoon-2.5d"}}, "studio.picture_style"),
    ],
)
def test_a_picture_that_cannot_be_shown_is_refused_before_it_is_stored(
    api: TestClient,
    engine: Engine,
    client: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    change: dict[str, Any],
    request_: dict[str, Any],
    code: str,
) -> None:
    monkeypatch.setattr("ve_api.studio.preflight.worker_available", lambda *_a, **_k: True)
    data = _image()
    assert _upload(api, client, data).status_code == 201
    picture = {**PICTURE, "sha256": hashlib.sha256(data).hexdigest(), **change}
    package = _pictured({key: value for key, value in picture.items() if value is not None})
    package["request"] = {**package["request"], **request_}
    refused = _submit(api, client, package)
    assert (refused.status_code, code in _codes(refused)) == (422, True), refused.text
    assert _count(engine, "SELECT count(*) FROM studio_request") == 0


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        _image("GIF"),
        _image("WEBP"),
        _image(size=(63, 200)),
        _image()[:-400],
        _image("PNG")[:-40],
    ],
    ids=["empty", "svg", "gif", "webp", "small", "cut-jpeg", "cut-png"],
)
def test_only_a_picture_that_opens_is_stored(
    api: TestClient, engine: Engine, client: dict[str, str], data: bytes
) -> None:
    refused = _upload(api, client, data)
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"] == "studio.picture_invalid"
    assert _count(engine, "SELECT count(*) FROM artifact") == 0


def test_a_scene_without_a_drawing_or_a_picture_is_refused(
    api: TestClient, engine: Engine, client: dict[str, str]
) -> None:
    package = _pictured({"scene_id": "S1"})
    del package["pictures"]
    refused = _submit(api, client, package)
    assert refused.status_code == 422, refused.text
    assert _count(engine, "SELECT count(*) FROM studio_request") == 0


def test_full_3d_keeps_its_models_as_requirements(
    api: TestClient, engine: Engine, client: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same envelope carries a Full 3D package: the models are asked for, never sent."""
    package = _with(overrides={"visual_style": "full-3d"})
    needs = {
        "schema_version": 1,
        "requirements": [
            {
                "requirement_key": "berg",
                "concept": "Iceberg",
                "category": "environment",
                "scene_ids": ["S4"],
                "features": ["iceberg"],
                "preferred_formats": ["glb"],
            }
        ],
    }
    package = {**package, "files": copy.deepcopy(package["files"])}
    pose = {"pos": [0, 1, 10], "target": [0, 1, 0], "fov": 40}
    for entry in package["files"]:
        if entry["path"].endswith("storyboard.json"):
            story = json.loads(entry["body"])
            for scene in story:
                scene["compose"] = {
                    "projection": "perspective",
                    "background": "#dff1fb",
                    "objects": [
                        {"id": "berg", "kind": "sphere", "position": [0, 1, 0], "radius": 1,
                         "color": "#e4f6ff"}
                    ],
                    "motions": [],
                    "camera": {"move": "static", "from": pose, "to": pose},
                }  # fmt: skip
            entry["body"] = json.dumps(story)
    path = f"{FOLDER}/visual-requirements.json"
    package["files"].append(
        {"path": path, "body": json.dumps(needs), "media_type": "application/json", "sha256": ""}
    )
    _rehash(package)
    offline = _preflight(api, client, package)
    assert [p["code"] for p in offline["problems"]] == ["studio.visual_conflict"]
    monkeypatch.setattr(
        "ve_api.studio.preflight.worker_available",
        lambda _conn, _lease, capability, *_a, **_k: capability == "media.render.3d",
    )
    report = _preflight(api, client, package)
    assert report["ok"], report["problems"]
    assert report["plan"]["style"] == "full-3d"
    assert _submit(api, client, package).status_code == 201
    with engine.connect() as conn:
        asked = conn.execute(
            text("SELECT requirement_key, video_revision FROM visual_requirement")
        ).all()
    assert [tuple(row) for row in asked] == [("berg", 1)]
    broken = {**needs, "requirements": [{**needs["requirements"][0], "category": "Rock!"}]}
    package["files"][-1]["body"] = json.dumps(broken)
    assert any(p["path"] == path for p in _preflight(api, client, _rehash(package))["problems"])


def test_a_late_failure_rolls_everything_back(
    api: TestClient, engine: Engine, client: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _snapshot(engine)

    def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("after every write")

    with monkeypatch.context() as patched:
        patched.setattr(external.queue, "complete", broken)
        assert _submit(api, client, EXAMPLE).status_code == 500
    assert _snapshot(engine) == before
    assert _submit(api, client, EXAMPLE).status_code == 201  # the key is still free


def test_the_size_limit_is_the_owners_setting(
    api: TestClient, engine: Engine, client: dict[str, str]
) -> None:
    def limit() -> int:
        found = api.get(f"{URL}/capabilities", headers=client).json()
        return int(found["limits"]["max_request_bytes"])

    assert limit() == 1536 * 1024
    owner = audit.Actor("user", "owner-sub")
    with engine.begin() as conn:
        app_settings.put(conn, app_settings.SUBMISSION_LIMIT_KEY, "256", actor=owner)
    assert limit() == 256 * 1024
    big = _submit(api, client, b" " * (256 * 1024 + 1))
    assert big.status_code == 413
    assert big.json()["error"]["code"] == "studio.submission_too_large"
    # A picture has the renderer's limit, whatever the owner set for a package.
    noise = Image.frombytes("RGB", (1200, 1200), os.urandom(3 * 1200 * 1200))
    out = io.BytesIO()
    noise.save(out, format="PNG")
    assert 4 * 1024**2 < len(out.getvalue()) < 8 * 1024**2
    assert _upload(api, client, out.getvalue()).status_code == 201
    most = api.get(f"{URL}/capabilities", headers=client).json()["limits"]["max_picture_bytes"]
    assert most == 8 * 1024**2 == bundle.MAX_FILE_BYTES
    big = _upload(api, client, b" " * (most + 1))
    assert big.status_code == 413
    assert big.json()["error"]["code"] == "studio.submission_too_large"
    with engine.begin() as conn, pytest.raises(Exception, match="listed size"):
        app_settings.put(conn, app_settings.SUBMISSION_LIMIT_KEY, "4096", actor=owner)
    with engine.begin() as conn:
        app_settings.put(conn, app_settings.SUBMISSION_LIMIT_KEY, None, actor=owner)
    assert limit() == 1536 * 1024


def test_capabilities_name_what_a_client_may_send(api: TestClient, client: dict[str, str]) -> None:
    answer = api.get(f"{URL}/capabilities", headers=client)
    assert answer.status_code == 200, answer.text
    found = answer.json()
    bounds = {p["preset_key"]: (p["min_seconds"], p["max_seconds"]) for p in found["presets"]}
    assert bounds["science-short"] == (15, 180)
    assert bounds["science-long"][0] == 60 and bounds["science-long"][1] >= 600
    assert found["presets"][0]["visual_styles"] == ["auto"]  # no animation worker is online
    required = {d["path"] for d in found["documents"] if d["required"]}
    assert "videos/<video_id>/VIDEO.md" in required and len(required) == 8
    assert {"editorial-submission@1", "visual-requirements@1", "scenes.v1"} <= set(found["schemas"])
    assert found["limits"]["max_pictures"] == 40
    assert found["limits"]["picture_media_types"] == ["image/jpeg", "image/png"]
    assert not re.search(r"token_sha256|postgres|/opt/|api_key", answer.text)


def test_the_reference_client_packs_the_example(tmp_path: Path) -> None:
    for entry in EXAMPLE["files"]:
        path = tmp_path / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(entry["body"], encoding="utf-8")
    script = runpy.run_path(str(ROOT / "examples/editorial-submission/submit.py"))
    assert script["pack"](tmp_path, EXAMPLE["request"], EXAMPLE["source"]) == EXAMPLE

    (tmp_path / "s1.jpg").write_bytes(_image())
    listed = {**PICTURE, "file": "s1.jpg"}
    (tmp_path / "pictures.json").write_text(json.dumps([listed]), encoding="utf-8")
    sha = hashlib.sha256(_image()).hexdigest()
    packed = script["pack"](tmp_path, EXAMPLE["request"], EXAMPLE["source"])
    assert packed == {**EXAMPLE, "pictures": [{**PICTURE, "sha256": sha}]}


def test_a_token_opens_only_the_editorial_routes(
    api: TestClient, engine: Engine, client: dict[str, str]
) -> None:
    made = _submit(api, client, EXAMPLE).json()["submission_id"]
    other = _token(engine, "other", "editorial_submit")
    assert api.get(f"{URL}/submissions/{made}", headers=client).status_code == 200
    assert api.get(f"{URL}/submissions/{made}", headers=other).status_code == 404
    for method, path in (
        ("POST", "/v1/studio/requests"),
        ("GET", f"/v1/studio/requests/{made}"),
        ("POST", "/v1/studio/runner/claim"),
        ("GET", "/v1/owner/studio/submissions"),
        ("POST", "/v1/owner/studio/editorial-clients"),
        ("POST", "/v1/intake"),
        ("PUT", "/v1/inventory/items/x"),
    ):
        denied = api.request(method, path, headers=client, json={})
        assert denied.status_code in (401, 403, 404, 405), (path, denied.status_code)
    assert api.post("/v1/studio/requests", headers=client, json={}).status_code == 403
    assert api.post("/v1/studio/runner/claim", headers=client, json={}).status_code == 403
    for scope in ("runner", "request"):
        assert _submit(api, _token(engine, f"a-{scope}", scope), EXAMPLE).status_code == 403
    assert _submit(api, {}, EXAMPLE).status_code == 401


def test_the_owner_makes_and_revokes_clients_and_sees_what_they_sent(
    api: TestClient, engine: Engine
) -> None:
    clients = "/v1/owner/studio/editorial-clients"
    assert api.get(clients).status_code == 401
    _register_owner_session(engine, "owner-token", "owner-csrf")
    api.cookies.set("ve_owner_session", "owner-token", domain="lan.internal", path="/")
    api.cookies.set("ve_owner_csrf", "owner-csrf", domain="lan.internal", path="/")
    write = {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}
    with engine.begin() as conn:
        enroll(conn, "studio-runner", "runner")
    taken = api.post(clients, json={"name": "studio-runner"}, headers=write)
    assert (taken.status_code, taken.json()["error"]["code"]) == (409, "studio.client_exists")
    made = api.post(clients, json={"name": "codex"}, headers=write)
    assert made.status_code == 201 and made.headers["cache-control"] == "no-store"
    token = made.json()["token"]
    assert api.post(clients, json={"name": "codex"}, headers=write).status_code == 409
    sender = {"Authorization": f"Bearer {token}"}
    sent = _submit(api, sender, EXAMPLE)
    assert sent.status_code == 201
    listed = api.get(clients)
    assert token not in listed.text
    assert [(c["name"], c["active"], c["submissions"]) for c in listed.json()] == [
        ("codex", True, 1)
    ]
    [seen] = api.get("/v1/owner/studio/submissions").json()
    assert (seen["client"], seen["video_id"]) == ("codex", VIDEO)
    assert seen["source"] == {"agent": "example-client"}
    # A stopped package names its reason and who acts next.
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE studio_task SET status = 'hold', hold_reason = 'package.build_failed' "
                "WHERE kind = 'package'"
            )
        )
    held = api.get(f"{URL}/submissions/{seen['submission_id']}", headers=sender).json()
    assert (held["status"], held["reason_code"]) == ("blocked", "package.build_failed")
    assert held["next_step"]["code"] == "owner_recover"

    assert api.delete(f"{clients}/studio-runner", headers=write).status_code == 404
    assert api.delete(f"{clients}/codex", headers=write).status_code == 204
    assert _submit(api, sender, EXAMPLE).status_code == 401
    assert api.get(clients).json()[0]["active"] is False
    with engine.connect() as conn:
        trail = conn.execute(
            text(
                "SELECT action, actor_id, after::text AS after FROM audit_event "
                "WHERE entity_type = 'studio_credential' AND entity_id = 'codex' ORDER BY id"
            )
        ).all()
    assert [t.action for t in trail] == ["studio.credential_enrolled", "studio.credential_revoked"]
    assert {t.actor_id for t in trail} == {"owner-sub"}
    assert token not in "".join(t.after for t in trail)
    # The old name gets a new token, and the Videos it sent stay its own.
    renewed = api.post(clients, json={"name": "codex"}, headers=write).json()["token"]
    again = _submit(api, {"Authorization": f"Bearer {renewed}"}, EXAMPLE)
    assert (again.status_code, again.json()["replayed"]) == (200, True)
