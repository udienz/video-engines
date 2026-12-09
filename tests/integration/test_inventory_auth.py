"""Inventory producer credentials: bound to one producer, separate from intake tokens."""

from __future__ import annotations

import hashlib
import stat
from pathlib import Path

import pytest
from fastapi import FastAPI
from invsupport import InventoryApi, inventory_api  # noqa: F401
from sqlalchemy import Engine, text

from ve_api import inventory_producers, submitters
from ve_api.auth import UnauthorizedError
from ve_api.inventory_auth import TOKEN_PREFIX, CurrentProducer, authenticate_producer

pytestmark = pytest.mark.integration


@pytest.fixture
def probe(inventory_api: InventoryApi) -> InventoryApi:  # noqa: F811
    """The credential dependency on a throwaway route; the real route has its own tests."""
    app: FastAPI = inventory_api.client.app  # type: ignore[assignment]

    @app.get("/_probe")
    def _probe(producer: CurrentProducer) -> dict[str, str]:
        return {"producer": producer.name}

    return inventory_api


def test_unknown_token_is_401(probe: InventoryApi) -> None:
    for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic abc"}):
        r = probe.client.get("/_probe", headers=headers)
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "auth.unauthorized"
    r = probe.client.get("/_probe", headers=probe.headers("git_repository"))
    assert r.json() == {"producer": "git_repository"}


def test_token_resolves_to_its_producer(inventory_api: InventoryApi) -> None:  # noqa: F811
    for name, token in inventory_api.tokens.items():
        assert token.startswith(TOKEN_PREFIX)
        assert authenticate_producer(inventory_api.engine, token).name == name


def test_intake_token_rejected_on_inventory(probe: InventoryApi) -> None:
    with probe.engine.begin() as conn:
        intake_token = submitters.enroll_submitter(conn, "video-editorial")
    with pytest.raises(UnauthorizedError):
        authenticate_producer(probe.engine, intake_token)
    r = probe.client.get("/_probe", headers={"Authorization": f"Bearer {intake_token}"})
    assert r.status_code == 401


def test_inventory_token_rejected_on_intake_and_assets(
    inventory_api: InventoryApi,  # noqa: F811
) -> None:
    headers = inventory_api.headers("video_editorial")
    assert inventory_api.client.post("/v1/intake", json={}, headers=headers).status_code == 401
    sha = hashlib.sha256(b"x").hexdigest()
    r = inventory_api.client.put(
        f"/v1/assets/{sha}", params={"artifact_type": "media.video"}, content=b"x", headers=headers
    )
    assert r.status_code == 401


def test_revoked_token_is_401(inventory_api: InventoryApi) -> None:  # noqa: F811
    with inventory_api.engine.begin() as conn:
        assert inventory_producers.revoke_producer(conn, "git_repository") == 1
    with pytest.raises(UnauthorizedError):
        authenticate_producer(inventory_api.engine, inventory_api.tokens["git_repository"])
    authenticate_producer(inventory_api.engine, inventory_api.tokens["video_editorial"])


def test_enroll_is_idempotent_and_rotates(
    engine: Engine, fresh_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    path = tmp_path / "token"
    args = ["enroll", "--producer", "video_editorial", "--token-file", str(path)]
    assert inventory_producers.main(args) == 0
    first = path.read_text()
    assert first.startswith(TOKEN_PREFIX)
    assert inventory_producers.main(args) == 0 and path.read_text() == first
    assert inventory_producers.main([*args, "--rotate"]) == 0 and path.read_text() != first
    with engine.connect() as conn:
        live = conn.execute(
            text("SELECT token_sha256 FROM inventory_credential WHERE revoked_at IS NULL")
        ).scalars()
        assert list(live) == [hashlib.sha256(path.read_text().strip().encode()).hexdigest()]
        actions = conn.execute(
            text("SELECT action FROM audit_event WHERE action LIKE 'inventory.credential%'")
        ).scalars()
        assert set(actions) == {"inventory.credential_enrolled", "inventory.credential_revoked"}
    assert inventory_producers.main(["revoke", "--producer", "video_editorial"]) == 0
    assert inventory_producers.main(["revoke", "--producer", "video_editorial"]) == 0


def test_enroll_refuses_third_producer(
    engine: Engine, fresh_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    path = tmp_path / "token"
    with pytest.raises(SystemExit) as exit_info:
        inventory_producers.main(["enroll", "--producer", "agent", "--token-file", str(path)])
    assert exit_info.value.code != 0
    assert not path.exists()
    with engine.begin() as conn, pytest.raises(ValueError, match="agent"):
        inventory_producers.enroll_producer(conn, "agent")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM inventory_credential")).scalar_one() == 0


def test_token_file_mode_0400(
    engine: Engine, fresh_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    path = tmp_path / "secrets" / "token"
    code = inventory_producers.main(
        ["enroll", "--producer", "git_repository", "--token-file", str(path)]
    )
    assert code == 0
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
