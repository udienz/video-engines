"""One text that says what is wrong with this installation, to paste to whoever helps.

It is built from an allow list, not by blanking secrets: codes, counts, states and version
numbers only. Free text stays out (scripts, titles, hold reasons, host names, addresses), because
nobody can tell by pattern whether such text holds something private. A code column is checked
too, so text that ended up there is not copied.
"""

import re
from datetime import datetime
from importlib.metadata import version
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api.owner_auth import OwnerOnly
from ve_api.studio import setup as studio_setup
from ve_artifacts import StorageError
from ve_orchestrator import app_settings, credentials

router = APIRouter(prefix="/v1/owner", tags=["owner-support"])

MAX_FAILURES = 20
_CODE = re.compile(r"[A-Za-z0-9_.:/-]{1,80}")

_FAILURES = text(
    """
    SELECT * FROM (
        SELECT a.created_at AS at, 'studio.' || t.kind AS step, a.failure_class,
               a.reason_code AS code, t.status AS now, t.task_id::text AS task
        FROM studio_task_attempt a JOIN studio_task t USING (task_id)
        WHERE a.failure_class IS NOT NULL OR a.reason_code IS NOT NULL
        UNION ALL
        SELECT coalesce(a.finished_at, a.created_at), t.task_class, a.failure_class,
               a.failure_reason_code, t.state, t.id::text
        FROM task_attempt a JOIN task_instance t ON t.id = a.task_id
        WHERE a.failure_class IS NOT NULL
        UNION ALL
        -- Held before any attempt, for example because no worker fits.
        SELECT t.state_changed_at, t.task_class, NULL, t.state_reason_code, t.state, t.id::text
        FROM task_instance t WHERE t.state = 'HOLD' AND t.attempt_count = 0
    ) f ORDER BY at DESC LIMIT :limit
    """
)
_WORKERS = text(
    """
    SELECT w.state, w.last_heartbeat_at AS at,
           coalesce(w.last_heartbeat_at > now() - make_interval(secs => :lease), false) AS alive,
           (SELECT string_agg(c.capability || ':' || c.status, ' ' ORDER BY c.capability)
            FROM worker_capability c WHERE c.worker_id = w.id) AS capabilities
    FROM worker w WHERE w.state <> 'DISABLED' ORDER BY w.created_at LIMIT 50
    """
)
_COUNTS = text(
    """
    SELECT 'studio' AS part, status AS state, count(*) AS n FROM studio_task GROUP BY 2
    UNION ALL SELECT 'production', state, count(*) FROM task_instance GROUP BY 2
    ORDER BY 1, 2
    """
)


class SupportReport(BaseModel):
    text: str


def _code(value: str | None) -> str:
    if value is None:
        return "-"
    return value if _CODE.fullmatch(value) else "(not a code)"


def _when(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC") if value else "never"


def _setting(key: str, value: Any) -> str:
    # Only numbers and switches: an address or a name can be private.
    shown = app_settings.text_of(value) if isinstance(value, bool | int | float) else "changed"
    return f"- {key}: {shown}"


def _section(title: str, lines: list[str], empty: str) -> list[str]:
    return [f"## {title}", "", *(lines or [empty]), ""]


def build(conn: Connection, *, lease_seconds: float, storage_ready: bool) -> str:
    now = conn.execute(text("SELECT now()")).scalar_one()
    schema = conn.scalar(text("SELECT version_num FROM alembic_version"))
    beat = conn.scalar(text("SELECT beat_at FROM service_heartbeat WHERE service = 'orchestrator'"))
    setup = studio_setup.setup(conn, lease_seconds)
    out = [
        "# Video Engines support report",
        "",
        "Codes, counts and states only: no scripts, titles, names, addresses or keys.",
        "What a code means: https://github.com/udienz/video-engines/blob/main/docs/agents/troubleshoot.md",
        "",
        f"- Made: {_when(now)}",
        f"- API version: {version('ve-api')}, database schema: {_code(schema)}",
        f"- Artifact storage: {'ready' if storage_ready else 'NOT READY'}",
        f"- Orchestrator last seen: {_when(beat)}",
        f"- Can make a Video: {'yes' if setup.can_create else 'NO'}",
        "",
    ]
    out += _section("Parts", [f"- {item.key}: {item.state}" for item in setup.items], "None.")
    out += _section(
        "Workers",
        [
            f"- worker {number}: {_code(w.state)}, {'answers' if w.alive else 'SILENT'}, "
            f"last seen {_when(w.at)}, "
            + (" ".join(_code(c) for c in (w.capabilities or "").split()) or "no capability")
            for number, w in enumerate(conn.execute(_WORKERS, {"lease": lease_seconds}), 1)
        ],
        "No worker has registered.",
    )
    out += _section(
        "Tasks by state",
        [f"- {c.part} {_code(c.state)}: {c.n}" for c in conn.execute(_COUNTS)],
        "No tasks yet.",
    )
    out += _section(
        f"Last {MAX_FAILURES} failures",
        [
            f"- {_when(f.at)} | {_code(f.step)} | {_code(f.code)} | {_code(f.failure_class)} | "
            f"task now {_code(f.now)} | {f.task}"
            for f in conn.execute(_FAILURES, {"limit": MAX_FAILURES})
        ],
        "No failures recorded.",
    )
    stored = app_settings.stored(conn)
    out += _section(
        "Settings changed in the dashboard",
        [_setting(key, stored[key]) for key in sorted(stored)],
        "None.",
    )
    refused = credentials.rejected(conn)
    out += _section(
        "Keys saved (names only)",
        [
            # An account or destination key ends with the id of the owner's channel: leave it out.
            f"- {name.partition(':')[0]}{': REFUSED by the service' if name in refused else ''}"
            for name in sorted(credentials.present(conn))
        ],
        "None.",
    )
    return "\n".join(out)


@router.get("/support-report")
def support_report(request: Request, who: OwnerOnly) -> SupportReport:
    """What is wrong here, without anything the owner wrote or any secret."""
    try:
        request.app.state.store.check(writable=())
        storage_ready = True
    except StorageError:
        storage_ready = False
    with request.app.state.engine.connect() as conn:
        return SupportReport(
            text=build(
                conn,
                lease_seconds=request.app.state.execution.lease_seconds,
                storage_ready=storage_ready,
            )
        )
