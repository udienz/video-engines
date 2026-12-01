# contracts

Versioned contracts for data that crosses a process or repository boundary (`ve_contracts`). Decision D5 in [MVP Implementation Stack](../../docs/decisions/mvp-implementation-stack.md): the JSON Schema 2020-12 files are canonical; the Pydantic models validate the same contracts at runtime.

## Contracts

| Contract | Version | Schema | Model | Used for |
|---|---|---|---|---|
| `workflow-definition` | 1 | `schemas/workflow-definition.v1.schema.json` | `WorkflowDefinitionV1` | Canonical definition payload stored per published version |
| `dispatch-message` | 1 | `schemas/dispatch-message.v1.schema.json` | `DispatchMessageV1` | Dramatiq wake-up signal: task ID and attempt ID, plus an optional worker ID that tells the node agent whom to wake |
| `artifact-ref` | 1 | `schemas/artifact-ref.v1.schema.json` | `ArtifactRefV1` | Provider-neutral reference to a promoted artifact |
| `production-request` | 1 | `schemas/production-request.v1.schema.json` | `ProductionRequestV1` | **Internal and temporary**: starts a workflow instance until editorial intake is accepted (issue #24). Not for other repositories |

The workflow-definition schema is structural. Unique task IDs, edges that point at existing tasks, acyclicity, and the graph limits (100 nodes, 500 edges, depth 20) are checked by the strict publish validator in Milestone 3, not by the schema.

## Rules

- Models are strict (no type coercion), reject unknown fields and explicit `null`, and are immutable.
- A change that existing documents would fail is a new version: add `<name>.v<N+1>.schema.json`, a new model, fixtures, and register both in `registry.py` and `models.MODELS`. Never edit a released schema in place.
- Workflow definitions in an older schema version are upgraded by the Orchestrator's chain in `ve_orchestrator.definitions.upgrade` (current version plus the two before it).
- `canonical.py` gives the canonical JSON form and SHA-256 used for every payload checksum.

## Tests

`tests/contract/` runs every fixture in `tests/contract/fixtures/<contract>/{valid,invalid}/` through both the JSON Schema and the Pydantic model and requires the same verdict. Every contract needs at least one valid and one invalid fixture. Python's `re` lets `$` match before a trailing newline; the test validator applies the ECMA-262 meaning that JSON Schema specifies.
