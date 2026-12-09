"""Git sources of the inventory scanner: their settings, their own credentials, their audit."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_managed_configuration import KEY, WRITE, client  # noqa: F401

from ve_orchestrator.vault import Vault, VaultOpenError

pytestmark = pytest.mark.integration

BASE = "/v1/owner/inventory/sources"
HTTPS = "https://github.com/udienz/video-editorial.git"
SSH = "git@github.com:udienz/private-notes.git"
HOST_KEYS = (
    "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
)
TOKEN = "github_pat_0123456789abcdefghij"
PEM = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH PRIVATE KEY-----"


def add(client: TestClient, **changes: Any) -> Any:  # noqa: F811
    body = {"name": "editorial", "url": HTTPS, **changes}
    return client.post(BASE, json=body, headers=WRITE)


def test_sources_need_the_owner_session(client: TestClient) -> None:  # noqa: F811
    anonymous = TestClient(client.app, base_url=str(client.base_url))
    assert anonymous.get(BASE).status_code == 401
    assert anonymous.post(BASE, json={}, headers=WRITE).status_code == 401
    # A write from the owner without the CSRF token is refused too.
    assert client.post(BASE, json={"name": "x", "url": HTTPS}).status_code in (401, 403)


def test_add_list_change_and_remove_a_source(client: TestClient) -> None:  # noqa: F811
    created = add(client, interval_seconds=900)
    assert created.status_code == 201, created.text
    source = created.json()
    assert (
        source["branch"] == "main" and source["credential"] is None and source["last_run"] is None
    )
    assert source["next_run_at"] is not None
    assert add(client).status_code == 409  # the name is taken

    changed = client.patch(
        f"{BASE}/{source['id']}", json={"enabled": False, "branch": "dev"}, headers=WRITE
    )
    assert changed.status_code == 200 and changed.json()["enabled"] is False
    assert changed.json()["branch"] == "dev"
    manual = client.patch(f"{BASE}/{source['id']}", json={"interval_seconds": None}, headers=WRITE)
    assert manual.json()["interval_seconds"] is None and manual.json()["next_run_at"] is None

    assert [s["name"] for s in client.get(BASE).json()] == ["editorial"]
    assert client.delete(f"{BASE}/{source['id']}", headers=WRITE).status_code == 204
    assert client.get(BASE).json() == []
    assert client.delete(f"{BASE}/{source['id']}", headers=WRITE).status_code == 404


@pytest.mark.parametrize(
    "changes",
    [
        {"url": "http://github.com/x/y.git"},
        {"url": "https://user:secret@github.com/x/y.git"},
        {"url": "https://ghp_token@github.com/x/y.git"},
        {"url": "https://localhost/x.git"},
        {"url": "https://127.0.0.1/x.git"},
        {"url": "https://192.168.1.10/x.git"},
        {"url": "file:///srv/repo"},
        {"url": SSH},  # an ssh source needs its host keys
        {"interval_seconds": 60},
        {"branch": "a b"},
        {"layout": "other"},
        {"name": ""},
    ],
)
def test_a_source_must_be_safe_and_complete(client: TestClient, changes: dict[str, Any]) -> None:  # noqa: F811
    assert add(client, **changes).status_code == 422
    assert client.get(BASE).json() == []


def test_a_credential_belongs_to_one_source_and_is_never_returned(
    client: TestClient,  # noqa: F811
    engine: Engine,
) -> None:
    public = add(client, name="public").json()
    private = add(client, name="private", url=SSH, host_keys=HOST_KEYS).json()
    other = add(client, name="other", url="https://github.com/udienz/other.git").json()

    set_token = client.put(
        f"{BASE}/{other['id']}/credential",
        json={"kind": "https_token", "value": TOKEN, "owner_label": "udienz"},
        headers=WRITE,
    )
    assert set_token.status_code == 204
    set_key = client.put(
        f"{BASE}/{private['id']}/credential", json={"kind": "ssh_key", "value": PEM}, headers=WRITE
    )
    assert set_key.status_code == 204

    # Nothing the API says contains a secret; it shows only the kind, the label, and the time.
    listing = client.get(BASE)
    assert TOKEN not in listing.text and "OPENSSH PRIVATE KEY" not in listing.text
    by_name = {s["name"]: s for s in listing.json()}
    assert by_name["public"]["credential"] is None
    assert by_name["other"]["credential"]["kind"] == "https_token"
    assert by_name["other"]["credential"]["owner_label"] == "udienz"
    assert by_name["private"]["credential"]["kind"] == "ssh_key"

    # Stored sealed, and a value cannot be moved to another source.
    with engine.connect() as conn:
        rows = {
            str(r.source_id): bytes(r.ciphertext)
            for r in conn.execute(
                text("SELECT source_id, ciphertext FROM inventory_source_credential")
            )
        }
        audit_text = " ".join(
            str(r.after) for r in conn.execute(text("SELECT after FROM audit_event"))
        )
    assert set(rows) == {other["id"], private["id"]} and public["id"] not in rows
    assert TOKEN.encode() not in rows[other["id"]]
    vault = Vault(KEY)
    assert vault.open(f"inventory_source:{other['id']}", rows[other["id"]]) == TOKEN + "\n"
    with pytest.raises(VaultOpenError):
        vault.open(f"inventory_source:{private['id']}", rows[other["id"]])
    assert TOKEN not in audit_text and "PRIVATE KEY" not in audit_text

    assert client.delete(f"{BASE}/{other['id']}/credential", headers=WRITE).status_code == 204
    assert {s["name"]: s["credential"] for s in client.get(BASE).json()}["other"] is None


@pytest.mark.parametrize(
    ("name", "url", "body"),
    [
        ("https", HTTPS, {"kind": "ssh_key", "value": PEM}),  # a key does not fit an https URL
        ("ssh", SSH, {"kind": "https_token", "value": TOKEN}),
        ("short", HTTPS, {"kind": "https_token", "value": "x"}),
        ("multi", HTTPS, {"kind": "https_token", "value": TOKEN + "\nsecond"}),
        ("notkey", SSH, {"kind": "ssh_key", "value": "just some text here"}),
    ],
)
def test_a_credential_must_fit_its_source(
    client: TestClient,  # noqa: F811
    name: str,
    url: str,
    body: dict[str, Any],
) -> None:
    source = add(client, name=name, url=url, host_keys=HOST_KEYS if url == SSH else None).json()
    r = client.put(f"{BASE}/{source['id']}/credential", json=body, headers=WRITE)
    assert r.status_code == 422
    assert client.get(BASE).json()[0]["credential"] is None


def test_a_manual_sync_is_requested_and_audited(client: TestClient, engine: Engine) -> None:  # noqa: F811
    source = add(client).json()
    asked = client.post(f"{BASE}/{source['id']}/sync", headers=WRITE)
    assert asked.status_code == 202 and asked.json()["sync_requested_at"] is not None
    client.patch(f"{BASE}/{source['id']}", json={"enabled": False}, headers=WRITE)
    assert client.post(f"{BASE}/{source['id']}/sync", headers=WRITE).status_code == 422
    with engine.connect() as conn:
        actions = {r.action for r in conn.execute(text("SELECT action FROM audit_event"))}
    assert {"inventory.source_created", "inventory.source_sync_requested"} <= actions


def test_runs_list_newest_first(client: TestClient, engine: Engine) -> None:  # noqa: F811
    source = add(client).json()
    assert client.get(f"{BASE}/{source['id']}/runs").json() == []
    with engine.begin() as conn:
        for i, result in enumerate(("failed", "ok")):
            conn.execute(
                text(
                    "INSERT INTO inventory_source_run (source_id, trigger, started_at, result, "
                    "commit, found, registered, reason_code) VALUES (:s, 'manual', "
                    "now() + make_interval(mins => :i), :r, 'abc', 3, 3, :c)"
                ),
                {
                    "s": source["id"],
                    "i": i,
                    "r": result,
                    "c": "git.clone_failed" if i == 0 else None,
                },
            )
    runs = client.get(f"{BASE}/{source['id']}/runs").json()
    assert [r["result"] for r in runs] == ["ok", "failed"]
    assert client.get(BASE).json()[0]["last_run"]["result"] == "ok"
    assert client.get(f"{BASE}/00000000-0000-0000-0000-000000000000/runs").status_code == 404
