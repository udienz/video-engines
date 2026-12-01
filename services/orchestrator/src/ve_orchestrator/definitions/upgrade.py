"""Forward-only upgrade chain for workflow definition schemas (N-2 window).

A published definition keeps its original JSON payload forever. Before
validation, projection, or execution the Orchestrator derives a normalized
payload in the current schema by applying registered upgrade steps in order
(docs/decisions/mvp-workflow-lifecycle-and-operations.md, sections 3, 4, 12).

Rules enforced here:

- One step per source version; each step moves exactly one version forward.
- Only the current version and the previous ``SUPPORT_WINDOW`` versions are supported.
  Anything else, or a gap in the chain, is a structured error: never a guess or
  a partial upgrade.
- Steps are pure functions of the payload. They receive a deep copy, so the
  original is never mutated.
- The result records the ordered step identities and a fingerprint so the
  normalized payload can be reproduced and cached.

Version 2 added instance inputs. The machinery is also tested with synthetic
registries in tests/unit/test_definition_upgrade.py.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from ve_contracts.canonical import sha256_hex
from ve_contracts.models import WorkflowDefinitionV2
from ve_shared.errors import VideoEnginesError

CURRENT_SCHEMA_VERSION = 2
SUPPORT_WINDOW = 2  # current plus the two previous schema versions

Payload = dict[str, Any]
StepFunction = Callable[[Payload], Payload]
Validator = Callable[[Payload], None]


class DefinitionUpgradeError(VideoEnginesError):
    http_status = 422


SCHEMA_VERSION_MISSING = "definition.schema_version_missing"
SCHEMA_UNSUPPORTED = "definition.schema_unsupported"
UPGRADE_STEP_MISSING = "definition.upgrade_step_missing"
UPGRADE_INVALID = "definition.upgrade_invalid"


@dataclass(frozen=True)
class UpgradeStep:
    step_id: str
    source: int
    apply: StepFunction = field(repr=False)

    @property
    def target(self) -> int:
        return self.source + 1

    @property
    def checksum(self) -> str:
        """Identity of the step's code: changes whenever the function body changes."""
        return hashlib.sha256(inspect.getsource(self.apply).encode()).hexdigest()


@dataclass(frozen=True)
class UpgradeResult:
    payload: Payload
    source_version: int
    target_version: int
    steps: tuple[str, ...]
    fingerprint: str
    source_sha256: str
    normalized_sha256: str


def chain_fingerprint(steps: Iterable[UpgradeStep]) -> str:
    return sha256_hex([[s.step_id, s.source, s.target, s.checksum] for s in steps])


class UpgradeRegistry:
    def __init__(
        self,
        steps: Iterable[UpgradeStep],
        *,
        current: int,
        validate: Validator,
    ) -> None:
        self.current = current
        self._validate = validate
        self._steps: dict[int, UpgradeStep] = {}
        for step in steps:
            if step.source in self._steps:
                raise ValueError(f"two upgrade steps start at schema version {step.source}")
            if step.target > current:
                raise ValueError(f"step {step.step_id} upgrades past the current version {current}")
            self._steps[step.source] = step

    @property
    def oldest_supported(self) -> int:
        return max(1, self.current - SUPPORT_WINDOW)

    def missing_steps(self) -> list[int]:
        """Source versions inside the support window that have no step."""
        return [v for v in range(self.oldest_supported, self.current) if v not in self._steps]

    def chain_for(self, source: int) -> tuple[UpgradeStep, ...]:
        if not self.oldest_supported <= source <= self.current:
            raise DefinitionUpgradeError(
                f"Schema version {source} is not supported "
                f"(supported: {self.oldest_supported} to {self.current})",
                code=SCHEMA_UNSUPPORTED,
                details={"schema_version": source, "current": self.current},
            )
        chain = []
        for version in range(source, self.current):
            step = self._steps.get(version)
            if step is None:
                raise DefinitionUpgradeError(
                    f"No upgrade step from schema version {version}",
                    code=UPGRADE_STEP_MISSING,
                    details={"from_version": version},
                )
            chain.append(step)
        return tuple(chain)

    def upgrade(self, payload: Mapping[str, Any]) -> UpgradeResult:
        source = payload.get("schema_version")
        if type(source) is not int:
            raise DefinitionUpgradeError(
                "Definition has no integer schema_version", code=SCHEMA_VERSION_MISSING
            )
        chain = self.chain_for(source)
        current: Payload = copy.deepcopy(dict(payload))
        for step in chain:
            current = step.apply(copy.deepcopy(current))
            if current.get("schema_version") != step.target:
                raise DefinitionUpgradeError(
                    f"Step {step.step_id} did not produce schema version {step.target}",
                    code=UPGRADE_INVALID,
                    details={"step": step.step_id},
                )
        try:
            self._validate(current)
        except (ValidationError, ValueError) as exc:
            raise DefinitionUpgradeError(
                "Upgraded definition fails the current contract",
                code=UPGRADE_INVALID,
                details={"steps": [s.step_id for s in chain], "error_type": type(exc).__name__},
            ) from None
        return UpgradeResult(
            payload=current,
            source_version=source,
            target_version=self.current,
            steps=tuple(s.step_id for s in chain),
            fingerprint=chain_fingerprint(chain),
            source_sha256=sha256_hex(dict(payload)),
            normalized_sha256=sha256_hex(current),
        )


def _validate_current(payload: Payload) -> None:
    WorkflowDefinitionV2.model_validate(payload)


def _v1_to_v2(payload: Payload) -> Payload:
    """Version 2 adds instance inputs. A version 1 document must not already use them."""
    tasks = payload.get("tasks")
    slots = [
        slot
        for task in (tasks if isinstance(tasks, list) else [])
        if isinstance(task, dict) and isinstance(task.get("inputs"), list)
        for slot in task["inputs"]
    ]
    if "instance_inputs" in payload or any(
        isinstance(slot, dict) and "instance_input" in slot for slot in slots
    ):
        raise DefinitionUpgradeError("Instance inputs need schema_version 2", code=UPGRADE_INVALID)
    payload["instance_inputs"] = []
    payload["schema_version"] = 2
    return payload


# Production registry. Add one UpgradeStep per new schema version, never edit
# a released step, and add fixtures for every supported source version.
REGISTRY = UpgradeRegistry(
    (UpgradeStep("workflow-definition-1-to-2", 1, _v1_to_v2),),
    current=CURRENT_SCHEMA_VERSION,
    validate=_validate_current,
)
