# MVP Host Bring-up

One document from an empty host to the first real production, then the MVP acceptance checklist. It joins the existing runbooks in the order an operator needs them and adds the checks that were missing. Every command here exists in this repository; a step that has only been exercised in CI or on the temporary VPS says so.

**Status (2026-12-06): nothing in this runbook has been run on the target host.** The parts ran separately: the Compose topology in CI, the control plane on the [temporary VPS](temporary-vps.md), renders on a WSL2 development host. Owner-side blockers are listed once in [Owner Actions](owner-actions.md). Do not record the MVP or production readiness as reached until the [acceptance checklist](#mvp-acceptance-checklist) is filled in with evidence from the real host.

## 1. Prerequisites

| Need | Value | Source |
|---|---|---|
| Host | One x86-64 Linux host. Target: the owner's Dell 5070 mini PC. The temporary VPS is a stand-in for the control plane only | [Worker Hardware Profile](../architecture/worker-hardware-profile.md) |
| OS | Any Linux that runs Docker Engine. The images use Debian bookworm; CI runs Ubuntu 24.04 | `.github/workflows/ci.yml` |
| Memory | Control plane about 235 MB (measured on the VPS). A render worker is limited to 1500 MiB by default; the 1080x1920 scene of a bundle needed that much. Plan at least 4 GB for control plane plus one Piper render, and 8 GB when the worker narrates with F5 (the F5 model alone peaked at 3.3 GB) | [render README](../../workers/render/README.md#resources) |
| Disk | At least 20 GiB free for images (the render image is about 1.7 GB) plus the artifact store. Retention does not exist yet, so the store only grows ([decision](../decisions/mvp-storage-evolution-and-retention.md)) | `scripts/preflight.py` |
| Docker | Engine 24 or newer with Compose v2, run by a user who can reach the daemon | `scripts/preflight.py` |
| Tools | `make`, `git`, `python3` 3.11 or newer on the host. `ffmpeg` on the host only to run `make test-integration` | [Development](../development.md) |
| Pinned in images | Python 3.13.18, Node 22, PostgreSQL 19.0, Redis 8.4.0, Piper 1.8.0 with voice `id_ID-news_tts-medium`, Remotion from `package-lock.json`, HyperFrames (optional) from its lockfile | Dockerfiles and `infrastructure/compose/compose.dev.yaml` |
| Network | Outbound to Docker Hub and Hugging Face at build time; outbound to the stock providers and Google from the `footage` and publisher processes at run time. Workers have no route outside by design | [Worker Gateway](../architecture/worker-gateway.md) |

Run the host check before anything else. It is read-only and names every gap:

```bash
python3 scripts/preflight.py --production --render \
  --secrets-dir /etc/video-engines/secrets --env-file .env
```

`FAIL` stops the bring-up; `WARN` is explained on the line. After step 3 run it again.

## 2. Get the code and the settings

```bash
git clone https://github.com/udienz/video-engines.git && cd video-engines
git checkout <release commit>      # never a moving branch on a production host
make env-production                # creates .env from config/.env.production.example if missing
```

If `.env` already exists from development, back it up and replace it with `config/.env.production.example` before continuing; `make env-production` never overwrites an existing file.

Edit `.env` (placeholders only live in the example):

| Variable | Set to | Why |
|---|---|---|
| `VE_ENVIRONMENT` | `prod` | Services then refuse any value containing `change-me` |
| `VE_INGRESS_BIND`, `VE_INGRESS_ADDRESS` | The host's LAN address | The HTTPS ingress serves the LAN; never `0.0.0.0` |
| `VE_OWNER_SUBJECT`, `VE_OIDC_*`, `VE_OWNER_PUBLIC_ORIGIN` | Per [Owner Access](owner-access.md#api-configuration) | Owner sign-in |
| `VE_INTAKE_WORKFLOW_KEY` | `production` (or set it in the dashboard) | Intake answers 503 while empty |
| `VE_NOTIFY_TELEGRAM_CHAT_ID` | The chat ID | HOLD notifications; also needs the bot token secret |
| `VE_RENDER_MEMORY_LIMIT`, `VE_RENDER_CONCURRENCY` | Measured values for the host | Compose defaults are 5g (F5; 1500m for Piper only), 1, and `VE_RENDER_CPUS` (`make up-render` sets 0.9 times the host's cores, 5.4 on the 6 cores) |
| `VE_RENDER_WITH_HYPERFRAMES`, `VE_RENDER_RENDERERS` | `0` / `remotion` unless the owner chose HyperFrames ([owner decision C1](owner-actions.md#c-decisions)) | A second renderer is opt-in |
| `VE_HOST_ARTIFACTS_DIR` | Absolute path on the dedicated disk, e.g. `/srv/video-engines/artifacts`; keep container `VE_STORAGE_DIR` at its default | Production Compose binds `staging/` and `objects/` here; [Artifact Storage](../architecture/artifact-storage.md#configuration) |
| `VE_PRODUCTION_NODE_NAME` | `video-engine-primary` | Dedicated production worker/dispatch identity |
| `VE_IMAGE_TAG` | The checked-out 12-character commit SHA | Reproducible image tags |
| `VE_EXEC_*` | Keep defaults until target-host measurements exist | [Task Execution](../architecture/task-execution.md) |

Before initializing storage, mount the dedicated disk so that `VE_HOST_ARTIFACTS_DIR` is on that filesystem (not the OS disk). Load the values from `.env`, verify the device, then create the two directories with the container UID:

```bash
set -a; . ./.env; set +a
findmnt -T "$VE_HOST_ARTIFACTS_DIR" -o SOURCE,TARGET,FSTYPE
sudo install -d -o 10001 -g 10001 -m 0750 "$VE_HOST_ARTIFACTS_DIR/staging" "$VE_HOST_ARTIFACTS_DIR/objects"
```

Check that `findmnt` reports the intended dedicated disk before proceeding. Do not initialize the store while the disk is unmounted.


Secrets are files, never environment variables ([Secret Handling](../decisions/mvp-secret-handling.md)):

```bash
sudo make secrets SECRETS_DIR=/etc/video-engines/secrets NODE_NAMES=video-engine-primary SECRETS_MODE= SECRETS_ARGS=--external
```

The command generates the internal ones (database password and URL, credential key, Redis ACL and per-node accounts, worker node token) and prompts for the external ones: the OIDC client secret, the Telegram bot token, and the Cloudflare tunnel token. It never overwrites an existing file and never prints a value. **Back up `ve_credential_key` outside the host**: without it every stored credential is unreadable.

## 3. Start the control plane

```bash
make compose-production-config SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
make storage-init-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=  # once, after findmnt verification
make up-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
make smoke-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=        # must end with SUCCEEDED
make ingress-ca-production SECRETS_DIR=/etc/video-engines/secrets
```

`make up-production` starts PostgreSQL, Redis, `migrate` (applies the single `0001_initial_schema`), `storage-init` (checks the mounted store; it does not initialize it), `api`, `orchestrator`, `footage`, `worker-gateway`, `dispatch-agent` under `VE_PRODUCTION_NODE_NAME`, and `ingress`. The development echo worker is disabled by default. Health checks:

| Service | Port in the container | Check |
|---|---|---|
| api | 8000 | `/healthz`, `/readyz` |
| orchestrator | 8200 | `/healthz`, `/readyz`, `/metrics` |
| footage | 8210 | `/healthz`, `/readyz` |
| worker-gateway | 8100 | `/healthz`, `/readyz` |
| dispatch-agent | 8300 | `/healthz` |
| ingress | 443 | answers with the internal CA; `/metrics` is refused |

```bash
make ps-production                         # every default production service healthy
curl -fsS http://127.0.0.1:8000/readyz     # published on loopback; a failing dependency is named by code
```

`/readyz` answering 503 names the cause: `dependency.schema_missing` means the migration did not run, `storage.unavailable` means the store marker is missing ([Incident Response](incident-response.md)).

## 4. Sign in and enter the credentials

Credentials live in the database, entered once in the dashboard (**Pengaturan**), write-only, sealed with `ve_credential_key` ([Managed Configuration](../decisions/mvp-managed-configuration.md)).

| Credential | Where | What you need | Status |
|---|---|---|---|
| Owner login | authentik client per [Owner Access](owner-access.md) | OIDC client and the owner's `sub` | Worked on the temporary VPS; LAN and Cloudflare Access paths are untested (#44) |
| Pexels key `footage.pexels_api_key` | Pengaturan | A Pexels API key (Pexels has paused new keys) | Never run against Pexels |
| Pixabay key `footage.pixabay_api_key` | Pengaturan | A Pixabay API key | Never run against Pixabay |
| Google OAuth client, then **Sambungkan** per YouTube destination | Pengaturan, tab Publikasi | A Google Cloud project, the redirect `<public origin>/api/v1/owner/oauth/callback` registered, a test account | Never run against YouTube ([Publishing Adapters](../architecture/publishing-adapters.md#what-is-built-for-youtube)) |
| Telegram bot token and chat ID | Secret file `ve_notify_telegram_bot_token` plus `VE_NOTIFY_TELEGRAM_CHAT_ID`, or the dashboard | A bot and the chat ID | No message delivered on a host yet (#83) |

Keep the provider keys to the quota the providers state: Pexels 200 requests per hour and 20,000 per month, Pixabay 100 per 60 seconds. The service enforces both limits and a 24-hour cache.

## 5. Add the workers

```bash
make probe-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=  # what the media worker can prove on this CPU; honest about no device
make up-production-media SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=  # FFmpeg worker: transcode and QC
make up-production-render SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE= # render worker (Remotion) and TTS worker (F5, or Libra with VE_RENDER_WITH_LIBRA=1 VE_RENDER_VOICE_ENGINE=libra); about 7.7 GB image with F5, first build is slow
```

The F5 voice (and the Piper fallback files) are inside the render image, fetched at build time from pinned Hugging Face revisions with checksums, so there is nothing to install on the host. The render worker offers `media.render` as `validated` only if its renderers are present, and the TTS worker offers `media.tts` as `validated` only if its configured engine (F5 or Libra) is present (never Piper instead; see the [narration runbook](narration.md)): check that capability in the dashboard under Workers or `GET /v1/owner/workers`. To add HyperFrames: set `VE_RENDER_WITH_HYPERFRAMES=1` and `VE_RENDER_RENDERERS=remotion,hyperframes`, rebuild, and confirm the capability again. The HyperFrames image build has not been run yet. For a worker on a second host see [Worker Onboarding](workers.md); that has never run on separate hosts.

## 6. Open intake for editorial

```bash
make submitter-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE= # writes ve_submitter_token
make publish-workflow-production WORKFLOW=production-master SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE= # editorial sends a master MP4
```

Set the intake workflow key if `.env` does not ([Production Workflow and Intake](production-intake.md)). Give the token to the editorial scheduler through its secret store, and for a cloud scheduler add the nginx forwarding from [Intake Reachable from Outside](../decisions/mvp-public-intake.md). Editorial then sends a package with `scripts/send_handoff.py` ([sending guide](https://github.com/udienz/video-editorial/blob/main/docs/workflows/kirim-intake.md)); the status route `GET /v1/intake/{package_id}/{revision}` shows progress ([Intake Status](../decisions/mvp-intake-status.md)).

## 7. Backup and restore

Set it up before the first real production, because artifacts exist once between backups ([Backup](../../infrastructure/backup/README.md)):

1. Install `restic` and `rclone` on the host, write `/etc/video-engines/backup.env` (mode 0600) as the Backup README shows.
2. Prove the Restic password against the repository, then `make restic-password-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`.
3. `VE_BACKUP_ENV_FILE=/etc/video-engines/backup.env infrastructure/backup/host-test.sh` must create a snapshot, restore it, and verify every promoted artifact. At least one promoted artifact must exist, so run it after the first production.
4. Schedule the daily backup (cron example in the Backup README) and run `verify-restore.sh` on a schedule too.

Restoring from the real off-site destination has not been done (#42).

## 8. Monitoring, logs, and alerts

No collection stack is deployed ([Observability](../decisions/mvp-observability.md)). What exists: JSON logs with correlation IDs (`make logs-production`), `/metrics` on every service reached from inside the Compose network, HOLD notifications by Telegram or webhook, and the dashboard **Attention** view. Check by hand until a stack is chosen:

```bash
set -a; . ./.env; set +a
df -h /var/lib/docker /etc/video-engines "$VE_HOST_ARTIFACTS_DIR"    # warn at 80 percent; retention does not exist yet
make ps-production
make logs-production
```

## 9. Deploy, upgrade, and roll back

Use [Deployment, Upgrade, and Rollback](deployment.md) unchanged. Before an upgrade run `python3 scripts/preflight.py --production --render --secrets-dir /etc/video-engines/secrets --env-file /etc/video-engines/.env`, take a verified backup, then `git pull --ff-only`, update `VE_IMAGE_TAG` in `.env` to the new commit SHA, and run `make up-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`. A rollback with a new migration restores the database taken before the upgrade. A rollback has not been rehearsed on a host.

## Move to another host

The store and the database are the state; everything else is rebuilt from the repository and the secrets. The application contracts do not change ([decision](../decisions/mvp-storage-evolution-and-retention.md)).

1. On the old host stop the writers (`api`, `orchestrator`, `footage`, `worker-gateway`) and run a backup, then `verify-restore.sh`.
2. On the new host run steps 1 to 3 through secret generation. Copy the secret files, **especially `ve_credential_key`**, from your offline copy; mount the dedicated disk and set `VE_HOST_ARTIFACTS_DIR` in `.env`.
3. Restore the database and the `objects/` tree from the snapshot ([Backup](../../infrastructure/backup/README.md)). Keep the current filesystem provider until the RustFS adapter is implemented and verified; do not switch `VE_STORAGE_PROVIDER` based on the proposal alone.
4. Run `make storage-init-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=` only after verifying the dedicated mount, then `make up-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`, `make smoke-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`, and `make up-production-media SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`. Start `make up-production-render` only if the selected workflow uses a render bundle.
5. Point DNS or the reverse proxy and the editorial scheduler at the new host. Re-trust the ingress root certificate on devices if the CA volume was not carried over.

This procedure is written from the design and the restore test; it has not been run.

## Troubleshooting

| Symptom | Likely cause | Do |
|---|---|---|
| `make up-production` stops at `migrate` | Database revision from an older schema | The first release squashed migrations; recreate the database ([Roadmap](../implementation-roadmap.md#penyatuan-migration-2026-12-02)) |
| `/readyz` 503 `storage.unavailable` | Store not mounted or marker missing | Verify `findmnt`; only then run `make storage-init-production` once. Never initialize an unmounted mountpoint |
| Intake answers 503 | No intake workflow key | Set it in Pengaturan or `.env` |
| Intake answers 401 | Submitter token missing or revoked | `make submitter-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=` again, give the new file to editorial |
| Footage request fails `footage.credential_missing` | Provider key not entered | Enter it in Pengaturan |
| `footage.rate_limited` | Provider quota | Wait; the service backs off and caches 24 hours |
| Render task HOLD `render.renderer_unavailable` | Bundle asks for a renderer the worker does not offer, and Remotion cannot stand in (the bundle asks for `remotion` at a HyperFrames-only worker, or the worker offers neither) | Enable the renderer in `VE_RENDER_RENDERERS` and rebuild, or rebuild the bundle with `remotion`. A HyperFrames bundle at a worker with Remotion is drawn by Remotion and does not hold |
| Render OOM-killed | Memory limit too low | Raise `VE_RENDER_MEMORY_LIMIT` from a measurement; 1500m is the smallest value that finished one scene |
| No worker picks a task | `scheduling.no_eligible_worker` | Check worker state, heartbeat, and the `validated` capability |
| Google **Sambungkan** refuses | Request not from the public origin | Start it from `VE_OWNER_PUBLIC_ORIGIN` and register the callback in Google Cloud |
| Backup `wrong password or no key found` | The Restic password file was replaced with a wrong value | Backup README, "The restic password in the dashboard" |
| HOLD, nothing arrives in Telegram | Token or chat ID missing | Check the secret file and `VE_NOTIFY_TELEGRAM_CHAT_ID`; messages stay pending until set |

## MVP acceptance checklist

The MVP is reached when every box has evidence (command output, run link, or a dated note). Leave a box open when it was only tested by a mock. Evidence goes in [the roadmap](../implementation-roadmap.md) and in the release checklist.

- [ ] `scripts/preflight.py --production --render` has no FAIL on the target host
- [ ] `make up-production SECRETS_MODE=` healthy and `make smoke-production SECRETS_MODE=` ends in `SUCCEEDED` on the target host
- [ ] Owner signs in on the LAN path and on the remote path (#44)
- [ ] Pexels or Pixabay: one real footage request returns candidates with provenance, on the host (#192, #185)
- [ ] One real stock clip is judged, bundled as version 3, and rendered (#185)
- [ ] `make up-production-media SECRETS_MODE=` and `make up-production-render SECRETS_MODE=` are healthy; the render worker advertises `media.render` as `validated`; one video of at least five minutes renders, with narration in sync and captions
- [ ] The measured time, peak memory, and output size are written in the render README, with Piper timed separately (#49, [TTS decision](../decisions/mvp-tts-in-render-worker.md))
- [ ] QC passes; the approval page lists footage credits; the YouTube description carries them
- [ ] One private upload reaches a test YouTube channel; the video link is recorded (#169, #133)
- [ ] One HOLD notification reaches Telegram (#83)
- [ ] A package goes from the editorial scheduler to a finished video with no manual step (#163)
- [ ] Backup is restored from the off-site destination and every promoted artifact verifies (#42)
- [ ] NAS or the chosen store passes the failure checks on the host (#89)
- [ ] A rollback is rehearsed
- [ ] The owner approves the release

When all boxes are ticked, **MVP Production** may be reported. **Production Readiness** additionally needs the measured defaults, a rehearsed rollback and move, a chosen monitoring stack, retention in place, and the repository settings in the [owner actions](owner-actions.md). **Full Ecosystem** covers more platforms, formats, and automation than the MVP and is tracked in the roadmap, not here.
