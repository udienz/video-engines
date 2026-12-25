# contracts

Versioned contracts for data that crosses a process or repository boundary (`ve_contracts`). Decision D5 in [MVP Implementation Stack](../../docs/decisions/mvp-implementation-stack.md): the JSON Schema 2020-12 files are canonical; the Pydantic models validate the same contracts at runtime.

## Contracts

| Contract | Version | Schema | Model | Used for |
|---|---|---|---|---|
| `workflow-definition` | 1 | `schemas/workflow-definition.v1.schema.json` | `WorkflowDefinitionV1` | Definition payload of versions published before instance inputs; upgraded to 2 when used |
| `workflow-definition` | 2 | `schemas/workflow-definition.v2.schema.json` | `WorkflowDefinitionV2` | Current definition schema, with [instance inputs](../../docs/architecture/workflow-instance-assets.md) |
| `qc-report` | 1 | `schemas/qc-report.v1.schema.json` | `QcReportV1` | What one checker found in one artifact ([QC and approval](../../docs/architecture/qc-and-approval.md)) |
| `dispatch-message` | 1 | `schemas/dispatch-message.v1.schema.json` | `DispatchMessageV1` | Dramatiq wake-up signal: task ID and attempt ID, plus an optional worker ID that tells the node agent whom to wake |
| `artifact-ref` | 1 | `schemas/artifact-ref.v1.schema.json` | `ArtifactRefV1` | Provider-neutral reference to a promoted artifact |
| `intake-request` | 1 | `schemas/intake-request.v1.schema.json` | `IntakeRequestV1` | One approved editorial package and its decision record ([Editorial Intake](../../docs/architecture/editorial-intake.md)) |
| `intake-request` | 2 | `schemas/intake-request.v2.schema.json` | `IntakeRequestV2` | The same for a package that names its video, family, and video revision ([Editorial Intake](../../docs/architecture/editorial-intake.md#videos-intake-request-v2)) |
| `intake-result` | 1 | `schemas/intake-result.v1.schema.json` | `IntakeResultV1` | The engine's answer: accepted or rejected, with coded errors and warnings |
| `footage-request` | 1 | `schemas/footage-request.v1.schema.json` | `FootageRequestV1` | What the editorial scheduler asks the footage service to find ([Footage Service Contract](../../docs/architecture/footage-service-contract.md)) |
| `studio-request` | 1 | `schemas/studio-request.v1.schema.json` | `StudioRequestV1` | The body of a Studio request ([Studio](../../docs/architecture/studio.md)) |
| `studio-preset` | 1 | `schemas/studio-preset.v1.schema.json` | `StudioPresetV1` | A format preset synced from `video-editorial` |
| `studio-claim` | 1 | `schemas/studio-claim.v1.schema.json` | `StudioClaimV1` | What Studio answers a runner that claimed a task ([Studio](../../docs/architecture/studio.md#built-in-s2-the-editorial-queue-and-the-runner-protocol)); the optional `production` block carries the dashboard's production settings ([Studio](../../docs/architecture/studio.md#production-settings)) |
| `studio-complete` | 1 | `schemas/studio-complete.v1.schema.json` | `StudioCompleteV1` | What a runner sends to finish an attempt |
| `editorial-submission` | 1 | `schemas/editorial-submission.v1.schema.json` | `EditorialSubmissionV1` | A finished editorial package from an outside agent: the `studio-request` it answers and every document of one new Video ([Editorial submission](../../docs/architecture/editorial-submission.md)) |
| `footage-result` | 1 | `schemas/footage-result.v1.schema.json` | `FootageResultV1` | The state of a footage request, with stored candidates or a failure code per item |

The workflow-definition schema is structural. Unique task IDs, edges that point at existing tasks, acyclicity, and the graph limits (100 nodes, 500 edges, depth 20) are checked by the strict publish validator in Milestone 3, not by the schema.

The `production-request` contract that Milestone 3 used was internal and temporary; intake replaced it and it is removed.

## The editorial schema we accept

`schemas/production-handoff.v1.schema.json` is the handoff package schema. `registry.py` records its SHA-256, and a contract test fails when the file and the pin differ, so a change is deliberate. `intake-request` v1 refers to it for the `package` object; v2 defines its own `package`. Its model allows the extra fields that schema allows.

## Rules

- Models are strict (no type coercion), reject unknown fields and explicit `null`, and are immutable.
- A change that existing documents would fail is a new version: add `<name>.v<N+1>.schema.json`, a new model, fixtures, and register both in `registry.py` and `models.MODELS`. Never edit a released schema in place.
- Workflow definitions in an older schema version are upgraded by the Orchestrator's chain in `ve_orchestrator.definitions.upgrade` (current version plus the two before it).
- `canonical.py` gives the canonical JSON form and SHA-256 used for every payload checksum.

## Tests

`tests/contract/` runs every fixture in `tests/contract/fixtures/<contract>/{valid,invalid}/` (versions after 1 under `<contract>/v<N>/`) through both the JSON Schema and the Pydantic model and requires the same verdict. Every contract needs at least one valid and one invalid fixture. Python's `re` lets `$` match before a trailing newline; the test validator applies the ECMA-262 meaning that JSON Schema specifies.
