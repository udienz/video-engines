# Temporary VPS deployment

> **Superseded on 2026-12-09:** the control plane moved to the Dell, and the VPS only forwards to it. See [Control plane on the Dell](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/dell-control-plane.md). The steps below describe the VPS as it was.

Dashboard and owner API only, without Cloudflare Access. Read [the decision](../decisions/mvp-temporary-vps-access.md) first. Run these from a checkout of `main` on the VPS.

## Secrets and settings

```bash
make env
sudo make secrets SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE= SECRETS_ARGS=--external
```

Enter only the Video Engines OIDC client secret at the prompt. In `.env`, set the owner variables from [Owner Access](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/owner-access.md#api-configuration). Leave both Cloudflare Access variables unset, and set both redirect URI variables to `https://<public-host>/api/v1/owner/callback`, registered in authentik.

## Start the services

Only the control plane and Caddy run. Workers, the Worker Gateway, and the tunnel stay stopped, so Caddy starts with `--no-deps`.

```bash
export VE_DEV_SECRETS_DIR=/etc/video-engines/secrets
compose() { docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml -f infrastructure/compose/compose.oidc.yaml "$@"; }
compose build api
compose build orchestrator
compose build footage
compose build ingress
compose up --detach --no-build --wait api orchestrator footage
compose up --detach --no-build --wait --no-deps ingress
```

`footage` is the [footage service](../architecture/footage-service-contract.md): it writes the artifact store and holds the provider keys, so it is a process of its own and the orchestrator keeps its read-only mount.

## Update

Take a backup first: migrations are forward-only. Then pull, build, and start as above.

If the release added a secret file, create it before starting: Compose refuses to start without it. `make secrets` only creates what is missing and prints `kept` for the rest. The release that added the credential store needs `ve_credential_key`:

```bash
sudo make secrets SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
sudo ls -l /etc/video-engines/secrets/ve_credential_key   # mode 0400, owner 10001
```

Back this key up apart from the database backup: without it, every credential entered in the dashboard must be entered again.

```bash
(umask 077; compose exec -T postgres pg_dump -U video_engines -d video_engines --format=custom > ~/ve-before-update.dump)
compose exec -T postgres pg_restore --list < ~/ve-before-update.dump > /dev/null && ls -l ~/ve-before-update.dump
git pull --ff-only
compose build api && compose build orchestrator && compose build footage && compose build ingress
compose up --detach --no-build --wait api orchestrator footage
compose up --detach --no-build --wait --no-deps ingress
```

`api` brings `migrate` up first, which applies new migrations. `ingress` mounts the Caddyfile from the checkout; after a change to that file alone, run `compose restart ingress`. Delete the dump once the update is verified; it holds session hashes and workflow data.

## Publish

Copy [the nginx example](../../infrastructure/networking/nginx-owner-api.conf.example) to `/etc/nginx/sites-available/`, set the server name, link it into `sites-enabled`, then:

```bash
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d <public-host>
```

## Verify

| Request to `https://<public-host>` | Expected |
|---|---|
| `GET /` | 200, the dashboard |
| `GET /api/v1/owner/login` | 302 to authentik |
| `GET /api/v1/owner/session` without a session | 401 |
| `POST /api/v1/intake` (401 once [intake is opened](production-intake.md)), `GET /api/healthz`, `GET /gateway/readyz`, `GET /metrics` | 404 |

Then sign in with a browser: the callback ends on the dashboard. Another authentik account must be refused. With no worker running, the dashboard shows no online worker, which is correct here.

## Upgrade PostgreSQL 16 to 19

PostgreSQL 19 does not start on a data volume written by 16: the container exits and leaves the data as it is. Move the data with a dump, in this order. Step 3 deletes the old database, so check the dump first.

```bash
compose stop api orchestrator ingress
# 1. Before pulling: dump from the running 16 server.
(umask 077; compose exec -T postgres pg_dump -U video_engines -d video_engines --format=custom > ~/ve-pg16.dump)
# 2. Check that the dump is readable.
compose exec -T postgres pg_restore --list < ~/ve-pg16.dump > /dev/null && ls -l ~/ve-pg16.dump
# 3. Remove the 16 server and its volume.
compose down
docker volume rm video-engines-dev_postgres-data
# 4. Start 19 and restore.
git pull --ff-only
compose up --detach --wait postgres
compose exec -T postgres pg_restore -U video_engines -d video_engines --no-owner --exit-on-error < ~/ve-pg16.dump
# 5. Rebuild and start.
compose build api
compose build orchestrator
compose build footage
compose build ingress
compose up --detach --no-build --wait api orchestrator footage
compose up --detach --no-build --wait --no-deps ingress
```

Delete the dump after you have signed in again; it holds session hashes and workflow data.

## Remove

```bash
sudo rm /etc/nginx/sites-enabled/<site> && sudo systemctl reload nginx
compose down
```
