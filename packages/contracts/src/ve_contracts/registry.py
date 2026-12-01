"""Access to the canonical JSON Schema files shipped with this package."""

from __future__ import annotations

import json
from functools import cache
from importlib.resources import files
from typing import Any

CONTRACTS = {
    "workflow-definition": (1,),
    "dispatch-message": (1,),
    "artifact-ref": (1,),
    "production-request": (1,),
}


@cache
def load_schema(name: str, version: int) -> dict[str, Any]:
    if version not in CONTRACTS.get(name, ()):
        raise KeyError(f"unknown contract {name} v{version}")
    text = files("ve_contracts").joinpath("schemas", f"{name}.v{version}.schema.json").read_text()
    schema: dict[str, Any] = json.loads(text)
    return schema
