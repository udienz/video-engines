"""A local proxy that adds the chat router key, so the writer session never holds it.

The session user talks to ``http://127.0.0.1:<port>`` with a placeholder key. This process runs as
the runner user, reads the real key from a file only it can read, and forwards a few fixed
paths to the router. Nothing else is forwarded, the client's own ``Authorization`` is dropped, and
the key is never logged or returned. The standard library only.
"""

from __future__ import annotations

import http.client
import http.server
import socketserver
import threading
import urllib.parse
from pathlib import Path

ALLOWED = ("/chat/completions", "/responses", "/models")
MAX_BODY = 8 * 1024 * 1024
TIMEOUT = 900
HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "host"}


class Proxy(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    upstream: urllib.parse.SplitResult
    key_file: Path


class Handler(http.server.BaseHTTPRequestHandler):
    server: Proxy
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # no request line, no headers
        return

    def _refuse(self, status: int, message: str) -> None:
        body = message.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _forward(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if not any(path.endswith(allowed) for allowed in ALLOWED):
            return self._refuse(404, "this path is not forwarded")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._refuse(413, "request too large")
        body = self.rfile.read(length) if length else None
        try:
            key = self.server.key_file.read_text().strip()
        except OSError:
            return self._refuse(503, "the router key is unavailable")
        target = self.server.upstream
        headers = {
            name: value
            for name, value in self.headers.items()
            if name.lower() not in HOP | {"authorization", "content-length"}
        }
        headers["Authorization"] = f"Bearer {key}"
        if body is not None:
            headers["Content-Length"] = str(len(body))
        connection_class = (
            http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
        )
        upstream = connection_class(target.netloc, timeout=TIMEOUT)
        try:
            upstream.request(self.command, target.path.rstrip("/") + self._tail(path), body, headers)
            answer = upstream.getresponse()
        except (OSError, http.client.HTTPException):
            upstream.close()
            return self._refuse(502, "the router could not be reached")
        self.send_response(answer.status)
        for name, value in answer.getheaders():
            if name.lower() not in HOP | {"content-length"}:
                self.send_header(name, value)
        self.send_header("Connection", "close")  # the body is streamed until the router ends it
        self.end_headers()
        try:
            while chunk := answer.read1(8192):
                self.wfile.write(chunk)
                self.wfile.flush()
        except (OSError, http.client.HTTPException):
            pass
        finally:
            upstream.close()
            self.close_connection = True

    def _tail(self, path: str) -> str:
        """The part of the request path after the proxy's own base (always ``/v1/...``-free)."""
        for allowed in ALLOWED:
            if path.endswith(allowed):
                return allowed
        return path

    do_GET = _forward
    do_POST = _forward


def start(upstream_base: str, key_file: Path) -> tuple[Proxy, str]:
    """Serve on a free local port in a thread; returns the server and the base URL to give a client."""
    target = urllib.parse.urlsplit(upstream_base)
    if target.scheme not in ("http", "https") or not target.netloc:
        raise ValueError("the router address must be an http or https URL")
    server = Proxy(("127.0.0.1", 0), Handler)
    server.upstream = target
    server.key_file = key_file
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"
