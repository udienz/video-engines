# Release Checklist

The step-by-step bring-up and the MVP acceptance checklist are in [MVP Host Bring-up](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/mvp-host-bringup.md); this page keeps the release evidence. Use it for each release. A box is ticked only with evidence: a CI run, command output, or a dated note about a host. The state of the first MVP release is recorded below; it is **not ready**.

## Checklist

- [ ] CI green on the release commit: lint, types, unit, contract, integration, dashboard, Compose boot, and the NFS workflow
- [ ] `make test-integration` passes locally on the release commit, with FFmpeg: CI skips the 22 `ffmpeg` tests (note the FFmpeg version)
- [ ] Every [fault scenario](../testing/fault-scenarios.md) has a passing test
- [ ] Migrations applied from an empty database and from the previous release
- [ ] [Backup](../../infrastructure/backup/README.md) restored on the real off-site destination
- [ ] [NAS acceptance](https://github.com/udienz/video-engines/issues/89) on the production host
- [ ] Owner sign-in verified on the LAN path and the Cloudflare Access path ([Owner Access](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/owner-access.md))
- [ ] One production from intake to publishing handoff on the owner's hardware
- [ ] One HOLD notification delivered on the host
- [ ] Worker probes and benchmarks on the owner's hardware, defaults updated from them
- [ ] Rollback rehearsed ([Deployment](deployment.md#rollback))
- [ ] Limitations and resource needs reviewed
- [ ] The owner approves the release

## Evidence today (2026-12-02)

On commit `4c6966c` of pull request #114, [CI](https://github.com/udienz/video-engines/actions/runs/46705181176) and the [NFS workflow](https://github.com/udienz/video-engines/actions/runs/46705181655) passed: 458 unit and contract tests, 291 integration tests with 2 skipped there and run by the NFS workflow, 11 dashboard tests, and the Compose boot. That is evidence for CI and the fault scenarios, from an empty database only; an upgrade from the previous release is not tested. No release commit is chosen yet, so no box is ticked. Every box that names a host is open.

| Open item | Issue |
|---|---|
| NAS on the production host | [#89](https://github.com/udienz/video-engines/issues/89), [#39](https://github.com/udienz/video-engines/issues/39) |
| Off-site backup and restore | [#42](https://github.com/udienz/video-engines/issues/42) |
| Sign-in on LAN and through Access | [#44](https://github.com/udienz/video-engines/issues/44) |
| End-to-end on the owner's hardware | [#47](https://github.com/udienz/video-engines/issues/47) |
| Telegram delivery | [#83](https://github.com/udienz/video-engines/issues/83) |
| iGPU validation and benchmarks | [#36](https://github.com/udienz/video-engines/issues/36), [#49](https://github.com/udienz/video-engines/issues/49) |

## Known limitations

- Publishing: the YouTube adapter has uploaded three videos from the development host (see [Publishing Adapters](../architecture/publishing-adapters.md)); the automatic private upload is built, off (`auto_private` is false on both destinations), and has not run against YouTube. Production acceptance of publishing is not claimed. Instagram and TikTok do not exist.
- Only the development Compose topology exists. Multi-node operation is untested on separate hosts.
- Media work: CPU transcode, technical QC, and a TTS worker (F5, spoken once) and a render worker (Remotion, optional HyperFrames) that has not been measured on the target host. No editorial QC.
- Single owner. No roles or delegation.
- Execution defaults (timeouts, leases, weights) are starting values, not measurements.
- No rate limit on uploads or intake.

## Resource needs

Not measured on the target host. The temporary control plane uses about 235 MB of memory; a render worker is limited to 1500 MiB by default and needed it for one 1080x1920 scene ([render README](../../workers/render/README.md#resources)). Size workers after issue #49.

## Rollback

[Deployment, Upgrade, and Rollback](deployment.md#rollback).
