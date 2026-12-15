# Handover: Studio fixes, TTS/regen, skills, compose consolidation (2026-12-12)

Update this file after every finished task. A new session should be able to continue from here alone.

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

## Studio and Editorial integration, M7 (2026-12-15)

[Engines #380](https://github.com/udienz/video-engines/pull/380) and
[Editorial #200](https://github.com/udienz/video-editorial/pull/200) are reciprocal drafts.
Merge order after review and green CI is Engines #375, #377, #380, then Editorial #200
after confirming the templates on Engines main. Three checksum manifests matched
byte for byte on the submitted branches. Verify all entries after merge and run
the isolated packaging and render smoke in the [Sculta runbook](docs/decisions/sculta.md)
before enabling Studio selection. Nine isolated Studio tests, 56 Editorial tests
and 12 subtests passed. Engines lint, types, dashboard types and docs passed.
The paired fixture package revealed a regression for unchanged scenes with multiple images.
The companion fixes preserve those scenes and their timing. The corrected ZIP unpacked
with its GLB digest and the original image lists. 108 bundle and 13 Editorial tests passed.
Check refreshed CI and review. Browser model preview is absent.
No merge, deploy or publication. M3 remains with pane 1:1. The five-hour
allowance reached checkpoint mode. Start with CI results and reviewer feedback
on both drafts, then run a packaging-to-render smoke in an isolated Studio.

## Domain templates, M4–M6 (2026-12-15)

[#376](https://github.com/udienz/video-engines/issues/376), branch
`feat/domain-3d-1215` based on [#375](https://github.com/udienz/video-engines/pull/375).
Twelve conceptual templates bring the total to 20, including model_showcase.
Both adapters share identical manifests and template code. The Dell smoke rendered
600 frames across all twelve at 1080×1920 in 64.20 s. The corrected terrain, flow and
scale comparison rendered 150 frames in 22.04 s with two CPU cores. Frame inspection
confirmed full terrain framing, separated particle trajectories and readable size
labels. The globe is a graticule without geographical boundaries. Physics and biology
are schematic. The scale comparison normalizes each mesh and uses illustrative ratios.
No production changes. Next is M7 Studio and the separate Editorial companion PR.
M3 assets and verification remain with pane 1:1.

## 3D library, M1 and M2 (2026-12-15)

[Engines #373](https://github.com/udienz/video-engines/issues/373), branch
`feat/m1-sculta-1215`. [Decision and pins](docs/decisions/sculta.md).
M1 host smoke passed with an isolated filesystem store, bundle v1 and silent
Remotion output (1080x1920, 50 frames, 2 s, visible ring). Smoke resumed
from stored PNG after supplying the required narration label. Missing tool,
strict geometry and timeout recovered. Two focused unit tests passed.
Initial 300-frame A/B ring 27.776/16.329 s and assembly 22.278/16.245 s.
Generic GLB [#374](https://github.com/udienz/video-engines/issues/374) measured 23.482 and 21.951 s.
129 unit and eight isolated Studio integration tests passed. Lint, types and docs passed.
Next review combined PR CI and start M4-M6 with a separate lock. M3 belongs to
pane 1:1. No production changes. Quota 51% five-hour and 47% weekly.

## Landscape delivery, isolated host validation (2026-12-14)

[Issue #361](https://github.com/udienz/video-engines/issues/361). The previous production
worker rejected the 1920x1080 bundle after narration. On Dell, isolated Remotion renders
using the new composition and Libra audio passed output inspection and full media QC
at 1920x1080 (425.34 s) and 2560x1440 (422.98 s). The API upload path with the new
workers and both active definitions still needs production validation. Follow the
[rollout order](docs/runbooks/production-intake.md) after deployment approval.
Keep render-only tests isolated from automatic private uploads.

## Phase 5 development validated (2026-12-14)

The [Studio style cards](docs/architecture/studio.md) use the preset's style labels.
The two silent samples come from the Danau Toba and Timun Mas development renders.
Chromium checked both clips, keyboard selection, focus return, reduced motion,
the production blocker and automatic preflight. All 30 Studio tests passed.
Only automatic selection can pass production preflight today.

Workflow `33ae6cc8-1188-48ba-89d1-c02769d11618` promoted Danau Toba revision
`a9978d6e-35f5-4b50-bfb2-66e6bde6d1b6` in 210.39 seconds. The father frowns
before shouting. Mother and child look worried during the storm. The 1,800-frame
render preserves the previous AAC stream and all 18 subtitle cues. The player
reached the end after seeking. Human review and production acceptance remain open.

## Phase 4 development validated (2026-12-14)

[Danau Toba](docs/architecture/studio.md#danau-toba-development-preview) ran in the isolated
`ve-chase352` project. Workflow `8d24f9b1-bfec-4838-aac1-4e2fc06a2feb` promoted
`4acc112e-d063-4859-bdd6-f3fce90d9e9d`. Libra Nina spoke 49.36 seconds in ten scenes.
After fixing frame-zero interpolation we retried only the render through the owner API.
Keep the API and orchestrator on matching revisions for task retries.
FFprobe measured 1,800 frames at 30 fps, 1080 × 1920, H.264/AAC.
Headless Chromium played past the first seven seconds and reached the end after a seek.
All 18 captions and action maps matched the plan. The development fixture uses
layered SVG in Remotion. Production remains unchanged.

## Two-scene development preview (2026-12-14)

The [example plan](config/examples/timun-mas-story.json) runs through the same
[owner preview](docs/architecture/studio.md#two-scene-preview). On Dell the browser
started workflow `1a97b998-fc49-4e3e-9bdd-8437ee82fae8` and played promoted artifact
`250dcfe6-7e7b-44f1-9a10-1004f22b102d` past the cut at 3.8 s.
FFprobe reported 312 frames, 720×1280 H.264 with AAC, 10.4 s. Workflow time was
166.9 s. All five sentence/action pairs matched the plan. Eight sampled frames
showed the walk, glance, pursuit and pouch. The adapter and bundle suites passed
107 tests. The worker image rebuilt after the render also passed a cache write
check. The plan is an operator fixture. Free-form editorial generation, a full
episode and production selection remain outside this preview.

## Studio development chase (2026-12-14)

[Setup and scope](docs/architecture/studio.md#danau-toba-development-preview).
On Dell, a browser with a test owner session started workflow
`6773120f-cdaf-4f8a-95a8-b202d542075a` on an isolated Compose project.
Piper and the dedicated render worker completed through the gateway in 168 seconds.
Studio played the promoted H.264/AAC artifact at 720×1280 (290 frames).
The test used a mounted API and worker source tree. After building the standalone
development image we checked registration and read the same artifact back through
the API. No production rollout. Normal Studio requests still block character animation.

## Chase HD benchmark (#351, 2026-12-13)

The local adapter rendered the same narrated shot at 720×1280 and 1080×1920.
See [measurements and reproduction](workers/render/local/README.md#chase-output-resolution).
The development-only constructor switch and the Studio block remain in place.

## Local worker preview (#350, 2026-12-13)

The [development profile](docs/architecture/render-bundle.md#development-profile-for-character-animation-v5)
uses the fixture from video-editorial #189. Only the local adapter constructor enables it.
No Studio scheduling or deployment. The local adapter rendered 289 frames at 360×640
with Indonesian Piper narration, sentence cues, music and captioned action. Dell scope
elapsed 42 seconds, peak memory 1,499,742,208 bytes, two cores. The test store supplied
the artifacts. Inspect the MP4 before considering any further template or capability rollout.

## Studio visual preflight (#345) and development preview (#346), 2026-12-13

The owner and agent preflight routes share checks with request creation. The dashboard
uses preset style labels and requires preview before submission. New develop tasks
carry input.visual_plan and input.input_type. Coordinate with video-editorial #184.
Character tracks remain unavailable in bundle v4. No production activation or deployment.

See [local preview instructions](workers/render/local/README.md#timun-mas-development-preview).
Dell development render of 300 frames at 360×640 took 34 seconds with two CPUs,
one browser render and software WebGL. The scope recorded 56.99 CPU seconds and
1,595,904,000 bytes peak memory. The highest two-second sample of the temporary
directory was 52,552 KiB excluding build cache. Audio synthesis and mux ran separately.
Inspect the preview before planning worker integration. This measurement does not
predict 1080p performance.

## Studio package recovery (#347)

After #344, angka-waktu passed intake but its captionless v1 bundle failed render. The pumice simulation lacked taxonomy.themes. See the [Studio runbook](docs/runbooks/studio-production.md#recover-a-studio-video) for unresolved fields. Video Editorial handles captionless stills and unique theme matches at package time.

## Empty Studio targets (#343)

The provider retry on angka-waktu succeeded. Intake still rejected package.target_platforms.0 because the editorial serializer turned an empty list into a blank string. See video-editorial #183 and the Studio production runbook for the automatic private destination rule.

## Destination readiness ([#341](https://github.com/udienz/video-engines/issues/341), 2026-12-13)

Read-only production queries found six Instagram holds on revision 1.1 of `paradoks-olbers_id_short_std` and three on 1.2. Both packages requested YouTube, Instagram and TikTok for science. Only YouTube was configured. Neither narration task reached a worker. Confirm the intended targets before following the [recovery steps](docs/runbooks/studio-production.md#recover-a-studio-video). No production changes or retries.

## Studio recovery ([#339](https://github.com/udienz/video-engines/issues/339), follow-up to #338, 2026-12-13)

- Git drafts had no next action and the abandon endpoint accepted Git edits. The dashboard links to the source and adoption request form. Owner writes now lock and check ownership. Operators still import the latest checkout and update the registry through the [existing procedure](docs/runbooks/studio-production.md#2-presets-legacy-import-adoption).
- A cancelled revision left the Video waiting for changes but the API refused new notes. Studio now queues one fresh revision and keeps the cancelled task. Missing tasks, receipts and hold reasons have diagnostic steps. Inventory offers retry on Studio errors instead of guessing ownership.
- Local evidence from focused dashboard and PostgreSQL integration tests covers a 503 followed by reload, assisted revision through intake, automatic and manual gates, preset correction with asset reuse, and Git adoption with retry through package 2.1. The tests use runner API calls and synthetic packages.
- Host recovery remains unverified. No deployment, registry edit or production retry. The read-only snapshot showed a provider hold on `angka-waktu_id_short_std` (`codex.provider`). Resolve the provider failure before retrying.

## Studio long videos ([#332](https://github.com/udienz/video-engines/issues/332))

The Indonesian Jaka Linglung Short hit `render.too_long` at 293.4 seconds. The long edition needs its own Video ID and QA. See [Studio production settings](docs/architecture/studio.md#production-settings) for the separate render budget.

## Owner restart for blocked jobs ([#328](https://github.com/udienz/video-engines/issues/328))

Implemented on `fix/restart-cancelled-task` (2026-12-13). The existing **Ulangi** action restarts an individually cancelled task after its prerequisites succeed. See [task execution](docs/architecture/task-execution.md). 209 focused tests passed. No production job was restarted.

## P0 — OWNER-MANDATED: Studio failure recovery (Issue #325)

Implemented and tested on `fix/studio-325` (2026-12-12). See [Issue #325](https://github.com/udienz/video-engines/issues/325) and [recovery steps](docs/runbooks/studio-production.md#recover-a-studio-video). No deployment or production data changes.

## Automatic private upload ([#330](https://github.com/udienz/video-engines/issues/330))

New non-shadow automatic Videos, including translations, use the private upload gate after QC. Existing policies stay in place. See [Studio](docs/architecture/studio.md#autonomy-stop_at-and-the-schedule-switch).

- 27 integration tests passed on PostgreSQL 19 and Redis 7.4 (`test_studio_owner.py` and `test_studio_handoff.py`). 39 dashboard tests passed (`Studio.test.tsx` and `nextStep.test.ts`). Lint, type checks and docs checks passed.
- Resume with `gh pr checks fix/studio-325`. Address any failed checks on this branch. Leave merging to the maintainer. After deployment use the owner actions on affected Videos individually. Never bulk retry, bypass review or overwrite a rejection.

## OPEN WORK at 2026-12-12 ~20:50 WIB (read this first)

0. **FIRST (2026-12-12 ~21:10 WIB): deploy the Libra language fix.** engines#322 (merged) maps `id-ID` to `id`; before it, the production of `jaka-linglung-bledug-kuwu_id_short_std` sits in HOLD at task `narrate` (`tts.language_unsupported`; Libra lists `id`, the script says `id-ID`). The preset change (#320) is deployed. The worker image is building from main: `docker build ... -t video-engines/worker-render:dev-f5-hf3` (log `~/studio-work/build-worker-*.log`; `docker images | grep dev-f5-hf3`). When it exists: set `image: video-engines/worker-render:dev-f5-hf3` for `worker-render` and `worker-tts` in `infrastructure/compose/compose.dell-node.yaml` (commit via PR), then `cd ~/ve-prod && scripts/dell-stack.sh node up -d`, check both workers `healthy` and registered (`docker logs video-engines-node-worker-tts-1 | grep registered`), then in the dashboard open the Video, Task/Inventaris job `narrate` and "Coba lagi". Rollback: image `dev-f5-hf` (still on the host).
1. **Preset change (engines#320) is deployed and verified (api image `0735bb89c9bc` healthy).** Old note: engines#320 (`0735bb89c9bc`: `PUT /videos/{id}/preset` + select in the Ringkasan tab) is merged. `~/ve-prod` is checked out at it, `.env` has `VE_IMAGE_TAG=0735bb89c9bc`, dump `~/studio-work/prod-backup/pre-0735bb89c9bc-*.dump`, images were building (log `~/studio-work/build-0735bb89c9bc.log`). Finish: `cd ~/ve-prod && docker images | grep 0735bb89c9bc` (expect api, orchestrator, worker-gateway, footage, dispatch-agent, migrate), else rerun `scripts/dell-stack.sh prod build migrate worker-gateway footage api ingress orchestrator dispatch-agent`; then `scripts/dell-stack.sh prod up --detach --wait`; verify `docker ps | grep prod` all healthy, `curl http://10.77.0.2:18000/healthz`. No migration. Rollback: `VE_IMAGE_TAG=25de717343d5`.
2. **Then fix the held Video:** `jaka-linglung-bledug-kuwu_id_short_std` has preset `science-long` (brand science) but its package says brand storytelling (`studio.brand_mismatch`; its status is `approved` now, DB check 2026-12-12 20:50). In the dashboard open the Video, Ringkasan, set preset `storytelling-long`, "Simpan preset", then "Susun paket ulang". Not done yet.
3. **Timun Mas simulation (not finished):** unattended `claude -p` as `ve-editor` is running (prompt `/var/lib/ve-editor/work/timun-prompt.md`, workspace `/var/lib/ve-editor/work/youtube-shorts`, output `/var/lib/ve-editor/work/deliveries/timun-mas/`, log `.../deliveries/sim1.json`, timeout 3 h from 19:55). At 20:50 it had `SCRIPT.md` and renders under `out/timun-mas/`, no `final.mp4` yet. Check: `sudo ls -la /var/lib/ve-editor/work/deliveries/timun-mas; pgrep -u ve-editor -f "claude -p # Environment"`. If it ends without `final.mp4`, read `sim1.json` (`result`) and `REPORT.md` for the cause and fix it.
4. **After the simulation:** owner wants (a) the Timun Mas result delivered to Video Engines, and (b) a rewritten baseline Scheduler prompt that can deliver (not a raw copy of the editorial prompt), based on what the simulation proved. Gaps found so far (report these): the 15:35 scheduler run died on the 5-hour Claude limit (quota shared with interactive sessions; runs at 21:35, 03:35, 09:35 succeeded); resume-from-checkpoint never proven; baseline prompt only writes editorial packages (no render, no send); an independent MP4 has no route to intake (`video-package` needs a `PH-ID`, QA report and AUTO_ACCEPT; master route is video-editorial issue #31); `ve-editor` had no Node, Remotion project or Piper voice, so I provisioned `/var/lib/ve-editor/work` by hand (Node 22 in `/opt/node22`, venv, voice) and this must become part of the runner install; the workspace checkout is not pulled, so the scheduler still reads the old `prompt.md` from claude-project (new `run.sh` is on claude-project `main`).
5. **Open owner decisions:** second F5 TTS worker ([engines#319](https://github.com/udienz/video-engines/issues/319)); WireGuard-port firewall for `compose.dell.yaml`; whether to delete `~/ve-node`.

## Applied (2026-12-12 ~19:40 WIB, Host validated)

- engines#317 (`25de717`) and editorial#181 merged; `~/ve-prod` at `25de717`, `VE_IMAGE_TAG=25de717343d5`, schema `0019`, all `video-engines-prod` services healthy, API and Gateway `/healthz` 200. Rollback: `VE_IMAGE_TAG=d69bb0432349`, restore `~/studio-work/prod-backup/pre-25de717-*.dump`.
- `video-engines-node` and `-store` now managed by `scripts/dell-stack.sh` (store untouched, node render/tts workers recreated and healthy, same image).
- `/opt/ve-studio-runner/run-runner.sh` updated (baseline prompt check); claude-project main has `install-skills.sh` and `project/video-studio/skills.md`.
- Simulated as `ve-editor`: `prompts/scheduler-daily.md` from merged main readable, `video` and `cartoon-3d-short` skills visible. Not run: a full scheduler run or a Studio request with `/skill` mention.
- Old compose copies `~/ve-node` can be removed once you are happy (backup in `~/studio-work/compose-backup-20261212T190538`).

## Status

| Task | State | Where |
|---|---|---|
| T1 `request.invalid` on large prompts | code done | engines PR (this branch). Cause: dashboard sent `language: null` / `overrides: null`; the contract rejects explicit null (length was fine: 8 KB vs 50000 limit). Fix: omit optional fields; the 422 message now names the failing field. |
| T2 TTS choice + regenerate | code done | per-Video TTS override (migration `0019`), "render again" (`kind: render`), `generator: "ai"` for scene regen, dashboard controls (Produksi tab, scenes). Per-scene TTS not done (one `media.tts` task per Video). Compose: Libra built into the render image, `worker-tts` default engine `libra`. |
| T3 baseline prompt | code done | editorial PR (`prompts/scheduler-daily.md`) + claude-project runner scripts fail with `prompt.missing` when absent/empty. |
| T4 skills | partly | `/video` family and `cartoon-3d-short` installed for `ve-editor` (`project/video-studio/runner/install-skills.sh`); `/skill` mention passed as `requested_skills` in `.studio/task.json`; prompts honor it (editorial PR). Docs: `project/video-studio/skills.md`. |
| T5 compose consolidation | code done | `scripts/dell-stack.sh <prod\|node\|store\|all>`, four compose files now tracked; rendered config identical to running (checked with `docker compose config`). Backup: `~/studio-work/compose-backup-20261212T190538`. |

## Decisions

- Compose project names/volumes/networks unchanged, so apply is a no-op recreate-wise.
- F5 and Libra are both in the image, but one TTS worker speaks one engine (`VE_RENDER_VOICE_ENGINE`, default `libra`). A Video override to F5 fails `tts.engine_unavailable` until a second F5 worker with engine routing exists. Not built.
- Security review flagged `compose.dell.yaml` ports on `10.77.0.2` (18000/18080/18100). Unchanged (existing topology, WireGuard-bound); option: firewall to the VM and worker peers only, or Caddy `header_up X-VE-Client-IP`. Owner decision.

## Next steps

- Merge order: video-editorial PR first, then claude-project runner scripts (`sudo install -m 755 project/video-studio/runner/run-runner.sh /opt/ve-studio-runner/`), then engines PR.
- Deploy engines per `docs/runbooks/studio-production.md` (pg_dump first; migration `0019` is new), then `cd ~/ve-prod && git checkout <merged main> && scripts/dell-stack.sh prod up -d` and `... node up -d` (worker image needs rebuild for Libra default).
- Test "render again" on dev before trusting it from `approved_for_handoff`.
