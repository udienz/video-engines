"""HTTP clients for the Worker Gateway and the node's dispatch agent."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

TRANSFER_CHUNK = 1024 * 1024


class GatewayError(Exception):
    """The Gateway refused a call. ``code`` is its stable error code."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message

    @property
    def is_stale(self) -> bool:
        """The execution was replaced, fenced, or never belonged to this worker."""
        return self.code in (
            "attempt.stale",
            "attempt.not_assigned",
            "attempt.lease_expired",
            "footage.stale",
        )


def _raise_for(response: httpx.Response) -> None:
    if response.is_success:
        return
    try:
        error = response.json()["error"]
        raise GatewayError(response.status_code, error["code"], error["message"])
    except (ValueError, KeyError, TypeError):
        raise GatewayError(response.status_code, "http.error", response.text[:200]) from None


class Gateway:
    def __init__(
        self,
        base_url: str,
        token: str,
        timeout: float,
        handoff_timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url.rstrip("/") + "/v1",
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
            transport=transport,
        )
        self._timeout = timeout
        self._handoff_timeout = handoff_timeout or timeout

    def close(self) -> None:
        self._http.close()

    def _post(
        self, path: str, body: dict[str, Any] | None = None, timeout: float | None = None
    ) -> Any:
        if timeout is None:
            response = self._http.post(path, json=body or {})
        else:
            response = self._http.post(path, json=body or {}, timeout=timeout)
        _raise_for(response)
        return response.json() if response.content else None

    def register(
        self, max_concurrency: int, capabilities: list[dict[str, Any]], runtime: dict[str, Any]
    ) -> dict[str, Any]:
        result: dict[str, Any] = self._post(
            "/workers/register",
            {"max_concurrency": max_concurrency, "capabilities": capabilities, "runtime": runtime},
        )
        return result

    def worker_heartbeat(
        self, telemetry: dict[str, Any], capabilities: list[dict[str, Any]] | None = None
    ) -> None:
        body: dict[str, Any] = {"telemetry": telemetry}
        if capabilities is not None:
            body["capabilities"] = capabilities
        self._post("/workers/heartbeat", body)

    def next_assignment(self, wait_seconds: float) -> dict[str, Any] | None:
        """Block until an attempt is placed on this worker. None means none came in time."""
        response = self._http.get(
            "/assignments/next",
            params={"wait": wait_seconds},
            timeout=wait_seconds + self._timeout,
        )
        if response.status_code == 204:
            return None
        _raise_for(response)
        message: dict[str, Any] = response.json()
        return message

    def download_input(
        self, attempt_id: str, generation: int, name: str, destination: Path
    ) -> None:
        """Stream a declared input into ``destination``. The caller verifies size and hash."""
        with self._http.stream(
            "GET",
            f"/attempts/{attempt_id}/inputs/{name}",
            headers={"X-VE-Generation": str(generation)},
            timeout=self._handoff_timeout,
        ) as response:
            if not response.is_success:
                response.read()
                _raise_for(response)
            with destination.open("wb") as writing:
                for chunk in response.iter_bytes(TRANSFER_CHUNK):
                    writing.write(chunk)

    def upload_staged(
        self, attempt_id: str, generation: int, slot: str, source: Path, size: int, sha256: str
    ) -> dict[str, Any]:
        """Stream an output into the attempt's staging area. Repeating it is harmless."""

        def chunks() -> Iterator[bytes]:
            with source.open("rb") as reading:
                while chunk := reading.read(TRANSFER_CHUNK):
                    yield chunk

        response = self._http.put(
            f"/attempts/{attempt_id}/staged/{slot}",
            content=chunks(),
            headers={
                "X-VE-Generation": str(generation),
                "X-VE-SHA256": sha256,
                "Content-Length": str(size),
                "Content-Type": "application/octet-stream",
            },
            timeout=self._handoff_timeout,
        )
        _raise_for(response)
        result: dict[str, Any] = response.json()
        return result

    # --- footage: a worker downloads what the control plane searched for -------------------

    def next_footage(self, wait_seconds: float) -> dict[str, Any] | None:
        """Block until a searched request can be claimed. None means none came in time."""
        response = self._http.get(
            "/footage/next", params={"wait": wait_seconds}, timeout=wait_seconds + self._timeout
        )
        if response.status_code == 204:
            return None
        _raise_for(response)
        claim: dict[str, Any] = response.json()
        return claim

    def _footage_post(
        self, request_id: str, generation: int, path: str, body: dict[str, Any] | None = None
    ) -> Any:
        response = self._http.post(
            f"/footage/{request_id}/{path}",
            json=body or {},
            headers={"X-VE-Generation": str(generation)},
        )
        _raise_for(response)
        return response.json() if response.content else None

    def footage_heartbeat(self, request_id: str, generation: int) -> None:
        self._footage_post(request_id, generation, "heartbeat")

    def upload_footage_file(
        self, request_id: str, generation: int, item_id: str, hit_index: int, data: bytes
    ) -> dict[str, Any]:
        """Send one downloaded file. The control plane keeps it only if the bytes check out."""
        response = self._http.put(
            f"/footage/{request_id}/files/{item_id}/{hit_index}",
            content=data,
            headers={
                "X-VE-Generation": str(generation),
                "Content-Type": "application/octet-stream",
            },
            timeout=self._handoff_timeout,
        )
        _raise_for(response)
        result: dict[str, Any] = response.json()
        return result

    def report_footage_item(
        self,
        request_id: str,
        generation: int,
        item_id: str,
        code: str | None = None,
        message: str | None = None,
    ) -> None:
        self._footage_post(
            request_id, generation, f"items/{item_id}", {"code": code, "message": message}
        )

    def complete_footage(self, request_id: str, generation: int) -> str:
        return str(self._footage_post(request_id, generation, "complete")["state"])

    def claim(self, attempt_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self._post(f"/attempts/{attempt_id}/claim")
        return result

    def start(self, attempt_id: str, generation: int) -> None:
        self._post(f"/attempts/{attempt_id}/start", {"generation": generation})

    def heartbeat(self, attempt_id: str, generation: int) -> dict[str, Any]:
        result: dict[str, Any] = self._post(
            f"/attempts/{attempt_id}/heartbeat", {"generation": generation}
        )
        return result

    def progress(self, attempt_id: str, generation: int, phase: str, percent: float | None) -> None:
        self._post(
            f"/attempts/{attempt_id}/progress",
            {"generation": generation, "phase": phase, "percent": percent},
        )

    def hand_off(self, attempt_id: str, generation: int, artifact: dict[str, Any]) -> str:
        result = self._post(
            f"/attempts/{attempt_id}/artifacts",
            {"generation": generation, **artifact},
            timeout=self._handoff_timeout,
        )
        return str(result["artifact_id"])

    def complete(self, attempt_id: str, generation: int, outputs: dict[str, str]) -> str:
        result = self._post(
            f"/attempts/{attempt_id}/complete", {"generation": generation, "outputs": outputs}
        )
        return str(result["task_state"])

    def fail(
        self,
        attempt_id: str,
        generation: int,
        failure_class: str,
        reason_code: str,
        detail: dict[str, Any] | None = None,
    ) -> str:
        result = self._post(
            f"/attempts/{attempt_id}/fail",
            {
                "generation": generation,
                "failure_class": failure_class,
                "reason_code": reason_code,
                "detail": detail,
            },
        )
        return str(result["task_state"])

    def cancelled(self, attempt_id: str, generation: int) -> str:
        result = self._post(f"/attempts/{attempt_id}/cancelled", {"generation": generation})
        return str(result["task_state"])


class Agent:
    def __init__(self, base_url: str, node_token: str, timeout: float) -> None:
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {node_token}"},
            timeout=timeout,
        )
        self._timeout = timeout

    def close(self) -> None:
        self._http.close()

    def wake(self, worker_id: str, wait_seconds: float) -> dict[str, Any] | None:
        """Block until the agent has a wake-up for this worker. None means none came in time."""
        response = self._http.get(
            "/v1/wake",
            params={"worker_id": worker_id, "wait": wait_seconds},
            timeout=wait_seconds + self._timeout,
        )
        if response.status_code == 204:
            return None
        _raise_for(response)
        message: dict[str, Any] = response.json()
        return message
