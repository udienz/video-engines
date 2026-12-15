"""Register one reviewed M3 GLB using the configured artifact provider."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ve_api.config import ApiSettings
from ve_api.studio import sculta
from ve_contracts.curated_models import ARTIFACT_TYPE, catalog
from ve_contracts.model import validate
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence.audit import Actor
from ve_persistence.db import make_engine
from ve_shared.config import load_settings


def register(state: Any, asset_id: str, path: Path) -> dict[str, Any]:
    asset = catalog().get(asset_id)
    if asset is None:
        raise ValueError("model.unknown_catalog_id")
    if path.stat().st_size != asset["bytes"]:
        raise ValueError("model.integrity")
    data = path.read_bytes()
    if len(data) != asset["bytes"] or hashlib.sha256(data).hexdigest() != asset["sha256"]:
        raise ValueError("model.integrity")
    count = validate(data)
    return {
        **sculta.publish(
            state,
            Actor("system", "curated-model-import"),
            "model.glb",
            data,
            artifact_type=ARTIFACT_TYPE,
        ),
        "catalog_id": asset_id,
        "triangles": count,
    }


def main() -> None:
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("asset_id", choices=sorted(catalog()))
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    api = load_settings(ApiSettings)
    storage = load_settings(StorageSettings)
    engine = make_engine(api.database_url.get_secret_value())
    try:
        print(
            json.dumps(
                register(
                    SimpleNamespace(engine=engine, store=storage.store(), storage=storage),
                    args.asset_id,
                    args.file,
                )
            )
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
