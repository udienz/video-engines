#!/usr/bin/env python3
"""Local OpenAI-compatible image generation server on the Intel iGPU (OpenVINO GenAI).

Serves the contract the Studio runner's ``generate_image.py`` uses:

    GET  /v1/models              -> {"object": "list", "data": [{id, capabilities: {sizes: [...]}}]}
    POST /v1/images/generations  -> {"created": ..., "data": [{"b64_json": ...}]}

plus ``GET /healthz`` (process answers) and ``GET /readyz`` (engine loaded and not wedged; never
generates an image).

Generation is synchronous and serialized: one image at a time, because the GPU is shared with
rendering and TTS on the same host. A second request while one is running gets 503 with
``Retry-After`` instead of queueing behind a minute-long job; the runner treats that as transient.

Recovery: the engine is replaced after repeated failures, and a single generation that runs longer
than ``VE_LOCAL_IMAGE_STUCK_SECONDS`` both fails ``/readyz`` and makes the process exit, so
``restart: unless-stopped`` replaces the wedged GPU process.

Configuration (environment):

    VE_LOCAL_IMAGE_MODEL_DIR     OpenVINO GenAI model folder (required)
    VE_LOCAL_IMAGE_DEVICE        ``GPU`` (default) or ``CPU``
    VE_LOCAL_IMAGE_MODEL_ID      id reported by /v1/models (default ``sd15-local``)
    VE_LOCAL_IMAGE_TOKEN         bearer token clients must send; empty disables auth
    VE_LOCAL_IMAGE_STEPS         default sampling steps (default 20)
    VE_LOCAL_IMAGE_STUCK_SECONDS one generation longer than this makes /readyz fail (default 900)
    VE_LOCAL_IMAGE_MAX_FAILURES  engine failures before the engine is replaced (default 2)
    VE_LOCAL_IMAGE_HOST/PORT     bind address (default 0.0.0.0:8080)

The engine is imported lazily so request handling and validation can be tested without OpenVINO.
"""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MAX_PROMPT = 2000
MIN_SIZE, MAX_SIZE, SIZE_STEP = 64, 1024, 8
DEFAULT_SIZE = (512, 512)
MAX_STEPS = 50
MAX_BODY = 64 * 1024
DEFAULT_STUCK_SECONDS = 900
DEFAULT_MAX_FAILURES = 2
PROGRESS_UNSUPPORTED = "progress is not reported; the request returns when the image is ready"

# Sizes the pipeline renders on the UHD 630 within the measured budget (see the runbook). Portrait
# and landscape pairs are advertised so a scene keeps its orientation instead of being cropped from
# a square. 512x896 and larger were rejected: 284 s and ~9 GiB at 512x896, OOM under the 8 GiB cap.
ADVERTISED_SIZES: tuple[tuple[int, int], ...] = (
    (512, 512),
    (512, 640),
    (640, 512),
    (512, 768),
    (768, 512),
)


class BadRequestError(ValueError):
    """The request cannot be served; ``code`` is the stable client-facing reason."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _size(value: Any) -> tuple[int, int]:
    if value is None:
        return DEFAULT_SIZE
    if not isinstance(value, str) or not re.fullmatch(r"\d{2,4}x\d{2,4}", value):
        raise BadRequestError("invalid_size", "size must look like 512x768")
    width, height = (int(part) for part in value.split("x"))
    for side in (width, height):
        if not MIN_SIZE <= side <= MAX_SIZE or side % SIZE_STEP:
            raise BadRequestError(
                "invalid_size",
                f"each side must be {MIN_SIZE}..{MAX_SIZE} and a multiple of {SIZE_STEP}",
            )
    return width, height


def _int(body: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = body.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise BadRequestError("invalid_parameter", f"{key} must be an integer from {low} to {high}")
    return value


def parse_generation(body: Any, default_steps: int) -> dict[str, Any]:
    """Validate a ``/v1/images/generations`` body; raise ``BadRequestError`` if unservable."""
    if not isinstance(body, dict):
        raise BadRequestError("invalid_body", "body must be a JSON object")
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise BadRequestError("invalid_prompt", "prompt must be a non-empty string")
    if len(prompt) > MAX_PROMPT:
        raise BadRequestError("invalid_prompt", f"prompt is longer than {MAX_PROMPT} characters")
    if body.get("n", 1) != 1:
        raise BadRequestError(
            "unsupported_n", "n must be 1; this server generates one image per request"
        )
    if body.get("response_format", "b64_json") != "b64_json":
        raise BadRequestError("unsupported_response_format", "only b64_json is supported")
    width, height = _size(body.get("size"))
    return {
        "prompt": prompt,
        "model": str(body.get("model") or ""),
        "width": width,
        "height": height,
        "steps": _int(body, "steps", default_steps, 1, MAX_STEPS),
        "seed": _int(body, "seed", -1, -1, 2**31 - 1),
    }


def model_entry(model_id: str) -> dict[str, Any]:
    """One entry of ``GET /v1/models``: the id plus the sizes this backend accepts.

    A client that reads ``capabilities.sizes`` asks for a portrait or landscape size it can render
    instead of a square it has to crop; a client that ignores it keeps asking for whatever it
    wants, and every size below is a multiple of 8 within the accepted range.
    """
    return {
        "id": model_id,
        "object": "model",
        "owned_by": "local",
        "capabilities": {
            "sizes": [f"{width}x{height}" for width, height in ADVERTISED_SIZES],
            "response_formats": ["b64_json"],
            "max_batch": 1,
            "synchronous": True,
        },
    }


def make_engine(
    model_dir: str, device: str, model_id: str
) -> Callable[[dict[str, Any]], tuple[bytes, float]]:
    """Load OpenVINO GenAI once; return a callable producing PNG bytes and seconds."""
    import io

    import openvino_genai as ovg  # imported here so unit tests need no OpenVINO
    from PIL import Image

    pipe = ovg.Text2ImagePipeline(model_dir, device)

    def generate(request: dict[str, Any]) -> tuple[bytes, float]:
        started = time.monotonic()
        result = pipe.generate(
            request["prompt"],
            width=request["width"],
            height=request["height"],
            num_inference_steps=request["steps"],
            rng_seed=request["seed"] if request["seed"] >= 0 else -1,
        )
        buffer = io.BytesIO()
        Image.fromarray(result.data[0]).save(buffer, format="PNG")
        image = buffer.getvalue()
        if not image:
            raise RuntimeError("empty image")
        return image, time.monotonic() - started

    return generate


class Engine:
    """The pipeline plus its recovery state: replace after repeated failures, report wedged."""

    def __init__(
        self,
        factory: Callable[[], Callable[[dict[str, Any]], tuple[bytes, float]]],
        *,
        max_failures: int = DEFAULT_MAX_FAILURES,
        stuck_seconds: int = DEFAULT_STUCK_SECONDS,
    ) -> None:
        self._factory = factory
        self._generate: Callable[[dict[str, Any]], tuple[bytes, float]] | None = None
        self._failures = 0
        self._max_failures = max(1, max_failures)
        self._stuck_seconds = max(1, stuck_seconds)
        self._lock = threading.Lock()
        self._load_lock = threading.Lock()
        self._busy_since: float | None = None
        self.last_error: str = ""

    def ready(self) -> bool:
        """Loaded, and no single generation has been running longer than the stuck timeout."""
        with self._lock:
            if self._generate is None:
                return False
            since = self._busy_since
        return since is None or time.monotonic() - since <= self._stuck_seconds

    def status(self) -> dict[str, Any]:
        """Public state for /healthz and /readyz; the engine's error text stays out."""
        with self._lock:
            since = self._busy_since
            loaded = self._generate is not None
            return {
                "loaded": loaded,
                "busy": since is not None,
                "ready": loaded
                and (since is None or time.monotonic() - since <= self._stuck_seconds),
                "failures": self._failures,
            }

    def warm(self) -> None:
        """Load the pipeline if it is not loaded; outside the lock, so /readyz answers meanwhile."""
        with self._lock:
            if self._generate is not None:
                return
        with self._load_lock:
            with self._lock:
                if self._generate is not None:
                    return
            engine = self._factory()
            with self._lock:
                self._generate = engine
                self._failures = 0

    def run(self, request: dict[str, Any]) -> tuple[bytes, float]:
        self.warm()
        with self._lock:
            self._busy_since = time.monotonic()
            generate = self._generate
        if generate is None:  # warm() above guarantees one; a reload raced it away
            with self._lock:
                self._busy_since = None
            self.failed("the engine is not loaded")
            raise RuntimeError("the engine is not loaded")
        try:
            image, seconds = generate(request)
        except BaseException as exc:
            self.failed(f"{type(exc).__name__}: {exc}")
            raise
        with self._lock:
            self._busy_since = None
            self._failures = 0
        return image, seconds

    def failed(self, reason: str) -> None:
        """Count a failure; after ``max_failures`` the engine is dropped and reloaded next time.

        A wedged GPU context (``ErrorDeviceLost``) leaves nothing to reset from Python, so the
        replacement is a fresh pipeline; when even that cannot load, ``/readyz`` fails and the
        container health check restarts the process.
        """
        with self._lock:
            self._busy_since = None
            self._failures += 1
            self.last_error = reason[:300]
            if self._failures >= self._max_failures:
                self._generate = None

    def stuck(self) -> bool:
        """A single generation has been running longer than the stuck timeout."""
        with self._lock:
            since = self._busy_since
        return since is not None and time.monotonic() - since > self._stuck_seconds


class Handler(BaseHTTPRequestHandler):
    server_version = "ve-image-local/2"
    protocol_version = "HTTP/1.1"

    # Set on the class by make_server.
    engine: Engine
    model_id: str = "sd15-local"
    token: str = ""
    default_steps: int = 20
    device: str = "GPU"
    busy = threading.Lock()

    def log_message(self, fmt: str, *args: Any) -> None:
        # One line per request without prompts or tokens.
        print(f"{self.address_string()} {fmt % args}", flush=True)

    def _send(
        self, status: int, payload: dict[str, Any], headers: dict[str, str] | None = None
    ) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _error(
        self, status: int, code: str, message: str, headers: dict[str, str] | None = None
    ) -> None:
        self._send(status, {"error": {"code": code, "message": message}}, headers)

    def _authorized(self) -> bool:
        if not self.token:
            return True
        return self.headers.get("Authorization", "") == f"Bearer {self.token}"

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/healthz", "/readyz"):
            # healthz: the process answers. readyz: the engine is loaded, warm and not wedged.
            if path == "/readyz" and not self.engine.ready():
                self._error(503, "not_ready", "the engine is loading or wedged")
                return
            self._send(200, {"status": "ok", **self.engine.status()})
            return
        if not self._authorized():
            self._error(401, "unauthorized", "bearer token required")
            return
        if path == "/v1/models":
            self._send(200, {"object": "list", "data": [model_entry(self.model_id)]})
            return
        self._error(404, "not_found", "unknown endpoint")

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if not self._authorized():
            self._error(401, "unauthorized", "bearer token required")
            return
        if path != "/v1/images/generations":
            self._error(404, "not_found", "unknown endpoint")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._error(400, "invalid_body", "bad Content-Length")
            return
        if length <= 0 or length > MAX_BODY:
            self._error(413, "invalid_body", f"body must be 1..{MAX_BODY} bytes")
            return
        try:
            body = json.loads(self.rfile.read(length))
            request = parse_generation(body, self.default_steps)
        except ValueError as exc:  # BadRequestError and json.JSONDecodeError
            code = getattr(exc, "code", "invalid_json")
            self._error(400, code, str(getattr(exc, "message", exc)))
            return
        if not self.engine.ready():
            self._error(503, "not_ready", "the engine is loading or wedged", {"Retry-After": "30"})
            return
        if not self.busy.acquire(blocking=False):
            self._error(503, "busy", "another image is generating", {"Retry-After": "60"})
            return
        try:
            image, seconds = self.engine.run(request)
        except MemoryError:
            self._error(507, "out_of_memory", "not enough memory to generate the image")
            return
        except Exception as exc:
            print(f"generation failed: {type(exc).__name__}: {exc}", flush=True)
            self._error(500, "generation_failed", "the engine could not generate the image")
            return
        finally:
            self.busy.release()
        self._send(
            200,
            {
                "created": int(time.time()),
                "output_format": "png",
                "data": [{"b64_json": base64.b64encode(image).decode()}],
            },
            {
                "X-VE-Backend": "openvino-genai",
                "X-VE-Device": self.device,
                "X-VE-Model": self.model_id,
                "X-VE-Seconds": f"{seconds:.2f}",
                "X-VE-Seed": str(request["seed"]),
                "X-VE-Steps": str(request["steps"]),
                "X-VE-Size": f"{request['width']}x{request['height']}",
            },
        )


def make_server(
    engine: Engine,
    *,
    model_id: str,
    token: str,
    device: str,
    default_steps: int,
    host: str,
    port: int,
) -> ThreadingHTTPServer:
    """Build the HTTP server with a concrete engine; the unit tests call this with a fake."""
    handler = type(
        "BoundHandler",
        (Handler,),
        {
            "engine": engine,
            "model_id": model_id,
            "token": token,
            "device": device,
            "default_steps": default_steps,
            "busy": threading.Lock(),
        },
    )
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def watch_stuck(engine: Engine, interval: int) -> None:
    """Exit the process when one generation has been running past the stuck timeout.

    Docker restarts the container (``restart: unless-stopped``), which is the only way to clear a
    GPU context that no longer answers: Python cannot reset it, and an unhealthy status alone does
    not restart anything outside Swarm.
    """
    while True:
        time.sleep(interval)
        if engine.stuck():
            print("a generation is stuck; exiting so the container restarts", flush=True)
            os._exit(1)


def main() -> int:
    model_dir = os.environ.get("VE_LOCAL_IMAGE_MODEL_DIR", "")
    if not model_dir or not os.path.isdir(model_dir):
        print("VE_LOCAL_IMAGE_MODEL_DIR must point at an OpenVINO GenAI model folder", flush=True)
        return 2
    device = os.environ.get("VE_LOCAL_IMAGE_DEVICE", "GPU")
    model_id = os.environ.get("VE_LOCAL_IMAGE_MODEL_ID", "sd15-local")
    token = os.environ.get("VE_LOCAL_IMAGE_TOKEN", "")
    steps = int(os.environ.get("VE_LOCAL_IMAGE_STEPS", "20"))
    host = os.environ.get("VE_LOCAL_IMAGE_HOST", "0.0.0.0")  # noqa: S104 - inside the container
    port = int(os.environ.get("VE_LOCAL_IMAGE_PORT", "8080"))
    stuck = int(os.environ.get("VE_LOCAL_IMAGE_STUCK_SECONDS", str(DEFAULT_STUCK_SECONDS)))
    max_failures = int(os.environ.get("VE_LOCAL_IMAGE_MAX_FAILURES", str(DEFAULT_MAX_FAILURES)))
    print(f"loading {model_id} from {model_dir} on {device}", flush=True)
    engine = Engine(
        lambda: make_engine(model_dir, device, model_id),
        max_failures=max_failures,
        stuck_seconds=stuck,
    )
    server = make_server(
        engine,
        model_id=model_id,
        token=token,
        device=device,
        default_steps=steps,
        host=host,
        port=port,
    )
    print(f"listening on {host}:{port}", flush=True)
    # Load the pipeline in the background so /readyz turns 200 when the GPU is actually ready,
    # instead of waiting for the first request (the Docker health check reads /readyz).
    threading.Thread(target=engine.warm, daemon=True).start()
    threading.Thread(target=watch_stuck, args=(engine, max(10, stuck // 10)), daemon=True).start()
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
