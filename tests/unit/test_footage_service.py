"""The footage service process: settings and an app that answers its health route."""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from ve_orchestrator import footage_service


def test_the_service_listens_on_its_own_port_by_default() -> None:
    settings = footage_service.FootageSettings(database_url="postgresql://u:p@localhost/db")  # type: ignore[arg-type]
    assert settings.http_port == 8210


def test_the_app_is_a_service_app_named_footage(tmp_path: Path) -> None:
    settings = footage_service.FootageSettings(database_url="postgresql://u:p@localhost/db")  # type: ignore[arg-type]
    with mock.patch.dict(os.environ, {"VE_STORAGE_DIR": str(tmp_path)}):
        app = footage_service.create_app(settings)
    answer = TestClient(app).get("/healthz")  # no `with`: the loop is not started
    assert answer.status_code == 200
    assert answer.json()["service"] == "footage"
