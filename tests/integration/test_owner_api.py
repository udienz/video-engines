"""Owner API authorization and revision preconditions against PostgreSQL."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from ve_api.app import create_app
from ve_api.config import ApiSettings
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence.schema import owner_session

pytestmark = pytest.mark.integration


def test_owner_draft_etag_creation_update_and_stale_conflict(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> None:
    settings = ApiSettings(
        database_url=fresh_database_url,
        owner_subject="owner-sub",
        oidc_issuer="https://auth.example/application/o/video-engines/",
        oidc_client_id="video-engines",
        oidc_client_secret="test-secret",
        oidc_redirect_uri="https://video.example/v1/owner/callback",
        oidc_lan_redirect_uri="https://lan.internal/v1/owner/callback",
        owner_public_origin="https://video.example",
        cloudflare_access_issuer="https://team.cloudflareaccess.com",
        cloudflare_access_audience="access-tag",
    )
    with TestClient(
        create_app(settings, StorageSettings(dir=tmp_path / "store")),
        base_url="https://lan.internal",
    ) as client:
        session, csrf = "test-session-token", "test-csrf-token"
        with engine.begin() as conn:
            conn.execute(
                owner_session.insert().values(
                    token_sha256=hashlib.sha256(session.encode()).hexdigest(),
                    csrf_sha256=hashlib.sha256(csrf.encode()).hexdigest(),
                    subject="owner-sub",
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                )
            )
        client.cookies.set("ve_owner_session", session, domain="lan.internal", path="/")
        client.cookies.set("ve_owner_csrf", csrf, domain="lan.internal", path="/")
        headers = {"Origin": "https://lan.internal", "X-CSRF-Token": csrf}

        created = client.post(
            "/v1/owner/workflows",
            json={"key": "owner-demo", "display_name": "Owner demo"},
            headers=headers,
        )
        assert created.status_code == 201
        workflow_id = created.json()["workflow_id"]

        draft = {"schema_version": 1, "name": "draft"}
        created_draft = client.put(
            f"/v1/owner/workflows/{workflow_id}/draft",
            json=draft,
            headers={**headers, "If-Match": "*"},
        )
        assert created_draft.status_code == 200
        assert created_draft.headers["ETag"] == '"1"'

        read = client.get(f"/v1/owner/workflows/{workflow_id}/draft")
        assert read.status_code == 200
        assert read.headers["ETag"] == '"1"'
        assert read.json()["payload"] == draft

        stale = client.put(
            f"/v1/owner/workflows/{workflow_id}/draft",
            json=draft,
            headers={**headers, "If-Match": '"0"'},
        )
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "draft.revision_conflict"

        updated = client.put(
            f"/v1/owner/workflows/{workflow_id}/draft",
            json={**draft, "name": "updated"},
            headers={**headers, "If-Match": '"1"'},
        )
        assert updated.status_code == 200
        assert updated.headers["ETag"] == '"2"'
