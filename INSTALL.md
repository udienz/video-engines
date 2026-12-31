# Production Installation Guide

This guide takes you from a fresh Linux machine to Video Engines running in production, ending with the MVP acceptance checklist. Every command here exists in this repository.

**Status (2026-12-14):** The production control plane and workers have been brought up on the Dell 5070. The landscape render path was validated there at 1920×1080 and 2560×1440. This guide has not been followed end to end on a fresh host. Keep the MVP acceptance checklist open until each item has evidence from the target host.

**One computer, one owner (the shortest path).** `git clone https://github.com/udienz/video-engines.git && cd video-engines && ./install.sh` builds everything, generates every secret, starts the control plane, the workers and the Studio runner, and prints the address and a recovery code. `./update.sh` updates and goes back by itself when the new version is not healthy; `./restore.sh` puts a saved database back. It is not the production topology below: artifacts live in Docker volumes, there is no dedicated disk, and nothing needs `sudo`. Step by step: [Pasang satu perintah](docs/panduan/pasang.md). Status: the scripts and Compose file are checked in CI by `make compose-config`; a full run on a clean machine is recorded in the pull request that added them.

To run on a development machine (local, no dedicated disk), use the plain `make up` flow described in the [Developer Environment](docs/development.md).

---

## 0. Check the host first

Run this before anything else. The script only reads: it starts no containers, writes no files, and prints no secrets. It exits with code 1 if anything fails.

```bash
python3 scripts/preflight.py --production --render \
  --secrets-dir /etc/video-engines/secrets --env-file .env
```

A `FAIL` stops the installation; a `WARN` needs to be read.

### Host prerequisites

| Requirement | Value | Source |
|---|---|---|
| Architecture | x86-64 Linux. ARM64, Windows (WSL2) and Mac are prepared but not verified by a person: [Windows, Mac and ARM](docs/install-windows-mac.md) | `scripts/preflight.py` |
| OS | Any Linux that runs Docker Engine. Images use Debian bookworm; CI uses Ubuntu 24.04 | `Dockerfile` |
| RAM | At least 8 GB, 16 GB is comfortable. The production containers used about 5 GB at one measurement, 2.2 GB of it the voice; a peak has not been measured | `scripts/preflight.py` |
| Disk | At least 20 GiB free for pinned images, plus a dedicated artifacts disk | `scripts/preflight.py` |
| Docker | Engine 24 or newer, Compose v2 2.17+ (needs `--wait`), run by a user who can reach the daemon | `scripts/preflight.py` |
| Host tools | `make`, `git`, `python3` 3.11 or newer. `ffmpeg` only for `make test-integration` | [development.md](docs/development.md) |
| Versions pinned in images | Python 3.13, Node 22, PostgreSQL 19.0, Redis 8.4.0, Remotion from `package-lock.json` | Dockerfile and `compose.dev.yaml` |
| Network | Outbound to Docker Hub and Hugging Face at build time; outbound to stock providers and Google while `footage` and the publisher run. Workers have no outbound route | [Worker Gateway](docs/architecture/worker-gateway.md) |

---

## 1. Get the code

```bash
git clone https://github.com/udienz/video-engines.git
cd video-engines
git checkout <release SHA>      # always a specific commit on a production host, never a moving branch
```

---

## 2. Create the configuration

```bash
make env-production    # copies config/.env.production.example to .env (does not overwrite an existing file)
```

If `.env` already exists from development, back it up and replace it with `config/.env.production.example` before continuing.

Edit `.env`:

| Variable | Value | Why |
|---|---|---|
| `VE_ENVIRONMENT` | `prod` | Services reject `change-me` values in prod mode |
| `VE_INGRESS_BIND`, `VE_INGRESS_ADDRESS` | The host's LAN address | The HTTPS ingress serves the LAN; do not use `0.0.0.0` |
| `VE_OWNER_SUBJECT`, `VE_OIDC_*`, `VE_OWNER_PUBLIC_ORIGIN` | Per [Owner Access](docs/runbooks/owner-access.md#api-configuration), or empty | Owner sign-in through OIDC. Left empty, the owner signs in with a password: [Authentication](docs/runbooks/authentication.md#bootstrap-and-recovery-host-only) |
| `VE_INTAKE_WORKFLOW_KEY` | Leave empty | The API publishes and uses the shipped workflows; name one only to choose your own |
| `VE_NOTIFY_TELEGRAM_CHAT_ID` | Chat ID | HOLD notifications; also needs the bot token file |
| `VE_RENDER_MEMORY_LIMIT`, `VE_RENDER_CONCURRENCY` | Values measured on the host | Compose defaults are 1500m and 1 |
| `VE_RENDER_WITH_HYPERFRAMES`, `VE_RENDER_RENDERERS` | `0` / `remotion` unless the owner chooses HyperFrames | The second renderer is opt-in |
| `VE_HOST_ARTIFACTS_DIR` | An absolute path on the dedicated disk, e.g. `/srv/video-engines/artifacts` | Production Compose bind-mounts `staging/` and `objects/` here |
| `VE_PRODUCTION_NODE_NAME` | Choose a stable node name, such as `dell-node` | Production worker/dispatch identity. Use the same value when generating node secrets. |
| `VE_IMAGE_TAG` | The 12-character SHA of the checked-out commit | A reproducible image tag |

---

## 3. Prepare the artifacts disk and secrets

### Artifacts disk

Mount the dedicated disk before creating the artifact directories. Never initialize storage on a mountpoint that is not mounted.

```bash
set -a; . ./.env; set +a
findmnt -T "$VE_HOST_ARTIFACTS_DIR" -o SOURCE,TARGET,FSTYPE    # confirm it is the right disk
sudo install -d -o 10001 -g 10001 -m 0750 \
  "$VE_HOST_ARTIFACTS_DIR/staging" \
  "$VE_HOST_ARTIFACTS_DIR/objects"
```

### Secrets

Secrets are files, not environment variables ([Secret Handling](docs/decisions/mvp-secret-handling.md)). Compose mounts each file under `/run/secrets` only into the services that need it; workers receive no database or Redis secret.

```bash
sudo make secrets \
  SECRETS_DIR=/etc/video-engines/secrets \
  NODE_NAMES=video-engine-primary \
  SECRETS_MODE= \
  SECRETS_ARGS=--external
```

This generates the internal secrets (database password and URL, credential key, Redis ACL, node tokens) and asks for the external ones: the OIDC client secret, the Telegram bot token, and the Cloudflare tunnel token. It never overwrites an existing file and never prints a value.

> **Back up `ve_credential_key` off the host.** Without this key, every credential stored in the dashboard (footage API keys, Google OAuth, the Telegram bot token) becomes unreadable.

Run `preflight.py` again after this step to confirm every secret file is readable:

```bash
python3 scripts/preflight.py --production --render \
  --secrets-dir /etc/video-engines/secrets --env-file .env
```

---

## 4. Start the control plane

```bash
make compose-production-config \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=

make storage-init-production \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # once only, after verifying with findmnt

make up-production \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
```

`make up-production` starts PostgreSQL, Redis, `migrate` (applies migrations), `storage-init` (checks the store), `api`, `orchestrator`, `footage`, `worker-gateway`, `dispatch-agent` under `VE_PRODUCTION_NODE_NAME`, and the ingress. The development echo worker is off by default.

Without OIDC, create the first password account now: `make setup-link-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE= SETUP_ORIGIN=https://<dashboard address>` prints a one-time link; open it and choose a name and a passphrase ([Authentication](docs/runbooks/authentication.md#bootstrap-and-recovery-host-only)). Until then every owner page answers `auth.not_configured`.

```bash
make ps-production                              # every service must be healthy
curl -fsS http://127.0.0.1:8000/readyz         # API; failing dependencies are named by code
make smoke-production \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # must end in SUCCEEDED
```

Export the ingress root CA certificate to any device that needs to reach the dashboard over HTTPS:

```bash
make ingress-ca-production \
  SECRETS_DIR=/etc/video-engines/secrets
```

Services and ports checked:

| Service | Port | Endpoints |
|---|---|---|
| api | 8000 | `/healthz`, `/readyz` |
| orchestrator | 8200 | `/healthz`, `/readyz`, `/metrics` (only from inside the Compose network) |
| worker-gateway | 8100 | `/healthz`, `/readyz` |
| footage | 8210 | `/healthz`, `/readyz` |
| dispatch-agent | 8300 | `/healthz` |
| ingress | 443 | Uses the internal certificate; `/metrics` is always refused |

> The commands above describe a fresh-host installation. Existing production deployments may use a different topology. See Production Installation Guide for host-specific validation status.

---

## 5. Sign in and enter credentials

Credentials live in the database, are entered once in the dashboard (**Settings**), are write-only, and are encrypted with `ve_credential_key`.

| Credential | Where | What you need | Status |
|---|---|---|---|
| Owner sign-in | authentik client per [Owner Access](docs/runbooks/owner-access.md) | OIDC client and the owner's `sub` | Worked on the temporary VPS; the LAN path and Cloudflare Access are untested |
| Pexels key `footage.pexels_api_key` | Settings | Pexels API key | Never run against Pexels |
| Pixabay key `footage.pixabay_api_key` | Settings | Pixabay API key | Never run against Pixabay |
| Google OAuth, then connect each YouTube destination | Settings, Publishing tab | Google Cloud project, redirect `<address of the dashboard>/api/v1/owner/oauth/callback`; the address is `https://127.0.0.1:8443` or an HTTPS name, never another IP address | [Terbitkan video](docs/panduan/terbitkan.md) (Indonesian) has the steps |
| Telegram bot token and chat ID | Secret file + `VE_NOTIFY_TELEGRAM_CHAT_ID`, or the dashboard | A bot and a chat ID | No message sent from a real host yet |

---

## 6. Add workers

```bash
make probe-production \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # prove what this CPU can do

make up-production-media \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # FFmpeg worker: transcode and QC

make up-production-render \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # render + Libra TTS worker
```

**Voice policy:** this project uses **Libra TTS only** for all speech synthesis and never uses Piper, including for tests or fallback. If Libra is unavailable, synthesis stops and reports an error. See the [narration runbook](docs/runbooks/narration.md).

Confirm the worker capabilities are `validated` in the dashboard (Workers) or with:

```bash
curl -fsS -H "Authorization: Bearer <owner-token>" \
  http://127.0.0.1:8000/v1/owner/workers
```

---

## 7. Open intake to editorial

```bash
make submitter-production \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # writes ve_submitter_token
```

The workflows are already published ([First start](docs/architecture/studio.md#first-start)). Give `secrets/ve_submitter_token` to the editorial scheduler through its own secret store. For a cloud scheduler, add the nginx forwarding from [Intake Reachable from Outside](docs/decisions/mvp-public-intake.md).

---

### Studio

Studio (making Videos in the dashboard) is part of the API. To run it you also need the runner on the host and the render and narration workers; follow [Studio in production](docs/runbooks/studio-production.md). The [Studio user guide](docs/studio-user-guide.md) covers the dashboard.

---

## 8. Set up backups

Set this up before the first production run, because an artifact exists only once between two backups.

1. Install `restic` and `rclone` on the host and create `/etc/video-engines/backup.env` (mode 0600) as described in the [Backup README](infrastructure/backup/README.md).
2. Prove the Restic password against the repository, then:
   ```bash
   make restic-password-production \
     SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
   ```
3. Run `VE_BACKUP_ENV_FILE=/etc/video-engines/backup.env infrastructure/backup/host-test.sh`. It must create a snapshot, restore it, and verify every promoted artifact. At least one promoted artifact must exist, so run it after the first production.
4. Schedule the daily backup (a cron example is in the Backup README) and run `verify-restore.sh` on a schedule too.

> Restoring from the real off-site destination has not been done.

---

## 9. Monitoring

No collection stack is deployed. What exists today: JSON logs with correlation IDs, `/metrics` on every service from inside the Compose network, HOLD notifications by Telegram or webhook, and the dashboard **Attention** view.

```bash
make ps-production
make logs-production
set -a; . ./.env; set +a
df -h /var/lib/docker /etc/video-engines "$VE_HOST_ARTIFACTS_DIR"    # warn at 80 percent
```

---

## 10. Upgrade and roll back

Use [Deployment, Upgrade, and Rollback](docs/runbooks/deployment.md). Before an upgrade:

1. Run `python3 scripts/preflight.py --production --render`.
2. Take a verified backup.
3. `git pull --ff-only`, then update `VE_IMAGE_TAG` in `.env` to the new commit SHA.
4. `make up-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`.

To roll back across a new migration, restore the database taken before the upgrade, then run `make up-production` with the old SHA. A rollback has not been rehearsed on a host.

---

## Troubleshooting

| Symptom | Likely cause | Do |
|---|---|---|
| `make up-production` stops at `migrate` | Database revision from an older schema | Recreate the database; see the [Roadmap](docs/implementation-roadmap.md) |
| `/readyz` 503 `storage.unavailable` | Store not mounted or marker missing | Verify `findmnt`; only then run `make storage-init-production` once. Never initialize an unmounted mountpoint |
| Intake answers 503 | No intake workflow yet | Create the first owner ([Authentication](docs/runbooks/authentication.md)) or restart the API once; or choose a workflow in Settings |
| Intake answers 401 | Submitter token missing or revoked | Run `make submitter-production` again and give the new file to editorial |
| Footage request fails `footage.credential_missing` | Provider key not entered | Enter it in Settings |
| `footage.rate_limited` | Provider quota | Wait; the service backs off and caches for 24 hours |
| Render task HOLD `render.renderer_unavailable` | The bundle asks for a renderer the worker does not offer | Enable the renderer in `VE_RENDER_RENDERERS` and rebuild |
| Render OOM-killed | Memory limit too low | Raise `VE_RENDER_MEMORY_LIMIT`; 1500m is the smallest value that finished one scene |
| No worker picks up a task | `scheduling.no_eligible_worker` | Check worker state, heartbeat, and the `validated` capability |
| Google **Sambungkan** (Connect) refuses | The dashboard is open at an address Google does not accept | With `VE_OWNER_PUBLIC_ORIGIN` set, start from that address. Without it, open `https://127.0.0.1:8443` on the machine itself or use an HTTPS name. Register that address with `/api/v1/owner/oauth/callback` in Google Cloud |
| Backup `wrong password or no key found` | The Restic password file holds a wrong value | See the Backup README, "The restic password in the dashboard" |
| HOLD, nothing arrives in Telegram | Token or chat ID missing | Check the secret file and `VE_NOTIFY_TELEGRAM_CHAT_ID`; messages stay pending until set |

---

## MVP acceptance checklist

The MVP is reached when every box has evidence (command output, run link, or a dated note). Leave a box open when it was only tested with a mock. Evidence goes in the [Implementation Roadmap](docs/implementation-roadmap.md) and the [release checklist](docs/runbooks/release-checklist.md).

- [ ] `scripts/preflight.py --production --render` has no `FAIL` on the target host
- [ ] `make up-production` is healthy and `make smoke-production` ends in `SUCCEEDED` on the target host
- [ ] The owner signs in over the LAN path and over the remote path
- [ ] One real footage request (Pexels or Pixabay) returns candidates with provenance, on the host
- [ ] One real stock clip is judged, bundled as version 3, and rendered
- [ ] `make up-production-media` and `make up-production-render` are healthy; the render worker advertises `media.render` as `validated`; one video of at least five minutes renders, with narration in sync and captions
- [ ] The measured time, peak memory, and output size are written in the render README
- [ ] QC passes; the approval page lists footage credits; the YouTube description carries them
- [ ] One private upload reaches a test YouTube channel; the video link is recorded
- [ ] One HOLD notification reaches Telegram
- [ ] A package goes from the editorial scheduler to a finished video with no manual step
- [ ] A backup is restored from the off-site destination and every promoted artifact verifies
- [ ] NAS or the chosen store passes the failure checks on the host
- [ ] A rollback is rehearsed
- [ ] The owner approves the release

---

## Next steps

- [Developer Environment](docs/development.md): run on a local machine without a dedicated disk.
- [Owner Access](docs/runbooks/owner-access.md): set up owner sign-in.
- [Narration Runbook](docs/runbooks/narration.md): choosing and configuring the TTS engine.
- [Backup](infrastructure/backup/README.md): the full backup and restore procedure.
- [AGENTS.md](AGENTS.md): working rules for contributors.
