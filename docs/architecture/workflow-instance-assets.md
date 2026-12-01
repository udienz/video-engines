# Workflow Instance Asset Inputs

- Status: Implemented for issue [#84](https://github.com/udienz/video-engines/issues/84) in workflow definition schema version 2
- Code: [`ve_orchestrator.instance_inputs`](../../services/orchestrator/src/ve_orchestrator/instance_inputs.py), [`ve_orchestrator.execution.inputs`](../../services/orchestrator/src/ve_orchestrator/execution/inputs.py)
- Related: [Workflow Engine](workflow-engine.md), [Editorial Intake](editorial-intake.md)

A task can read an asset of the accepted package, not only the output of a predecessor.

## Declaring an input

Schema version 2 adds a top-level `instance_inputs` list. A task input names one declaration with `instance_input` and then needs no edge.

```json
{
  "schema_version": 2,
  "name": "transcode-package-video",
  "instance_inputs": [
    {
      "id": "package-video",
      "artifact_type": "media.video",
      "contract_version": 1,
      "asset": { "role": "master" }
    }
  ],
  "tasks": [
    {
      "id": "transcode",
      "task_type": "media.transcode",
      "task_class": "ffmpeg",
      "requires": { "capabilities": ["media.transcode"] },
      "inputs": [
        {
          "name": "source",
          "artifact_type": "media.video",
          "contract_version": 1,
          "instance_input": "package-video"
        }
      ],
      "outputs": [{ "name": "video", "artifact_type": "media.video", "contract_version": 1 }]
    }
  ]
}
```

`asset` names exactly one of:

- `role`: what the asset is for. This is the selector to use for packages, because every package can state the same role while asset IDs differ.
- `asset_id`: one specific asset. Useful when every package uses the same ID.

One declaration may fill several task inputs.

## Publish-time rules

Each task input has exactly one source: one edge, or one declaration.

| Code | Refused when |
|---|---|
| `artifact.input_unsatisfied` | Nothing supplies the input |
| `artifact.input_ambiguous` | An edge and a declaration, or two edges, supply it |
| `artifact.instance_input_unknown` | No declaration has the named ID |
| `artifact.instance_input_mismatch` | The declaration has another artifact type or contract version |
| `artifact.instance_input_unused` | No task reads a declaration |
| `graph.duplicate_instance_input_id` | Two declarations share an ID |

## Resolving and pinning

`create_instance` receives the assets the caller verified. Before it inserts anything, it finds the asset of every declaration and checks the artifact row again: it exists, is `PROMOTED`, belongs to the configured storage provider, has the verified SHA-256, and has the declared artifact type. The result is stored as `task_artifact` rows with the role `input`, in the same transaction, and listed in the `workflow_instance.create` audit event.

| Code from `create_instance` | Code in the intake result | Meaning |
|---|---|---|
| `workflow.instance_asset_missing` | `intake.workflow_input_missing` | No verified asset matches, including an optional asset that was left out |
| `workflow.instance_asset_ambiguous` | `intake.workflow_input_ambiguous` | More than one asset has the role |
| `workflow.instance_asset_invalid` | `intake.workflow_input_invalid` | The artifact fails one of the checks above |

Intake rolls the acceptance back, answers 422 `REJECTED`, and records `intake.rejected` on its own. The revision was never accepted, so the corrected package can be sent again. Two assets with the same role are accepted as long as no declaration selects that role.

The owner API starts instances without assets, so it answers `workflow.instance_asset_missing` for a workflow that declares instance inputs. Such workflows start through intake.

## Delivery to the worker

The Gateway returns pinned inputs and predecessor outputs together at claim, one artifact per slot. A predecessor supplies a slot only when its edge carries that artifact. The scheduler uses the same query for data locality, and holds a task with reason `input.unresolved` if a declared input has no source or more than one, so it is never dispatched into a claim that cannot work.

## Compatibility

Version 1 definitions stay stored as published. The step `workflow-definition-1-to-2` adds an empty `instance_inputs`; their projections do not change. A version 1 document that already uses the new fields is refused (`definition.upgrade_invalid`).

## Choices not confirmed yet

| Choice | Default |
|---|---|
| Where `role` comes from | The engine reads an optional `role` (an identifier) on package assets. The pinned editorial schema allows extra asset fields but does not define it; formalizing it belongs in `video-editorial` |
| Contract versions of uploaded assets | The declaration asserts compatibility. Artifacts do not record a contract version, so the engine cannot check the bytes against it |
