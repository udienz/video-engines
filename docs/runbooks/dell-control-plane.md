# Control plane on the Dell

Since 2026-12-09 the control plane (PostgreSQL, Redis, API, Orchestrator, Footage, Worker Gateway, ingress) runs on the Dell 5070 instead of the temporary VPS described in [Temporary VPS deployment](temporary-vps.md). The VPS only runs nginx, which forwards to the Dell over WireGuard. This is not the documented single-host production topology: it is the production overlay plus two local overlays, on a host that already holds the artifact store and the workers.

## Layout

- Compose project `video-engines-prod`, checkout `~/ve-prod`, `VE_ENVIRONMENT=prod`, `VE_PRODUCTION_NODE_NAME=dell-node`, `VE_IMAGE_TAG` the 12-character commit SHA. Files, in order: `compose.dev.yaml`, `compose.oidc.yaml`, `compose.production.yaml`, `compose.s3.yaml`, `compose.dell.yaml`.
- Artifacts stay in RustFS (S3 backend, bucket `video-engines-artifacts`, data on the dedicated disk). The filesystem volumes that `compose.production.yaml` defines are unused with this backend, but `storage-init` still checks them, so run `init` once on the empty directories: `docker compose … run --rm --no-deps storage-init python -m ve_artifacts init`.
- Secrets live in `/etc/video-engines-prod/secrets` (`VE_DEV_SECRETS_DIR`). Compose needs `sudo env VE_DEV_SECRETS_DIR=… docker compose --env-file .env <files> …`.
- Worker node: `compose.dell-node.yaml` (outside this repository) runs the media, render, TTS, and footage workers with `VE_GATEWAY_URL=http://10.77.0.2:18100`.
- Edge nginx on the Dell sends intake, status, footage, assets, and videos to the API (`10.77.0.2:18000`) and everything else to the ingress (`10.77.0.2:18080`), setting `X-VE-Remote-Access` and `X-VE-Client-IP` itself. The VPS nginx does the same for public traffic.

The two local overlays (not tracked in Git on the host). The S3 overlay is the one the VPS used:

```yaml
# compose.s3.yaml
x-s3: &s3
  environment:
    VE_STORAGE_BACKEND: s3
    VE_STORAGE_S3_ENDPOINT: http://10.77.0.2:9000
    VE_STORAGE_S3_BUCKET: video-engines-artifacts
    VE_DEPENDENCY_TIMEOUT_SECONDS: "10"
  secrets: [ve_storage_s3_access_key, ve_storage_s3_secret_key]
services:
  api: *s3
  orchestrator: *s3
  footage: *s3
  worker-gateway: *s3
secrets:
  ve_storage_s3_access_key:
    file: ${VE_DEV_SECRETS_DIR:-../../secrets}/ve_storage_s3_access_key
  ve_storage_s3_secret_key:
    file: ${VE_DEV_SECRETS_DIR:-../../secrets}/ve_storage_s3_secret_key
```

```yaml
# compose.dell.yaml: the API, ingress, and Gateway on the WireGuard address, and the pull node
services:
  api:
    ports: ["10.77.0.2:18000:8000"]
  worker-gateway:
    ports: ["10.77.0.2:18100:8100"]
  ingress:
    ports: ["10.77.0.2:18080:8080"]
  orchestrator:
    environment:
      VE_EXEC_PULL_NODES: "[\"dell-node\"]"
```

`.env` also sets the loopback ports so they do not collide with other stacks on the host: `VE_DEV_API_PORT=18000`, `VE_DEV_GATEWAY_PORT=18100`, `VE_DEV_PROXY_PORT=18081`, `VE_DEV_HTTPS_PORT=18443`, `VE_DEV_POSTGRES_PORT=15432`, `VE_DEV_REDIS_PORT=16379`.

## Moving a control plane between hosts

1. Build the images on the new host and start only PostgreSQL, then restore a copy of the database and start only the API. Check `/readyz` and a submitter read. Do not start the Orchestrator while another stack shares the bucket: its housekeeping works from its own copy of the database and can delete objects the live stack just wrote.
2. Confirm the pipeline is idle (no workflow, task attempt, or publication in flight).
3. Stop the API, Orchestrator, Footage, and Gateway on the old host, take the final `pg_dump --format=custom`, and restore it with `pg_restore --clean --if-exists --no-owner` on the new host.
4. Start the new stack, repoint the workers to the new Gateway and recreate them, then repoint the nginx forwards (check `nginx -t` before each reload).
5. Stop the rest of the old stack and keep its PostgreSQL volume for rollback.

After a schema migration, rebuild every service that checks the schema, including a second Gateway or API on another host. An older image refuses the newer schema (`dependency.schema_unknown_revision`, `/readyz` 503); workers keep pulling work, but the container shows `unhealthy`.

## Backup

`video-engines-backup.timer` runs on the Dell at 03:15 Jakarta time with `backup.sh` (database dump into the shared restic repository) and a drop-in that also snapshots the RustFS bucket directory under the tag `video-engines-rustfs`. `verify-restore.sh` needs the objects on the filesystem, so it does not apply to the S3 backend; no restore of the RustFS snapshot has been tested.
