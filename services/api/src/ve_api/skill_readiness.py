"""Resolve and verify what a skill needs, using the registries the engine already has.

Readiness is a claim about the running system, so every check reads the same authoritative
records a production would read: the artifact store for the package bytes, the visual asset
registry for licensed versions, and the live worker capability rows for what a worker can draw.
Nothing here runs package code, resolves a dependency from a package-declared command, or installs
anything on a host.

A missing dependency is resolved before it is reported: an ``asset:<slug>`` is pinned to the
approved, licensed version that already exists, and a capability or template the installed
workers already prove is accepted as available. Only what the registries genuinely cannot supply
becomes an actionable finding for the owner, with the recovery step beside it.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import Connection, text

from ve_api import skill_lifecycle
from ve_api.studio.preflight import worker_available
from ve_api.visual_assets import registry, skills, storage, validation
from ve_orchestrator.errors import NotFoundError, UnprocessableError

ASSET_PREFIX = "asset:"
TEMPLATE_PREFIX = "template:"


def asset(conn: Connection, slug: str, version: str | None) -> Any:
    """An explicit slug is never replaced with a similar asset or a different pinned version."""
    return conn.execute(
        text(
            "SELECT v.id, v.sha256, v.format, v.version, s.license_id, s.attribution, "
            "x.object_key, x.size_bytes FROM visual_asset a "
            "JOIN visual_asset_version v ON v.asset_id=a.id "
            "JOIN visual_asset_source s ON s.id=v.source_id "
            "JOIN artifact x ON x.id=v.artifact_id AND x.state='PROMOTED' AND x.sha256=v.sha256 "
            "WHERE a.slug=:slug AND v.status='approved' AND s.verification_status='verified' "
            "AND s.commercial_use AND s.derivative_allowed AND s.license_id IS NOT NULL "
            "AND (CAST(:version AS uuid) IS NULL OR v.id=CAST(:version AS uuid)) "
            "AND NOT EXISTS (SELECT 1 FROM visual_asset_validation t WHERE t.version_id=v.id "
            "AND t.result='fail') ORDER BY v.version DESC LIMIT 1"
        ),
        {"slug": slug, "version": version},
    ).one_or_none()


def requirement(name: str) -> tuple[str, str]:
    """``(kind, target)`` for one declared requirement.

    ``asset:<slug>`` names a registered asset, ``template:<name>`` names a Studio animation
    template a render worker must draw, and anything else is a worker capability name.
    """
    if name.startswith(ASSET_PREFIX):
        return "asset", name.removeprefix(ASSET_PREFIX)
    if name.startswith(TEMPLATE_PREFIX):
        return "template", name.removeprefix(TEMPLATE_PREFIX)
    return "capability", name


def drawn_templates(conn: Connection, lease_seconds: float) -> set[str]:
    """Every template the live render workers say they can draw, across backends."""
    rows = conn.execute(
        text(
            "SELECT c.details FROM worker_capability c JOIN worker w ON w.id = c.worker_id "
            "WHERE c.capability LIKE 'media.render%' AND c.status = 'validated' "
            "AND w.state IN ('ONLINE', 'DRAINING') "
            "AND w.last_heartbeat_at > now() - make_interval(secs => :lease)"
        ),
        {"lease": lease_seconds},
    ).scalars()
    found: set[str] = set()
    for details in rows:
        if not isinstance(details, dict):
            continue
        for value in details.get("templates") or ():
            found.add(str(value))
        for values in (details.get("renderer_templates") or {}).values():
            found.update(str(value) for value in values or ())
    return found


def _pinned(conn: Connection, slug: str, pin: dict[str, Any]) -> tuple[bool, str]:
    row = asset(conn, slug, pin.get("id"))
    if row is None:
        return False, f"No approved, licensed copy of {slug} is registered"
    if row.sha256 != pin.get("sha256"):
        return False, f"The approved version of {slug} no longer matches the pinned digest"
    return True, f"v{row.version} ({row.license_id})"


def _requirements(
    conn: Connection, metadata: dict[str, Any], lease_seconds: float
) -> list[dict[str, Any]]:
    """One entry per declared requirement with the live answer from the registries."""
    pins = metadata.get("asset_versions") or {}
    templates = drawn_templates(conn, lease_seconds)
    out: list[dict[str, Any]] = []
    for name in dict.fromkeys(metadata["dependencies"] + metadata["capabilities"]):
        kind, target = requirement(name)
        if kind == "asset":
            ok, detail = _pinned(conn, target, pins.get(target, {}))
            recovery = (
                f"Approve a verified, licensed version of {target} in Visual Asset Studio "
                f"and validate the skill again."
                if not ok
                else ""
            )
        elif kind == "template":
            ok = target in templates
            detail = (
                "advertised by a live render worker" if ok else "no live render worker draws it"
            )
            recovery = "" if ok else f"Start a render worker whose image carries {target}."
        else:
            ok = worker_available(conn, lease_seconds, target, online_only=True)
            detail = "proven by a live worker" if ok else "no online worker proves it"
            recovery = "" if ok else f"Start a trusted worker that proves {target}."
        out.append(
            {
                "name": name,
                "kind": kind,
                "status": "ok" if ok else "missing",
                "detail": detail,
                "recovery": recovery,
            }
        )
    return out


def prepare(
    conn: Connection,
    metadata: dict[str, Any],
    *,
    lease_seconds: float,
) -> list[dict[str, Any]]:
    """Resolve dependencies before they are checked, so a resolvable one never blocks import.

    Pins a registered asset version into the version metadata. Returns the requirement list.
    """
    pins = metadata.setdefault("asset_versions", {})
    for name in dict.fromkeys(metadata["dependencies"] + metadata["capabilities"]):
        kind, target = requirement(name)
        if kind != "asset":
            continue
        row = asset(conn, target, pins.get(target, {}).get("id"))
        if row is None:
            continue
        pins[target] = {
            "id": str(row.id),
            "sha256": row.sha256,
            "version": row.version,
            "license": row.license_id,
            "attribution": row.attribution,
        }
    return _requirements(conn, metadata, lease_seconds)


def live(
    conn: Connection,
    metadata: dict[str, Any],
    validation_record: dict[str, Any],
    *,
    lease_seconds: float,
) -> dict[str, Any]:
    """The current readiness of a stored version, without trusting a stale earlier answer.

    A package that failed its own validation never becomes ready; a validated package is ready
    only while every requirement still answers yes right now.
    """
    stored = validation_record.get("readiness") or {}
    checks = dict(stored.get("checks") or {})
    if validation_record.get("status") != "validated":
        return {
            "ready": False,
            "checks": checks,
            "requirements": _requirements(conn, metadata, lease_seconds),
            "recovery": list(stored.get("recovery") or []),
        }
    requirements = _requirements(conn, metadata, lease_seconds)
    missing = [item for item in requirements if item["status"] != "ok"]
    checks["assets"] = (
        "failed" if any(item["kind"] == "asset" for item in missing) else checks.get("assets", "ok")
    )
    checks["capabilities"] = (
        "failed"
        if any(item["kind"] != "asset" for item in missing)
        else checks.get("capabilities", "ok")
    )
    recovery = list(stored.get("recovery") or [])
    known = {item["code"] for item in recovery}
    for item in missing:
        code = "skill.asset_unavailable" if item["kind"] == "asset" else "skill.capability_missing"
        if code not in known:
            recovery.append({"code": code, "message": item["recovery"]})
    return {
        "ready": bool(missing == [] and all(v == "ok" for v in checks.values())),
        "checks": checks,
        "requirements": requirements,
        "recovery": recovery,
    }


def check(
    request: Request,
    conn: Connection,
    name: str,
    manifest: list[dict[str, Any]],
    metadata: dict[str, Any],
    report: dict[str, Any],
) -> None:
    if report["status"] != "validated":
        return

    state = request.app.state
    lease = state.execution.lease_seconds
    readiness: dict[str, Any] = {"checks": {}, "requirements": [], "recovery": []}

    def error(code: str, message: str, check: str, recovery: str) -> None:
        report["status"] = "failed"
        report["findings"].append({"severity": "error", "code": code, "message": message})
        readiness["checks"][check] = "failed"
        readiness["recovery"].append({"code": code, "message": recovery})

    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            provenance = root / "provenance.json"
            for item in manifest:
                path = item["path"]
                skill_lifecycle._check_path(path)
                artifact = registry.artifact_row(conn, UUID(item["artifact_id"]))
                if artifact.size_bytes != item["bytes"] or artifact.sha256 != item["sha256"]:
                    error(
                        "skill.digest_mismatch",
                        "Restore the original package artifact",
                        "package",
                        "Import the package again; the stored bytes no longer match the manifest.",
                    )
                    report["readiness"] = readiness
                    return
                raw = storage.readable_path(state.store, artifact.object_key).read_bytes()
                if hashlib.sha256(raw).hexdigest() != item["sha256"]:
                    error(
                        "skill.digest_mismatch",
                        "Restore the original package bytes",
                        "package",
                        "Import the package again; the stored bytes no longer match the manifest.",
                    )
                    report["readiness"] = readiness
                    return
                target = root / name / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
                if path == "SKILL.md":
                    provenance.write_text(
                        json.dumps(
                            {"files": {f"content/.claude/skills/{name}/SKILL.md": item["sha256"]}}
                        )
                    )
            readiness["checks"]["package"] = "ok"
            refs = metadata["references"]
            for offset in range(0, max(1, len(refs)), skills.MAX_REFERENCES):
                skills.load_skill(
                    root, provenance, name, references=refs[offset : offset + skills.MAX_REFERENCES]
                )
    except skills.SkillError as exc:
        error(
            exc.code,
            str(exc),
            "loader",
            "Import the package again with its supporting files.",
        )
        report["readiness"] = readiness
        return
    except (OSError, NotFoundError, UnprocessableError):
        error(
            "skill.materialize_failed",
            "Restore missing files or correct conflicting package paths",
            "package",
            "Import the package again with unique, relative file paths.",
        )
        report["readiness"] = readiness
        return
    readiness["checks"]["loader"] = "ok"
    report["smoke"] = {
        "loader": skills.SKILL_CONTRACT_VERSION,
        "digest": skill_lifecycle.digest_of(manifest),
    }

    requirements = prepare(conn, metadata, lease_seconds=lease)
    pins = metadata["asset_versions"]
    for item in requirements:
        kind, target = requirement(item["name"])
        if kind == "asset":
            row = asset(conn, target, pins.get(target, {}).get("id"))
            if row is None:
                error(
                    "skill.asset_unavailable",
                    f"No approved, licensed copy of {target} is registered",
                    "assets",
                    f"Approve a verified, licensed version of {target} in Visual Asset Studio.",
                )
                continue
            if any(entry["path"] == f"assets/{target}.{row.format}" for entry in manifest):
                error(
                    "skill.asset_conflict",
                    f"Remove the duplicate package file for {target}",
                    "assets",
                    f"The package already carries assets/{target}.{row.format}. "
                    "Delete it so the pinned registry version is used.",
                )
                continue
            limits = state.visual
            try:
                path = storage.readable_path(state.store, row.object_key)
                valid = (
                    storage.measure(path) == (row.sha256, row.size_bytes)
                    and validation.inspect(
                        path,
                        declared=row.format,
                        max_bytes=limits.max_item_bytes,
                        max_pixels=limits.max_image_pixels,
                        max_texture=limits.max_texture_dimension,
                        max_svg_bytes=limits.max_svg_bytes,
                    ).safe
                )
            except OSError:
                valid = False
            if not valid or pins.get(target, {}).get("sha256", row.sha256) != row.sha256:
                error(
                    "skill.asset_invalid",
                    f"The stored bytes of {target} are no longer safe",
                    "assets",
                    f"Quarantine and import {target} again in Visual Asset Studio.",
                )
                continue
            report["findings"].append(
                {
                    "severity": "info",
                    "code": "skill.asset_pinned",
                    "message": f"{target} v{row.version} ({row.license_id})",
                }
            )
        elif item["status"] != "ok":
            error(
                "skill.capability_missing",
                f"No live worker provides {target}",
                "templates" if kind == "template" else "capabilities",
                item["recovery"],
            )
        else:
            report["findings"].append(
                {
                    "severity": "info",
                    "code": "skill.capability_available",
                    "message": item["name"],
                }
            )
    if readiness["checks"].get("assets") != "failed":
        readiness["checks"]["assets"] = "ok"
    if readiness["checks"].get("capabilities") != "failed":
        readiness["checks"]["capabilities"] = "ok"
    readiness["requirements"] = requirements
    report["readiness"] = readiness
