# ruff: noqa: F811  (the imported fixtures are used by name)
"""Editorial profiles: the owner's reusable settings for Create Video and schedules.

The four fixtures are created here with the API, never seeded from Git. They are the shapes the
acceptance run uses: Science Shorts (90 s, portrait, 2.5D, id), Science Documentary (600 s,
landscape, automatic), Nusantara Storytelling (180 s, portrait, 2D, id), and Applied Physics
(120 s, portrait, full 3D, en).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from execsupport import ready_destination, ready_instagram
from sqlalchemy import Engine, text
from test_studio_handoff import BODY, ORIGIN, Flow, _doc, api, develop_files  # noqa: F401
from test_studio_owner import PREFIX, flow  # noqa: F401
from test_studio_requests import PRESET, _write_presets
from test_studio_schedule import connect_ai

from ve_api.studio import preflight
from ve_api.studio.presets import sync_presets
from ve_api.studio.schedule import fire_due
from ve_api.visual_assets.skills import SkillMeta
from ve_orchestrator import app_settings
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit

pytestmark = pytest.mark.integration

OTHER_PRESETS = [
    {
        "preset_key": "science-doc",
        "title": "Science Documentary",
        "brand_id": "sains",
        "format": "long",
        "defaults": {
            "gate_policy": "assisted",
            "fps": 30,
            "width": 1920,
            "height": 1080,
            "target_seconds": 600,
            "language": "id",
        },
    },
    {
        "preset_key": "nusantara-short",
        "title": "Nusantara Storytelling",
        "brand_id": "nusantara",
        "format": "short",
        "defaults": {
            "gate_policy": "assisted",
            "fps": 30,
            "width": 1080,
            "height": 1920,
            "target_seconds": 120,
            "language": "id",
        },
    },
    {
        "preset_key": "physics-short",
        "title": "Applied Physics",
        "brand_id": "fisika",
        "format": "short",
        "defaults": {
            "gate_policy": "assisted",
            "fps": 30,
            "width": 1080,
            "height": 1920,
            "target_seconds": 120,
            "language": "en",
        },
    },
]

ALL_PRESETS = [PRESET, *OTHER_PRESETS]

PROFILES = [
    {
        "title": "Science Shorts",
        "preset_key": "science-short",
        "configuration": {
            "category": "sains",
            "editorial_instructions": "Satu pertanyaan sains per video, dijawab dengan analogi sehari-hari.",
            "target_duration_seconds": 90,
            "visual_style": "cartoon-2.5d",
            "language": "id",
            "mode": "assisted",
        },
    },
    {
        "title": "Science Documentary",
        "preset_key": "science-doc",
        "configuration": {
            "category": "sains",
            "editorial_instructions": "Dokumenter tiga babak dengan sumber primer di setiap klaim.",
            "target_duration_seconds": 600,
            "visual_style": "auto",
            "language": "id",
        },
    },
    {
        "title": "Nusantara Storytelling",
        "preset_key": "nusantara-short",
        "configuration": {
            "category": "legenda",
            "editorial_instructions": "Ceritakan legenda Nusantara dengan bahasa hangat dan hormat.",
            "target_duration_seconds": 180,
            "visual_style": "cartoon-2d",
            "language": "id",
        },
    },
    {
        "title": "Applied Physics",
        "preset_key": "physics-short",
        "configuration": {
            "category": "fisika",
            "editorial_instructions": "Explain applied physics with one worked example.",
            "target_duration_seconds": 120,
            "visual_style": "full-3d",
            "language": "en",
        },
    },
]

HEADERS = {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}


@pytest.fixture(autouse=True)
def presets(api: Any, engine: Engine, tmp_path: Path) -> None:
    """Every format the four fixtures stand on, synced the way the editorial CLI syncs."""
    with engine.begin() as conn:
        _write_presets(tmp_path / "presets-i02", *ALL_PRESETS)
        sync_presets(conn, tmp_path / "presets-i02", "a" * 40)


def _sync(engine: Engine, tmp_path: Path, *presets: dict[str, Any]) -> None:
    with engine.begin() as conn:
        _write_presets(tmp_path / "presets-i02", *presets)
        sync_presets(conn, tmp_path / "presets-i02", "b" * 40)


def _one(flow: Flow, sql: str) -> Any:
    with flow.engine.connect() as conn:
        return conn.execute(text(sql)).scalar_one_or_none()


def _profile(flow: Flow, fixture: dict[str, Any], **overrides: Any) -> Any:
    return flow.api.post(f"{PREFIX}/profiles", json={**fixture, **overrides}, headers=HEADERS)


def _request(flow: Flow, body: dict[str, Any], key: str, profile_key: str | None = None) -> Any:
    params = {"profile_key": profile_key} if profile_key else None
    return flow.api.post(
        f"{PREFIX}/requests",
        json=body,
        params=params,
        headers={**HEADERS, "Idempotency-Key": key},
    )


def _profile_of(flow: Flow, title: str) -> dict[str, Any]:
    listed = flow.api.get(f"{PREFIX}/profiles", headers=HEADERS).json()
    return next(item for item in listed if item["title"] == title)


def _edit(flow: Flow, fixture: dict[str, Any], key: str, **changes: Any) -> Any:
    configuration = {**(fixture["configuration"]), **changes.pop("configuration", {})}
    return flow.api.put(
        f"{PREFIX}/profiles/{key}",
        json={**fixture, "configuration": configuration, **changes},
        headers=HEADERS,
    )


def _tiktok_account(engine: Engine, account: str, remote: str, credential: bool = True) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_account (id, platform, label, remote_id, verified_at) "
                "VALUES (:a, 'tiktok', :a, :r, now()) ON CONFLICT DO NOTHING"
            ),
            {"a": account, "r": remote},
        )
        if credential:
            conn.execute(
                text(
                    "INSERT INTO credential (name, ciphertext, key_id, updated_by) "
                    "VALUES ('account:' || :a, :c, 'test', 'test') ON CONFLICT DO NOTHING"
                ),
                {"a": account, "c": b"x" * 40},
            )


def _tiktok_destination(engine: Engine, destination: str, brand: str, account: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_destination "
                "(id, platform, brand_id, label, enabled, account_id) "
                "VALUES (:d, 'tiktok', :b, :d, true, :a)"
            ),
            {"d": destination, "b": brand, "a": account},
        )


@pytest.fixture
def workers(monkeypatch: pytest.MonkeyPatch) -> None:
    """A render worker that draws every style, so the profile's style is not the blocker."""
    monkeypatch.setattr(preflight, "worker_available", lambda *args, **kwargs: True)


def test_the_owner_creates_lists_and_duplicates_the_four_fixtures(flow: Flow) -> None:
    for item in PROFILES:
        made = _profile(flow, item)
        assert made.status_code == 201, made.text
        view = made.json()
        assert view["profile_key"].startswith("p_")
        assert view["title"] == item["title"]
        assert view["preset_key"] == item["preset_key"]
        assert view["preset_active"] is True
        assert view["archived_at"] is None
        assert view["target_duration_seconds"] == item["configuration"]["target_duration_seconds"]
        assert view["visual_style"] == (item["configuration"].get("visual_style") or "auto")
    listed = flow.api.get(f"{PREFIX}/profiles", headers=HEADERS).json()
    assert [item["title"] for item in listed] == sorted(item["title"] for item in PROFILES)
    assert _one(
        flow, "SELECT count(*) FROM audit_event WHERE action = 'studio.profile.created'"
    ) == len(PROFILES)
    source = _profile_of(flow, "Science Shorts")
    copied = flow.api.post(
        f"{PREFIX}/profiles/{source['profile_key']}/duplicate", json={}, headers=HEADERS
    )
    assert copied.status_code == 201, copied.text
    copy = copied.json()
    assert copy["profile_key"] != source["profile_key"]
    assert copy["title"] == "Science Shorts (salinan)"
    assert copy["category"] == "sains"
    assert copy["target_duration_seconds"] == 90


def test_a_profile_refuses_unknown_keys_bad_values_and_unknown_skills(flow: Flow) -> None:
    base = PROFILES[0]
    assert (
        _profile(flow, {**base, "configuration": {"voice": "id-ID-Standard-A"}}).status_code == 422
    )
    refused = _profile(
        flow,
        {**base, "configuration": {**base["configuration"], "target_duration_seconds": 181}},
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.duration_out_of_bounds"
    refused = _profile(flow, {**base, "configuration": {**base["configuration"], "language": "zz"}})
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.language_unsupported"
    refused = _profile(
        flow, {**base, "configuration": {**base["configuration"], "destination_id": "youtube"}}
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.destination_unavailable"
    refused = _profile(
        flow,
        {**base, "configuration": {**base["configuration"], "production_skill": "not-installed"}},
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.production_skill_unknown"
    refused = _profile(flow, {**base, "preset_key": "no-such-preset"})
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.preset_not_found"
    assert _one(flow, "SELECT count(*) FROM studio_profile") == 0


def test_a_destination_of_another_brand_is_refused(flow: Flow) -> None:
    ready_destination(flow.engine, "youtube", brand="sains")
    base = PROFILES[2]  # the Nusantara preset belongs to another brand
    refused = _profile(
        flow, {**base, "configuration": {**base["configuration"], "destination_id": "youtube"}}
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.destination_unavailable"
    allowed = _profile(
        flow,
        {
            **PROFILES[0],
            "configuration": {**PROFILES[0]["configuration"], "destination_id": "youtube"},
        },
    )
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["destination_ids"] == ["youtube"]  # one ID is still accepted


def test_every_target_of_a_profile_reaches_the_requests_and_the_video(
    flow: Flow, workers: None
) -> None:
    for destination in ("youtube", "youtube-2"):
        ready_destination(
            flow.engine, destination, brand="sains" if destination == "youtube" else "x"
        )
    ready_instagram(flow.engine, "ig", "sains")
    # The Instagram login expires: the video is still made, and approval looks at it again.
    with flow.engine.begin() as conn:
        conn.execute(text("DELETE FROM credential WHERE name = 'account:ig-main'"))
    base = PROFILES[0]
    configuration = {**base["configuration"], "destination_ids": ["youtube", "ig"]}
    saved = _profile(flow, {**base, "configuration": configuration})
    assert saved.status_code == 201, saved.text
    key = saved.json()["profile_key"]
    assert saved.json()["destination_ids"] == ["youtube", "ig"]

    body = {**BODY, "preset_key": base["preset_key"]}
    made = _request(flow, body, "targets-1", key)
    assert made.status_code == 201, made.text
    asked = "SELECT input->'target_platforms' FROM studio_task WHERE kind = 'develop'"
    assert _one(flow, asked) == ["youtube", "instagram"]
    done = flow.complete(flow.claim("develop"), develop_files())
    assert done.status_code == 200, done.text
    assert _one(flow, "SELECT target_platforms FROM studio_video") == ["youtube", "instagram"]

    for refused in (["ig"], ["youtube", "youtube-2"], ["youtube", "nowhere"]):
        only = _profile(
            flow,
            {**base, "title": "x", "configuration": {**configuration, "destination_ids": refused}},
        )
        assert only.json()["error"]["code"] == "studio.destination_unavailable", refused


@pytest.mark.parametrize(
    ("accounts", "expected_credentials"),
    [
        ({"tiktok-sains": "tiktok-main", "tiktok-nusantara": "tiktok-main"}, 1),
        ({"tiktok-sains": "tiktok-sains", "tiktok-nusantara": "tiktok-nusantara"}, 2),
    ],
)
def test_shared_and_separate_tiktok_accounts_reach_profiles_and_schedules(
    flow: Flow,
    workers: None,
    accounts: dict[str, str],
    expected_credentials: int,
) -> None:
    ready_destination(flow.engine, "youtube-sains", brand="sains")
    ready_destination(flow.engine, "youtube-nusantara", brand="nusantara")
    for number, account in enumerate(dict.fromkeys(accounts.values())):
        _tiktok_account(flow.engine, account, f"700000000000000000{number + 1}")
    for destination, account in accounts.items():
        brand = "sains" if destination == "tiktok-sains" else "nusantara"
        _tiktok_destination(flow.engine, destination, brand, account)

    science = PROFILES[0]
    science_destinations = ["youtube-sains", "tiktok-sains"]
    saved_science = _profile(
        flow,
        {
            **science,
            "configuration": {
                **science["configuration"],
                "destination_ids": science_destinations,
            },
        },
    )
    assert saved_science.status_code == 201, saved_science.text
    assert saved_science.json()["destination_ids"] == science_destinations
    made = _request(
        flow,
        {**BODY, "preset_key": science["preset_key"]},
        "tiktok-targets-1",
        saved_science.json()["profile_key"],
    )
    assert made.status_code == 201, made.text
    asked = "SELECT input->'target_platforms' FROM studio_task WHERE kind = 'develop'"
    assert _one(flow, asked) == ["youtube", "tiktok"]
    done = flow.complete(flow.claim("develop"), develop_files())
    assert done.status_code == 200, done.text
    assert _one(flow, "SELECT target_platforms FROM studio_video") == ["youtube", "tiktok"]

    story = PROFILES[2]
    story_destinations = ["youtube-nusantara", "tiktok-nusantara"]
    saved_story = _profile(
        flow,
        {
            **story,
            "configuration": {**story["configuration"], "destination_ids": story_destinations},
        },
    )
    assert saved_story.status_code == 201, saved_story.text
    key = saved_story.json()["profile_key"]
    schedule = flow.api.put(
        f"{PREFIX}/schedules/story",
        json={
            "cron": "0 3 * * *",
            "preset_key": "nusantara-short",
            "shadow": False,
            "active": True,
            "profile_key": key,
            "configuration": {"display_name": "Nusantara malam", "timezone": "Asia/Jakarta"},
        },
        headers=HEADERS,
    )
    assert schedule.status_code == 200, schedule.text
    assert schedule.json()["configuration"]["destination_ids"] == story_destinations
    connect_ai(flow)
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_schedule SET next_fire_at = now() - interval '1 minute'"))
        assert fire_due(conn, utcnow()) == 1
    claimed = flow.claim("discover")
    assert claimed["input"]["configuration"]["destination_ids"] == story_destinations
    brief = "---\ntitle: Asal usul Danau Toba\n---\n\n# Asal usul Danau Toba\n\nSudut: ...\n"
    done = flow.complete(claimed, [_doc("research/briefs/2026-12-21-danau-toba.md", brief)])
    assert done.status_code == 200, done.text
    assert (
        _one(
            flow,
            "SELECT overrides->'destination_ids' FROM studio_request WHERE schedule_key IS NOT NULL",
        )
        == story_destinations
    )
    request_id = _one(flow, "SELECT request_id FROM studio_request WHERE schedule_key IS NOT NULL")
    assert request_id is not None
    develop = (
        "SELECT input->'target_platforms' FROM studio_task "
        f"WHERE kind = 'develop' AND request_id = '{request_id}'"
    )
    assert _one(flow, develop) == ["youtube", "tiktok"]
    with flow.engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT id, account_id FROM publishing_destination "
                "WHERE platform = 'tiktok' ORDER BY id"
            )
        ).all()
        credentials = conn.execute(
            text(
                "SELECT count(*) FROM credential WHERE name IN ('account:tiktok-main', "
                "'account:tiktok-sains', 'account:tiktok-nusantara')"
            )
        ).scalar_one()
    assert [(r.id, r.account_id) for r in found] == [
        ("tiktok-nusantara", accounts["tiktok-nusantara"]),
        ("tiktok-sains", accounts["tiktok-sains"]),
    ]
    assert credentials == expected_credentials


def test_an_unready_tiktok_destination_needs_a_ready_companion(flow: Flow) -> None:
    ready_destination(flow.engine, "youtube-sains", brand="sains")
    _tiktok_account(flow.engine, "tiktok-unconnected", "7000000000000000099", credential=False)
    _tiktok_destination(flow.engine, "tiktok-sains", "sains", "tiktok-unconnected")
    base = PROFILES[0]
    allowed = _profile(
        flow,
        {
            **base,
            "configuration": {
                **base["configuration"],
                "destination_ids": ["youtube-sains", "tiktok-sains"],
            },
        },
    )
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["destination_ids"] == ["youtube-sains", "tiktok-sains"]

    _tiktok_destination(flow.engine, "tiktok-story", "nusantara", "tiktok-unconnected")
    story = PROFILES[2]
    refused = _profile(
        flow,
        {
            **story,
            "configuration": {**story["configuration"], "destination_ids": ["tiktok-story"]},
        },
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.destination_unavailable"


def test_a_verified_skill_is_stored_and_a_long_preset_takes_long_durations(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    meta = SkillMeta(
        name="video-write",
        description="the default writer",
        tags=(),
        digest="a" * 64,
        contract_version="1",
        trusted=True,
        user_invocable=True,
        styles=("full-3d",),
    )
    monkeypatch.setattr("ve_api.studio.skills.catalogue", lambda *args, **kwargs: [meta])
    refused = _profile(
        flow,
        {
            **PROFILES[2],
            "configuration": {**PROFILES[2]["configuration"], "production_skill": meta.name},
        },
    )
    assert refused.status_code == 422 and "full-3d" in refused.text
    assert refused.json()["error"]["code"] == "studio.visual_conflict"
    made = _profile(
        flow,
        {
            **PROFILES[3],
            "configuration": {**PROFILES[3]["configuration"], "production_skill": "video-write"},
        },
    )
    assert made.status_code == 201, made.text
    assert made.json()["production_skill"] == "video-write"
    assert (
        _one(flow, "SELECT configuration->>'production_skill' FROM studio_profile") == "video-write"
    )
    documentary = _profile(flow, PROFILES[1])
    assert documentary.status_code == 201, documentary.text
    assert documentary.json()["target_duration_seconds"] == 600
    assert documentary.json()["width"] == 1920 and documentary.json()["height"] == 1080
    # A long target is checked against the owner's limit, and the message says where it is.
    longer = {
        **PROFILES[1],
        "title": "Dokumenter 20 menit",
        "configuration": {**PROFILES[1]["configuration"], "target_duration_seconds": 1200},
    }
    refused = _profile(flow, longer)
    assert refused.status_code == 422
    assert "60 sampai 900" in refused.json()["error"]["message"]
    assert "Pengaturan > Video" in refused.json()["error"]["message"]
    with flow.engine.begin() as conn:
        app_settings.put(
            conn, app_settings.LONG_LIMIT_KEY, "20", actor=audit.Actor("user", "owner-sub")
        )
    allowed = _profile(flow, longer)
    assert allowed.status_code == 201, allowed.text
    checked = flow.api.post(
        f"{PREFIX}/preflight",
        json={
            **BODY,
            "preset_key": PROFILES[1]["preset_key"],
            "overrides": {"target_duration_seconds": 1201},
        },
        headers={"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"},
    )
    assert checked.status_code == 200, checked.text
    assert any("1200" in message for message in checked.json()["blockers"]), checked.text


def test_archiving_keeps_the_row_and_refuses_new_work_until_restored(
    flow: Flow, workers: None
) -> None:
    key = _profile(flow, PROFILES[0]).json()["profile_key"]
    archived = flow.api.post(f"{PREFIX}/profiles/{key}/archive", json={}, headers=HEADERS)
    assert archived.status_code == 200
    assert archived.json()["archived_at"] is not None
    assert _one(flow, "SELECT archived_at IS NOT NULL FROM studio_profile") is True
    refused = _request(flow, BODY, "archived", profile_key=key)
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.profile_archived"
    assert _one(flow, "SELECT count(*) FROM studio_request") == 0
    listed = flow.api.get(f"{PREFIX}/profiles", headers=HEADERS).json()
    assert listed[-1]["archived_at"] is not None
    restored = flow.api.post(f"{PREFIX}/profiles/{key}/restore", json={}, headers=HEADERS)
    assert restored.status_code == 200 and restored.json()["archived_at"] is None
    assert _request(flow, BODY, "restored", profile_key=key).status_code == 201


def test_a_preset_sync_deactivates_the_preset_but_never_the_profile(
    flow: Flow, tmp_path: Path, workers: None
) -> None:
    key = _profile(flow, PROFILES[0]).json()["profile_key"]
    before = _one(flow, "SELECT configuration::text FROM studio_profile")
    _sync(flow.engine, tmp_path, *OTHER_PRESETS)  # the editorial file for science-short is gone
    assert _one(flow, "SELECT count(*) FROM studio_profile") == 1
    assert _one(flow, "SELECT configuration::text FROM studio_profile") == before
    assert _one(flow, "SELECT active FROM studio_preset WHERE preset_key='science-short'") is False
    refused = _request(flow, BODY, "inactive", profile_key=key)
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.profile_preset_inactive"
    listed = flow.api.get(f"{PREFIX}/profiles", headers=HEADERS).json()
    assert listed[0]["preset_active"] is False
    _sync(flow.engine, tmp_path, *ALL_PRESETS)
    assert _request(flow, BODY, "back", profile_key=key).status_code == 201


def test_a_profile_snapshots_the_request_and_explicit_overrides_win(
    flow: Flow, workers: None
) -> None:
    key = _profile(flow, PROFILES[0]).json()["profile_key"]
    body = {
        **BODY,
        "overrides": {"target_duration_seconds": 60, "content_category": "fisika-terapan"},
    }
    accepted = _request(flow, body, "snapshot", profile_key=key)
    assert accepted.status_code == 201, accepted.text
    snapshot = _one(flow, "SELECT overrides::text FROM studio_request")
    assert snapshot is not None
    saved = json.loads(str(snapshot))
    assert saved["target_duration_seconds"] == 60  # the form wins over the profile
    assert saved["content_category"] == "fisika-terapan"
    assert saved["editorial_direction"] == PROFILES[0]["configuration"]["editorial_instructions"]
    assert saved["visual_style"] == "cartoon-2.5d"
    assert _one(flow, "SELECT profile_key FROM studio_request") == key
    assert _one(flow, "SELECT mode FROM studio_request") == "assisted"
    edited = _edit(
        flow,
        PROFILES[0],
        key,
        title="Science Shorts v2",
        configuration={
            "editorial_instructions": "Berubah setelah Video dibuat.",
            "target_duration_seconds": 150,
        },
    )
    assert edited.status_code == 200, edited.text
    assert json.loads(str(_one(flow, "SELECT overrides::text FROM studio_request"))) == saved


def test_a_profile_of_another_preset_is_refused(flow: Flow) -> None:
    key = _profile(flow, PROFILES[2]).json()["profile_key"]
    refused = _request(flow, BODY, "mismatch", profile_key=key)
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "studio.profile_preset_mismatch"


def test_the_same_idempotency_key_with_another_profile_is_a_conflict(
    flow: Flow, workers: None
) -> None:
    first = _profile(flow, PROFILES[0]).json()["profile_key"]
    second = _profile(
        flow,
        {
            **PROFILES[0],
            "title": "Science Shorts B",
            "configuration": {**PROFILES[0]["configuration"], "category": "sains-b"},
        },
    ).json()["profile_key"]
    assert _request(flow, BODY, "same", profile_key=first).status_code == 201
    refused = _request(flow, BODY, "same", profile_key=second)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "studio.idempotency_conflict"


def test_a_schedule_stores_the_profile_snapshot_and_fires_with_it(
    flow: Flow, workers: None
) -> None:
    key = _profile(flow, PROFILES[0]).json()["profile_key"]
    body = {
        "cron": "0 3 * * *",
        "preset_key": "science-short",
        "shadow": False,
        "active": True,
        "profile_key": key,
        "configuration": {
            "display_name": "Sains pagi",
            "timezone": "Asia/Jakarta",
            "specific_topic": "Kenapa langit biru?",
        },
    }
    saved = flow.api.put(f"{PREFIX}/schedules/morning", json=body, headers=HEADERS)
    assert saved.status_code == 200, saved.text
    view = saved.json()
    assert view["profile_key"] == key
    assert view["configuration"]["category"] == "sains"
    assert (
        view["configuration"]["editorial_instructions"]
        == PROFILES[0]["configuration"]["editorial_instructions"]
    )
    assert view["configuration"]["target_duration_seconds"] == 90
    assert view["configuration"]["language"] == "id"
    assert view["mode"] == "assisted"
    assert view["configuration"]["display_name"] == "Sains pagi"
    # The profile changes, the schedule keeps its snapshot until the owner reapplies it.
    edited = _edit(
        flow,
        PROFILES[0],
        key,
        configuration={"editorial_instructions": "Pedoman baru.", "target_duration_seconds": 150},
    )
    assert edited.status_code == 200, edited.text
    connect_ai(flow)
    with flow.engine.begin() as conn:
        conn.execute(text("UPDATE studio_schedule SET next_fire_at = now() - interval '1 minute'"))
        assert fire_due(conn, utcnow()) == 1
    claimed = flow.claim("discover")
    task = claimed["input"]
    assert task["profile_key"] == key
    assert task["configuration"]["editorial_instructions"].startswith("Satu pertanyaan")
    assert task["configuration"]["target_duration_seconds"] == 90
    done = flow.complete(
        claimed,
        [
            _doc(
                "research/briefs/2026-12-21-langit-biru.md",
                "---\ntitle: Kenapa langit biru\n---\n\n# Kenapa langit biru\n\nSudut: ...\n",
            )
        ],
    )
    assert done.status_code == 200, done.text
    assert _one(flow, "SELECT profile_key FROM studio_request") == key
    assert _one(flow, "SELECT overrides->>'target_duration_seconds' FROM studio_request") == "90"


def test_reapplying_a_profile_never_activates_the_schedule(flow: Flow, workers: None) -> None:
    key = _profile(flow, PROFILES[0]).json()["profile_key"]
    body = {
        "cron": "0 3 * * *",
        "preset_key": "science-short",
        "shadow": True,
        "active": False,
        "profile_key": key,
        "configuration": {"display_name": "Sains pagi", "timezone": "Asia/Jakarta"},
    }
    made = flow.api.put(f"{PREFIX}/schedules/paused", json=body, headers=HEADERS)
    assert made.status_code == 200, made.text
    edited = _edit(
        flow,
        PROFILES[0],
        key,
        configuration={"editorial_instructions": "Pedoman baru.", "target_duration_seconds": 150},
    )
    assert edited.status_code == 200, edited.text
    replayed = flow.api.post(f"{PREFIX}/schedules/paused/profile", json={}, headers=HEADERS)
    assert replayed.status_code == 200, replayed.text
    view = replayed.json()
    assert view["configuration"]["editorial_instructions"] == "Pedoman baru."
    assert view["configuration"]["target_duration_seconds"] == 150
    assert view["active"] is False and view["shadow"] is True
    assert view["configuration"]["display_name"] == "Sains pagi"
    assert (
        _one(
            flow,
            "SELECT count(*) FROM audit_event WHERE action = 'studio.schedule.profile_applied'",
        )
        == 1
    )
    again = flow.api.post(f"{PREFIX}/schedules/paused/profile", json={}, headers=HEADERS)
    assert again.status_code == 200  # replaying is idempotent
    plain = flow.api.put(
        f"{PREFIX}/schedules/plain",
        json={**body, "profile_key": None, "cron": "0 4 * * *"},
        headers=HEADERS,
    )
    assert plain.status_code == 200, plain.text
    refused = flow.api.post(f"{PREFIX}/schedules/plain/profile", json={}, headers=HEADERS)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "studio.schedule_no_profile"
