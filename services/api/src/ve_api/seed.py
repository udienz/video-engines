"""Fill a new installation with what the Studio needs before the first Video.

The files ship with the image, so nobody has to load them by hand: the format presets, the
credentials the Studio uses in its own process, the workflow definitions, and the two intake
settings that name them. It runs at every API start and after the owner bootstrap.

Only what was never there is added. A preset, workflow, setting or credential that exists, also
one the owner changed, deactivated or revoked, stays as it is; ``ve_api.studio.presets sync`` and
``ve_api.workflows publish`` remain the way to take a newer version of a file.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from sqlalchemy import Engine, text

from ve_api import auth_state, workflows
from ve_api.config import ApiSettings
from ve_api.inventory_producers import enroll_producer
from ve_api.studio.presets import sync_presets
from ve_api.submitters import enroll_submitter
from ve_orchestrator import app_settings
from ve_persistence import audit

log = logging.getLogger(__name__)

SYSTEM = audit.Actor("system", "first-start")
SEED_LOCK = 0x53454544
STUDIO = "studio"
WORKFLOW_KEY = "production-master"
RENDER_WORKFLOW_KEY = "production-render"
# The siblings are the ones a handoff names itself (ve_api.studio.animation, ve_api.intake).
WORKFLOWS = (
    WORKFLOW_KEY,
    RENDER_WORKFLOW_KEY,
    "production-render-animation",
    "production-render-3d",
)

_IMAGE = Path("/opt/video-engines")
_LOCAL = Path(__file__).resolve().parents[4]


def _shipped(relative: str) -> Path:
    folder = _IMAGE / relative
    return folder if folder.is_dir() else _LOCAL / relative


def run(engine: Engine, settings: ApiSettings) -> dict[str, list[str]]:
    """Add what is missing and return its names. Repeating it changes nothing."""
    added: dict[str, list[str]] = {
        "presets": [],
        "credentials": [],
        "workflows": [],
        "settings": [],
    }
    with engine.begin() as conn:
        # One API process at a time; the workflows below are published while this one is held.
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SEED_LOCK})
        added["presets"] = sync_presets(
            conn, _shipped("runner/config/presets"), "shipped", only_missing=True
        )["added"]
        # Studio sends in process and only looks the credential up, so the token is never used.
        if not conn.execute(
            text("SELECT 1 FROM submitter_credential WHERE name = :n"), {"n": STUDIO}
        ).first():
            enroll_submitter(conn, STUDIO)
            added["credentials"].append("submitter")
        if not conn.execute(
            text("SELECT 1 FROM inventory_credential WHERE producer = :n"), {"n": STUDIO}
        ).first():
            enroll_producer(conn, STUDIO)
            added["credentials"].append("inventory")
        owner = auth_state.workflow_owner(conn, settings)
        # An intake that already names a workflow belongs to the operator, siblings included: a new
        # definition would change which worker a bundle goes to. Without an owner nobody could see
        # the workflows, so they wait for the bootstrap.
        if owner is not None and not app_settings.effective(
            conn, "intake.workflow_key", settings.intake_workflow_key
        ):
            added["workflows"] = _publish_missing(engine, owner)
            wanted = {"intake.workflow_key": WORKFLOW_KEY}
            if not app_settings.effective(
                conn, "intake.render_workflow_key", settings.intake_render_workflow_key
            ):
                wanted["intake.render_workflow_key"] = RENDER_WORKFLOW_KEY
            for key, value in wanted.items():
                app_settings.put(conn, key, value, actor=SYSTEM)
                added["settings"].append(key)
    if any(added.values()):
        log.info("installation defaults added", extra={"fields": added})
    return added


def _publish_missing(engine: Engine, owner: str) -> list[str]:
    with engine.connect() as conn:
        present = set(conn.execute(text("SELECT key FROM workflow_definition")).scalars())
    missing = [key for key in WORKFLOWS if key not in present]
    for key in missing:
        definition = json.loads((_shipped("config/workflows") / f"{key}.json").read_text("utf-8"))
        workflows.publish(engine, key, definition, owner)
    return missing
