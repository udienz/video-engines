"""The local key proxy adds the router key, streams, passes errors, and hides the key."""

from __future__ import annotations

import http.client
import http.server
import importlib.util
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "runner" / "scripts" / "key_proxy.py"
spec = importlib.util.spec_from_file_location("key_proxy", SCRIPT)
assert spec and spec.loader
key_proxy = importlib.util.module_from_spec(spec)
sys.modules["key_proxy"] = key_proxy
spec.loader.exec_module(key_proxy)

SEEN: list[dict] = []


class Router(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        SEEN.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        if b"boom" in body:
            out = b'{"error":"over budget"}'
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for part in (b"data: one\n\n", b"data: two\n\n", b"data: [DONE]\n\n"):
            self.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")


def call(base: str, path: str, body: bytes, auth: str | None = "Bearer fake"):
    host = base.removeprefix("http://")
    conn = http.client.HTTPConnection(host, timeout=10)
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = auth
    conn.request("POST", path, body, headers)
    answer = conn.getresponse()
    data = answer.read()
    conn.close()
    return answer.status, data


def test_proxy_adds_key_streams_and_refuses_other_paths(tmp_path):
    router = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Router)
    threading.Thread(target=router.serve_forever, daemon=True).start()
    key = tmp_path / "chat-key-0"
    key.write_text("real-secret\n")
    proxy, base = key_proxy.start(f"http://127.0.0.1:{router.server_address[1]}/v1", key)
    try:
        status, data = call(base, "/v1/chat/completions", b'{"stream":true}')
        assert status == 200
        assert data == b"data: one\n\ndata: two\n\ndata: [DONE]\n\n"
        assert SEEN[-1]["auth"] == "Bearer real-secret"  # the client's own header was replaced
        assert SEEN[-1]["path"] == "/v1/chat/completions"

        status, data = call(base, "/v1/chat/completions", b"boom")
        assert status == 429 and b"over budget" in data  # router errors pass through

        count = len(SEEN)
        status, data = call(base, "/v1/files", b"{}")
        assert status == 404 and len(SEEN) == count  # not forwarded
        assert b"real-secret" not in data

        key.unlink()  # key gone: a clear refusal, never the key
        status, data = call(base, "/v1/chat/completions", b"{}")
        assert status == 503 and b"real-secret" not in data
    finally:
        proxy.shutdown()
        router.shutdown()


@pytest.mark.parametrize("files", [["chat-key-0"], ["chat-key-0", "image-key"], []])
def test_runner_grants_only_the_keys_that_exist(tmp_path: Path, files: list[str]) -> None:
    """A task without an image key (topic research) must start although the chat key stays back."""
    runner = (SCRIPT.parents[1] / "run-runner.sh").read_text("utf-8")
    head = 'if [ -n "${EDITOR_USER:-}" ] && [ -d "$RUN_DIR/secrets" ]; then\n  KEY_FILES=()'
    block = head + runner.split(head, 1)[1].split("\nfi\n", 1)[0] + "\nfi\n"
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    for name in files:
        (secrets / name).write_text("synthetic-only")
    # Like the real setfacl, the stand-in refuses a call that names no file.
    stub = tmp_path / "setfacl"
    stub.write_text('#!/bin/sh\n[ "$#" -ge 3 ] || exit 2\necho "$@" >> "$0.log"\n')
    stub.chmod(0o700)
    subprocess.run(
        ["bash", "-euc", "fail() { exit 1; }\n" + block],
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "EDITOR_USER": "editor"}
        | {"RUN_DIR": str(tmp_path)},
        check=True,
    )
    log = tmp_path / "setfacl.log"
    calls = log.read_text() if log.exists() else ""
    assert "chat-key" not in calls
    assert ("image-key" in calls) is ("image-key" in files)
