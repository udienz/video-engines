# Deployment, Upgrade, and Rollback

Today the only deployable topology is the development Compose file, on one host. It is what CI boots and what the [temporary VPS](temporary-vps.md) runs. A production topology for the homelab nodes does not exist yet.

## Before you start

- Docker with Compose, `make`, and the repository checked out at the commit you mean to run.
- Secrets outside Git: `make secrets` creates the internal ones. External ones: [Owner Access](owner-access.md) (OIDC client secret) and `SECRETS_ARGS=--external` (Telegram, tunnel).
- Settings in an untracked `.env` (`make env`).
- Host requirements measured so far: the temporary VPS runs PostgreSQL, Redis, API, and Orchestrator in about 235 MB of memory. Worker needs depend on the media and are not measured ([issue #49](https://github.com/udienz/video-engines/issues/49)).

## First deployment

1. `make up` builds, migrates, and waits for health. `make up-media` adds the FFmpeg worker.
2. `make smoke` must end with `SUCCEEDED`.
3. `make ingress-ca`, then trust the root on each device ([HTTPS Ingress](../architecture/ingress.md)).
4. `make submitter` creates the intake token for `video-editorial`.
5. Publish the production workflow and set the intake workflow key ([Production Workflow and Intake](production-intake.md)).

## Upgrade

1. Read the diff: migrations in `packages/persistence/src/ve_persistence/migrations/versions`, new settings in `config/.env.example`, image versions in `infrastructure/compose`.
2. Stop writers and take a backup ([Backup](../../infrastructure/backup/README.md)). A PostgreSQL major upgrade needs a dump and restore; the steps are in the [temporary VPS runbook](temporary-vps.md#upgrade-postgresql-16-to-19).
3. `git pull --ff-only`, then `make up`. The `migrate` service applies migrations before the services start.
4. Check `/readyz` of each service and run `make smoke`.

Upgrade the control plane before the workers. A newer Gateway accepts older workers; a workflow that needs a new task type waits until a worker with the capability is online.

## Rollback

Migrations are forward-only. Older code refuses to become ready on a newer schema (`dependency.schema_unknown_revision`).

- No new migration in the release: check out the previous commit and run `make up`.
- With a new migration: stop the services, restore the database taken before the upgrade, check out the previous commit, and start. Work accepted after the backup is lost from the database; submit those packages again (intake is idempotent), and expect their uploaded files to be re-registered.

A rollback of a workflow definition is separate and needs no deployment: use the rollback route of the [Owner API](../architecture/owner-api.md). Existing productions keep their version.
