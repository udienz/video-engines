"""Exercise gateway readiness against an actual NFS mount and its loss."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from ve_artifacts import FilesystemStore
from ve_worker_gateway.app import create_app
from ve_worker_gateway.config import WorkerGatewaySettings

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("VE_RUN_STORAGE_TESTS") != "1",
        reason="requires the dedicated NFS and Restic workflow",
    ),
]


@pytest.fixture
def nfs_client(
    monkeypatch: pytest.MonkeyPatch, fresh_database_url: str, engine: Engine
) -> Iterator[TestClient]:
    root = Path(os.environ["VE_NFS_TEST_STORE"])
    store = FilesystemStore(root)
    store.initialize()
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    monkeypatch.setenv("VE_STORAGE_DIR", str(root))
    with TestClient(create_app(WorkerGatewaySettings())) as client:
        yield client


def test_nfs_mount_loss_makes_gateway_not_ready(nfs_client: TestClient) -> None:
    ready = nfs_client.get("/readyz")
    assert ready.status_code == 200, ready.text
    assert nfs_client.app.state.store.root.is_mount()

    subprocess.run(["sudo", "umount", str(nfs_client.app.state.store.root)], check=True)

    unavailable = nfs_client.get("/readyz")
    assert unavailable.status_code == 503, unavailable.text
    storage = next(c for c in unavailable.json()["checks"] if c["name"] == "storage")
    assert storage["reason_code"] == "storage.unavailable"
