"""Every fixture gets the same verdict from the JSON Schema and the Pydantic model.

JSON Schema is canonical (decision D5). Python's ``re`` lets ``$`` match before
a trailing newline, while ECMA-262 regexes (the JSON Schema dialect) and
Pydantic do not; the validator below applies ECMA semantics for ``$``.
"""

from __future__ import annotations

import hashlib
import json
import re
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


def test_the_accepted_editorial_schema_is_pinned_byte_for_byte() -> None:
    """Changing the editorial schema we accept is a deliberate edit of the copy and the pin."""
    data = files("ve_contracts").joinpath(*EDITORIAL_HANDOFF_PATH).read_bytes()
    assert hashlib.sha256(data).hexdigest() == EDITORIAL_HANDOFF_SHA256
    Draft202012Validator.check_schema(EDITORIAL)
