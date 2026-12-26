# MVP Render Reuse by Fingerprint

Status: not doing (2026-12-24). We keep rendering again (option 3): option 2 as written conflicts with the unique constraints on `artifact` and `qc_result`, see [#265](https://github.com/udienz/video-engines/issues/265). Date: 2026-12-09. Plan item: T11 part B (DM8) of the [video domain model plan](https://github.com/udienz/claude-project/blob/main/docs/superpowers/plans/2026-12-09-video-domain-model.md).

## Context

Intake records a render fingerprint for each accepted package ([Editorial Intake](../architecture/editorial-intake.md#render-fingerprint)) and warns when a revision has the fingerprint of an earlier revision of the same package ID. The revision is still produced again. We want a metadata-only revision to cost no render and no QC.

Three facts shape the options:

- `intake_record` and `workflow_instance` are one to one (`UNIQUE(workflow_instance_id)`), and publication, approval, status, and inventory find a package's metadata through its artifact, instance, and intake record (`publication.py`, `destinations.py`, `intake_status.py`, `inventory_query.py`).
- Artifact bytes are content-addressed in storage; an `artifact` row is metadata over them. A `qc_result` belongs to a task instance and points to its report artifact.
- A published upload is tied to the artifact it sent. Video finality, once set, never changes.

## Options

1. **Share the instance.** The new revision points at the source instance. Breaks the one-to-one rule and every join above; a package's metadata would no longer be found from its instance. Rejected.
2. **Adopt the results into a new instance (proposed).** The new revision keeps its own intake record and its own instance. Instead of running the render and QC tasks, the instance records them as `SUCCEEDED` with `adopted_from_task_id` set, copies the output `artifact` rows (same storage object, new row owned by the new instance) and the `qc_result` rows (new row, same verdict and report artifact reference). Every join keeps working; nothing is shared except bytes.
3. **Keep producing again.** Today's behavior. Costs a render per revision; safe.

## Proposed decision

Option 2, under these rules:

- Adopt only from an instance whose render and QC tasks all `SUCCEEDED`, whose fingerprint equals the new one, and whose QC verdict is a pass. Anything else runs as today.
- Never adopt across Video IDs, workflow keys, or workflow versions: the fingerprint holds the workflow key, and the source instance must have run the same active version.
- The audit trail says so: event `task.adopted` with the source task, instance, and fingerprint; the dashboard shows "reused from revision X" on the task.
- A switch (`INTAKE_REUSE_RENDER`) turns it off. It ships on by default, after the first measured case (this replaces the earlier default off; see the rule of 2026-12-26 in `CLAUDE.md`).
- The fingerprint version (`render_fingerprint.VERSION`) changes whenever an input is added; an old fingerprint never matches a new one.

## Consequences

- A metadata-only revision reaches `PUBLISHABLE` without a render. The cost is a new task state path (adopted) in the transitions, the dispatch, and the dashboard.
- A render defect fixed by changing the renderer, not the inputs, would not trigger a new render. The workflow version is part of the match, so a new published version does; a defect fixed outside both needs the switch off for that revision.
- Tests needed: adoption happy path; different fingerprint runs; failed or unpassed source runs; different workflow version runs; adopted artifacts and QC readable by publication, approval, and status; audit event; switch off.

## Open for the owner

- Accept option 2, option 3 (stop here), or another approach.
- Whether the switch defaults to on after the first measured case.
