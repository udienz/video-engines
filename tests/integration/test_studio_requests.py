"""Studio requests: idempotency, tokens, mode rule, and the immutable record."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from test_owner_api import _register_owner_session, _settings

from ve_api.app import create_app
from ve_api.studio.animation import template_capability
from ve_api.studio.credentials import enroll, revoke
from ve_api.studio.materialize import build_manifest
from ve_api.studio.presets import sync_presets
from ve_artifacts import FilesystemStore
from ve_orchestrator import app_settings
from ve_orchestrator.artifacts import StorageSettings

pytestmark = pytest.mark.integration

ORIGIN = "https://lan.internal:8443"
PRESET = {
    "preset_key": "science-short",
    "title": "Science Short",
    "brand_id": "sains",
    "format": "short",
    "defaults": {
        "gate_policy": "assisted",
        "fps": 30,
        "width": 1080,
        "height": 1920,
        "target_seconds": 120,
        "language": "id",
    },
}
BODY = {"input_type": "brief", "input_text": "Kenapa langit biru?", "preset_key": "science-short"}


def _write_presets(directory: Path, *presets: dict[str, Any]) -> None:
    directory.mkdir(exist_ok=True)
    for old in directory.glob("*.json"):
        old.unlink()
    for preset in presets:
        (directory / f"{preset['preset_key']}.json").write_text(json.dumps(preset))


@pytest.fixture
def api(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[TestClient]:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    app = create_app(_settings(fresh_database_url), StorageSettings(dir=store.root))
    with engine.begin() as conn:
        _write_presets(tmp_path / "presets", PRESET)
        sync_presets(conn, tmp_path / "presets", "a" * 40)
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        yield client


def _token(engine: Engine, name: str, scope: str) -> dict[str, str]:
    with engine.begin() as conn:
        return {"Authorization": f"Bearer {enroll(conn, name, scope)}"}


def _post(api: TestClient, headers: dict[str, str], key: str, body: dict[str, Any] = BODY) -> Any:
    return api.post("/v1/studio/requests", json=body, headers={**headers, "Idempotency-Key": key})


def _count(engine: Engine, sql: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(sql)).scalar_one())


def test_replay_and_conflict(api: TestClient, engine: Engine) -> None:
    agent = _token(engine, "agent", "request")
    preview = api.post(
        "/v1/studio/preflight",
        headers=agent,
        json={**BODY, "input_text": "https://github.com/mromidev/claude-animated-shorts"},
    )
    assert preview.json()["skill"] == "cartoon-3d-short"
    assert preview.json()["blockers"]
    for brief in (
        "/claude-animated-shorts Jaka Linglung",
        "/cartoon-3d-short Timun Mas",
        "Kartun 3D Timun Mas",
        "Format 16:9",
        "/carton-3d-short",
        "Full 3D",
        "Kartun 2D",
        "1920x1080",
    ):
        blocked = _post(api, agent, "k1", {**BODY, "input_text": brief})
        assert blocked.status_code == 422
        assert blocked.json()["error"]["code"] == "studio.visual_conflict"
    assert _count(engine, "SELECT count(*) FROM studio_task") == 0
    for overrides in ({"visual_style": "full-3d"}, {"editorial_direction": "Kartun 3D"}):
        assert _post(api, agent, "k1", {**BODY, "overrides": overrides}).status_code == 422
    first = _post(api, agent, "k1")
    assert first.status_code == 201 and first.json()["replayed"] is False
    again = _post(api, agent, "k1")
    assert again.status_code == 200 and again.json()["request_id"] == first.json()["request_id"]
    assert again.json()["replayed"] is True
    assert (
        _count(
            engine, "SELECT count(*) FROM studio_task WHERE kind = 'develop' AND status = 'queued'"
        )
        == 1
    )
    other = _post(api, agent, "k1", {**BODY, "input_text": "Lain"})
    assert (
        other.status_code == 409 and other.json()["error"]["code"] == "studio.idempotency_conflict"
    )
    assert _post(api, agent, "bad key!").status_code == 422
    assert (
        _count(engine, "SELECT count(*) FROM audit_event WHERE action = 'studio.request.created'")
        == 1
    )


def test_agent_reads_only_its_own_request(api: TestClient, engine: Engine) -> None:
    mine = _token(engine, "agent", "request")
    other = _token(engine, "other", "request")
    made = _post(api, mine, "k").json()["request_id"]
    assert api.get(f"/v1/studio/requests/{made}", headers=mine).status_code == 200
    assert api.get(f"/v1/studio/requests/{made}", headers=other).status_code == 404


def test_full_3d_request_requires_a_live_3d_worker(
    api: TestClient, engine: Engine, monkeypatch
) -> None:
    agent = _token(engine, "agent", "request")
    available = {("media.render.3d", None)}
    monkeypatch.setattr(
        "ve_api.studio.preflight.worker_available",
        lambda _conn, _lease, capability, template=None, **kwargs: (
            (capability, template) in available
        ),
    )
    animation = {
        **BODY,
        "input_text": "Buat kartun 2D tentang warna langit.",
        "overrides": {"visual_style": "cartoon-2d"},
    }
    blocked = api.post("/v1/studio/preflight", json=animation, headers=agent).json()
    assert blocked["style"] == "cartoon-2d" and any(
        "worker animasi" in b for b in blocked["blockers"]
    )
    available.add((template_capability("scene-deck@1"), None))
    api.app.state.settings = api.app.state.settings.model_copy(
        update={"studio_animation_2d_enabled": False}
    )
    blocked = api.post("/v1/studio/preflight", json=animation, headers=agent).json()
    assert blocked["blockers"]
    assert _post(api, agent, "2d-closed", animation).status_code == 422
    api.app.state.settings = api.app.state.settings.model_copy(
        update={"studio_animation_2d_enabled": True}
    )
    ready = api.post("/v1/studio/preflight", json=animation, headers=agent).json()
    assert ready["style"] == "cartoon-2d" and ready["blockers"] == []
    conflict = _post(api, agent, "style-conflict", {**animation, "input_text": "Full 3D"})
    assert (
        conflict.status_code == 422 and "full-3d" in conflict.text and "2.5D" not in conflict.text
    )
    two_point_five_d = {
        **animation,
        "overrides": {"visual_style": "cartoon-2.5d"},
    }
    unavailable = api.post("/v1/studio/preflight", json=two_point_five_d, headers=agent).json()
    assert any("2.5D" in blocker for blocker in unavailable["blockers"])
    body = {
        **BODY,
        "input_text": "Jelaskan bagaimana daun tersusun pada bunga matahari.",
        "overrides": {"visual_style": "full-3d"},
    }
    plan = api.post("/v1/studio/preflight", json=body, headers=agent)
    assert plan.status_code == 200
    assert plan.json()["style"] == "full-3d" and plan.json()["blockers"] == []
    created = _post(api, agent, "3d-live", body)
    assert created.status_code == 201


def test_tokens(api: TestClient, engine: Engine) -> None:
    agent = _token(engine, "agent", "request")
    runner = _token(engine, "runner", "runner")
    assert _post(api, runner, "k").status_code == 403
    assert _post(api, {}, "k").status_code == 401
    with engine.begin() as conn:
        revoke(conn, "agent")
    assert _post(api, agent, "k").status_code == 401


def test_agent_is_automatic_only(api: TestClient, engine: Engine) -> None:
    agent = _token(engine, "agent", "request")
    denied = _post(api, agent, "a", {**BODY, "mode": "assisted"})
    assert denied.status_code == 422 and denied.json()["error"]["code"] == "studio.mode_not_allowed"
    assert _post(api, agent, "b").status_code == 201
    with engine.connect() as conn:
        assert conn.execute(text("SELECT mode FROM studio_request")).scalar_one() == "automatic"


def test_owner_gets_preset_mode_and_lists_presets(
    api: TestClient, engine: Engine, monkeypatch
) -> None:
    _register_owner_session(engine, "owner-token", "owner-csrf")
    api.cookies.set("ve_owner_session", "owner-token", domain="lan.internal", path="/")
    api.cookies.set("ve_owner_csrf", "owner-csrf", domain="lan.internal", path="/")
    headers = {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf", "Idempotency-Key": "o1"}
    presets = api.get("/v1/owner/studio/presets").json()
    assert [p["preset_key"] for p in presets] == ["science-short"]
    assert (presets[0]["min_seconds"], presets[0]["max_seconds"]) == (15, 180)
    assert presets[0]["visual_styles"]["cartoon-2d"] == "Kartun 2D (belum tersedia)"
    plan = api.post(
        "/v1/owner/studio/preflight",
        json={**BODY, "input_text": "Kartun 3D berdurasi 60 detik"},
        headers=headers,
    )
    assert plan.json()["style"] == "cartoon-2.5d"
    assert len(plan.json()["blockers"]) == 1 and plan.json()["seconds"] == 60
    # The blockers follow the account's language; a new account reads English.
    assert "The 2.5D animation worker is offline" in " ".join(plan.json()["blockers"])
    api.put("/v1/owner/preferences", json={"locale": "id"}, headers=headers)
    indonesian = api.post(
        "/v1/owner/studio/preflight",
        json={**BODY, "input_text": "Kartun 3D berdurasi 60 detik"},
        headers=headers,
    )
    assert "Worker animasi 2.5D belum online" in " ".join(indonesian.json()["blockers"])
    monkeypatch.setattr(
        "ve_api.studio.preflight.worker_available",
        lambda _conn, _lease, capability, template=None, **kwargs: (
            capability == template_capability("scene-deck@1")
            and template is None
            and kwargs.get("online_only") is True
        ),
    )
    api.app.state.settings = api.app.state.settings.model_copy(
        update={"studio_animation_2d_enabled": False}
    )
    assert (
        api.get("/v1/owner/studio/presets")
        .json()[0]["visual_styles"]["cartoon-2d"]
        .endswith("(belum tersedia)")
    )
    api.app.state.settings = api.app.state.settings.model_copy(
        update={"studio_animation_2d_enabled": True}
    )
    live = api.get("/v1/owner/studio/presets").json()[0]["visual_styles"]
    assert live["cartoon-2d"] == "Kartun 2D (tersedia)"
    assert live["cartoon-2.5d"] == "Kartun 2.5D (belum tersedia)"
    assert live["full-3d"] == "Full 3D (belum tersedia)"
    assert _count(engine, "SELECT count(*) FROM studio_request") == 0
    for kind, content in (
        ("brief", "Gerak horizontal tanpa kartun 3D"),
        ("raw_script", "Kartun 3D durasi 60 detik"),
    ):
        safe = api.post(
            "/v1/owner/studio/preflight",
            json={**BODY, "input_type": kind, "input_text": content},
            headers=headers,
        )
        assert safe.json()["blockers"] == []
    # A length named without the word "duration" is taken; a span inside a scene is not.
    for text_, seconds in (
        ("Jelaskan gerhana dalam 55 detik", 55),
        ("Explain tides in 2 minutes", 120),
        ("Dalam 5 detik bola jatuh, jelaskan gravitasi", None),
        ("Kenapa langit biru dan senja merah? Jelaskan hamburan cahaya dalam 45 detik.", 45),
        ("Ceritakan legenda Malin Kundang dalam 50 detik, tanpa pesan moral yang panjang.", 50),
        (
            "Cara mudah membuktikan bumi bulat dengan bayangan tongkat di dua kota, langkah demi langkah, 55 detik.",
            55,
        ),
        ("Bola jatuh, 5 detik kemudian memantul, jelaskan gravitasi", None),
    ):
        plan = api.post(
            "/v1/owner/studio/preflight", json={**BODY, "input_text": text_}, headers=headers
        ).json()
        assert seconds is None or plan["seconds"] == seconds, (text_, plan["seconds"])
        assert seconds is not None or plan["seconds"] == PRESET["defaults"]["target_seconds"]
    corrected = {
        **BODY,
        "input_text": "Legenda berdurasi 60 detik",
        "overrides": {"target_duration_seconds": 60, "content_category": "Legenda"},
    }
    made = api.post("/v1/owner/studio/requests", json=corrected, headers=headers)
    assert made.status_code == 201
    read = api.get(f"/v1/owner/studio/requests/{made.json()['request_id']}")
    assert read.status_code == 200 and read.json()["status"] == "accepted"
    with engine.connect() as conn:
        task_id = conn.execute(text("SELECT task_id FROM studio_task")).scalar_one()
        files = build_manifest(conn, task_id)
        task = json.loads(next(f.body for f in files if f.path == ".studio/task.json" and f.body))
        assert task["brand_id"] == PRESET["brand_id"]
        assert task["input"]["local_visuals"] == []
        assert task["input"]["visual_plan"]["seconds"] == 60
        assert task["limit_seconds"] == 600  # what the render accepts, not what was asked
        assert task["model_triangles"] == 50_000
        assert task["spin_rpm"] == 5.6
        assert task["input"]["input_type"] == "brief"
        assert task["overrides"]["content_category"] == "Legenda"
        assert task["production_skill"] is None
        assert task["facts"] == "given"  # a person wrote it and answers for it
        assert conn.execute(text("SELECT mode FROM studio_request")).scalar_one() == "assisted"
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO app_setting (key, value, updated_by) VALUES (:k, '250000', 'test')"),
            {"k": "visual.model3d.max_render_triangles"},
        )
    with engine.connect() as conn:
        files = build_manifest(conn, task_id)
        task = json.loads(next(f.body for f in files if f.path == ".studio/task.json" and f.body))
        assert task["model_triangles"] == 250_000
    unknown = api.post(
        "/v1/owner/studio/requests",
        json={**BODY, "preset_key": "nope"},
        headers={**headers, "Idempotency-Key": "o2"},
    )
    assert (
        unknown.status_code == 404 and unknown.json()["error"]["code"] == "studio.preset_not_found"
    )


def test_the_form_opens_on_a_short_preset_then_on_the_last_one_used(
    api: TestClient, engine: Engine, tmp_path: Path
) -> None:
    """New: the first preset by name is the ten-minute one, the slowest and dearest first Video."""
    long = {**PRESET, "preset_key": "science-long", "title": "Science Long", "format": "long"}
    long["defaults"] = {**PRESET["defaults"], "width": 1920, "height": 1080, "target_seconds": 600}
    with engine.begin() as conn:
        _write_presets(tmp_path / "presets", PRESET, long)
        sync_presets(conn, tmp_path / "presets", "a" * 40)
        conn.execute(
            text("INSERT INTO app_setting (key, value, updated_by) VALUES (:k, '10', 'test')"),
            {"k": app_settings.LONG_LIMIT_KEY},
        )
    _register_owner_session(engine, "owner-token", "owner-csrf")
    api.cookies.set("ve_owner_session", "owner-token", domain="lan.internal", path="/")
    api.cookies.set("ve_owner_csrf", "owner-csrf", domain="lan.internal", path="/")

    def presets() -> dict[str, Any]:
        return {p["preset_key"]: p for p in api.get("/v1/owner/studio/presets").json()}

    found = presets()
    assert found["science-short"]["preselected"] and not found["science-long"]["preselected"]
    # The owner's limit, not a number the form keeps.
    assert (found["science-long"]["min_seconds"], found["science-long"]["max_seconds"]) == (60, 600)
    # Another sender's request does not change what this owner's form opens on.
    agent = _token(engine, "agent", "request")
    assert _post(api, agent, "a", {**BODY, "preset_key": "science-long"}).status_code == 201
    assert presets()["science-short"]["preselected"]
    made = api.post(
        "/v1/owner/studio/requests",
        json={**BODY, "preset_key": "science-long"},
        headers={"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf", "Idempotency-Key": "o1"},
    )
    assert made.status_code == 201, made.text
    found = presets()
    assert found["science-long"]["preselected"] and not found["science-short"]["preselected"]


@pytest.mark.parametrize(
    ("brief", "chosen", "seconds", "language", "note"),
    [
        ("Durasi 60 detik", {}, 60, "id", "60 detik"),
        ("Durasi 600 detik", {}, 180, "id", "180 detik"),  # the nearest this format allows
        ("Buat dalam bahasa Inggris", {}, 120, "en", "ide Anda: Inggris"),
        ("Durasi 60 detik", {"overrides": {"target_duration_seconds": 90}}, 90, "id", "90 detik"),
        ("Buat dalam bahasa Inggris", {"language": "id"}, 120, "id", "bahasa Indonesia"),
        # Two different numbers are not one answer, so neither is taken.
        ("Durasi 60 detik, lalu durasi 90 detik", {}, 120, "id", "120 detik"),
        ("Durasi 2 menit", {}, 120, "id", None),
    ],
)
def test_a_brief_fills_what_the_form_left_empty(
    api: TestClient,
    engine: Engine,
    brief: str,
    chosen: dict[str, Any],
    seconds: int,
    language: str,
    note: str | None,
) -> None:
    """New: a difference between the brief and the form used to stop the Video."""
    agent = _token(engine, "agent", "request")
    body = {**BODY, "input_text": brief, **chosen}
    plan = api.post("/v1/studio/preflight", headers=agent, json=body).json()
    assert plan["blockers"] == []
    assert (plan["seconds"], plan["language"]) == (seconds, language)
    assert [note in line for line in plan["notes"]] == ([True] if note else [])
    made = _post(api, agent, "k", body)
    assert made.status_code == 201 and made.json()["notes"] == plan["notes"]
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT language, overrides, input FROM studio_request JOIN studio_task USING "
                "(request_id)"
            )
        ).one()
    assert row.language == language and row.input["visual_plan"]["seconds"] == seconds
    # The session reads the length from the overrides, so a length of the brief is written there.
    assert row.overrides.get("target_duration_seconds", 120) == seconds


def test_original_input_and_documents_cannot_change(api: TestClient, engine: Engine) -> None:
    agent = _token(engine, "agent", "request")
    _post(api, agent, "k")
    with pytest.raises(DBAPIError, match="studio_request_immutable"), engine.begin() as conn:
        conn.execute(text("UPDATE studio_request SET input_text = 'changed'"))
    with engine.begin() as conn:  # the link to the video is allowed to be set later
        conn.execute(text("UPDATE studio_request SET status = 'accepted'"))
        conn.execute(
            text(
                "INSERT INTO studio_document (scope_type, scope_id, path, version, kind, "
                "media_type, body, body_sha256, created_by) VALUES ('video', 'v', 'p.md', 1, "
                "'other', 'text/markdown', 'x', :h, 'test')"
            ),
            {"h": "0" * 64},
        )
    for sql in ("UPDATE studio_document SET body = 'y'", "DELETE FROM studio_document"):
        with pytest.raises(DBAPIError, match="studio_document_append_only"), engine.begin() as conn:
            conn.execute(text(sql))


def test_preset_sync_is_idempotent(engine: Engine, tmp_path: Path) -> None:
    directory = tmp_path / "presets"
    _write_presets(directory, PRESET)
    with engine.begin() as conn:
        assert sync_presets(conn, directory, "a" * 40)["added"] == ["science-short"]
        assert sync_presets(conn, directory, "b" * 40) == {
            "added": [],
            "changed": [],
            "deactivated": [],
        }
    _write_presets(directory, {**PRESET, "preset_key": "other-short"})
    with engine.begin() as conn:
        result = sync_presets(conn, directory, "c" * 40)
        assert result["added"] == ["other-short"] and result["deactivated"] == ["science-short"]


def _pinned_skill(root: Path, name: str, front: str, body: str = "Steps.") -> tuple[Path, Path]:
    content = root / "skills"
    directory = content / name
    directory.mkdir(parents=True, exist_ok=True)
    raw = f"---\n{front}\n---\n# Body\n\n{body}\n"
    (directory / "SKILL.md").write_text(raw)
    provenance = root / "provenance.json"
    single = json.loads(provenance.read_text()) if provenance.exists() else {"files": {}}
    single["files"][f"content/.claude/skills/{name}/SKILL.md"] = hashlib.sha256(
        raw.encode()
    ).hexdigest()
    provenance.write_text(json.dumps(single))
    return content, provenance


def test_preflight_uses_the_installed_verified_production_skill(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> None:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    content, provenance = _pinned_skill(
        tmp_path,
        "video-write",
        "name: video-write\ndescription: writes the script\nuser-invocable: true",
    )
    _pinned_skill(
        tmp_path,
        "ve-explainer",
        "name: ve-explainer\ndescription: explains a subject\nuser-invocable: true",
    )
    _pinned_skill(
        tmp_path,
        "flat-only",
        "name: flat-only\ndescription: flat pictures\nuser-invocable: true\nstyles: [cartoon-2d]",
    )
    settings = _settings(fresh_database_url).model_copy(
        update={"studio_skills_dir": content, "studio_skills_provenance": provenance}
    )
    app = create_app(settings, StorageSettings(dir=store.root))
    with engine.begin() as conn:
        _write_presets(tmp_path / "presets", PRESET, {**PRESET, "preset_key": "storytelling-short"})
        sync_presets(conn, tmp_path / "presets", "a" * 40)
    agent = _token(engine, "agent", "request")
    digest = hashlib.sha256((content / "video-write" / "SKILL.md").read_bytes()).hexdigest()
    default_digest = hashlib.sha256(
        (content / "ve-explainer" / "SKILL.md").read_bytes()
    ).hexdigest()
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        automatic = client.post("/v1/studio/preflight", headers=agent, json=BODY)
        assert automatic.status_code == 200, automatic.text
        assert automatic.json()["skill"] == "ve-explainer"
        assert automatic.json()["skill_digest"] == default_digest
        assert automatic.json()["blockers"] == []

        # A story and a finished script follow the short skill; a choice still wins.
        for extra in ({"preset_key": "storytelling-short"}, {"input_type": "raw_script"}):
            story = client.post("/v1/studio/preflight", headers=agent, json={**BODY, **extra})
            assert story.json()["skill"] == "video-write", story.text
        owner_choice = client.post(
            "/v1/studio/preflight",
            headers=agent,
            json={
                **BODY,
                "preset_key": "storytelling-short",
                "overrides": {"production_skill": "ve-explainer"},
            },
        )
        assert owner_choice.json()["skill"] == "ve-explainer"

        chosen = client.post(
            "/v1/studio/preflight",
            headers=agent,
            json={**BODY, "overrides": {"production_skill": "video-write"}},
        )
        assert chosen.status_code == 200, chosen.text
        assert chosen.json()["skill"] == "video-write"
        assert chosen.json()["skill_digest"] == digest
        assert chosen.json()["blockers"] == []

        unknown = client.post(
            "/v1/studio/preflight",
            headers=agent,
            json={**BODY, "overrides": {"production_skill": "video-nope"}},
        )
        assert any("video-nope" in message for message in unknown.json()["blockers"])

        clash = client.post(
            "/v1/studio/preflight",
            headers=agent,
            json={
                **BODY,
                "overrides": {"production_skill": "flat-only", "visual_style": "cartoon-2.5d"},
            },
        )
        assert any("tidak cocok dengan gaya visual" in m for m in clash.json()["blockers"])

        created = _post(
            client, agent, "skill-1", {**BODY, "overrides": {"production_skill": "video-write"}}
        )
        assert created.status_code == 201, created.text
        default_made = _post(client, agent, "skill-default", BODY)
        assert default_made.status_code == 201, default_made.text
        rejected = _post(
            client, agent, "skill-2", {**BODY, "overrides": {"production_skill": "video-nope"}}
        )
        assert rejected.status_code == 422
        assert rejected.json()["error"]["code"] == "studio.visual_conflict"

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT task_id, input->'visual_plan' AS plan FROM studio_task "
                "WHERE kind = 'develop'"
            )
        ).all()
        assert len(rows) == 2
        plans = {row.plan["skill"]: row.plan for row in rows}
        assert plans["video-write"]["skill_digest"] == digest
        assert plans["ve-explainer"]["skill_digest"] == default_digest
        for skill_name, expected in (("video-write", digest), ("ve-explainer", default_digest)):
            row = next(row for row in rows if row.plan["skill"] == skill_name)
            files = build_manifest(conn, row.task_id)
            task = json.loads(
                next(f.body for f in files if f.path == ".studio/task.json" and f.body)
            )
            assert task["input"]["visual_plan"]["skill_digest"] == expected
            assert task["production_skill"] is None
            assert task["facts"] == "check"  # an agent wrote this brief


def test_an_unsupported_language_is_refused_before_the_claim(
    api: TestClient, engine: Engine
) -> None:
    """New: the voice engine decides which languages exist, so a bad one fails at the door."""
    agent = _token(engine, "agent", "request")
    checked = api.post("/v1/studio/preflight", headers=agent, json={**BODY, "language": "ms-MY"})
    assert checked.status_code == 200
    assert any("ms-MY" in message for message in checked.json()["blockers"])
    refused = _post(api, agent, "lang-1", {**BODY, "language": "ms-MY"})
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.visual_conflict"
    assert "ms-MY" in refused.json()["error"]["message"]
    ok = _post(api, agent, "lang-2", {**BODY, "language": "ja"})
    assert ok.status_code == 201, ok.text


def test_a_duration_outside_the_format_is_refused_before_the_claim(
    api: TestClient, engine: Engine
) -> None:
    """New: the form and the preflight share the format's bounds (CREATE-03)."""
    agent = _token(engine, "agent", "request")
    body = {**BODY, "overrides": {"target_duration_seconds": 600}}
    checked = api.post("/v1/studio/preflight", headers=agent, json=body)
    assert checked.status_code == 200
    assert any("15 sampai 180" in message for message in checked.json()["blockers"])
    refused = _post(api, agent, "dur-1", body)
    assert refused.status_code == 422
    assert "15 sampai 180" in refused.json()["error"]["message"]
    ok = _post(api, agent, "dur-2", {**BODY, "overrides": {"target_duration_seconds": 90}})
    assert ok.status_code == 201, ok.text
