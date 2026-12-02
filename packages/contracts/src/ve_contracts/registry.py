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
    "intake-request": (1,),
    "intake-result": (1,),
    "qc-report": (1,),
}

# The editorial schema intake accepts: an exact copy from udienz/video-editorial. Accepting a
# newer one means copying it again and changing the pin here; a contract test compares both.
EDITORIAL_HANDOFF_PATH = (
    "schemas",
    "external",
    "video-editorial",
    "production-handoff.schema.json",
)
EDITORIAL_HANDOFF_COMMIT = "33d5803f7a2559721281f657fb31fde169ecb1fd"
EDITORIAL_HANDOFF_SHA256 = "96b3e33b59f56221f0f590cc39622b3081c0594cb30cff2d2714368a6f6a88ad"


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
