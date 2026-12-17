# Visual Lab: the persistent PREPROD copy

The Visual Lab is the long-running sibling of [PREPROD](preprod.md). It runs the same service
definitions and the same release images, but it is a different Compose project
(`video-engines-visual-lab`) with its own database, queue, secrets, node identity, worker tokens
and — unlike PREPROD — data on bind mounts that a teardown cannot delete.

PREPROD is acceptance on demand: start it, run the fixtures, `make preprod-down` and its volumes
are gone. The Visual Lab is the place where the Visual Asset Studio can be exercised over days
without losing its catalog. The lab now publishes no host port at all, so it and the ephemeral
PREPROD copy no longer compete for one; the guard still refuses a second stack that would publish
the same port.

```bash
make visual-lab-network  # create the visual-lab-edge network the edge nginx joins
make visual-lab-config   # validate Compose and generate the lab's secrets
make visual-lab-up       # start it (idempotent; no image is built)
make visual-lab-status   # containers plus the /readyz probe
make visual-lab-bootstrap  # publish config/workflows/*.json under the lab identity
make visual-lab-stop     # stop; containers, database and objects stay
make visual-lab-down     # remove containers and networks; data stays on the bind mounts
make visual-lab-backup   # database dump and object-store archive
make visual-lab-restore-check  # restore the newest dump into a throwaway database
make visual-lab-isolate        # (visual-lab-up already runs this) deny production from the lab
make visual-lab-unisolate      # (visual-lab-down already runs this) remove those rules
```

The first bring-up (2026-12-17), for the record: 11 containers, `/readyz` ready (then still on
`127.0.0.1:29000`; the stack publishes nothing since decision X13), the dashboard on
`https://video-engine-preprod.udienz.web.id`, workflows published under `visual-lab`, and both a
`stop`/`up` and a `down --volumes`/`up` cycle kept the database, the workflow definitions and an
artifact row intact.

## What is isolated

| Piece | How |
|---|---|
| Compose project | `-p video-engines-visual-lab` (`infrastructure/compose/compose.visual-lab.yaml`) |
| Database | Bind mount `${VE_VISUAL_LAB_DATA_DIR}/postgres`, its own `ve_database_url`, migrated by `migrate` |
| Queue | Its own Redis, password file and node account (`ve_redis_url_visual-lab-node`) |
| Object store | Filesystem `ArtifactStore` on `/srv/ve-artifacts/visual-lab/{staging,objects}` (decision X02, no RustFS credentials) |
| Secrets | `secrets-visual-lab/`, generated for this stack alone; nothing is copied from `secrets/`, `secrets-preprod/` or production |
| Ports | None. The stack is reachable only over the `visual-lab-edge` Docker network; `compose.visual-lab-debug.yaml` adds loopback-only ports when `VE_VISUAL_LAB_DEBUG=1` |
| Node | `visual-lab-node`, its own dispatch queue `ve.dispatch.visual-lab-node`, its own worker tokens |
| Publication | Nothing: the database starts without a destination credential |
| Notifications | Nothing: no bot token, no webhook, and the Telegram overlay is never applied |

The artifact store is the filesystem adapter, not RustFS: the shared RustFS instance still has a
single root key that production also uses, so pointing the lab at it would break the credential
isolation this stack exists to keep. Moving to a scoped S3 key is a later, owner-approved step.

## Where it runs

| Item | Path |
|---|---|
| Deployment directory | `/srv/video.udienz.web.id/preprod` |
| Environment file | `/srv/video.udienz.web.id/preprod/.env.visual-lab` (never in Git) |
| Secrets | `/srv/video.udienz.web.id/preprod/secrets-visual-lab/` |
| Database bind | `/srv/video.udienz.web.id/preprod/data/postgres` |
| Artifacts | `/srv/ve-artifacts/visual-lab/{staging,objects}` on the 916 GB disk |
| Backups | `/srv/video.udienz.web.id/preprod/backups/` |
| Compose inputs | a release snapshot of this repository at `<deployment>/repo` |

`make visual-lab-up` reads `.env.visual-lab` from the repository root by default. In the
deployment directory the commands run from the repository snapshot with
`VISUAL_LAB_ENV_FILE=/srv/video.udienz.web.id/preprod/.env.visual-lab` and
`VISUAL_LAB_SECRETS_DIR=/srv/video.udienz.web.id/preprod/secrets-visual-lab`:

```bash
cd /srv/video.udienz.web.id/preprod/repo
make visual-lab-up \
  VISUAL_LAB_ENV_FILE=/srv/video.udienz.web.id/preprod/.env.visual-lab \
  VISUAL_LAB_SECRETS_DIR=/srv/video.udienz.web.id/preprod/secrets-visual-lab \
  VISUAL_LAB_BACKUP_DIR=/srv/video.udienz.web.id/preprod/backups
```

## Images

A release is a set of image tags, not one. `.env.visual-lab` names the tag each service runs, so
the lab starts from images the host already has and never builds on the host:

```dotenv
VE_IMAGE_TAG=s7-86bd06e
VE_RENDER_IMAGE_TAG=s5-f3d1e80-universal
VE_TTS_IMAGE_TAG=s5-bee9e95
VE_API_IMAGE_TAG=s7-6bf15e4
```

`s7-86bd06e` is the release production runs; the two worker tags are the ones that release kept
from earlier builds. `VE_API_IMAGE_TAG` moves one service on its own: the API, the `migrate`
service and the storage initialiser then run the newer code while every other service stays on the
release, which is how a migration and its endpoints reach the lab before they reach production.
Bumping the lab to another release means editing these lines and `make visual-lab-up` again: the
database is migrated by the `migrate` service on start, which reported `0023 (head)` after the
visual asset registry landed.

## Start, stop, data

`visual-lab-up` starts with `up --detach --wait` and the `render` profile (the universal render
worker and the Libra speech worker); the FFmpeg worker and the echo worker stay off until a task
needs them (`--profile media`). `visual-lab-stop` runs `docker compose stop`, which keeps the
containers — and therefore the in-flight Redis signals — for the next `visual-lab-up`.

Both the database and the artifact store are bind mounts, so even
`docker compose -p video-engines-visual-lab down --volumes` leaves them on the host. That is the
property the ephemeral PREPROD teardown needs: `make preprod-down` deletes only the volumes of
project `video-engines-preprod`, and the lab has none.

## Scheduler, publication, notifications

The scheduler starts **disabled** (`VE_SCHEDULER_ENABLED=false`), the same default the execution
runbook asks for until the fixtures pass (decision X11). It is switched on per run, not by editing
the repository:

```bash
VE_SCHEDULER_ENABLED=true make visual-lab-up
```

Nothing in this stack can publish: a publication needs a stored destination credential, and the
lab database has none. No bot token or webhook is mounted, and `compose.telegram.yaml` is never
added to this project, so a failing task cannot reach a person.

## Visual asset work

The API hosts the coordinator that runs import, preview and validation jobs
(`VE_VISUAL_JOBS_ENABLED`, on by default in this overlay). It claims a job with a lease, bumps a
generation, and finishes the row, so an API restart mid-job resumes instead of losing the work. It
reads `visual-resource/status.json` under the data directory and `/proc/meminfo` before it claims
anything: with `VE_VISUAL_RESOURCE_GATE=enforced`, a busy or unknown host defers the job with a
reason code and the job waits in the rows. Preview concurrency is one, deliberately.

The lab has no port of its own; jobs reach the render workers through the same node and queue as
production, and they never publish. Preview renders also need `ffmpeg` in the API image
(`EXTRA_APT_PACKAGES=ffmpeg`), because the poster and the contact sheet are cut from the rendered
MP4; without it the job records `stills_unavailable` and keeps the video.

## Owner login

The lab is reachable at `https://video-engine-preprod.udienz.web.id` and its owner routes are
protected by authentik. The application `video-engines-preprod` was created on 2026-12-17 as a
copy of `video-engines-dev` (provider 8, client id `ve-preprod-fee2c5a4b685a3a2`):

| Setting | Value |
|---|---|
| Type | confidential, authorization code, PKCE `S256` |
| Scopes | `openid profile` (the two default authentik mappings) |
| Subject mode | hashed user id, the same `sub` the other Video Engines clients receive |
| Redirect | `https://video-engine-preprod.udienz.web.id/api/v1/owner/callback` (strict) |
| Binding | the owner only (`mahyuddin`); no group binding |
| Issuer | `https://auth.udienz.web.id/application/o/video-engines-preprod/` |

`ak shell` in `auth-server-1` created it, because the host has no authentik API token:

```bash
docker exec -i auth-server-1 ak shell <<'EOF'
from authentik.providers.oauth2.models import OAuth2Provider
from authentik.core.models import Application
print(OAuth2Provider.objects.get(name="Video Engines Preprod").client_id)
EOF
```

Creating a provider that way leaves `grant_types` empty, and the authorize endpoint then answers
`redirect_uri=...error=invalid_request` with `Invalid grant_type for provider` in the authentik log.
Set it to `["authorization_code"]` afterwards; the Video Engines Dev provider carries the same
value. Without it, `/api/v1/owner/login` redirects correctly but the login fails.

The client secret is not in Git: it lives in `<deployment>/secrets-visual-lab/oidc_client_secret`,
mode `0444` so the container user (uid 10001) can read it. To rotate it, generate a new secret in
authentik, replace the file, and run `make visual-lab-up` again.

### `VE_OWNER_SUBJECT` is the subject of the bound account

`VE_OWNER_SUBJECT` must hold the `sub` the provider issues for the account the application is bound
to, which here is `mahyuddin` only. With `sub_mode` `hashed_user_id` that value is the account's
authentik uid, not the email, the username, the primary key or the UUID. The same provider family
uses one `sub` per provider, so a value copied from `video-engines` (production, bound to `akadmin`
as well) authenticates a different account and every login then fails at the callback.

Read the value from the provider rather than deriving it by hand:

```bash
docker exec auth-server-1 ak shell -c \
  "from authentik.core.models import User; print(User.objects.get(username='mahyuddin').uid)"
```

Two distinct failures reach the browser, both are HTTP 401 at `/api/v1/owner/callback`:

| Code | Meaning | Correction |
|---|---|---|
| `auth.owner_mismatch` | the provider issued a different `sub` than `VE_OWNER_SUBJECT` | compare both identities, then fix `VE_OWNER_SUBJECT` and recreate `api` |
| `auth.nonce_mismatch` | the ID token does not answer this login attempt (`nonce`) | start the login again from the dashboard; if it repeats, check that the provider echoes `nonce` |

The API logs a warning `owner subject mismatch received=<hash> configured=<hash>` with the first 12
characters of the SHA-256 of each subject, so an operator can compare the issued identity with the
configured one without a personal identifier appearing in the log. Compare `received` with the uid
from the command above to decide which side is wrong.

After changing `VE_OWNER_SUBJECT` in the deployment env file, recreate only the API container:

```bash
sudo bash -lc 'cd /srv/video.udienz.web.id/preprod/repo && make visual-lab-up'
```

`make visual-lab-up` recreates the services whose configuration changed and waits for health;
`docker restart` is not enough, because the variable is read from the environment at start.

The owner session cookie carries no `Domain` attribute, so the browser binds it to
`video-engine-preprod.udienz.web.id` and it cannot be replayed on production. Unauthenticated
calls to `/api/v1/owner/session` answer 401; `/api/v1/owner/login` answers 302 to authentik.

## Ingress

Nothing in the lab publishes a host port (decision X13). The edge nginx joins the dedicated Docker
network `visual-lab-edge`, where the lab ingress answers as `visual-lab-ingress:8080`, and
`/srv/edge/nginx/conf.d/52-video-engine-preprod.conf` sends every path — `/api/` included — there.
Caddy removes the `/api` prefix before it reaches `api:8000`, so the API keeps its own `/v1/...`
routes and the dashboard is served from the same listener. The lab's Caddyfile is
`infrastructure/caddy/Caddyfile.visual-lab`, not the shared one, because in this stack the 8080
listener is the only way in rather than a loopback debugging path.

One-time host setup, both persisted:

```bash
docker network create --driver bridge --label com.udienz.stack=visual-lab visual-lab-edge
docker network connect visual-lab-edge edge-nginx    # /srv/edge/compose.yaml keeps it
```

The vhost resolves the ingress name through Docker's DNS (`resolver 127.0.0.11 valid=10s`), so a
recreated ingress container is picked up without a reload. It allows `127.0.0.1`,
`100.64.65.0/24` and `10.77.0.0/24` and denies everything else: the LAN, WireGuard and the host
reach it, a Docker bridge address does not. Pi-hole answers the name with `100.64.65.10` for the
LAN and WireGuard, and the Cloudflare Tunnel route is an owner action (see the discovery document).

What the network change removed: the API on `10.77.0.2:29000`, the ingress proxy on
`10.77.0.2:29080` and the loopback copies of every PREPROD port. `make visual-lab-status` therefore
probes `/readyz` and the ingress from inside the API container, and reports the published ports it
finds (none, unless the debug overlay is on).

Debugging without the edge:

```bash
make visual-lab-up VISUAL_LAB_DEBUG=1   # then 127.0.0.1:29000 is the API again
```

The debug overlay is opt-in and loopback-only; it never reaches the LAN or WireGuard.

## Backup and restore

```bash
make visual-lab-backup          # <stamp>-database.dump + <stamp>-objects.tar.gz
make visual-lab-restore-check   # restores the newest dump into a scratch database
```

`restore-check` starts `postgres:19.0-bookworm` on `127.0.0.1:65433` as
`ve-visual-lab-restore-check`, restores the dump with `pg_restore --create`, and writes the table
count and `alembic_version` to `restore-check.json`. It does not touch the running lab. A full
restore into the live stack is a stop, an empty data directory, `pg_restore` against the fresh
database and an extraction of the object archive; it is documented here rather than automated
because it destroys the current state.

The backups sit on the root disk of the host. Copy them off the machine before relying on them;
there is no off-site timer for the lab.

## Production protection

- `visual-lab-up` runs `visual-lab-isolate` after the stack is healthy: the same `iptables` rules
  `make preprod-isolate` installs for PREPROD, applied to the lab's three networks. They deny new
  connections from those networks to `10.77.0.2` (the production API, proxy and gateway) and the
  host address, so a lab container cannot reach production. `visual-lab-down` removes them again.
  Verified from inside the lab api container: production `18000`, `18080`, `18100` and the
  production database and Redis addresses are all unreachable.
- The rules deny `--ctstate NEW` only. Dropping every packet also ate the reply of the edge nginx
  forward into the published port, and the lab was unreachable over HTTPS while the rules were
  in place without the state match.
- Resource limits are conservative (512 MB and 1 CPU for the control plane, 1 GB for PostgreSQL,
  3 GB and 2 CPUs for each render worker). The host swap is full, so the lab must not be used for
  heavy rendering while production is busy.
- Production health is checked before and after any shared change: `/readyz` on
  `10.77.0.2:18000` (from a machine that is not denied, e.g. the host over loopback
  `127.0.0.1:18000`), `docker compose -p video-engines-prod ps`, and its artifact store.

## Only one stack at a time

The ephemeral PREPROD copy still publishes the six PREPROD ports; the lab publishes none unless the
debug overlay is on. `visual-lab-up` and `preprod-up` both start with `scripts/visual_lab.py guard`,
which checks only the ports the stack about to start would publish: the full PREPROD set for
`preprod`, the loopback debug ports when `VE_VISUAL_LAB_DEBUG=1`, nothing otherwise. A port the
stack already publishes itself is not a conflict, so `make visual-lab-up` stays idempotent.

