# Video Engines handover

Updated 2026-12-15. The [archive index](docs/archive/README.md) links the previous
Studio handover and its implementation, incident and benchmark history.

## Start here

Keep the Studio 2D gate closed. Finish Editorial #202 and validate one isolated
Studio job through the W2b workflow, the animation worker and QC. Claude owns
image builds, the acceptance run and rollout. Track ownership in
[claude-project](https://github.com/udienz/claude-project/blob/main/project/COORDINATION.md).
Use [the Studio runbook](docs/runbooks/studio-production.md) for existing recovery.

## Browser model preview and Studio smoke, M7 (2026-12-15)

[#387](https://github.com/udienz/video-engines/issues/387). This branch depends on
[#386](https://github.com/udienz/video-engines/pull/386). Merge compatible changes
and keep the feature off until the images and Editorial runner are ready. The real
Studio dashboard and API ran on Dell loopback with disposable PostgreSQL, Redis and
filesystem storage. Browser validation uncovered missing template model counts.
The API now supplies them. Chromium under the ingress CSP loaded Rock 09 textures,
accepted keyboard camera movement and saved the selection. Packaging exported the
selected digest and verified bytes. The Editorial packager consumed those files
in an isolated handoff fixture, and Remotion rendered 50 frames at 1080×1920.
This smoke used silence and no publishing destination. The runner transport and
production artifact-provider integration were not exercised end to end.

The production API was inspected read-only. Its image was m7-3d-d8a62fa with
Studio 3D selection disabled. Claude owns any image build and rollout.
Review and CI are required, then run the [isolated rollout smoke](docs/decisions/sculta.md)
against the intended provider and matching images before enabling Studio selection.

## Curated model registration, M3 runtime (2026-12-15)

[#385](https://github.com/udienz/video-engines/issues/385). Rock 09 came from merged #382.
The operator import verifies the manifest and registers both models in the existing
artifact provider. The restricted NASA prototype is generated locally and stays out of
Git. Studio requires explicit factual, non-promotional use and Remotion displays the
NASA credit. The Dell validation used disposable PostgreSQL, Redis and filesystem
storage. Nine Studio integration tests and 110 targeted unit tests passed.
Isolated Remotion rendered both models in one 4 s, 100-frame 1080×1920 output.
Frame inspection confirmed both textures and the NASA credit. Production observations
were read-only. Production imports, image builds and rollout are outside this run.
Next validate the real Studio packaging path on the host and browser model preview.

## Studio cartoon 2D routing, W2b (2026-12-15)

[#389](https://github.com/udienz/video-engines/issues/389) follows merged worker #384.
Studio routes cartoon-2d to production-render-animation. Intake requires the
pinned render task to use media.render.animation. Package claims specify a
portrait v5 Remotion bundle with one story-run@1 shot per scene. The handoff
rejects incompatible bundles. W3 owns the storyboard-to-bundle conversion.
The focused integration test dispatches an approved Studio fixture through the
Gateway and proves standard and 3D workers cannot claim the animation job.
No render or production change was performed.

Keep VE_STUDIO_ANIMATION_2D_ENABLED off in production. The next acceptance step
belongs to Claude after compatible packaging is available. Publish the workflow
in isolation and verify one real Studio job routes, renders and passes QC before
opening the gate. See the [rollout gate](docs/runbooks/studio-production.md#cartoon-2d-routing-and-rollout-gate).

## 3D in production

Engines [#375](https://github.com/udienz/video-engines/pull/375),
[#377](https://github.com/udienz/video-engines/pull/377),
[#380](https://github.com/udienz/video-engines/pull/380),
[#381](https://github.com/udienz/video-engines/pull/381) and
[#382](https://github.com/udienz/video-engines/pull/382) merged as
`c300ed0`, `148846c`, `d08676d`, `d8a62fa` and `fa40db9`, respectively.
[Editorial #200](https://github.com/udienz/video-editorial/pull/200) merged as
`848925b`.

Dell deployed Engines `d8a62fa` with Editorial `848925b` at 07:58 UTC on
December 15. There were no migrations. Sculta stays off. The running API,
orchestrator, footage, worker gateway and ingress use `m7-3d-d8a62fa`.
The 3D worker uses `production-3d-d8a62fa`. The production API has Studio
3D selection disabled. Rock 09 from #382 is on Engines main.

[Curated asset registration #386](https://github.com/udienz/video-engines/pull/386)
and [Studio preview #388](https://github.com/udienz/video-engines/pull/388)
were validated on the isolated Dell host. These follow-ups are outside the
deployed release. Production provider and runner acceptance remain separate.

## Release recovery and backups

Use `~/ve-node/releases/m7-3d-d8a62fa/rollout.txt` and the release's
`cmds.txt`, `rollback-prod.yaml`, `rollback-node.yaml` and `pre.dump`.
The rollback overlays name these pre-rollout tags.

| Service | Previous tag |
|---|---|
| API | `studio-resume-3ff4c61` |
| Orchestrator, footage, worker gateway | `studio-3d-c093623` |
| Ingress | `studio-qc-override-c5e16b0` |
| 3D worker | `production-3d-b104814` |

The Dell backup services now target local Restic repositories. The database
repository is `/srv/ve-artifacts/backups/restic-db` on `sda1` and the store
repository is `/var/lib/video-engines/backups/restic-store` on NVMe-backed root.
The pre-rollout dump is also on NVMe. The repository paths were checked in the
effective backup configuration. A restore test on these targets is still open.

## Studio 2D and 2.5D

Follow the [2D and 2.5D plan](https://github.com/udienz/claude-project/blob/main/project/video-studio/PLAN-2D-25D.md).
W1 [#383](https://github.com/udienz/video-engines/pull/383) merged as `cdcc81a`.
W2 [#384](https://github.com/udienz/video-engines/pull/384) merged as `4017109`.
The dedicated animation worker is dormant on production.

W2b [#390](https://github.com/udienz/video-engines/pull/390) defines the Studio
route to `media.render.animation`. Its CI passed and a Gateway test verified that
ordinary and 3D workers cannot claim the job. W3 [Editorial #202](https://github.com/udienz/video-editorial/pull/202)
builds version 5 `story-run@1` bundles. Review it against the canonical W2b
package claim and worker parser before rollout. Keep
`VE_STUDIO_ANIMATION_2D_ENABLED` off until Claude records the isolated routing,
render and QC evidence. The 2.5D template remains unavailable.
