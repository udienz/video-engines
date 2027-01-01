# PREPROD: the isolated acceptance copy

PREPROD is a copy of the platform that is started on demand, given fixtures, accepted, and
stopped. It exists so a release can be exercised before it is promoted, without touching the
data, queue, or credentials of the running production.

`make preprod-up` starts it, `make preprod-down` deletes it. It is never a long-running
environment and never the place a real publication happens.

## What is isolated

| Piece | How |
|---|---|
| Compose project | `-p video-engines-preprod`: its own containers, networks and named volumes |
| Database | Its own PostgreSQL volume and `ve_database_url`, migrated from scratch by the `migrate` service |
| Queue | Its own Redis volume, password file and node account (`ve_redis_url_preprod-node`) |
| Object store | Its own `dev-artifacts-staging` and `dev-artifacts-objects` volumes, initialized by `storage-init` |
| Secrets | `secrets-preprod/`, generated for this copy alone. No file is copied from `secrets/` or from production |
| Ports | 65432 (PostgreSQL), 65379 (Redis), 29000 (API), 29100 (Gateway), 29443 (HTTPS), 29080 (proxy); all loopback |
| Node and workers | Node `preprod-node`, its own dispatch queue `ve.dispatch.preprod-node`, its own worker tokens |
| Network | `make preprod-isolate` denies every PREPROD network the production address, so no worker can reach a production API, gateway or queue by mistake (`make preprod-unisolate`, also run by `preprod-down`, removes the rules) |
| Publication | Off (`VE_PUBLISHING_ENABLED=false` in `compose.preprod.yaml`), and the preprod database has no stored credential |
| Notifications | Nothing: no bot token, no webhook, so an acceptance run cannot reach a person |

The shared service definitions in `compose.dev.yaml` name their node secrets after `dev-node`,
and a service may not rename a secret without duplicating its whole list. The PREPROD overlay
therefore keeps the alias names and points them at `ve_node_token_preprod-node` and
`ve_redis_url_preprod-node`. The tokens and the Redis account are PREPROD's own.

## Bring it up

```bash
make env-preprod          # .env.preprod from config/.env.preprod.example, once
$EDITOR .env.preprod      # VE_IMAGE_TAG: the candidate release under acceptance
make preprod-up           # secrets for preprod, then build and start everything
```

A release is a set of image tags, not one: a service that did not change keeps the tag it already
runs. Name each changed service in `.env.preprod` (`VE_API_IMAGE_TAG`, `VE_ORCHESTRATOR_IMAGE_TAG`,
`VE_MEDIA_IMAGE_TAG`, `VE_RENDER_IMAGE_TAG`, `VE_INGRESS_IMAGE_TAG`, ...) and leave the rest on
`VE_IMAGE_TAG`; retagging an old image to the release tag hides which commit it came from.

`make preprod-up` builds the images from the checked-out commit (`PREPROD_BUILD=1`, the default).
To accept a candidate that was already built and tagged, run `make preprod-up PREPROD_BUILD=0`:
Compose then uses the tags above exactly as they are on the host. A release accepted here is the
same commit, the same Dockerfiles and the same tags that production runs.

`.env.preprod` sets `VE_RENDER_WITH_LIBRA=1`: the acceptance copy speaks
Libra.

Check it before running fixtures:

```bash
docker compose --env-file .env.preprod -p video-engines-preprod \
  -f infrastructure/compose/compose.dev.yaml -f infrastructure/compose/compose.preprod.yaml ps
curl -fsS http://127.0.0.1:29000/readyz && echo
```

The media probe is a one-off, so it is not part of the running stack: `make preprod-probe`
runs it once and reports what FFmpeg and VA-API see on this host.

## Prove the isolation

```bash
make preprod-isolate      # idempotent; run it after preprod-up
docker exec video-engines-preprod-api-1 python -c '
import socket
for host, port in [("10.77.0.2", 18000), ("10.77.0.2", 18080), ("127.0.0.1", 15432),
                   ("ve-prod-gateway", 8100), ("ve-store-rustfs", 9000), ("ve-prod-api", 8000)]:
    sock = socket.socket(); sock.settimeout(3)
    try:
        sock.connect((host, port)); print(host, port, "CONNECTED")
    except OSError as exc:
        print(host, port, type(exc).__name__, exc)
    finally:
        sock.close()'
```

Two chains are needed because a published port is rewritten before it reaches `DOCKER-USER`: the
rule there matches the address the packet was sent to (`--ctorigdst`), and the `INPUT` rule covers
the addresses the host itself owns. The target's address is `PREPROD_DENY_TARGET`, 10.77.0.2 on
this host. Without the rules a PREPROD container reaches the ports production publishes there; with
them every attempt times out while both stacks stay healthy, measured on 2026-12-17.

The production Gateway and store have no host port on that address any more: they are reached over
the Docker networks `ve-gateway`, `ve-store` and, for the edge nginx, `ve-edge`
([Dell network](../../examples/deployments/owner-homelab/dell-network.md)). Never add a PREPROD or Visual Lab service to those three networks.
The production names in the check above must fail to resolve (`gaierror`).

PREPROD's object store is a filesystem volume (`/var/lib/video-engines/artifacts`), while
production uses the S3 bucket `video-engines-artifacts`; its database and Redis are its own
volumes, and its node is `preprod-node` with its own worker tokens.

## Run the acceptance fixtures

PREPROD starts with an empty database, so the definitions a package starts and the credential
that sends it exist only after two bootstrap steps:

```bash
make preprod-bootstrap    # publish config/workflows/*.json under the preprod identity
make preprod-submitter    # write secrets-preprod/ve_submitter_token
make preprod-fixture                        # id-ID package through Libra, render, and QC
make preprod-fixture FIXTURE_ARGS=--language=en-US
make preprod-fixture FIXTURE_ARGS="--style=3d --revision=1.0"
make preprod-fixture FIXTURE_ARGS="--style=animation --revision=1.0"
```

`preprod-bootstrap` publishes the definitions from inside the api container, because
`python -m ve_api.workflows publish` needs an owner subject together with a complete OIDC
configuration, and PREPROD deliberately has neither.

`preprod-fixture` (`scripts/preprod_fixture.py`) uploads its own render bundle and narration
script, submits one package, and follows it to the end. The bundle is two scenes of generated
SVG, the narration is one sentence per scene, and the package starts only the platform's own
work: Libra synthesis, render, and QC. Nothing reaches a provider, a destination, or a person.
It prints one JSON line with the final stage, reason code, and output artifact; a QC pass exits
0, anything else exits 1.

`--style` decides what the render worker is asked to draw. `2d` (the default) is the generation
above. `3d` submits a version 6 bundle whose scenes are procedural shots of `solar_system@1`
and `city_blocks@1`, drawn at 1920x1080 because that definition's QC rejects a portrait frame,
so the package starts `production-render-3d` and the worker has to draw three.js. `animation` submits a version 5 bundle holding one `story-run@1` shot of the
`timun-mas` actor in the `forest`, so the package starts `production-render-animation`. Both
styles are the only fixtures in the repository that make a worker draw 3D or animation instead of
only claiming the capability; neither downloads anything or needs a registered model. The intake
reads the templates out of the bundle and picks the matching definition, so the style needs no
extra flag on the API side.

## Owner login

PREPROD normally runs **without** OIDC: the redirect URI would have to be registered with the
identity provider for the preprod origin, which is an owner action. Owner-authenticated screens
(severity column, settings, manual publish) are therefore accepted on production after the
promotion, with the owner's own session, or on PREPROD if a client for its redirect URI is
registered and `secrets-preprod/oidc_client_secret` exists — then `preprod-up` adds
`compose.oidc.yaml` automatically.

An acceptance that reaches `handoff` with a render bundle needs an owner identity, not only a
password owner: `handoff` publishes the derived render workflow (`studio-render-<hash>`) under
`VE_OWNER_SUBJECT`, so its render task asks for exactly the template capability the bundle pins.
Without a subject the base workflow is used instead, its render task asks for the broader
capability, intake answers `workflow.render_capability_mismatch`, and the package holds with
`studio.animation_workflow_unavailable`. Set `VE_OWNER_SUBJECT` to the identity
`preprod-bootstrap` publishes under plus placeholder `VE_OIDC_*` values, and create
`secrets-preprod/oidc_client_secret` readable by the api user (mode 644): mode 600 makes it
restart with `PermissionError` while it reads `/run/secrets/ve_oidc_client_secret`.

PREPROD can also run a **password-only** owner, which is what the test accounts use
([Authentication](authentication.md)). Run `python -m ve_api.bootstrap init` inside the preprod
api container with a throwaway passphrase; that is PREPROD-local data and is never copied to
production. Invitations and the `test` role exist only where the deployment is not production,
so this is the only place to exercise them.

Everything that does not need an owner session is accepted here: migrations, worker execution,
QC repair and quarantine, narration, publication guards, the scheduler, storage, and the
isolation in the table above.

## Fixtures first, no real spend

Acceptance uses fixture data only: a fixture package, fixture media, and the render and
narration tasks it needs. Do not point PREPROD at real provider keys, real destination
credentials, or a paid third-party API. A test that would spend money is not an acceptance
test.

## Stop it

```bash
make preprod-down         # containers, networks and volumes; the acceptance data is disposable
```

Keep `secrets-preprod/` between runs: the files are idempotent and no other environment uses
them. Delete the directory only when the copy is retired for good.

## What a post-deploy manifest does not prove

A manifest check on the running production says which images and digests are live. It says
nothing about whether the release *behaves*: that is what PREPROD is for. Treat a successful
manifest check as the start of acceptance, not as the end of it.

## Keep an evaluation off the paid image providers

Set `VE_PAID_PROVIDERS=off` in the environment file of an evaluation or development stack. Studio then sends no image provider to its runner, whatever routes and keys were copied into the settings, and scenes use library assets, uploaded pictures and the local engines. An evaluation on copied settings once spent the image budget that production falls back to.
