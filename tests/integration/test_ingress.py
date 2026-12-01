"""The HTTPS ingress against the real Caddyfile, with fake upstreams (needs a Docker daemon).

Checks what issue #67 asks for: an HTTPS request succeeds with the exported root certificate and
fails without it, certificates are issued for a bare IP address, and /metrics is never routed to an
upstream, however the path is written.
"""

from __future__ import annotations

import http.client
import shutil
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
CADDY_IMAGE = "caddy:2.11.9-alpine"
PYTHON_IMAGE = "python:3.13.18-slim-bookworm"
UPSTREAM = (
    "import http.server as h, sys\n"
    "class H(h.BaseHTTPRequestHandler):\n"
    "    def do_GET(s):\n"
    "        s.send_response(200); s.end_headers(); "
    "s.wfile.write((('remote='+s.headers.get('X-VE-Remote-Access', '')+';client='+"
    "s.headers.get('X-VE-Client-IP', '')) if s.path.endswith('/headers') else 'UPSTREAM '+s.path).encode())\n"
    "    log_message = lambda *a: print('REQUEST', a[2], flush=True)\n"
    "h.ThreadingHTTPServer(('0.0.0.0', int(sys.argv[1])), H).serve_forever()\n"
)


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=180)
    if check and result.returncode != 0:
        raise AssertionError(f"docker {' '.join(args)}: {result.stderr}")
    return result


class Ingress:
    def __init__(
        self,
        port: int,
        remote_port: int,
        proxy_port: int,
        root: Path,
        containers: dict[str, str],
    ) -> None:
        self.port, self.remote_port, self.proxy_port = port, remote_port, proxy_port
        self.root, self.containers = root, containers

    def raw(self, path: str, headers: dict[str, str] | None = None) -> tuple[int, str, Any]:
        """The plain listener, with the path sent exactly as written."""
        connection = http.client.HTTPConnection("127.0.0.1", self.proxy_port, timeout=10)
        try:
            connection.request("GET", path, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read().decode(), response.headers
        finally:
            connection.close()

    def get(
        self,
        path: str,
        *,
        trust: bool,
        remote: bool = False,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, str]:
        context = ssl.create_default_context(cafile=str(self.root)) if trust else None
        port = self.remote_port if remote else self.port
        request_headers = dict(headers or {})
        if remote:
            request_headers["Host"] = "video.example."
        request = urllib.request.Request(f"https://127.0.0.1:{port}{path}", headers=request_headers)
        try:
            with urllib.request.urlopen(request, context=context, timeout=10) as response:  # noqa: S310
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def upstream_requests(self, name: str) -> str:
        return docker("logs", self.containers[name]).stdout


@pytest.fixture(scope="module")
def ingress(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Ingress]:
    if shutil.which("docker") is None or docker("info", check=False).returncode != 0:
        pytest.skip("no Docker daemon")
    for image in (CADDY_IMAGE, PYTHON_IMAGE):
        missing = docker("image", "inspect", image, check=False).returncode != 0
        if missing and docker("pull", image, check=False).returncode != 0:
            pytest.skip(f"{image} is not available")
    tag = uuid.uuid4().hex[:8]
    network = f"ve-ingress-test-{tag}"
    containers: dict[str, str] = {}
    docker("network", "create", network)
    try:
        for alias, port in (("api", "8000"), ("worker-gateway", "8100")):
            containers[alias] = docker(
                "run", "-d", "--rm", "--network", network, "--network-alias", alias,
                PYTHON_IMAGE, "python", "-c", UPSTREAM, port,
            ).stdout.strip()  # fmt: skip
        # A stand-in for the built dashboard that the ingress image carries.
        dashboard = tmp_path_factory.mktemp("dashboard")
        (dashboard / "assets").mkdir()
        (dashboard / "index.html").write_text("<title>Video Engines</title>")
        (dashboard / "assets" / "app-abc123.js").write_text("export {};")
        for path in (dashboard, dashboard / "assets"):
            path.chmod(0o755)
        containers["caddy"] = docker(
            "run", "-d", "--rm", "--network", network,
            "-p", "127.0.0.1::443", "-p", "127.0.0.1::8444", "-p", "127.0.0.1::8080",
            "-e", "VE_INGRESS_ADDRESS=127.0.0.1",
            "-v", f"{ROOT / 'infrastructure/caddy/Caddyfile'}:/etc/caddy/Caddyfile:ro",
            "-v", f"{dashboard}:/srv/dashboard:ro",
            CADDY_IMAGE,
        ).stdout.strip()  # fmt: skip
        mapping = ""
        for _ in range(60):
            mapping = docker("port", containers["caddy"], "443").stdout.strip()
            ready = docker(
                "exec", containers["caddy"], "wget", "-q", "-O", "/dev/null",
                "http://127.0.0.1:2019/config/", check=False,
            ).returncode == 0  # fmt: skip
            if mapping and ready:
                break
            time.sleep(0.5)
        port = int(mapping.splitlines()[0].rsplit(":", 1)[1])
        remote_mapping = docker("port", containers["caddy"], "8444").stdout.strip()
        remote_port = int(remote_mapping.splitlines()[0].rsplit(":", 1)[1])
        proxy_mapping = docker("port", containers["caddy"], "8080").stdout.strip()
        proxy_port = int(proxy_mapping.splitlines()[0].rsplit(":", 1)[1])
        root = tmp_path_factory.mktemp("ca") / "root.crt"
        for _ in range(40):  # the root exists once Caddy has issued its first certificate
            exported = subprocess.run(
                ["python3", str(ROOT / "scripts/export_ingress_ca.py"), "--container",
                 containers["caddy"], "--out", str(root), "--address", "127.0.0.1"],
                capture_output=True, text=True,
            )  # fmt: skip
            if exported.returncode == 0:
                break
            time.sleep(0.5)
        assert exported.returncode == 0, exported.stderr
        yield Ingress(port, remote_port, proxy_port, root, containers)
    finally:
        for container in containers.values():
            docker("rm", "-f", container, check=False)
        docker("network", "rm", network, check=False)


def test_a_request_succeeds_with_the_exported_root_and_fails_without_it(ingress: Ingress) -> None:
    status, body = ingress.get("/api/anything", trust=True)
    assert (status, body) == (200, "UPSTREAM /anything")  # the /api prefix is stripped
    with pytest.raises(urllib.error.URLError) as caught:
        ingress.get("/api/anything", trust=False)
    assert isinstance(caught.value.reason, ssl.SSLCertVerificationError)


def test_a_certificate_was_issued_for_the_bare_ip_address(ingress: Ingress) -> None:
    # The handshake carries no server name for an IP address, and the check above passed
    # hostname verification against 127.0.0.1, so the certificate names that address.
    assert ingress.get("/gateway/ready", trust=True) == (200, "UPSTREAM /ready")


def test_each_prefix_reaches_its_own_upstream(ingress: Ingress) -> None:
    ingress.get("/api/only-api", trust=True)
    ingress.get("/gateway/only-gateway", trust=True)
    assert "/only-api" in ingress.upstream_requests("api")
    assert "/only-api" not in ingress.upstream_requests("worker-gateway")
    assert "/only-gateway" in ingress.upstream_requests("worker-gateway")


def test_remote_listener_marks_the_request_and_lan_listener_strips_client_marker(
    ingress: Ingress,
) -> None:
    lan_status, lan_headers = ingress.get(
        "/api/headers", trust=True, headers={"X-VE-Remote-Access": "required"}
    )
    remote_status, remote_headers = ingress.get(
        "/api/headers",
        trust=True,
        remote=True,
        headers={
            "X-VE-Remote-Access": "spoofed",
            "CF-Connecting-IP": "203.0.113.42",
        },
    )

    assert lan_status == 200 and lan_headers.startswith("remote=;client=")
    assert lan_headers.removeprefix("remote=;client=")
    assert remote_status == 200 and remote_headers == "remote=required;client=203.0.113.42"


def test_the_tunnel_listener_accepts_the_name_cloudflared_sends(ingress: Ingress) -> None:
    # cloudflared sends the origin's host name as SNI and the public host name as Host.
    context = ssl.create_default_context(cafile=str(ingress.root))
    with (
        socket.create_connection(("127.0.0.1", ingress.remote_port), timeout=10) as raw,
        context.wrap_socket(raw, server_hostname="ingress") as connection,
    ):
        connection.sendall(
            b"GET /api/headers HTTP/1.1\r\nHost: video.example\r\nConnection: close\r\n\r\n"
        )
        response = b"".join(iter(lambda: connection.recv(4096), b""))
    assert response.startswith(b"HTTP/1.1 200") and b"remote=required" in response


@pytest.mark.parametrize(
    "path",
    [
        "/metrics",
        "/api/metrics",
        "/gateway/metrics",
        "/api/metrics/",
        "/API/METRICS",
        "/api/%6Detrics",
        "/api//metrics",
        "/api/x/../metrics",
        "/gateway/v1/deep/metrics",
    ],
)
def test_metrics_is_never_routed_however_the_path_is_written(ingress: Ingress, path: str) -> None:
    status, body = ingress.get(path, trust=True)
    assert status == 404 and "UPSTREAM" not in body, path
    assert "metrics" not in ingress.upstream_requests("api").lower().replace("%6d", "m"), path
    assert "metrics" not in ingress.upstream_requests("worker-gateway").lower(), path


def test_an_unknown_path_is_a_404_that_reaches_no_upstream(ingress: Ingress) -> None:
    status, _ = ingress.get("/somewhere-else", trust=True)
    assert status == 404
    assert "somewhere-else" not in ingress.upstream_requests("api")
    assert "somewhere-else" not in ingress.upstream_requests("worker-gateway")


def test_the_exported_fingerprint_matches_the_certificate(ingress: Ingress) -> None:
    if shutil.which("openssl") is None:
        pytest.skip("no openssl")
    expected = subprocess.run(
        ["openssl", "x509", "-in", str(ingress.root), "-noout", "-fingerprint", "-sha256"],
        capture_output=True, text=True, check=True,
    ).stdout.split("=", 1)[1].strip()  # fmt: skip
    shown = subprocess.run(
        ["python3", str(ROOT / "scripts/export_ingress_ca.py"), "--container",
         ingress.containers["caddy"], "--out", str(ingress.root.parent / "again.crt")],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    assert f"SHA-256 fingerprint: {expected}" in shown
    assert "update-ca-certificates" in shown and "certutil" in shown


# --- the dashboard and the plain listener for a local reverse proxy ---------------------------


def test_every_listener_serves_the_dashboard_with_its_headers(ingress: Ingress) -> None:
    for remote in (False, True):
        status, body = ingress.get("/", trust=True, remote=remote)
        assert (status, body) == (200, "<title>Video Engines</title>")
    status, body, headers = ingress.raw("/")
    assert (status, body) == (200, "<title>Video Engines</title>")
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["cache-control"] == "no-cache"
    status, _, headers = ingress.raw("/assets/app-abc123.js")
    assert status == 200 and "immutable" in headers["cache-control"]
    status, _, headers = ingress.raw("/assets/gone.js")
    assert status == 404 and "immutable" not in headers.get("cache-control", "")
    for path in ("/../etc/passwd", "/%2e%2e/etc/passwd", "/assets/../../etc/passwd"):
        status, body, _ = ingress.raw(path)
        assert status == 404 and "root:" not in body, path


def test_the_plain_listener_forwards_only_the_owner_api(ingress: Ingress) -> None:
    status, body, _ = ingress.raw("/api/v1/owner/summary")
    assert (status, body) == (200, "UPSTREAM /v1/owner/summary")
    for path in (
        "/api/v1/intake-hidden",
        "/api/v1/assets/hidden",
        "/api/healthz-hidden",
        "/api/v1/owner/../intake-dots",
        "/api/v1/owner/%2e%2e/intake-encoded",
        "/api//v1/intake-slash",
        "/api/v1/ownerless-hidden",
        "/gateway/ready-hidden",
        "/api/v1/owner/metrics",
        "/metrics",
    ):
        status, body, _ = ingress.raw(path)
        assert status == 404 and "UPSTREAM" not in body, path
    seen = ingress.upstream_requests("api") + ingress.upstream_requests("worker-gateway")
    assert "hidden" not in seen
    # Whatever reaches the API stays below the owner prefix as the API reads it.
    for line in ingress.upstream_requests("api").splitlines():
        assert "intake-" not in line or line.split()[-3].startswith("/v1/owner/"), line


def test_the_plain_listener_trusts_the_proxy_for_the_client_address_only(
    ingress: Ingress,
) -> None:
    # The upstream stand-in echoes the two headers the API trusts on this exact path.
    status, body, _ = ingress.raw(
        "/api/v1/owner/headers",
        {"X-VE-Remote-Access": "spoofed", "X-VE-Client-IP": "203.0.113.7"},
    )
    assert (status, body) == (200, "remote=;client=203.0.113.7")
