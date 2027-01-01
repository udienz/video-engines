"""Keep the owner's skills repository installed without a video-engines deploy.

The repository has one folder per skill under ``skills/<name>/``. Each folder is installed like an
import: validated, pinned, and enabled when it passes. A skill whose folder is unchanged is left
alone, and a folder that fails validation or cannot be fetched leaves the previous version running.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from typing import Any

from fastapi import Request
from sqlalchemy import text

from ve_api import skill_lifecycle as lifecycle
from ve_api import skill_routes
from ve_api.skill_lifecycle import SKILL_NAME
from ve_orchestrator import app_settings
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_persistence import audit

log = logging.getLogger(__name__)

PREFIX = "skills/"
_INTERNAL = re.compile(r"^user-invocable:\s*false\s*$", re.MULTILINE | re.IGNORECASE)
ACTOR = audit.Actor("system", "skill-sync")


def configured(app: Any) -> tuple[str, str, int] | None:
    """The repository URL, branch, and interval in minutes, or ``None`` when sync is off."""
    with app.state.engine.connect() as conn:
        stored = app_settings.stored(conn)
    # Not stored: the project's own repository on a real install (a development stack stays offline
    # and deterministic). Stored but empty: the owner turned sync off.
    fallback = "" if app.state.settings.environment == "dev" else app_settings.SKILLS_REPO_DEFAULT
    url = str(stored.get("studio.skills.repo_url", fallback)).strip()
    url = url.removesuffix("/")
    if not url:
        return None
    ref = str(stored.get("studio.skills.repo_ref") or "main")
    return url, ref, int(stored.get("studio.skills.sync_minutes") or 15)


def split(files: dict[str, bytes]) -> dict[str, dict[str, bytes]]:
    """The package files of each skill folder, paths relative to that folder."""
    found: dict[str, dict[str, bytes]] = {}
    for path, data in files.items():
        if not path.startswith(PREFIX):
            continue
        name, _, rest = path[len(PREFIX) :].partition("/")
        if rest and SKILL_NAME.fullmatch(name):
            found.setdefault(name, {})[rest] = data
    return found


def _content_sha(files: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.encode() + b"\0" + hashlib.sha256(files[path]).digest())
    return digest.hexdigest()


def sync(app: Any, *, url: str, ref: str, rejected: dict[str, str] | None = None) -> dict[str, Any]:
    """One pass: fetch the repository and install what changed. Never raises for a bad skill."""
    request = Request({"type": "http", "app": app})
    report: dict[str, Any] = {
        "url": url,
        "ref": ref,
        "installed": [],
        "unchanged": [],
        "removed": [],
        "failed": {},
    }
    files = lifecycle.files_from_zip(skill_routes.fetch_repo(url, ref), whole=True)
    for name, package in sorted(split(files).items()):
        skill_md = package.get("SKILL.md", b"").decode(errors="replace")
        if _INTERNAL.search(skill_md.split("---", 2)[1] if skill_md.startswith("---") else ""):
            continue  # a workflow skill: the runner bundle carries those
        sha = _content_sha(package)
        if rejected is not None and rejected.get(name) == sha:
            report["failed"][name] = "skill.rejected_before"  # same bytes as a refused attempt
            continue
        source = {"kind": "repo", "url": url, "ref": ref, "path": f"{PREFIX}{name}", "sha": sha}
        with app.state.engine.connect() as conn:
            row = conn.execute(
                text("SELECT source, removed_at FROM studio_skill WHERE name = :n"), {"n": name}
            ).one_or_none()
        if row is not None and row.removed_at is not None:
            report["removed"].append(name)  # the owner removed it: it stays removed
            continue
        if row is not None and (row.source or {}).get("sha") == sha:
            report["unchanged"].append(name)
            continue
        try:
            skill_routes._write(
                request,
                name=name,
                files=package,
                source=source,
                actor=ACTOR,
                create=row is None,
                replace_system=True,
            )
            with app.state.engine.connect() as conn:
                newest = conn.execute(
                    text(
                        "SELECT validation->>'status' FROM studio_skill_version "
                        "WHERE skill_name = :n ORDER BY version DESC LIMIT 1"
                    ),
                    {"n": name},
                ).scalar_one_or_none()
            if newest == "validated" or rejected is None:
                report["installed"].append(name)
            else:
                # A version that fails validation is kept in history but never becomes current;
                # do not write the same failing bytes again on every pass.
                rejected[name] = sha
                report["failed"][name] = "skill.validation_failed"
        except (UnprocessableError, ConflictError) as exc:
            report["failed"][name] = exc.code if hasattr(exc, "code") else str(exc)
            if rejected is not None:
                rejected[name] = sha
    return report


def run_if_due(app: Any) -> None:
    """Called from the Studio recovery loop; syncs when the interval has passed."""
    state = app.state.__dict__.setdefault("skill_sync", {"at": 0.0, "report": None})
    setting = configured(app)
    if setting is None:
        return
    url, ref, minutes = setting
    if time.monotonic() - state["at"] < minutes * 60 and state["at"]:
        return
    state["at"] = time.monotonic()
    try:
        rejected = state.setdefault("rejected", {})
        state["report"] = {"ok": True, **sync(app, url=url, ref=ref, rejected=rejected)}
    except (UnprocessableError, OSError) as exc:
        # The previous versions keep running; the report tells the owner why.
        state["report"] = {"ok": False, "url": url, "error": getattr(exc, "code", str(exc))}
        log.warning("Skill sync failed: %s", state["report"]["error"])
