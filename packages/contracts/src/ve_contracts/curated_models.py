"""Read the repository's pinned M3 assets by catalog ID."""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

_REL = "assets/3d-library/asset-manifest.json"
_LOCAL = Path(__file__).resolve().parents[4] / _REL
_IMAGE = Path("/opt/video-engines") / _REL
ARTIFACT_TYPE = "studio.curated-model"


@cache
def catalog() -> dict[str, dict[str, Any]]:
    path = _IMAGE if _IMAGE.is_file() else _LOCAL
    if not path.is_file():
        return {}
    document = json.loads(path.read_bytes())
    return {
        asset["id"]: {**record, "label": asset["name"], "rights": asset["rights"]}
        for asset in document["assets"]
        for record in asset["files"]
        if record.get("role") == "validated_repacked_glb"
    }


def credit_for(digests: list[str]) -> str:
    return " · ".join(
        r["screen_credit"]
        for r in catalog().values()
        if r.get("screen_credit") and r["sha256"] in digests
    )
