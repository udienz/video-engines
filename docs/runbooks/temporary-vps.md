# Temporary VPS deployment

Owner API only, without Cloudflare Access. Read [the decision](../decisions/mvp-temporary-vps-access.md) first. Run these from a checkout of `main` on the VPS.

## Secrets and settings

```bash
make env
sudo make secrets SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE= SECRETS_ARGS=--external
```

Enter only the Video Engines OIDC client secret at the prompt. In `.env`, set the owner variables from [Owner Access](owner-access.md#api-configuration). Leave both Cloudflare Access variables unset, and set both redirect URI variables to `https://<public-host>/api/v1/owner/callback`, registered in authentik.

## Start the services

Only the control plane runs. Workers, the Worker Gateway, the Caddy ingress, and the tunnel stay stopped.

```bash
export VE_DEV_SECRETS_DIR=/etc/video-engines/secrets
compose() { docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml -f infrastructure/compose/compose.oidc.yaml "$@"; }
compose build api
compose build orchestrator
compose up --detach --no-build --wait api orchestrator
```

To update, pull `main` and run the last three commands again.

## Publish

Copy [the nginx example](../../infrastructure/networking/nginx-owner-api.conf.example) to `/etc/nginx/sites-available/`, set the server name, link it into `sites-enabled`, then:

```bash
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d <public-host>
```

## Verify

| Request to `https://<public-host>` | Expected |
|---|---|
| `GET /api/v1/owner/login` | 302 to authentik |
| `GET /api/v1/owner/session` without a session | 401 |
| `POST /api/v1/intake`, `GET /api/healthz`, `GET /gateway/readyz` | 404 |

Then sign in with a browser: the callback ends at `/api/v1/owner/session`. Another authentik account must be refused.

## Remove

```bash
sudo rm /etc/nginx/sites-enabled/<site> && sudo systemctl reload nginx
compose down
```
