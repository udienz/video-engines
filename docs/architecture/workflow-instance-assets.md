# Workflow instance asset inputs

**Status: Proposal for issue [#84](https://github.com/udienz/video-engines/issues/84).** This design is a recommendation for review, not an accepted decision.

## Problem and recommendation

Editorial intake verifies package assets and stores their artifact IDs on the workflow instance request. Workflow definition schema v1 can only satisfy a task input through an incoming edge from a predecessor task. A task with no predecessor therefore cannot consume a package asset, and the Worker Gateway only resolves predecessor outputs.

Add explicit instance-input declarations to workflow definition schema v2. Each declaration names a package asset by `asset_id` or role and declares its artifact type and contract version. A task input slot can bind to one declaration. At instance creation, resolve and pin the verified artifact ID to that task slot. Keep graph edges for task-to-task dependencies.

## Proposed schema v2

Schema v1 remains immutable. Schema v2 adds a top-level `instance_inputs` array and an optional `instance_input` reference on task input slots:

```json
{
  "schema_version": 2,
  "name": "transcode-package-video",
  "instance_inputs": [
    {
      "id": "package-video",
      "artifact_type": "video.source",
      "contract_version": 1,
      "asset": { "asset_id": "master-video" }
    }
  ],
  "tasks": [
    {
      "id": "transcode",
      "inputs": [
        {
          "name": "source",
          "artifact_type": "video.source",
          "contract_version": 1,
          "instance_input": "package-video"
        }
      ]
    }
  ],
  "edges": []
}
```

The `asset` selector is a strict choice of exactly one field: `asset_id` or `role`. A role matches the package asset's role field. The current pinned editorial handoff schema does not define `role`; it permits additional asset properties, but role naming, validation, and uniqueness are not a formal cross-repository contract. Asset ID matching can ship independently. Before relying on role matching, either pin a Video Editorial schema that defines it or explicitly validate the role extension at intake.

The task input's `instance_input` identifies its source. That slot must not also be supplied by an edge. Existing edge artifact contracts and task output slots retain their current shape.

## Strict validation

Extend publish-time validation so each task input has exactly one source:

- one matching incoming edge, as in v1; or
- one valid `instance_input` reference.

Reject a slot supplied by both paths, an unsupplied slot, an unknown declaration ID, duplicate declaration IDs, duplicate role selectors that could make resolution ambiguous, unused declarations, selectors with zero or two fields, and declaration/input artifact type or contract version mismatches. Use stable validation codes and paths in the existing `ValidationIssue` format. Graph limits and cycle checks stay unchanged. Instance inputs do not create graph edges.

## Resolve and pin assets at instance creation

Intake already verifies that referenced artifacts are registered, promoted, belong to the configured provider, and match their SHA-256. Extend its verified asset snapshot to retain artifact type and an optional role alongside `asset_id`, `artifact_id`, `sha256`, and `required`.

Within the `create_instance` transaction, resolve each selector against that verified snapshot and recheck that its artifact row is still `PROMOTED`, uses the configured provider, has the expected SHA-256, and has the declared artifact type. Fail before creating any instance or task if resolution fails.

The artifact table does not currently store an artifact contract version, and package assets do not currently declare one. Therefore the workflow declaration and task slot can be required to agree on `contract_version`, but the engine cannot independently prove the bytes conform to that version. Treat the declaration as the workflow's compatibility assertion for this change. If independent version verification is required, that needs a separate intake/registration contract decision and likely a persistence change. Do not claim that artifact rows are version-verified.

Recommended stable errors:

| Code | Meaning |
|---|---|
| `workflow.instance_asset_missing` | No verified package asset matches the declared asset ID or role |
| `workflow.instance_asset_ambiguous` | More than one package asset matches a role selector |
| `workflow.instance_asset_invalid` | The selected artifact is absent, not promoted, from another provider, or has a different hash or artifact type |

Return the declaration ID and selector kind in structured details. Do not include host paths, file contents, or secrets.

## Persistence, dependencies, and task input delivery

Use the existing `task_artifact` table with role `input` to pin each resolved artifact to its task and input slot. The table already permits this role and has a primary key on task, role, and name. Keep the workflow instance request as the immutable accepted-package snapshot.

No `task_dependency` row is needed for an instance input: it is verified before instance creation and does not represent work a predecessor must complete. A task with no task predecessors remains `READY`; tasks with predecessors retain the existing all-of readiness behavior.

Update `ve_worker_gateway.attempts.inputs_of` to combine the task's pinned `input` artifact rows with artifacts produced by predecessor tasks. Return only declared slot names and fail claim if an input is missing or has multiple sources. Keep fencing and claim authorization in the existing attempt service. Review `execution.dispatch._input_artifacts` too, so placement or locality logic that needs the complete input set includes pinned instance assets.

The `media.transcode` adapter can remain unchanged: it requests the declared `source` slot through `TaskContext.stage_input`. Add a contract test proving an instance-supplied source reaches that same slot. The Gateway, not the adapter, resolves the source artifact.

A database migration is not expected because the current schema already allows `task_artifact.role = 'input'`. Confirm migration and trigger behavior during implementation; add a migration only if a constraint prevents these rows.

## Schema upgrades and compatibility

- Add `workflow-definition.v2.schema.json` and a strict Pydantic model. Do not edit the v1 schema or model in place.
- Register workflow-definition versions 1 and 2 in the contract registry.
- Set the current definition schema version to 2 and add one pure, immutable 1-to-2 upgrade step. It adds an empty `instance_inputs` array; v1 edges and task inputs keep their meaning.
- Add valid and invalid v2 contract fixtures, plus upgrade fixtures proving v1 definitions with and without edges normalize without changing the source payload.
- Preserve upgrade fingerprint and normalization-cache behavior. Existing instances remain pinned to their original definition and normalized snapshot.

## Tests

1. V2 contract shape, unknown fields, invalid selectors, duplicate declaration IDs, and declaration/input type or version mismatches.
2. Strict validation for edge-supplied, instance-supplied, unsupplied, doubly supplied, and unknown declaration cases.
3. Instance creation by asset ID and role; missing ID or role, ambiguous role, invalid artifact state, provider mismatch, hash mismatch, and artifact-type mismatch.
4. Transaction rollback proving failed resolution creates no workflow instance, task rows, dependencies, or acceptance audit event.
5. Pinned `task_artifact` input rows and Gateway claim delivery to the exact slot, including tasks that also receive predecessor outputs in other slots.
6. Dispatch input enumeration when it uses the input set for worker selection.
7. `media.transcode` receives the instance asset through `source` without adapter-specific changes.
8. V1-to-v2 upgrade chain, source-payload immutability, and fixtures for every supported schema version.

For security checks, include a control that fails when a check is removed, such as removing state/provider/hash/type validation and confirming the matching instance-creation test fails.

## Open decisions

These remain defaults until reviewed:

- Whether role is formalized in the Video Editorial contract or accepted as a validated optional extension.
- Whether one package asset may satisfy multiple declarations and multiple task slots. Recommendation: allow reuse, checking each task slot independently.
- Exact error-code names and whether malformed role data is rejected at intake or reported as an unresolved selector.
- Whether to name the top-level field `instance_inputs` or `inputs`. Recommendation: `instance_inputs` to distinguish it from task artifact slots.
- Whether contract versions need independent verification on uploaded assets. Recommendation: defer and track separately unless implementation reveals an existing authoritative source.
