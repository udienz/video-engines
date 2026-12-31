# Deployment, Upgrade, and Rollback

The repository now has two Compose modes:

- **Development:** `infrastructure/compose/compose.dev.yaml`. CI and the temporary VPS use this topology; `make up` starts the development echo worker.
- **Production:** `infrastructure/compose/compose.dev.yaml` plus `infrastructure/compose/compose.production.yaml`. The overlay reuses the service definitions, switches the application environment and node identity, disables the echo worker by default, and binds artifact staging/objects to `VE_HOST_ARTIFACTS_DIR` on a dedicated host disk. PostgreSQL and Caddy retain separate named Docker volumes.

The production overlay is configuration-validated by `make compose-config`, but it has **not** been booted or acceptance-tested on the target host. Do not call the system production-ready until the [Production Installation Guide](../../INSTALL.md) checklist passes on that host. RustFS is not required for this first filesystem-backed deployment; its S3 adapter is a later migration.

## Release tag

Install production only from a `v*` tag whose full run is green. A pull request runs only the quick
checks and the integration tests it changes, so a green `main` is not enough.

```bash
git tag v2026.12.31 <commit on main> && git push origin v2026.12.31
```

The tag starts `ci` (every test) and `release validation` (images, a clean installation, legacy import).
If one fails, fix it through a pull request and make a new tag; never move a tag that was published.

## Before you start

- Docker Engine with the Compose v2 plugin, `make`, and the repository checked out at the exact release tag.
- A dedicated artifact disk mounted before store initialization. Set `VE_HOST_ARTIFACTS_DIR` to an absolute path on that disk; the overlay binds its `staging/` and `objects/` subdirectories into the application container.
- A production `.env` created from `config/.env.production.example`. The file contains settings only, not credentials. If a development `.env` already exists, back it up and replace it deliberately.
- Strict file secrets outside Git. Use `sudo make secrets NODE_NAMES=video-engine-primary SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE= SECRETS_ARGS=--external`; never use `--dev` on a real host.
- Owner login, OIDC client secret, Telegram bot token/chat ID (if notifications are enabled), provider keys, YouTube OAuth, and backup remote credentials as described in [Owner Actions](owner-actions.md).
- Current host resource evidence is incomplete: the temporary VPS has measured the control plane only; media, Piper, and Remotion must be measured on the target host (#49).

## First deployment

Run from the repository root. Replace the example node name, artifact path, ingress address, and image tag with the values chosen for the host.

1. Create and edit the production environment:

   ```bash
   make env-production
   ```

   Set `VE_HOST_ARTIFACTS_DIR`, `VE_PRODUCTION_NODE_NAME`, `VE_IMAGE_TAG` (the checked-out 12-character commit SHA), `VE_INGRESS_BIND`, and `VE_INGRESS_ADDRESS`. Leave `VE_INTAKE_WORKFLOW_KEY` empty to use the shipped workflows. If a development `.env` exists, back it up and replace it deliberately; `make env-production` does not overwrite it.

2. Mount the dedicated disk, then create the directories as the container UID:

   ```bash
   set -a; . ./.env; set +a
   findmnt -T "$VE_HOST_ARTIFACTS_DIR" -o SOURCE,TARGET,FSTYPE
   sudo install -d -o 10001 -g 10001 -m 0750 "$VE_HOST_ARTIFACTS_DIR/staging" "$VE_HOST_ARTIFACTS_DIR/objects"
   ```

   Confirm that `findmnt` reports the intended disk, not the OS filesystem.

3. Generate strict secrets. The node name passed here must match `VE_PRODUCTION_NODE_NAME` in `.env`:

   ```bash
   sudo make secrets NODE_NAMES=video-engine-primary SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE= SECRETS_ARGS=--external
   ```

   Back up `ve_credential_key` offline. Without it, stored credentials cannot be decrypted.

4. Validate the production Compose configuration, then initialize the artifact store exactly once after verifying the disk mount:

   ```bash
   make compose-production-config SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
   make storage-init-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
   ```

   Normal service startup runs `ve_artifacts check`, not `init`; a missing marker fails closed.

5. Build and start the production control plane, then run the temporary echo smoke test:

   ```bash
   make up-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
   make smoke-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
   make ps-production
   ```

   The echo worker is enabled only for the smoke test and is stopped afterward.

6. Start the worker required by the selected workflow:

   ```bash
   make up-production-media SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
   ```

   `production-master` uses the FFmpeg media worker. Start `make up-production-render SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=` only if using the `production-render` render-bundle workflow.

7. Export the ingress CA and issue the editorial submitter token. The API has already published the shipped workflows ([First start](../architecture/studio.md#first-start)):

   ```bash
   make ingress-ca-production SECRETS_DIR=/etc/video-engines/secrets
   make submitter-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
   ```

   Transfer the CA certificate and submitter token to the editorial runtime through a secure channel. Do not commit either file.

8. Configure credentials in the dashboard, connect the test YouTube destination, enter the provider keys, and set up the off-host backup remote. Export the Restic password after it has been entered in the dashboard:

   ```bash
   make restic-password-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
   ```

9. Follow [Production Intake](production-intake.md) for one real master handoff. A successful development smoke test is not a production E2E.

## Upgrade

1. Run `python3 scripts/preflight.py --production --render --secrets-dir /etc/video-engines/secrets --env-file .env` and resolve every FAIL.
2. Pause new intake, take and verify a backup while the database is available, then stop the stack with `make down-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`.
3. Check out the exact release commit with `git pull --ff-only` or `git checkout <release-commit>`; update `VE_IMAGE_TAG` in `.env` to that commit SHA.
4. Run `make up-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`, then restart the required media/render worker profiles.
5. Check `/readyz`, `make ps-production`, and `make smoke-production`. Re-open intake only after the smoke and workflow checks pass.

Upgrade the control plane before workers. A newer Gateway accepts older workers; a workflow that needs a new task type waits until a worker with the capability is online.

## Rollback

Migrations are forward-only. Older code refuses to become ready on a newer schema (`dependency.schema_unknown_revision`).

- **No new migration in the release:** stop the stack, check out the previous commit, restore its `VE_IMAGE_TAG`, and run `make up-production`.
- **With a new migration:** stop services, restore the database and artifact snapshot taken before the upgrade, check out the previous commit, restore its image tag, and start again. Work accepted after the backup is lost from the database; submit those packages again (intake is idempotent), and expect uploaded files to be re-registered.
- A rollback of a workflow definition is separate and needs no deployment: use the rollback route of the [Owner API](../architecture/owner-api.md). Existing productions keep their version.

A target-host upgrade and rollback rehearsal is still outstanding.
