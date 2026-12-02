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
EDITORIAL_HANDOFF_COMMIT = "8ef4d4f028f19ac6c0780d57b05860f5b5791285"
EDITORIAL_HANDOFF_SHA256 = "3f7925c411a0d3728a749dca49c102356427f6a3e559634546591a8d825562b8"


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
