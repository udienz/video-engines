"""Every fixture gets the same verdict from the JSON Schema and the Pydantic model.

JSON Schema is canonical (decision D5). Python's ``re`` lets ``$`` match before
a trailing newline, while ECMA-262 regexes (the JSON Schema dialect) and
Pydantic do not; the validator below applies ECMA semantics for ``$``.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from collections.abc import Iterator
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, ValidationError, validators
from pydantic import ValidationError as PydanticError
from referencing import Registry, Resource

from ve_contracts.models import MODELS
from ve_contracts.registry import (
    CONTRACTS,
    EDITORIAL_HANDOFF_PATH,
    EDITORIAL_HANDOFF_SHA256,
    load_editorial_handoff_schema,
    load_schema,
)

FIXTURES = Path(__file__).parent / "fixtures"
EDITORIAL = load_editorial_handoff_schema()
EXTERNAL = Registry().with_resource(EDITORIAL["$id"], Resource.from_contents(EDITORIAL))


def _ecma_pattern(
    validator: Any, pattern: str, instance: Any, schema: Any
) -> Iterator[ValidationError]:
    if not isinstance(instance, str):
        return
    ecma = re.sub(r"(?<!\\)\$$", r"\\Z", pattern)
    if not re.search(ecma, instance):
        yield ValidationError(f"{instance!r} does not match {pattern!r}")


EcmaValidator = validators.extend(Draft202012Validator, {"pattern": _ecma_pattern})


def fixture_dir(contract: str, version: int) -> Path:
    base = FIXTURES / contract
    return base if version == 1 else base / f"v{version}"


def fixtures() -> list[Any]:
    cases = []
    for contract, versions in CONTRACTS.items():
        for version in versions:
            for kind in ("valid", "invalid"):
                for path in sorted((fixture_dir(contract, version) / kind).glob("*.json")):
                    cases.append(
                        pytest.param(
                            contract, version, kind, path, id=f"{contract}-{kind}-{path.stem}"
                        )
                    )
    return cases


@pytest.mark.parametrize(("contract", "version", "kind", "path"), fixtures())
def test_schema_and_model_agree(contract: str, version: int, kind: str, path: Path) -> None:
    document = json.loads(path.read_text())
    schema_ok = EcmaValidator(load_schema(contract, version), registry=EXTERNAL).is_valid(document)
    try:
        MODELS[(contract, version)].model_validate(document)
        model_ok = True
    except PydanticError:
        model_ok = False
    expected = kind == "valid"
    assert schema_ok is expected, f"JSON Schema verdict for {path.name}"
    assert model_ok is expected, f"Pydantic verdict for {path.name}"


@pytest.mark.parametrize(
    ("contract", "version"), [(c, v) for c, vs in CONTRACTS.items() for v in vs]
)
def test_schema_is_valid_2020_12(contract: str, version: int) -> None:
    Draft202012Validator.check_schema(load_schema(contract, version))


@pytest.mark.parametrize(
    ("contract", "version"), [(c, v) for c, vs in CONTRACTS.items() for v in vs]
)
def test_every_contract_has_fixtures_and_a_model(contract: str, version: int) -> None:
    assert (contract, version) in MODELS
    assert list((fixture_dir(contract, version) / "valid").glob("*.json"))
    assert list((fixture_dir(contract, version) / "invalid").glob("*.json"))


def test_edge_aliases_round_trip() -> None:
    document = json.loads((FIXTURES / "workflow-definition/valid/full.json").read_text())
    model = MODELS[("workflow-definition", 1)].model_validate(document)
    dumped = model.model_dump(by_alias=True, exclude_unset=True)
    assert dumped == document


def _face_glb(triangles: int) -> bytes:
    """A self-contained GLB with ``triangles`` triangles over three shared vertices."""
    points = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    indices = struct.pack("<3I", 0, 1, 2) * triangles
    buf = points + indices
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [
            {"buffer": 0, "byteLength": len(points)},
            {"buffer": 0, "byteOffset": len(points), "byteLength": len(indices)},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5125, "count": 3 * triangles, "type": "SCALAR"},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
    }
    raw = json.dumps(doc).encode()
    raw += b" " * (-len(raw) % 4)
    return (
        struct.pack("<4s4I", b"glTF", 2, 28 + len(raw) + len(buf), len(raw), 0x4E4F534A)
        + raw
        + struct.pack("<2I", len(buf), 0x004E4942)
        + buf
    )


def _accessor_glb(count: int) -> bytes:
    """A self-contained GLB carrying ``count`` accessors over one triangle."""
    points = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(points)}],
        "bufferViews": [{"buffer": 0, "byteLength": len(points)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}] * count,
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
    }
    raw = json.dumps(doc).encode()
    raw += b" " * (-len(raw) % 4)
    return (
        struct.pack("<4s4I", b"glTF", 2, 28 + len(raw) + len(points), len(raw), 0x4E4F534A)
        + raw
        + struct.pack("<2I", len(points), 0x004E4942)
        + points
    )


def test_a_raised_render_budget_admits_a_larger_model() -> None:
    """The model contract takes the render budget: 60,000 faces over the default, under 100,000."""
    from ve_contracts.model import validate

    model = _face_glb(60_000)
    with pytest.raises(ValueError, match="invalid"):
        validate(model)
    assert validate(model, max_triangles=100_000) == 60_000
    crowded = _accessor_glb(2049)
    with pytest.raises(ValueError, match=r"model\.invalid"):
        validate(crowded)
    with pytest.raises(ValueError, match=r"model\.invalid"):
        validate(crowded, max_triangles=250_000)


def test_the_accepted_editorial_schema_is_pinned_byte_for_byte() -> None:
    """Changing the editorial schema we accept is a deliberate edit of the copy and the pin."""
    data = files("ve_contracts").joinpath(*EDITORIAL_HANDOFF_PATH).read_bytes()
    assert hashlib.sha256(data).hexdigest() == EDITORIAL_HANDOFF_SHA256
    Draft202012Validator.check_schema(EDITORIAL)
