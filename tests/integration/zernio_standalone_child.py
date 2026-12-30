"""Standalone Zernio engine pass used by the Z7 restart proof.

The process runs only the orchestrator publisher pass against PostgreSQL and a fake HTTPX
transport. It has no agent, MCP server, or real network access: every provider call goes through
``FakeZernio`` and every unexpected route fails the process.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from ve_orchestrator import zernio_publishing
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.vault import Vault
from ve_persistence.db import make_engine

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "zernio"


def load(name: str) -> dict[str, Any]:
    return json.loads((FIX / name).read_text())


class FakeZernio(httpx.BaseTransport):
    """Deterministic Zernio v2 fake; every provider call is logged and answered locally."""

    def __init__(self, log_path: str) -> None:
        self._log = Path(log_path)
        self._log.touch()
        self.calls: list[tuple[str, str]] = []
        self.created = False

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        with self._log.open("a", encoding="utf-8") as log:
            log.write(json.dumps([method, path]) + "\n")
        if method == "PUT":
            return httpx.Response(200)
        if path == "/v2/accounts":
            data = load("accounts-list-page1.json")
            data["pagination"] = {"hasMore": False}
            return httpx.Response(200, json=data)
        if path == "/v2/accounts/acc_tiktok_example/publishing-limits":
            return httpx.Response(200, json=load("publishing-limits.json"))
        if path == "/v2/media/uploads" and method == "POST":
            return httpx.Response(201, json=load("media-upload-create.json"))
        if path == "/v2/media/uploads/upload_example_01/complete":
            return httpx.Response(200, json=load("media-upload-complete.json"))
        if path == "/v2/posts/validations" and method == "POST":
            return httpx.Response(200, json=load("post-validation-ok.json"))
        if path == "/v2/posts" and method == "POST":
            assert len(body) > 0
            self.created = True
            return httpx.Response(202, json=load("post-create-202.json"))
        if path == "/v2/jobs/job_post_post_example_01":
            return httpx.Response(200, json=load("job-status.json"))
        if path == "/v2/posts/post_example_01":
            return httpx.Response(200, json=load("post-published.json"))
        raise AssertionError(f"unexpected provider call: {method} {path}")

    def close(self) -> None:
        return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--storage-dir", required=True)
    parser.add_argument("--vault-key", required=True)
    parser.add_argument("--log", required=True)
    parser.add_argument("--now", required=True)
    args = parser.parse_args()
    engine = make_engine(args.database_url)
    storage = StorageSettings(dir=Path(args.storage_dir), provider="test")
    fake = FakeZernio(args.log)
    try:
        touched = zernio_publishing.run_pass(
            engine,
            Vault(SecretStr(args.vault_key)),
            storage.store(),
            now=datetime.fromisoformat(args.now),
            transport=fake,
            transfer_transport=fake,
        )
    finally:
        fake.close()
        engine.dispose()
    print(json.dumps({"touched": touched, "create_intent": fake.created}))


if __name__ == "__main__":
    main()
