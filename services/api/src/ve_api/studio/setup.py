"""Whether this installation can make a Video at all, before anyone pays for a script.

Answers per part, from recorded rows only. ``missing``: it never reported to this installation, or
no AI connection is saved for the script, so a Video cannot be finished. ``offline``: it worked
here before and may come back, so a request simply waits in the queue. ``unknown``: an optional
part that is not set. Only ``missing`` stops the create form and the schedules.
"""

from typing import Literal

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api import chat_routes
from ve_api.studio import preflight, progress
from ve_orchestrator import app_settings, credentials

Part = Literal["runner", "voice", "render", "qc", "chat", "images"]
State = Literal["ready", "offline", "missing", "unknown"]

CAPABILITIES: dict[Part, str] = {
    "voice": "media.tts",
    "render": "media.render",
    "qc": "media.qc",
}


class SetupItem(BaseModel):
    key: Part
    state: State


class Setup(BaseModel):
    can_create: bool
    items: list[SetupItem]


def _runner(conn: Connection) -> State:
    status = progress.runner_status(conn)
    if status.last_seen_at is None:
        return "missing"
    return "offline" if status.silent else "ready"


def _worker(conn: Connection, capability: str, lease_seconds: float) -> State:
    if preflight.worker_available(conn, lease_seconds, capability):
        return "ready"
    known = conn.scalar(
        text("SELECT EXISTS (SELECT 1 FROM worker_capability WHERE capability = :c)"),
        {"c": capability},
    )
    return "offline" if known else "missing"


def missing_parts(conn: Connection) -> list[str]:
    """What a Video needs and never had here. The caller is a runner, so that part is present."""
    missing: list[str] = [
        key for key, name in CAPABILITIES.items() if _worker(conn, name, 0) == "missing"
    ]
    return missing if _chat(conn) == "ready" else [*missing, "chat"]


def _chat(conn: Connection) -> State:
    """The runner has no model of its own: without a saved connection every script is held."""
    return "ready" if chat_routes.NAME in credentials.present(conn) else "missing"


def _images(conn: Connection) -> State:
    stored = app_settings.stored(conn)
    chosen = stored.get("studio.image.base_url") and stored.get("studio.image.model")
    return "ready" if chosen else "unknown"


def setup(conn: Connection, lease_seconds: float) -> Setup:
    items = [SetupItem(key="runner", state=_runner(conn))]
    items += [
        SetupItem(key=key, state=_worker(conn, capability, lease_seconds))
        for key, capability in CAPABILITIES.items()
    ]
    items += [
        SetupItem(key="chat", state=_chat(conn)),
        SetupItem(key="images", state=_images(conn)),
    ]
    return Setup(can_create=all(item.state != "missing" for item in items), items=items)
