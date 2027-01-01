# Guide for AI agents that install, operate or repair Video Engines

For an agent working on a **running or new installation**. Rules for changing the code are in
[CLAUDE.md](../../CLAUDE.md), with the full text of the long ones in [engineering rules](engineering-rules.md). Read this page, then [Troubleshooting](troubleshoot.md) when something fails.

## Rules

- Ask the owner before any restart, deploy, migration, deletion or change of network or credentials on an installation that produces Videos. Looking is always allowed.
- Never publish. Publishing is the owner's click.
- Never print a secret. Read `.env` by the name of the key you need, not as a whole. Secret files in `secrets/` are checked for presence and mode only.
- Never change a status in SQL. The buttons and the API write the audit event and wake the next step; an `UPDATE` does neither.
- Never run `ve_artifacts init` on an artifact directory that is empty because its disk is not mounted.
- Speech is Libra only. If Libra fails, stop and report it.
- Say what you verified and what you did not.

## Which installation is this

```bash
docker compose ls                      # project names and the files each was started with
grep -E '^VE_(ENVIRONMENT|IMAGE_TAG)=' .env
git log -1 --format='%h %cs %s'
```

| Project | What it is | Commands |
|---|---|---|
| `video-engines`, `compose.dev.yaml` plus `compose.solo.yaml` | One-computer install by `./install.sh` (also on Windows, inside Ubuntu) | `docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml -f infrastructure/compose/compose.solo.yaml ps`, then `up --detach --wait` to start what stopped; `./update.sh` |
| `video-engines-dev`, only `compose.dev.yaml` | Local installation | `make up`, `make up-render`, `make ps`, `make logs` |
| same, with `compose.production.yaml` | Production by [INSTALL.md](../../INSTALL.md) | `make up-production`, `make ps-production`, `make logs-production` |
| `video-engines-prod`, `-node`, `-store` | The owner's own host | `examples/deployments/owner-homelab/dell-stack.sh prod`, `node` or `store` then the Compose arguments; [network](../../examples/deployments/owner-homelab/dell-network.md) |
| `video-engines-preprod` | Disposable test copy | [PREPROD](../runbooks/preprod.md) |

## The parts

| Part | Port inside | Health | Without it |
|---|---|---|---|
| `postgres` | 5432 | container health | Nothing works. It holds every status |
| `redis` | 6379 | container health | No new wake-ups; work resumes when it is back |
| `api` | 8000 | `/readyz` | No dashboard, no Studio |
| `orchestrator` | 8200 | `/readyz`, `/metrics` | Nothing is scheduled or recovered |
| `worker-gateway` | 8100 | `/readyz` | Workers get no tasks |
| `ingress` | 8443 on the host | container health | No HTTPS to the dashboard |
| `worker-render`, `worker-tts` | none | container health | No picture track, no voice |
| Studio runner | a timer on the host; in the one-computer install the `runner` container | `journalctl -u ve-studio-runner`, or the container health of `runner` | No script is written, no package is built |

A Video passes: request, runner writes the script, runner builds the package, intake, voice, render, QC, approval.

## Install on a new machine

| Step | Command | Expect |
|---|---|---|
| 1. Settings | `make env` | `.env` exists; an existing one is kept |
| 2. Start | `make up` | Ends without an error; the first build takes long |
| 3. Check the machine | `python3 scripts/preflight.py` | No `FAIL` |
| 4. Prove the path | `make smoke` | Ends in `SUCCEEDED` |
| 5. Voice and render | `make up-render` | `worker-render` and `worker-tts` healthy |
| 6. First account | `docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml exec api python -m ve_api.bootstrap init` | Asks for a passphrase. The owner types it, not you |
| 7. Runner | [Studio in production, section 4](../runbooks/studio-production.md#4-the-runner-with-two-users) | A claim attempt exits 0 |
| 8. What is missing | Ringkasan in the dashboard | Names each missing part and links to its setting |

Undo steps 2 to 5 with `make down`, which keeps the data. For a server use [INSTALL.md](../../INSTALL.md); for Windows, Mac and ARM read [this first](../install-windows-mac.md).

## Update and go back

Follow [Deployment, Upgrade, and Rollback](../runbooks/deployment.md). The short form: dump the database, note the running `VE_IMAGE_TAG`, check out the new commit, start, check `/readyz` and one task. An older version refuses a newer database, so going back across a migration needs the dump.
