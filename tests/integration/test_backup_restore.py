"""Restic backup and restore must preserve artifact metadata and bytes together."""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
from sqlalchemy import Engine, text

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("VE_RUN_BACKUP_TESTS") != "1",
        reason="requires the dedicated filesystem backup/restore workflow",
    ),
]


def test_restic_restore_matches_promoted_artifact_hashes(
    engine: Engine, fresh_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = urlsplit(fresh_database_url)
    store = tmp_path / "store"
    objects = store / "objects"
    objects.mkdir(parents=True)
    (objects / ".ve-store").write_text("video-engines artifact store\n")
    data = b"backup integration artifact"
    digest = hashlib.sha256(data).hexdigest()
    key = "objects/11111111-1111-4111-8111-111111111111"
    (store / key).write_bytes(data)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO artifact (artifact_type, state, storage_provider, object_key, "
                "size_bytes, sha256, promoted_at) VALUES ('test.backup', 'PROMOTED', "
                "'primary', :key, :size, :sha, now())"
            ),
            {"key": key, "size": len(data), "sha": digest},
        )

    repository = tmp_path / "restic-repository"
    password = tmp_path / "restic-password"
    password.write_text("ci-only-test-password\n")
    config = tmp_path / "backup.env"
    config.write_text(
        "\n".join(
            (
                f"RESTIC_REPOSITORY={repository}",
                f"RESTIC_PASSWORD_FILE={password}",
                f"PGHOST={connection.hostname}",
                f"PGPORT={connection.port or 5432}",
                f"PGUSER={unquote(connection.username or '')}",
                f"PGPASSWORD={unquote(connection.password or '')}",
                f"PGDATABASE={connection.path.lstrip('/')}",
                f"VE_STORAGE_DIR={store}",
            )
        )
        + "\n"
    )
    env = os.environ.copy()
    for key, value in (
        ("RESTIC_REPOSITORY", str(repository)),
        ("RESTIC_PASSWORD_FILE", str(password)),
        ("PGHOST", connection.hostname or "localhost"),
        ("PGPORT", str(connection.port or 5432)),
        ("PGUSER", unquote(connection.username or "")),
        ("PGPASSWORD", unquote(connection.password or "")),
        ("PGDATABASE", connection.path.lstrip("/")),
        ("VE_STORAGE_DIR", str(store)),
        ("VE_BACKUP_ENV_FILE", str(config)),
        ("TMPDIR", str(tmp_path)),
    ):
        env[key] = value
    subprocess.run(["restic", "init"], check=True, env=env)
    subprocess.run(["infrastructure/backup/backup.sh"], check=True, env=env)
    result = subprocess.run(
        ["infrastructure/backup/verify-restore.sh"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    assert "Restore verified: 1 promoted artifact(s)" in result.stdout
