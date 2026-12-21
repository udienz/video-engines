"""Exercise the pinned loader and resolve declared requirements without running package code."""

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

    def error(code: str, message: str) -> None:
        report["status"] = "failed"
        report["findings"].append({"severity": "error", "code": code, "message": message})

    state = request.app.state
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            provenance = root / "provenance.json"
            for item in manifest:
                path = item["path"]
                skill_lifecycle._check_path(path)
                artifact = registry.artifact_row(conn, UUID(item["artifact_id"]))
                if artifact.size_bytes != item["bytes"] or artifact.sha256 != item["sha256"]:
                    error("skill.digest_mismatch", "Restore the original package artifact")
                    return
                raw = storage.readable_path(state.store, artifact.object_key).read_bytes()
                if hashlib.sha256(raw).hexdigest() != item["sha256"]:
                    error("skill.digest_mismatch", "Restore the original package bytes")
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
            refs = metadata["references"]
            for offset in range(0, max(1, len(refs)), skills.MAX_REFERENCES):
                skills.load_skill(
                    root, provenance, name, references=refs[offset : offset + skills.MAX_REFERENCES]
                )
    except skills.SkillError as exc:
        error(exc.code, str(exc))
        return
    except (OSError, NotFoundError, UnprocessableError):
        error(
            "skill.materialize_failed", "Restore missing files or correct conflicting package paths"
        )
        return
    report["smoke"] = {
        "loader": skills.SKILL_CONTRACT_VERSION,
        "digest": skill_lifecycle.digest_of(manifest),
    }
    pins = metadata.setdefault("asset_versions", {})
    for requirement in dict.fromkeys(metadata["dependencies"] + metadata["capabilities"]):
        if requirement.startswith("asset:"):
            slug = requirement.removeprefix("asset:")
            row = asset(conn, slug, pins.get(slug, {}).get("id"))
            if row is None:
                error(
                    "skill.asset_unavailable",
                    f"Restore an approved, licensed version of {slug} in Visual Asset Studio",
                )
                continue
            if any(item["path"] == f"assets/{slug}.{row.format}" for item in manifest):
                error("skill.asset_conflict", f"Remove the duplicate package file for {slug}")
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
            if not valid or pins.get(slug, {}).get("sha256", row.sha256) != row.sha256:
                error("skill.asset_invalid", f"Restore verified asset bytes for {slug}")
                continue
            pins[slug] = {
                "id": str(row.id),
                "sha256": row.sha256,
                "version": row.version,
                "license": row.license_id,
                "attribution": row.attribution,
            }
            report["findings"].append(
                {
                    "severity": "info",
                    "code": "skill.asset_pinned",
                    "message": f"{slug} v{row.version} ({row.license_id})",
                }
            )
        elif not worker_available(
            conn, state.execution.lease_seconds, requirement, online_only=True
        ):
            error(
                "skill.capability_missing",
                f"No online worker provides {requirement}. Restore a compatible trusted worker.",
            )
        else:
            report["findings"].append(
                {"severity": "info", "code": "skill.capability_available", "message": requirement}
            )
