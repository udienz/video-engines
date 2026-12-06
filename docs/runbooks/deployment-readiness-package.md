# Deployment Readiness Package

- Last checked: 2026-12-06
- Intended target: one Video Engines host with a separately mounted durable artifact disk; worker placement may move to another host later.
- Status: **runbook package assembled; production Compose topology and target-host validation are not complete.** Do not call the system production-ready.

This page is the executable-documentation index. Use the linked runbooks as the detailed procedures; do not copy their commands into a second source of truth.

## 1. Hardware and operating system

- [MVP Host Bring-up](mvp-host-bringup.md): hardware/OS prerequisites, host preparation, ports, user/group permissions, ingress, provider credentials, Piper, smoke tests, backup, rollback, migration, and MVP acceptance checklist.
- [Owner Actions](owner-actions.md): server, disk, deployment access, measurement window, provider keys, YouTube OAuth, Telegram, and workflow-scope actions.
- Current measurements are development-host evidence only; target Dell 5070/production host resource limits are still open (#34, #49).

## 2. Software and pinned versions

- Python 3.13.18, Node 22, PostgreSQL 19.0, Redis 8.4.0.
- Piper 1.8.0 and voice `id_ID-news_tts-medium`; voice files are pinned to a Hugging Face revision and SHA-256 checksums in `infrastructure/docker/worker-render.Dockerfile`.
- Remotion is pinned by `workers/render/remotion/package-lock.json`; optional HyperFrames by its package lockfile.
- Python dependencies are pinned by `uv.lock`; dashboard dependencies by pnpm lockfile.
- HyperFrames is off by default; its optional image build and target-host measurement remain open (#175).

## 3. Docker Compose topology

- Current topology: `infrastructure/compose/compose.dev.yaml`. It is the only deployable Compose topology today and is used by CI and the temporary VPS.
- **Production/homelab Compose topology does not exist yet.** The dev topology binds ports to loopback, labels the node `dev-node`, and uses development secrets/volumes. Do not treat `make up` as a production deployment.
- The target-host production overlay, stable durable-disk bind mount, and non-development node identity must be implemented and tested before deployment. See [Deployment, Upgrade, and Rollback](deployment.md), storage issue #89, and owner action B2.

## 4. Database and Redis initialization

- Compose starts PostgreSQL and Redis with file-mounted secrets and health checks.
- The one-shot `migrate` service applies database migrations before API/Orchestrator services become ready.
- Redis uses an ACL file; no application password is stored in Compose environment variables.
- Use `make db-check`, `make db-current`, and `make smoke` after initialization. Production initialization remains blocked by the missing production Compose topology.

## 5. Storage configuration

- The current implementation is the filesystem adapter. It can use a local directory or mounted disk through `VE_STORAGE_DIR`; no S3/RustFS service is required for the initial MVP under the pending storage proposal (owner action B2).
- [Artifact Storage](../architecture/artifact-storage.md) and the proposed [Storage Evolution and Retention](../decisions/mvp-storage-evolution-and-retention.md) describe dedicated disk now and RustFS later. The proposal is not owner-confirmed (B2).
- The host bind mount is not wired into a production Compose file yet. Do not set a guessed host path or silently fall back to the OS disk.
- RustFS/S3 adapter is not implemented. Keep artifact IDs and task/editorial contracts provider-neutral.

## 6. Environment variables and secrets

- Start from `config/.env.example`; the actual `.env` is untracked.
- Use `make secrets` for generated internal secret files. Real-host secrets use `sudo make secrets SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE= SECRETS_ARGS=--external`.
- [Secret Handling](../decisions/mvp-secret-handling.md) defines file mounts and least privilege.
- Do not commit tokens, provider keys, database passwords, OIDC secrets, or backup passwords.

## 7. Provider configuration

- Pexels and Pixabay keys are stored in the managed credential vault, not in environment files or editorial packages.
- Provider mock tests pass; real Pexels/Pixabay search/download has not been verified. Pexels key issuance may be paused; Pixabay key requires owner setup (#185).
- [Footage Service](../decisions/mvp-footage-service.md) defines the service and provenance contract.

## 8. TTS and voice

- Piper and the selected Indonesian voice are baked into the render image at build time; no runtime network download is required.
- Voice model license remains unconfirmed; the Piper package license and voice dataset license are separate.
- Word-level alignment is not implemented. The current behavior uses sentence timing.
- See [TTS Inside the Render Worker](../decisions/mvp-tts-in-render-worker.md); owner confirmation C2 and target-host profiling remain open (#159).

## 9. Engine deployment

- Dev topology: `make up`, `make smoke`; `make up-media` starts the FFmpeg worker; `make up-render` starts the Remotion render worker.
- Workflow definitions: `production-master` transcodes a master MP4 and runs QC; `production-render` renders a bundle and runs QC.
- Publish `production-master` for the current editorial `send_handoff.py --master` path. Publish `production-render` only for a render-bundle handoff.
- [Production Intake](production-intake.md) documents the canonical sender and owner API path.
- Production Compose and host deployment remain blocked (#157, #163).

## 10. Editorial configuration and handoff

- Canonical `/video` skill source: `video-editorial/.claude/skills/video*`; `claude-project` contains workspace symlinks.
- The editorial sender requires `VE_INTAKE_URL`, `VE_TOKEN_FILE`, and optionally `VE_CA_FILE`; secrets must be supplied by the scheduled runtime, not committed.
- [Daily Editorial Scheduler](https://github.com/udienz/video-editorial/blob/main/docs/workflows/daily-editorial-scheduler.md) describes the checkpointed send process. The Scheduled Task is not active and has not completed a real cycle (#18).
- Intake response ledger is written by `scripts/send_handoff.py`; master packaging is routed through that sender in editorial PR #70 (CI green, review/merge pending).

## 11. Health checks and smoke tests

- Compose health checks use `/readyz`; API/owner routes and service readiness are described in [Deployment](deployment.md).
- Run `make compose-config`, `make smoke`, and the media/render worker health checks.
- For intake, use `GET /v1/intake/{package_id}/{revision}`; for owner diagnostics, use the Owner API.
- A passing development smoke test is not a production E2E.

## 12. Backup and restore

- [Backup and Restore](../../infrastructure/backup/README.md): Restic, rclone, PostgreSQL dump, promoted object store, restore verification, and host-test procedure.
- CI and development-VM restore tests exist. The target-host daily schedule and restore against the deployed artifact store are still open (#42, #89).
- A dedicated disk or RustFS is not a backup.

## 13. Rollback and migration

- [Deployment, Upgrade, and Rollback](deployment.md) describes migrations and rollback.
- [MVP Host Bring-up](mvp-host-bringup.md) describes backup-first upgrade, migration to a new server, worker re-enrollment, and acceptance.
- Migration has not been rehearsed on a target host. RustFS migration requires a tested S3 adapter and verified checksum transfer.

## 14. Troubleshooting

- [MVP Host Bring-up](mvp-host-bringup.md) includes health, logs, backup, rollback, and failure checks.
- [Render Worker](../../workers/render/README.md) documents resource and renderer limits.
- Issue #168 tracks packages that do not reach intake or do not produce a video; issue #192 tracks the footage service redeploy/retest.

## 15. MVP acceptance

The MVP is not accepted until the following are proven on the real target host:
- [ ] Production Compose topology with durable storage mount and production node identity.
- [ ] Database migration, Redis health, and service readiness.
- [ ] One real editorial master handoff reaches intake and `production-master`.
- [ ] FFmpeg transcode, media QC, approval, and private YouTube upload with provenance credits.
- [ ] Backup schedule and restore of PostgreSQL plus promoted artifacts.
- [ ] Worker restart/recovery, timeout, and storage failure behavior.
- [ ] Target-host resource measurements for Piper, media worker, Remotion, and optional HyperFrames.
- [ ] Provider live search/download and clip provenance verified.
- [ ] Scheduled editorial cycle completes and records a checkpoint.

See [owner actions](owner-actions.md) and [cross-repository test matrix](https://github.com/udienz/claude-project/blob/main/project/video-engines/TEST-MATRIX.md) for blockers and evidence.