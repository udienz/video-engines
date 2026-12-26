"""Resolve owner-selected template controls and model artifacts for packaging."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from ve_contracts.curated_models import ARTIFACT_TYPE, catalog
from ve_orchestrator.errors import UnprocessableError

_LOCAL = Path(__file__).resolve().parents[5] / "workers/render/remotion/src/three/templates"
_IMAGE = Path("/opt/video-engines/scene-templates")
MODEL_COUNTS = {"model_showcase@1": 1, "scale_comparison@1": 2}
FALLBACK = "Choose an available template and registered model, or keep the current picture."


def enabled() -> bool:
    """On unless the deployment says 0 or false."""
    return os.environ.get("VE_STUDIO_3D_SELECTION", "").strip().lower() not in ("0", "false")


def templates() -> dict[str, Any]:
    source = _IMAGE if _IMAGE.is_dir() else _LOCAL
    entries = (json.loads(path.read_bytes()) for path in sorted(source.glob("*/template.json")))
    result = {}
    for manifest in entries:
        if manifest["id"] == "compose":
            continue
        key = f"{manifest['id']}@{manifest['version']}"
        if key not in MODEL_COUNTS:
            continue  # it draws shapes, and a package never shows those
        result[key] = {**manifest, "model_count": MODEL_COUNTS[key]}
    return result


def available(conn: Connection, video_id: str, provider: str) -> dict[str, Any]:
    rows = conn.execute(
        text(
            "SELECT path, provenance FROM studio_asset WHERE scope_type='video' "
            "AND scope_id=:v AND superseded_by IS NULL ORDER BY path"
        ),
        {"v": video_id},
    )
    refs = {}
    for row in rows:
        mesh = row.provenance.get("outputs", {}).get("model.glb")
        if mesh:
            refs[mesh["sha256"]] = {**mesh, "label": Path(row.path).stem}
        for ref in row.provenance.get("registered_models", []):
            refs[ref["sha256"]] = ref
    curated = {r["sha256"]: r for r in catalog().values()}
    for digest, record in curated.items():
        if record.get("screen_credit") and digest in refs:
            refs[digest]["screen_credit"] = record["screen_credit"]
        imported = conn.execute(
            text(
                "SELECT id, size_bytes FROM artifact WHERE state='PROMOTED' AND "
                "storage_provider=:provider AND artifact_type=:kind AND sha256=:sha "
                "ORDER BY id LIMIT 1"
            ),
            {"provider": provider, "kind": ARTIFACT_TYPE, "sha": digest},
        ).one_or_none()
        if imported and imported.size_bytes == record["bytes"]:
            refs[digest] = {
                "id": str(imported.id),
                "bytes": imported.size_bytes,
                "sha256": digest,
                "label": record["label"],
                "screen_credit": record.get("screen_credit"),
            }
    return refs


def selection(
    template: str,
    params: dict[str, Any],
    digests: list[str],
    refs: dict[str, Any],
    *,
    factual_use_confirmed: bool = False,
) -> dict[str, Any]:
    spec = templates().get(template)
    if spec is None or params.keys() - spec["params"].keys():
        raise UnprocessableError(FALLBACK, code="model.template_invalid")
    for key, value in params.items():
        rule = spec["params"][key]
        if rule["type"] == "string":
            valid = isinstance(value, str) and value in rule["enum"]
        elif rule["type"] == "integer":
            valid = type(value) is int and rule["min"] <= value <= rule["max"]
        else:
            valid = (
                type(value) in (int, float)
                and rule["min"] <= value <= rule["max"]
                and math.isfinite(value)
            )
        if not valid:
            raise UnprocessableError(
                f"{key} is outside the template limits. {FALLBACK}", code="model.parameter_invalid"
            )
    if len(digests) != MODEL_COUNTS.get(template, 0) or any(d not in refs for d in digests):
        raise UnprocessableError(FALLBACK, code="model.missing")
    if any(refs[d].get("screen_credit") for d in digests) and not factual_use_confirmed:
        raise UnprocessableError(
            "Confirm factual, non-promotional use and keep the NASA credit.",
            code="model.rights_confirmation_required",
        )
    return {"template": template, "params": params, "models": [refs[d] for d in digests]}
