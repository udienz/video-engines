"""A sync end to end: a source row, a local repository, the inventory API, and the run record."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from invsupport import InventoryApi, inventory_api  # noqa: F401
from sqlalchemy import text

from ve_inventory_sync import gitfetch
from ve_inventory_sync.config import SyncSettings
from ve_inventory_sync.runner import lease_next, run_due
from ve_orchestrator.vault import Vault
from ve_shared.config import SecretStr

pytestmark = pytest.mark.integration

KEY = "A" * 43  # 32 bytes of zero, base64url


def make_repo(path: Path) -> None:
    path.mkdir()
    (path / "topics").mkdir()
    (path / "topics" / "TOP-A-001-x.md").write_text(
        '---\ntopic_id: TOP-A-001\ntitle: "Topik A"\n---\n'
    )
    (path / "deliverables").mkdir()
    (path / "deliverables" / "DEL-A-001-001-X.md").write_text(
        "---\ndeliverable_id: DEL-A-001-001\ntopic_id: TOP-A-001\nrevision: '1.1'\ntitle: D\n---\n"
    )
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "PATH": "/usr/bin:/bin",
    }
    for args in (["init", "-b", "main"], ["add", "."], ["commit", "-m", "x"]):
        subprocess.run(["git", *args], cwd=path, env=env, check=True, capture_output=True)


@pytest.fixture
def setup(
    inventory_api: InventoryApi,  # noqa: F811
    fresh_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(gitfetch, "ALLOWED_PROTOCOLS", "file")
    make_repo(tmp_path / "origin")
    settings = SyncSettings(
        database_url=fresh_database_url,  # type: ignore[arg-type]
        inventory_token=SecretStr(inventory_api.tokens["git_repository"]),
    )
    return inventory_api, settings, f"file://{tmp_path / 'origin'}"


def add_source(api: InventoryApi, url: str, **columns: object) -> str:
    values = {"name": "editorial", "url": url, "layout": "video_editorial", **columns}
    names = ", ".join(values)
    marks = ", ".join(f":{k}" for k in values)
    with api.engine.begin() as conn:
        return str(
            conn.execute(
                text(f"INSERT INTO inventory_source ({names}) VALUES ({marks}) RETURNING id"),
                values,
            ).scalar_one()
        )


def test_a_manual_sync_registers_what_the_repository_holds(setup) -> None:
    api, settings, url = setup
    source = add_source(api, url, sync_requested_at=datetime.now(UTC))
    assert run_due(api.engine, settings, None, api.client) == 1

    items = api.rows(
        "SELECT package_id, package_revision, artifact_type, topic_id, title "
        "FROM inventory_item ORDER BY package_id"
    )
    assert [tuple(r) for r in items] == [
        ("DEL-A-001-001", "1.1", "deliverable", "TOP-A-001", None),
        ("TOP-A-001", "1", "topic", None, None),
    ]
    run = api.rows('SELECT trigger, result, found, registered, "commit" FROM inventory_source_run')[
        0
    ]
    assert (run.trigger, run.result, run.found, run.registered) == ("manual", "ok", 2, 2)
    assert len(run.commit) == 40
    row = api.rows(
        "SELECT sync_requested_at, locked_until FROM inventory_source WHERE id = :s", s=source
    )[0]
    assert row.sync_requested_at is None and row.locked_until is None
    # Nothing is due now, and a second pass registers the same revisions as unchanged.
    assert run_due(api.engine, settings, None, api.client) == 0


def test_a_scheduled_source_runs_when_due_and_waits_its_interval(setup) -> None:
    api, settings, url = setup
    add_source(api, url, interval_seconds=3600)
    assert run_due(api.engine, settings, None, api.client) == 1
    after = api.rows("SELECT next_run_at FROM inventory_source")[0].next_run_at
    assert after > datetime.now(UTC) + timedelta(minutes=55)
    assert api.rows("SELECT trigger FROM inventory_source_run")[0].trigger == "schedule"
    assert run_due(api.engine, settings, None, api.client) == 0


def test_a_manual_only_source_never_runs_by_itself(setup) -> None:
    api, settings, url = setup
    add_source(api, url)  # no interval
    assert run_due(api.engine, settings, None, api.client) == 0


def test_a_leased_source_is_not_taken_twice(setup) -> None:
    api, settings, url = setup
    add_source(api, url, sync_requested_at=datetime.now(UTC))
    first = lease_next(api.engine, settings, datetime.now(UTC))
    assert first is not None
    assert lease_next(api.engine, settings, datetime.now(UTC)) is None


def test_a_failing_source_is_recorded_and_does_not_stop_the_next(setup) -> None:
    api, settings, url = setup
    now = datetime.now(UTC)
    add_source(api, "file:///does/not/exist", name="broken", sync_requested_at=now)
    add_source(api, url, name="good", sync_requested_at=now + timedelta(seconds=1))
    assert run_due(api.engine, settings, None, api.client) == 2
    runs = {
        r.name: r
        for r in api.rows(
            "SELECT s.name, r.result, r.reason_code FROM inventory_source_run r "
            "JOIN inventory_source s ON s.id = r.source_id"
        )
    }
    assert runs["broken"].result == "failed" and runs["broken"].reason_code.startswith("source.")
    assert runs["good"].result == "ok"


def test_a_credential_is_opened_for_its_own_source_only(setup) -> None:
    api, settings, url = setup
    vault = Vault(SecretStr(KEY))
    source = add_source(api, url, sync_requested_at=datetime.now(UTC))
    other = add_source(api, url, name="other")
    with api.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO inventory_source_credential (source_id, kind, ciphertext, key_id) "
                "VALUES (:s, 'https_token', :c, :k)"
            ),
            {"s": source, "c": vault.seal(f"inventory_source:{other}", "tok"), "k": vault.key_id},
        )
    # The value was sealed for another source, so it does not open here and the run fails by reason.
    run_due(api.engine, settings, vault, api.client)
    run = api.rows("SELECT result, reason_code FROM inventory_source_run")[0]
    assert (run.result, run.reason_code) == ("failed", "credential.cannot_open")
    assert "tok" not in str(run)


def test_a_credential_without_a_key_fails_by_reason(setup) -> None:
    api, settings, url = setup
    source = add_source(api, url, sync_requested_at=datetime.now(UTC))
    with api.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO inventory_source_credential (source_id, kind, ciphertext, key_id) "
                "VALUES (:s, 'https_token', :c, 'k')"
            ),
            {"s": source, "c": b"x"},
        )
    run_due(api.engine, settings, None, api.client)
    assert api.rows("SELECT reason_code FROM inventory_source_run")[0].reason_code == (
        "credential.vault_unavailable"
    )
