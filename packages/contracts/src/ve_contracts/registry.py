"""Access to the canonical JSON Schema files shipped with this package."""

from __future__ import annotations

import json
from functools import cache
from importlib.resources import files
from typing import Any

CONTRACTS = {
    "workflow-definition": (1, 2),
    "dispatch-message": (1,),
    "artifact-ref": (1,),
    "intake-request": (1, 2),
    "intake-result": (1,),
    "qc-report": (1,),
    "footage-request": (1,),
    "footage-result": (1,),
    "studio-request": (1,),
    "studio-preset": (1,),
    "studio-claim": (1,),
    "studio-complete": (1,),
    "editorial-submission": (1,),
    "visual-requirements": (1,),
}

# The handoff package schema intake accepts. A change to it is a contract change: update the pin.
EDITORIAL_HANDOFF_PATH = ("schemas", "production-handoff.v1.schema.json")
EDITORIAL_HANDOFF_SHA256 = "cdb6f0f0472ae8ed88741326c863f1d1a8446a902b2dcee8ed9ca69e6b0e6bad"


@cache
def load_schema(name: str, version: int) -> dict[str, Any]:
    if version not in CONTRACTS.get(name, ()):
        raise KeyError(f"unknown contract {name} v{version}")
    text = files("ve_contracts").joinpath("schemas", f"{name}.v{version}.schema.json").read_text()
    schema: dict[str, Any] = json.loads(text)
    return schema


@cache
def load_editorial_handoff_schema() -> dict[str, Any]:
    schema: dict[str, Any] = json.loads(
        files("ve_contracts").joinpath(*EDITORIAL_HANDOFF_PATH).read_text()
    )
    return schema
